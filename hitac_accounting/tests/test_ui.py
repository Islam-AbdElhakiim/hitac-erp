# -*- coding: utf-8 -*-
from odoo.fields import Command
from odoo.tests import HttpCase, tagged


@tagged('post_install', '-at_install')
class TestHitacReportsUi(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.ref('base.user_admin').group_ids |= cls.env.ref('account.group_account_manager')
        company = cls.env.company
        if not cls.env['account.journal'].search([('company_id', '=', company.id), ('type', '=', 'sale')], limit=1):
            cls.skipTest(cls, "No chart of accounts installed")
        partner = cls.env['res.partner'].create({'name': 'UI Customer'})
        move = cls.env['account.move'].create({
            'move_type': 'out_invoice',
            'partner_id': partner.id,
            'invoice_date': '2026-01-15',
            'invoice_line_ids': [Command.create({'name': 'x', 'quantity': 1, 'price_unit': 100.0,
                                                 'tax_ids': [Command.clear()]})],
        })
        move.action_post()

    def _check_report(self, xmlid, expected_text, unfold_lazy=False):
        action = self.env.ref(xmlid)
        code = """
            const wait = (cond, timeout = 15000) => new Promise((resolve, reject) => {
                const start = Date.now();
                const tick = () => {
                    const res = cond();
                    if (res) { return resolve(res); }
                    if (Date.now() - start > timeout) { return reject(new Error("timeout")); }
                    setTimeout(tick, 100);
                };
                tick();
            });
            (async () => {
                await wait(() => document.querySelector('.o_hitac_report_table tbody tr'));
                const text = document.querySelector('.o_hitac_report_sheet').innerText;
                if (!text.includes(%(expected)r)) {
                    throw new Error('Missing text: ' + %(expected)r + ' in ' + text.slice(0, 500));
                }
                if (%(unfold)s) {
                    const before = document.querySelectorAll('.o_hitac_report_table tbody tr').length;
                    document.querySelector('.o_hitac_unfoldable .o_hitac_line_name').click();
                    await wait(() => document.querySelectorAll('.o_hitac_report_table tbody tr').length > before);
                }
                // change the date filter: re-render through the server
                document.querySelector('.o_hitac_report_filters button').click();
                const item = await wait(() => [...document.querySelectorAll('.o-dropdown-item')].find(
                    (el) => el.textContent.includes('Last Financial Year')));
                item.click();
                await wait(() => document.querySelector('.o_hitac_report_sheet').innerText.includes('2025'));
                console.log('test successful');
            })().catch((e) => console.error(e.message));
        """ % {'expected': expected_text, 'unfold': 'true' if unfold_lazy else 'false'}
        self.browser_js('/odoo/action-%s' % action.id, code, login='admin', timeout=60)

    def test_balance_sheet_ui(self):
        self._check_report('hitac_accounting.action_report_balance_sheet', 'LIABILITIES + EQUITY')

    def test_general_ledger_ui(self):
        self._check_report('hitac_accounting.action_report_general_ledger', 'General Ledger', unfold_lazy=True)

    def test_aged_receivable_ui(self):
        self._check_report('hitac_accounting.action_report_aged_receivable', 'UI Customer')

    def test_screens_open(self):
        actions = [
            ('hitac_accounting.action_account_asset', '.o_list_view, .o_view_nocontent'),
            ('hitac_accounting.action_account_asset_model', '.o_list_view, .o_view_nocontent'),
            ('hitac_accounting.action_hitac_budget', '.o_list_view, .o_view_nocontent'),
            ('hitac_accounting.action_bank_statement_line', '.o_list_view, .o_view_nocontent'),
            ('hitac_accounting.action_partner_followup', '.o_list_view, .o_view_nocontent'),
            ('hitac_accounting.action_hitac_followup_line', '.o_list_view'),
        ]
        for xmlid, selector in actions:
            action = self.env.ref(xmlid)
            code = """
                (async () => {
                    const start = Date.now();
                    while (!document.querySelector(%(sel)r)) {
                        if (Date.now() - start > 15000) { throw new Error('view not loaded'); }
                        await new Promise((r) => setTimeout(r, 100));
                    }
                    const createBtn = document.querySelector('.o_list_button_add');
                    if (createBtn && %(form)s) {
                        createBtn.click();
                        while (!document.querySelector('.o_form_view, .o_data_row.o_selected_row')) {
                            if (Date.now() - start > 15000) { throw new Error('form not loaded'); }
                            await new Promise((r) => setTimeout(r, 100));
                        }
                    }
                    console.log('test successful');
                })().catch((e) => console.error(e.message));
            """ % {'sel': selector, 'form': 'true'}
            self.browser_js('/odoo/action-%s' % action.id, code, login='admin', timeout=60)

        wizard = self.env.ref('hitac_accounting.action_hitac_lock_dates')
        self.browser_js('/odoo/action-%s' % wizard.id, """
            (async () => {
                const start = Date.now();
                while (!document.querySelector('.modal .o_form_view')) {
                    if (Date.now() - start > 15000) { throw new Error('wizard not loaded'); }
                    await new Promise((r) => setTimeout(r, 100));
                }
                console.log('test successful');
            })().catch((e) => console.error(e.message));
        """, login='admin', timeout=60)
