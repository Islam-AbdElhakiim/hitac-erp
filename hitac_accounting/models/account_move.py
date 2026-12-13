# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError


class AccountMove(models.Model):
    _inherit = 'account.move'

    asset_id = fields.Many2one('account.asset', string='Asset', index='btree_not_null', ondelete='cascade',
                               copy=False, check_company=True)
    asset_move_type = fields.Selection([
        ('depreciation', 'Depreciation'),
        ('disposal', 'Disposal'),
        ('sale', 'Sale'),
    ], default='depreciation', copy=False)
    asset_depreciation_amount = fields.Monetary(string='Depreciation', copy=False,
                                                currency_field='company_currency_id')
    asset_depreciated_value = fields.Monetary(string='Cumulative Depreciation',
                                              compute='_compute_asset_board_values',
                                              currency_field='company_currency_id')
    asset_remaining_value = fields.Monetary(string='Depreciable Value', compute='_compute_asset_board_values',
                                            currency_field='company_currency_id')
    asset_ids = fields.One2many('account.asset', compute='_compute_asset_ids', string='Assets')
    asset_count = fields.Integer(compute='_compute_asset_ids')

    @api.depends('asset_id.depreciation_move_ids.asset_depreciation_amount', 'asset_id.original_value',
                 'asset_id.salvage_value', 'date')
    def _compute_asset_board_values(self):
        self.asset_depreciated_value = 0.0
        self.asset_remaining_value = 0.0
        for asset in self.asset_id:
            cumulated = 0.0
            depreciable = asset.original_value - asset.salvage_value
            for move in asset.depreciation_move_ids.sorted(lambda m: (m.date, m.id or 0)):
                cumulated += move.asset_depreciation_amount
                if move in self:
                    move.asset_depreciated_value = cumulated
                    move.asset_remaining_value = depreciable - cumulated

    def _compute_asset_ids(self):
        assets = self.env['account.asset'].sudo().search([('original_move_line_ids', 'in', self.line_ids.ids)])
        for move in self:
            move_assets = assets.filtered(lambda a: a.original_move_line_ids & move.line_ids)
            move.asset_ids = move_assets.sudo(False)
            move.asset_count = len(move_assets)

    def action_open_assets(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Assets'),
            'res_model': 'account.asset',
            'view_mode': 'list,form',
            'domain': [('id', 'in', self.asset_ids.ids)],
        }

    def _post(self, soft=True):
        posted = super()._post(soft=soft)
        posted._auto_create_assets()
        return posted

    def _auto_create_assets(self):
        lines = self.env['account.move.line']
        for move in self:
            if not move.is_purchase_document(include_receipts=True):
                continue
            for line in move.invoice_line_ids:
                if (line.account_id.create_asset != 'no'
                        and line.display_type == 'product'
                        and move.company_currency_id.compare_amounts(line.balance, 0.0) > 0
                        and not self.env['account.asset'].search_count(
                            [('original_move_line_ids', 'in', line.id)], limit=1)):
                    lines |= line
        if lines:
            self.env['account.asset'].sudo()._create_from_move_lines(lines)

    def button_draft(self):
        for move in self:
            if move.asset_id and move.asset_move_type in ('disposal', 'sale') and move.state == 'posted':
                raise UserError(_("Reset the disposal of the asset by reopening it instead."))
        return super().button_draft()

    def action_open_asset(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'account.asset',
            'res_id': self.asset_id.id,
            'views': [[False, 'form']],
        }
