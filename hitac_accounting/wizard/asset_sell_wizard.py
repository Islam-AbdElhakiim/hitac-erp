# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError


class HitacAssetSellWizard(models.TransientModel):
    _name = 'hitac.asset.sell.wizard'
    _description = 'Dispose or Sell an Asset'
    _check_company_auto = True

    asset_id = fields.Many2one('account.asset', required=True, ondelete='cascade')
    company_id = fields.Many2one(related='asset_id.company_id')
    action = fields.Selection([('dispose', 'Dispose'), ('sell', 'Sell')], required=True, default='dispose')
    date = fields.Date(required=True, default=fields.Date.context_today)
    invoice_id = fields.Many2one('account.move', string='Customer Invoice', check_company=True,
                                 domain="[('move_type', '=', 'out_invoice'), ('state', '=', 'posted')]")
    invoice_line_id = fields.Many2one('account.move.line', string='Invoice Line', check_company=True,
                                      domain="[('move_id', '=', invoice_id), ('display_type', '=', 'product')]")
    gain_account_id = fields.Many2one('account.account', string='Gain Account', check_company=True,
                                      compute='_compute_accounts', store=True, readonly=False)
    loss_account_id = fields.Many2one('account.account', string='Loss Account', check_company=True,
                                      compute='_compute_accounts', store=True, readonly=False)

    @api.depends('company_id')
    def _compute_accounts(self):
        for wizard in self:
            company = wizard.company_id
            wizard.gain_account_id = wizard.gain_account_id or company.income_account_id
            wizard.loss_account_id = wizard.loss_account_id or company.expense_account_id

    @api.onchange('invoice_id')
    def _onchange_invoice_id(self):
        lines = self.invoice_id.invoice_line_ids.filtered(lambda l: l.display_type == 'product')
        self.invoice_line_id = lines[:1] if len(lines) == 1 else False

    def action_apply(self):
        self.ensure_one()
        if self.action == 'sell' and not self.invoice_line_id:
            raise UserError(_("Select the invoice line of the sale."))
        move = self.asset_id._dispose(
            self.date,
            invoice_line=self.invoice_line_id if self.action == 'sell' else None,
            gain_account=self.gain_account_id,
            loss_account=self.loss_account_id,
        )
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'account.move',
            'res_id': move.id,
            'views': [[False, 'form']],
        }
