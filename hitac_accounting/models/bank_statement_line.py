# -*- coding: utf-8 -*-
from odoo import fields, models, _


class AccountBankStatementLine(models.Model):
    _inherit = 'account.bank.statement.line'

    def action_hitac_reconcile(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Reconcile: %s', self.payment_ref or self.move_id.name),
            'res_model': 'hitac.bank.reconcile.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_st_line_id': self.id},
        }

    def action_hitac_undo_reconciliation(self):
        self.action_undo_reconciliation()
        return True

    def action_open_move(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'account.move',
            'res_id': self.move_id.id,
            'views': [[False, 'form']],
        }
