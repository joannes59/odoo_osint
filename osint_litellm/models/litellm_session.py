# -*- coding: utf-8 -*-
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import fields, models, api
import json
from odoo.http import request
from urllib.parse import parse_qs, urlparse

import logging

_logger = logging.getLogger(__name__)

class LitellmSession(models.Model):
    _name = 'litellm.session'
    _description = 'AI Session, group of prompt requests and messages'

    name = fields.Char('Name', required=True)
    fields.Datetime('Date', default=fields.Datetime.now)
    prompt_ids = fields.One2many('litellm.prompt', 'session_id', string='Prompts')
    channel_id = fields.Many2one('discuss.channel', string='Channel')
    
    
    def get_answer(self, channel, body, values, command=False):
        """ Return answer to the user """
        
        # Create agent context information
        agent_context = self.parse_website_url()
        agent_context['channel_id'] = channel.id
        agent_context['attachment_ids'] = values.get('attachment_ids', [])
        agent_context['author_id'] = values.get('author_id', 0)
        
        for item in ['lang', 'tz', 'uid']:
            agent_context[item] = self.env.context.get(item, '')
            
        if agent_context.get('debug'):
            msg = 'Agent context:\n' + json.dumps(agent_context, indent=4, ensure_ascii=False)
            _logger.info(msg)
            
        # arch = view._get_combined_arch()
        # view = self.env["ir.ui.view"].browse(view_id)

        prompt = self.with_context(agent_context=agent_context).get_litellm_prompt()
        prompt.question = body
        answer = prompt.with_context(agent_context=agent_context).send()
        
        return answer
    
    def get_litellm_model(self):
        """ return the litellm model to use """
        # TODO filter and select model by context
        
        litellm_model = self.env['litellm.model'].search([('authorized', '=', True)], 
                                                         order='sequence asc', 
                                                         limit=1)
        return litellm_model
        
    def get_system_skill(self):
        """ return system message on create prompt """
        # TODO filter and select skill by context
        skill_system_ids = self.env['osint.agent.skill'].search(
            [('role', '=', 'system')], order='sequence', limit=1)
        
        message_system = ''
        for skill_system in skill_system_ids:
            message_system += skill_system.build_skill()
            
        return message_system
        
    def get_internal_mcp(self):
        """ get default internal mcp """
        # TODO filter and select mcp server by context
        odoo_mcp = self.env['fastmcp.server'].search([('name', '=', 'internal_odoo')])
        return odoo_mcp
        
        
    def get_litellm_prompt(self):
        """ Complete or Create prompt to ask llm """
        # TODO get previews prompt if needed by context
        message_system = self.get_system_skill()
        mcp_server = self.get_internal_mcp()
        litellm_model = self.get_litellm_model()
        
        prompt = self.prompt_ids.create({
            'session_id': self.id,
            'model_id': litellm_model.id,
            'message_system': message_system,
            'mcp_ids': mcp_server,
                })
        return prompt
               
        
    @api.model
    def parse_website_url(self):
        """ Get information about the web page being viewed by the user."""
        
        res = {}
        current_url = ''
        
        if request and hasattr(request, 'httprequest'):
            current_url = request.httprequest.headers.get('Referer')
            
        if current_url:
            parsed = urlparse(current_url)
            res = {
                "scheme": parsed.scheme,  # ex: 'https'
                "domain": parsed.netloc,  # ex: 'mon-site.com'
                "path": parsed.path,  # ex: '/shop/category/2'
                "query": parse_qs(parsed.query),  # ex: {'debug': ['1']}
                #"fragment": parsed.fragment,
            }
            
            if res['path'].startswith('/odoo/'):
                res['side'] = 'backend'
                res['res_id'] = 0
                
                backend_path = res['path'].replace('\n', '').split('/')
                
                action = backend_path[2]
                act_window = self.env['ir.actions.act_window']
                
                if action.startswith('action-'):
                    res['view_name'] = ''
                    action_id = action.replace('action-', '')
                    if action_id.isnumeric():
                        act_window = act_window.browse(int(action_id))
                else:
                    res['view_name'] = action
                    act_window = act_window.search([('path', '=', action)], limit=1)
                
                if act_window:
                    res['res_model'] = act_window.res_model
                    res['act_window_id'] = act_window.id
                    res['view_mode'] = act_window.view_mode
                    res['view_domain'] = act_window.domain
                    res['view_type'] = act_window.view_mode.split(',')[0]
                    
                if res['query'] and res['query'].get('view_type'):
                    res['view_type'] = res['query']['view_type'][0]

                if len(backend_path) >= 3 and backend_path[-1].isnumeric():
                    res['res_id'] = int(backend_path[-1])
                    res['view_type'] = 'form' 
                    
                if res['query'] and res['query'].get('debug'):
                    res['debug'] = True
                else:
                    res['debug'] = False
                        
            else:
                res['side'] = 'website'
                
        return res