#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Created on Sat Aug 22 16:13:57 2026

@author: joannes
"""
from odoo import api, fields, models
from odoo.exceptions import UserError

import logging

_logger = logging.getLogger(__name__)


class LitellmPromptMessage(models.Model):
    _name = 'litellm.prompt.message'
    _description = 'Prompt Message'
    _order = 'sequence, id'

    sequence = fields.Integer('Sequence', default=100)
    prompt_id = fields.Many2one('litellm.prompt', string='Prompt',
                                required=True, ondelete='cascade')
    
    message_json = fields.Json('Message (JSON)')

    role = fields.Selection([
        ('system', 'System'),
        ('error', 'Error'),
        ('developer', 'Developer'),
        ('tool', 'Tool'),
        ('user', 'User'),
        ('assistant', 'Assistant'),
    ], string='Role', required=True, default='user')
    
    content = fields.Text('Content')
    reasoning_content = fields.Text('reasoning_content')
    
    prompt_eval_count = fields.Float("Token in")
    eval_count = fields.Float("Total Token")
    cost = fields.Float("Cost")
    total_duration = fields.Float("Duration")
    
    mcp_ids = fields.Many2many('fastmcp.server', string='MCP server')
    tool_call_id = fields.Char('Tool call ID')
    tool_calls = fields.Json('Tool calls (JSON)')
    response_tool_call_id = fields.Many2one('fastmcp.tool.call', string="Tool call")
    
    
    

            
                
        
        
        
    

        
        
    