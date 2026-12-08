import asyncio
import json
import logging
import time

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

from .mcp_client import flatten_exception, open_mcp_session
from odoo.tools.safe_eval import safe_eval
import traceback

_logger = logging.getLogger(__name__)


class FastMCPToolCall(models.Model):
    _name = 'fastmcp.tool.call'
    _description = 'MCP Tool Call'
    _inherit = ['json.field.editor.mixin']
    _order = 'id desc'

    tool_id = fields.Many2one(
        'fastmcp.tool', string='Tool', index=True,
        ondelete='cascade',
    )
    mcp_server_id = fields.Many2one(
        related='tool_id.mcp_server_id', string='MCP Server',
        store=True, index=True, readonly=True,
    )
    tool_description = fields.Text(related='tool_id.description', readonly=True)
    input_schema = fields.Json(related='tool_id.input_schema', readonly=True)

    # --- Call parameters -------------------------------------------------
    tool_call_id = fields.Char('Tool call ID')
    tool_call_raw = fields.Json('Tool Call (JSON)', help="JSON Tool Call from llm.")
    arguments = fields.Json(
        'Arguments (JSON)', 
        help="JSON object passed as `arguments` to call_tool.",
    )
    tool_call_type = fields.Selection([('function', 'Function')], string="Type")
    timeout = fields.Integer(
        'Timeout (s)', default=60,
        help="Maximum duration of the whole call (connection included). 0 = no limit.",
    )

    # --- Execution & response -------------------------------------------
    state = fields.Selection(
        [('draft', 'Draft'), ('ready', 'Ready'), ('running', 'Running'), ('success', 'Success'), ('error', 'Error')],
        default='draft', copy=False, index=True,
    )
    content = fields.Text('Content', compute='_compute_content')
    
    call_date = fields.Datetime('Called on', readonly=True, copy=False)
    duration = fields.Float('Duration (s)', readonly=True, copy=False, digits=(16, 3))
    

    result_text = fields.Text('Text Result', readonly=True, copy=False)
    structured_content = fields.Text('Structured Content', readonly=True, copy=False)
    raw_response = fields.Json('Raw Response', readonly=True, copy=False)
    error_message = fields.Text('Error', readonly=True, copy=False)

    # ---------------------------------------------------------------------
    # Compute / constraints
    # ---------------------------------------------------------------------
    @api.depends('tool_id.name')
    def _compute_display_name(self):
        for call in self:
            call.display_name = f"{call.tool_id.name or ''}"
            
    @api.depends('raw_response')
    def _compute_content(self):
        for call in self:
            content = ''
            if call.state == "success":
                if call.raw_response.get("structuredContent"):
                    content = json.dumps(call.raw_response["structuredContent"], ensure_ascii=False, default=str)
                    
                elif call.raw_response.get("content"):
                    
                    for item in call.raw_response['content']:
                        if item.get('type', '?') == 'text':
                            if content:
                                content += '\n'
                            content += item.get('text', '')
            else:
                if call.raw_response.get("content"):
                    
                    for item in call.raw_response['content']:
                        if item.get('type', '?') == 'text':
                            if content:
                                content += '\n'
                            content += item.get('text', '')
                else:
                    content = "Unknown error while executing the tool"
                
                            
            call.content = content


    # ---------------------------------------------------------------------
    # Helpers
    # ---------------------------------------------------------------------

    @api.model
    def to_json(self, response_tool_calls):
        """ convert and save tools """
        result = {}
        
        if response_tool_calls is not None:
            if isinstance(response_tool_calls, dict):
                result = response_tool_calls
            elif hasattr(response_tool_calls, 'model_dump'):        # Pydantic v2, v3
                result = response_tool_calls.model_dump(exclude_none=True)
            elif hasattr(response_tool_calls, 'dict'):              # Pydantic v1
                result = response_tool_calls.dict(exclude_none=True)
            else:
                # TODO erreur format
                result = {}
     
        return result

    @api.model
    def create_tool_call(self, tool):
        """ Create a tool call with json tool description returned by llm """
        tool_call_vals = {'tool_call_raw': tool}
        tool_call = self.env['fastmcp.tool.call'].create(tool_call_vals)
        return tool_call
    
    def check_tool_call(self):
        """ Check and complete the tool call """
        self.ensure_one()        
        tool_vals = self.tool_call_raw or {}
        self.tool_call_id = tool_vals.get('id')
        
        if tool_vals.get('type', '?') == 'function':
            function_name = tool_vals['function'].get('name', '?')            
            function_ids = self.env['fastmcp.tool'].search([('name', '=', function_name)])
            
            if len(function_ids) == 1:
                self.tool_id = function_ids
                arguments_txt = tool_vals['function'].get('arguments')
                
                if not arguments_txt:
                    arguments = {}
                elif type(arguments_txt) == str:
                    try:
                        arguments = json.loads(arguments_txt)
                    except json.JSONDecodeError as e:
                        arguments = {}
                        self.state = 'error'
                        self.error_message = f'JSON argument error:{e}'
                elif type(arguments_txt) == dict:
                    arguments = arguments_txt
                else:
                    arguments = {}
                    self.state = 'error'
                    self.error_message = f'JSON argument error:{arguments_txt}'
                    
                self.arguments = arguments

            else:
                self.state = 'error'
                self.error_message = f'Tool not finding: {function_name}'
                
            
    @api.model
    def _run_async_call(self, server_url, apikey, tool_name, arguments, timeout=None):
        """Run call_tool in a fresh event loop (Odoo workers are synchronous)."""
        async def _call():
            async with open_mcp_session(server_url, apikey) as session:
                return await session.call_tool(tool_name, arguments)

        async def main():
            return await asyncio.wait_for(_call(), timeout=timeout or None)

        return asyncio.run(main())

    def _prepare_result_vals(self, result):
        """Convert a CallToolResult into field values."""
        #data = result.model_dump(mode='json', by_alias=True, exclude_none=True)
        print('----_prepare_result_vals----result-----', type(result), result)
        print('-------------dir(result--------------', dir(result))
        
        data = self.to_json(result)
        return {'raw_response': data}

    # ---------------------------------------------------------------------
    # Actions
    # ---------------------------------------------------------------------
    def action_call_tool(self):
        """ MCP server call tool """ 
        for call in self:
            start = time.monotonic()
            call.call_date = fields.Datetime.now()
            call.check_tool_call()
            
            if call.tool_id:
                if call._check_required_arguments():
                            
                    if call.mcp_server_id.built_in:
                        call._execute_built_in()
                    else:
                        call._execute_external()
                        
                    if call.raw_response.get('isError'):
                        call.state = 'error'
                    else:
                        call.state = 'success'                        
                else:
                    call.state = 'error'
            else:
                call.state = 'error'
                                    
            call.duration = time.monotonic() - start
            

    def _check_required_arguments(self):
        """Light validation against the `required` list of the tool input schema."""
        self.ensure_one()
        schema = self.tool_id.input_schema or {}
        required = schema.get('required') or []
        missing = [key for key in required if key not in self.arguments]
        if missing:
            self.state = 'error'
            e = ", ".join(missing)
            self.error_message = f"Missing required argument(s): {e}"
            return False
        else:
            return True

    def _execute_external(self):
        """ Call external MCP server """
        self.ensure_one()
        server = self.tool_id.mcp_server_id
        raw_response = {'isError': True, 'content': ''}

        try:
            result = self._run_async_call(
                server.server_url,
                server.get_server_apikey(),
                self.tool_id.name,
                self.arguments or {},
                self.timeout,
            )
        except Exception as e:
            error_message = ''
            for exc in e.exceptions:
                error_message += flatten_exception(exc)
                
            raw_response['content'] = [{'type': 'text', 'error':error_message}]

        else:
            raw_response = self.to_json(result)
        
        self.raw_response = raw_response
            
            
    def _get_eval_context(self):
        """Context to push on execute python."""
        self.ensure_one()

        eval_context = {
            'env': self.env,
            'properties': self.arguments or {},
            'logger': _logger,
            'result': None,   # the python code return response
        }
        return eval_context

    def _format_result(self, result):
        """Convert result in MCP blok list."""
        if isinstance(result, str):
            text = result
        else:
            # list, dict, int... => JSON readable by LLM
            text = json.dumps(result, ensure_ascii=False, default=str)
        return [{'type': 'text', 'text': text}]

    def _execute_built_in(self):
        """ Buit in function to execute """
        self.ensure_one()
        eval_context = self._get_eval_context()
        code = (self.tool_id.code or '')
        raw_response = {'isError': True, 'content': ''}
        
        if not code:
            raw_response['content'] = "No code on this call tool"
        else:
            try:
                safe_eval(
                    code,
                    context=eval_context,
                    mode='exec',
                )
            except Exception as e:
                raw_response['content'] = [{'type': 'text', 'error':str(e)}]
                
            else:            
                raw_response['isError'] = False
                raw_response['structuredContent'] = {'result': eval_context.get('result')}
                
        self.raw_response = raw_response
    
