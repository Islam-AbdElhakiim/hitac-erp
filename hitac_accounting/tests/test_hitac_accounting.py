# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import fields
from odoo.fields import Command
from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.addons.hitac_accounting.controllers.main import HitacFinancialReportController


@tagged('post_install', '-at_install')
class TestHitacAccounting(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.group_ids |= cls.env.ref('account.group_account_manager')
        cls.report = cls.env['hitac.financial.report']
        cls.revenue = cls.company_data['default_account_revenue']
        cls.expense = cls.company_data['default_account_expense']
        cls.receivable = cls.company_data['default_account_receivable']
        cls.misc_journal = cls.company_data['default_journal_misc']
        cls.bank_journal = cls.company_data['default_journal_bank']

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------

    def _invoice(self, amount, date, move_type='out_invoice', partner=None, account=None, post=True):
        line = {'name': 'line', 'quantity': 1, 'price_unit': amount, 'tax_ids': [Command.clear()]}
        if account:
            line['account_id'] = account.id
        move = self.env['account.move'].create({
            'move_type': move_type,
            'partner_id': (partner or self.partner_a).id,
            'invoice_date': date,
            'date': date,
            'invoice_line_ids': [Command.create(line)],
        })
        if post:
            move.action_post()
        return move

    def _options(self, report_key, date_from, date_to, **kwargs):
        options = {'date': {'filter': 'custom', 'date_from': date_from, 'date_to': date_to}}
        options.update(kwargs)
        return options

    def _line(self, data, line_id):
        return next(line for line in data['lines'] if line['id'] == line_id)

    def _values(self, line):
        return [c['value'] for c in line['columns'] if c['type'] == 'monetary']

    # ------------------------------------------------------------------
    # financial reports
    # ------------------------------------------------------------------

    def test_balance_sheet_and_profit_loss(self):
        self._invoice(1000.0, '2025-03-01')
        self._invoice(400.0, '2025-04-01', move_type='in_invoice')
        # previous year profit (must land in previous years earnings)
        self._invoice(250.0, '2024-06-01')

        bs = self.report.get_report_data('balance_sheet', self._options('balance_sheet', '2025-01-01', '2025-12-31'))
        assets = self._values(self._line(bs, 'bs_assets'))[0]
        liabilities = self._values(self._line(bs, 'bs_liabilities'))[0]
        equity = self._values(self._line(bs, 'bs_equity'))[0]
        self.assertAlmostEqual(assets, liabilities + equity)
        self.assertAlmostEqual(self._values(self._line(bs, 'bs_current_year_earnings'))[0], 600.0)
        self.assertAlmostEqual(self._values(self._line(bs, 'bs_previous_years_earnings'))[0], 250.0)
        self.assertAlmostEqual(self._values(self._line(bs, 'bs_total_liabilities_equity'))[0], assets)

        pl = self.report.get_report_data('profit_loss', self._options(
            'profit_loss', '2025-01-01', '2025-12-31',
            comparison={'filter': 'same_last_year', 'number_period': 1}))
        net = self._values(self._line(pl, 'pl_net_profit'))
        self.assertEqual(len(pl['columns']), 2)
        self.assertAlmostEqual(net[0], 600.0)
        self.assertAlmostEqual(net[1], 250.0)

    def test_trial_balance_and_ledgers(self):
        self._invoice(1000.0, '2024-05-01')
        self._invoice(300.0, '2025-02-01')
        tb = self.report.get_report_data('trial_balance', self._options('trial_balance', '2025-01-01', '2025-12-31'))
        total = self._values(self._line(tb, 'tb_total'))
        self.assertAlmostEqual(total[0], 0.0)          # initial balance
        self.assertAlmostEqual(total[1], total[2])     # debit == credit
        self.assertAlmostEqual(total[3], 0.0)          # end balance
        # previous year revenue moved to the undistributed earnings
        revenue_line = self._line(tb, 'tb|account:%s' % self.revenue.id)
        self.assertAlmostEqual(self._values(revenue_line)[0], 0.0)

        options = self._options('general_ledger', '2025-01-01', '2025-12-31')
        gl = self.report.get_report_data('general_ledger', options)
        receivable_line = self._line(gl, 'gl|account:%s' % self.receivable.id)
        self.assertTrue(receivable_line['lazy'])
        children = self.report.get_expanded_lines('general_ledger', options, receivable_line['id'])
        self.assertEqual(children[0]['name'], 'Initial Balance')
        self.assertAlmostEqual(children[0]['columns'][5]['value'], 1000.0)
        self.assertAlmostEqual(children[-1]['columns'][5]['value'], 1300.0)

        pl_options = self._options('partner_ledger', '2025-01-01', '2025-12-31')
        ledger = self.report.get_report_data('partner_ledger', pl_options)
        partner_line = self._line(ledger, 'pl|partner:%s' % self.partner_a.id)
        self.assertAlmostEqual(partner_line['columns'][5]['value'], 1300.0)
        action = self.report.action_open_line('partner_ledger', pl_options, partner_line['id'])
        self.assertEqual(action['res_model'], 'account.move.line')

        full = self.report.get_full_report('general_ledger', options)
        self.assertGreater(len(full['lines']), len(gl['lines']))
        xlsx = HitacFinancialReportController()._build_xlsx(full)
        self.assertTrue(xlsx.startswith(b'PK'))
        html = self.env['ir.actions.report']._render_qweb_html(
            'hitac_accounting.report_financial', [], data={'report_key': 'general_ledger', 'options': options})[0]
        self.assertIn(b'General Ledger', html)

    def test_aged_receivable_at_date(self):
        invoice = self._invoice(1000.0, '2025-01-01')
        payment = self.env['account.payment.register'].with_context(
            active_model='account.move', active_ids=invoice.ids).create({
                'payment_date': '2025-03-01', 'amount': 400.0})._create_payments()
        self.assertTrue(payment)

        before = self.report.get_report_data('aged_receivable',
                                             self._options('aged_receivable', '2025-02-15', '2025-02-15'))
        after = self.report.get_report_data('aged_receivable',
                                            self._options('aged_receivable', '2025-03-15', '2025-03-15'))
        partner_id = 'ar|partner:%s' % self.partner_a.id
        self.assertAlmostEqual(self._values(self._line(before, partner_id))[-1], 1000.0)
        self.assertAlmostEqual(self._values(self._line(after, partner_id))[-1], 600.0)

    def test_tax_report(self):
        tax = self.tax_sale_a
        move = self.env['account.move'].create({
            'move_type': 'out_invoice',
            'partner_id': self.partner_a.id,
            'invoice_date': '2025-05-01',
            'invoice_line_ids': [Command.create({'name': 'x', 'quantity': 1, 'price_unit': 100.0,
                                                 'tax_ids': [Command.set(tax.ids)]})],
        })
        move.action_post()
        data = self.report.get_report_data('tax_report', self._options('tax_report', '2025-01-01', '2025-12-31'))
        line = self._line(data, 'tax_sale|tax:%s' % tax.id)
        self.assertAlmostEqual(self._values(line)[0], 100.0)
        self.assertAlmostEqual(self._values(line)[1], move.amount_tax)

    # ------------------------------------------------------------------
    # assets
    # ------------------------------------------------------------------

    def _asset(self, **vals):
        values = {
            'name': 'Laptop',
            'original_value': 1200.0,
            'acquisition_date': '2025-01-01',
            'method': 'linear',
            'method_number': 12,
            'method_period': '1',
            'prorata_computation_type': 'none',
            'account_asset_id': self.company_data['default_account_assets'].id,
            'account_depreciation_id': self.company_data['default_account_assets'].copy().id,
            'account_depreciation_expense_id': self.expense.id,
            'journal_id': self.misc_journal.id,
        }
        values.update(vals)
        return self.env['account.asset'].create(values)

    def test_asset_linear(self):
        asset = self._asset()
        asset.validate()
        moves = asset.depreciation_move_ids
        self.assertEqual(len(moves), 12)
        self.assertEqual(set(moves.mapped('asset_depreciation_amount')), {100.0})
        self.assertEqual(set(moves.mapped('state')), {'posted'})  # all in the past
        self.assertAlmostEqual(asset.book_value, 0.0)
        self.assertEqual(moves.sorted('date')[-1].asset_remaining_value, 0.0)

    def test_asset_prorata_and_degressive(self):
        daily = self._asset(acquisition_date='2025-01-16', method_period='12', method_number=5,
                            prorata_computation_type='daily_computation', original_value=10000.0)
        daily.compute_depreciation_board()
        amounts = daily.depreciation_move_ids.sorted('date').mapped('asset_depreciation_amount')
        self.assertEqual(len(amounts), 6)
        self.assertAlmostEqual(sum(amounts), 10000.0)
        self.assertLess(amounts[0], amounts[1])

        degressive = self._asset(method='degressive_then_linear', method_period='12', method_number=5,
                                 method_progress_factor=0.4, original_value=10000.0, salvage_value=1000.0)
        degressive.compute_depreciation_board()
        amounts = degressive.depreciation_move_ids.sorted('date').mapped('asset_depreciation_amount')
        self.assertAlmostEqual(sum(amounts), 9000.0)
        self.assertAlmostEqual(amounts[0], 3600.0)  # 40% of the depreciable 9000

    def test_asset_dispose_and_sell(self):
        today = fields.Date.today()
        asset = self._asset(acquisition_date=today - timedelta(days=60), method_number=24)
        asset.validate()
        wizard = self.env['hitac.asset.sell.wizard'].create({
            'asset_id': asset.id, 'action': 'dispose', 'date': today,
            'loss_account_id': self.expense.id, 'gain_account_id': self.revenue.id,
        })
        wizard.action_apply()
        self.assertEqual(asset.state, 'close')
        disposal = asset.depreciation_move_ids.filtered(lambda m: m.asset_move_type == 'disposal')
        self.assertEqual(disposal.state, 'posted')
        self.assertFalse(asset.depreciation_move_ids.filtered(lambda m: m.state == 'draft'))
        asset_account_balance = sum(self.env['account.move.line'].search([
            ('move_id.asset_id', '=', asset.id), ('account_id', '=', asset.account_asset_id.id)]).mapped('balance'))
        self.assertAlmostEqual(asset_account_balance, -1200.0)

        sold = self._asset(name='Car', acquisition_date='2025-01-01', method_number=12)
        sold.validate()  # fully depreciated
        invoice = self._invoice(300.0, today)
        self.env['hitac.asset.sell.wizard'].create({
            'asset_id': sold.id, 'action': 'sell', 'date': today, 'invoice_id': invoice.id,
            'invoice_line_id': invoice.invoice_line_ids.id,
            'gain_account_id': self.revenue.id, 'loss_account_id': self.expense.id,
        }).action_apply()
        sale = sold.depreciation_move_ids.filtered(lambda m: m.asset_move_type == 'sale')
        gain_line = sale.line_ids.filtered(lambda l: l.balance < 0 and l.account_id == self.revenue)
        self.assertAlmostEqual(gain_line.balance, -300.0)

    def test_asset_from_bill(self):
        asset_account = self.company_data['default_account_assets']
        model = self._asset(state='model', name='Computers', original_value=0.0, method_number=36)
        asset_account.write({'create_asset': 'validate', 'asset_model_id': model.id})
        bill = self._invoice(3600.0, '2025-01-01', move_type='in_invoice', account=asset_account)
        self.assertEqual(bill.asset_count, 1)
        asset = bill.asset_ids
        self.assertEqual(asset.state, 'open')
        self.assertEqual(asset.method_number, 36)
        self.assertAlmostEqual(asset.original_value, 3600.0)

    # ------------------------------------------------------------------
    # budgets / follow-ups / bank / lock dates
    # ------------------------------------------------------------------

    def test_budget(self):
        self._invoice(500.0, '2025-02-01')
        self._invoice(200.0, '2025-02-01', move_type='in_invoice')
        budget = self.env['hitac.budget'].create({
            'name': 'B2025', 'date_from': '2025-01-01', 'date_to': '2025-12-31',
            'line_ids': [
                Command.create({'name': 'Sales', 'account_ids': [Command.set(self.revenue.ids)],
                                'planned_amount': 1000.0}),
                Command.create({'name': 'Costs', 'account_ids': [Command.set(self.expense.ids)],
                                'planned_amount': 400.0}),
            ],
        })
        sales, costs = budget.line_ids
        self.assertAlmostEqual(sales.practical_amount, 500.0)
        self.assertAlmostEqual(sales.percentage, 50.0)
        self.assertAlmostEqual(costs.practical_amount, 200.0)
        self.assertAlmostEqual(sales.theoretical_amount, 1000.0)  # period is over

    def test_followup(self):
        self.env['hitac.followup.line'].search([]).unlink()
        level1 = self.env['hitac.followup.line'].create({'name': 'L1', 'delay': 10})
        level2 = self.env['hitac.followup.line'].create({'name': 'L2', 'delay': 40})
        self.partner_a.email = 'customer@example.com'
        self._invoice(100.0, fields.Date.today() - timedelta(days=20))
        partner = self.partner_a
        self.assertEqual(partner.followup_status, 'in_need_of_action')
        self.assertEqual(partner.followup_next_level_id, level1)
        self.assertIn(partner, self.env['res.partner'].search([('followup_status', 'in', ['in_need_of_action'])]))
        partner.action_send_followup()
        partner.invalidate_recordset()
        self.assertEqual(partner.followup_line_id, level1)
        self.assertEqual(partner.followup_status, 'with_overdue_invoices')
        self.assertEqual(partner.followup_next_action_date, fields.Date.today() + timedelta(days=30))
        self.assertNotEqual(level2, partner.followup_line_id)
        pdf_html = self.env['ir.actions.report']._render_qweb_html(
            'hitac_accounting.report_followup', partner.ids)[0]
        self.assertIn(b'Statement of Account', pdf_html)

    def test_bank_reconciliation(self):
        invoice = self._invoice(1000.0, '2025-01-10')
        st_line = self.env['account.bank.statement.line'].create({
            'journal_id': self.bank_journal.id, 'date': '2025-01-20', 'payment_ref': invoice.name,
            'amount': 1000.0,
        })
        wizard = self.env['hitac.bank.reconcile.wizard'].with_context(
            default_st_line_id=st_line.id).create({})
        self.assertEqual(wizard.move_line_ids, invoice.line_ids.filtered(
            lambda l: l.account_id.account_type == 'asset_receivable'))
        self.assertAlmostEqual(wizard.difference, 0.0)
        wizard.action_reconcile()
        self.assertTrue(st_line.is_reconciled)
        self.assertIn(invoice.payment_state, ('paid', 'in_payment'))

        # bank fees booked directly on an expense account
        fees = self.env['account.bank.statement.line'].create({
            'journal_id': self.bank_journal.id, 'date': '2025-01-21', 'payment_ref': 'Fees', 'amount': -15.0,
        })
        self.env['hitac.bank.reconcile.wizard'].with_context(default_st_line_id=fees.id).create({
            'writeoff_account_id': self.expense.id,
        }).action_reconcile()
        self.assertTrue(fees.is_reconciled)
        self.assertAlmostEqual(fees.move_id.line_ids.filtered(lambda l: l.account_id == self.expense).balance, 15.0)

        # partial: only half of a new invoice is paid
        invoice2 = self._invoice(500.0, '2025-01-10')
        partial = self.env['account.bank.statement.line'].create({
            'journal_id': self.bank_journal.id, 'date': '2025-01-22', 'payment_ref': 'part', 'amount': 200.0,
            'partner_id': self.partner_a.id,
        })
        self.env['hitac.bank.reconcile.wizard'].with_context(default_st_line_id=partial.id).create({
            'move_line_ids': [Command.set(invoice2.line_ids.filtered(
                lambda l: l.account_id.account_type == 'asset_receivable').ids)],
        }).action_reconcile()
        self.assertTrue(partial.is_reconciled)
        self.assertAlmostEqual(invoice2.amount_residual, 300.0)

        partial.action_hitac_undo_reconciliation()
        self.assertFalse(partial.is_reconciled)
        self.assertAlmostEqual(invoice2.amount_residual, 500.0)

    def test_lock_dates(self):
        wizard = self.env['hitac.lock.dates.wizard'].create({'fiscalyear_lock_date': '2024-12-31'})
        wizard.action_save()
        self.assertEqual(str(self.env.company.fiscalyear_lock_date), '2024-12-31')
