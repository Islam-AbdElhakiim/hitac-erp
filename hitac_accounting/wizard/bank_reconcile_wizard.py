# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError
from odoo.fields import Command


class HitacBankReconcileWizard(models.TransientModel):
    _name = 'hitac.bank.reconcile.wizard'
    _description = 'Bank Statement Line Reconciliation'
    _check_company_auto = True

    st_line_id = fields.Many2one('account.bank.statement.line', string='Bank Transaction', required=True,
                                 ondelete='cascade')
    company_id = fields.Many2one(related='st_line_id.company_id')
    currency_id = fields.Many2one(related='company_id.currency_id')
    journal_id = fields.Many2one(related='st_line_id.journal_id')
    date = fields.Date(related='st_line_id.date')
    payment_ref = fields.Char(related='st_line_id.payment_ref', string='Transaction')
    partner_id = fields.Many2one('res.partner', string='Partner', check_company=True)
    amount = fields.Monetary(string='Amount', compute='_compute_amounts',
                             help="Transaction amount in company currency.")
    move_line_ids = fields.Many2many(
        'account.move.line', 'hitac_bank_rec_wizard_aml_rel', 'wizard_id', 'line_id',
        string='Matched Items', check_company=True)
    selected_amount = fields.Monetary(compute='_compute_amounts')
    difference = fields.Monetary(compute='_compute_amounts')
    writeoff_account_id = fields.Many2one('account.account', string='Counterpart Account', check_company=True,
                                          help="Account receiving the remaining amount (bank fees, "
                                               "direct expense, ...). Leave empty to keep it in the "
                                               "suspense account (partial reconciliation).")
    writeoff_label = fields.Char(string='Counterpart Label')

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        st_line = self.env['account.bank.statement.line'].browse(res.get('st_line_id'))
        if not st_line:
            return res
        res['partner_id'] = st_line.partner_id.id
        res['writeoff_label'] = st_line.payment_ref
        if 'move_line_ids' in fields_list:
            res['move_line_ids'] = [Command.set(st_line._hitac_suggested_lines().ids)]
        return res

    @api.depends('st_line_id', 'move_line_ids')
    def _compute_amounts(self):
        for wizard in self:
            liquidity_lines, _suspense, _other = wizard.st_line_id._seek_for_lines()
            amount = sum(liquidity_lines.mapped('balance'))
            selected = sum(wizard.move_line_ids.mapped('amount_residual'))
            wizard.amount = amount
            wizard.selected_amount = selected
            wizard.difference = amount - selected

    def _matching_domain(self):
        self.ensure_one()
        return self.st_line_id._get_default_amls_matching_domain()

    def action_reconcile(self):
        self.ensure_one()
        st_line = self.st_line_id
        currency = self.currency_id
        liquidity_lines, suspense_lines, other_lines = st_line._seek_for_lines()
        if other_lines:
            raise UserError(_("This transaction is already reconciled. Undo the reconciliation first."))
        if len(liquidity_lines) != 1:
            raise UserError(_("The transaction %s has an unexpected structure.", st_line.display_name))
        if not self.move_line_ids and not self.writeoff_account_id:
            raise UserError(_("Select the items to match or a counterpart account."))
        invalid = self.move_line_ids.filtered_domain(['!', *self._matching_domain()])
        if invalid:
            raise UserError(_("These items can't be matched: %s", ', '.join(invalid.mapped('display_name'))))

        if self.partner_id != st_line.partner_id:
            st_line.partner_id = self.partner_id

        # amount still to allocate, expressed like the residual of the matched items
        remaining = liquidity_lines.balance
        counterparts = []  # (matched aml | None, vals)
        for aml in self.move_line_ids.sorted(lambda l: (l.date_maturity or l.date, l.id)):
            if currency.is_zero(remaining):
                break
            residual = aml.amount_residual
            if (residual > 0) == (remaining > 0) and currency.compare_amounts(abs(residual), abs(remaining)) > 0:
                residual = remaining  # partial payment of this item
            remaining = currency.round(remaining - residual)
            counterparts.append((aml, {
                'name': aml.move_id.name if aml.name in (False, '', aml.move_id.name) else
                '%s: %s' % (aml.move_id.name, aml.name),
                'account_id': aml.account_id.id,
                'partner_id': aml.partner_id.id,
                'balance': -residual,
                'amount_currency': -residual,
                'currency_id': currency.id,
            }))
        if not currency.is_zero(remaining):
            account = self.writeoff_account_id or st_line.journal_id.suspense_account_id
            counterparts.append((None, {
                'name': self.writeoff_label or st_line.payment_ref,
                'account_id': account.id,
                'partner_id': self.partner_id.id,
                'balance': -remaining,
                'amount_currency': -remaining,
                'currency_id': currency.id,
            }))

        move = st_line.move_id
        existing = move.line_ids
        move.with_context(force_delete=True, skip_readonly_check=True).write({
            'line_ids': [Command.unlink(line.id) for line in suspense_lines]
                        + [Command.create(vals) for _aml, vals in counterparts],
        })
        new_lines = (move.line_ids - existing).sorted('id')
        for (aml, _vals), new_line in zip(counterparts, new_lines):
            if aml:
                (new_line + aml).reconcile()
        return {'type': 'ir.actions.act_window_close'}


class AccountBankStatementLine(models.Model):
    _inherit = 'account.bank.statement.line'

    def _hitac_suggested_lines(self):
        """Open items whose residual or reference matches the transaction."""
        self.ensure_one()
        AML = self.env['account.move.line']
        liquidity_lines, _suspense, other_lines = self._seek_for_lines()
        if other_lines or not liquidity_lines:
            return AML
        amount = liquidity_lines.balance
        domain = self._get_default_amls_matching_domain()
        if self.payment_ref:
            by_ref = AML.search(domain + ['|', ('move_id.name', '=', self.payment_ref.strip()),
                                          ('move_id.ref', '=', self.payment_ref.strip())], limit=5)
            if by_ref:
                return by_ref
        if self.partner_id:
            partner_lines = AML.search(domain + [('partner_id', '=', self.partner_id.commercial_partner_id.id)])
            exact = partner_lines.filtered(lambda l: self.company_id.currency_id.compare_amounts(
                l.amount_residual, amount) == 0)
            if exact:
                return exact[:1]
        return AML
