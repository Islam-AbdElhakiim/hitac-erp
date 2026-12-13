# -*- coding: utf-8 -*-
{
    'name': 'Hitac Accounting',
    'version': '19.0.1.0.0',
    'summary': 'Full accounting on top of Invoicing: financial reports, assets, '
               'budgets, bank reconciliation, follow-ups, lock dates',
    'description': """
Hitac Accounting
================
Turns the Community "Invoicing" app into a full accounting application,
modelled on the Odoo Accounting app:

* Interactive financial reports (Balance Sheet, Profit & Loss, Trial Balance,
  General Ledger, Partner Ledger, Aged Receivable / Payable, Tax Report)
  with period comparison, journal / analytic filters, drill-down, PDF and XLSX export.
* Fixed asset management with depreciation boards (linear, declining,
  declining-then-linear), auto-creation from vendor bills, disposal / sale.
* Budgets per account / analytic account with planned vs. achieved.
* Bank reconciliation of statement lines against open items or write-off accounts.
* Customer payment follow-ups (levels, statement PDF, e-mail, daily cron).
* Lock dates management and accountant / auditor access levels.
""",
    'author': 'Islam Elsayed',
    'category': 'Accounting/Accounting',
    'depends': ['account'],
    'data': [
        'security/hitac_accounting_security.xml',
        'security/ir.model.access.csv',
        'report/financial_report_templates.xml',
        'report/followup_report_templates.xml',
        'data/hitac_accounting_data.xml',
        'views/financial_report_actions.xml',
        'views/account_asset_views.xml',
        'views/account_budget_views.xml',
        'views/followup_views.xml',
        'views/bank_reconciliation_views.xml',
        'wizard/asset_sell_wizard_views.xml',
        'wizard/lock_dates_wizard_views.xml',
        'wizard/bank_reconcile_wizard_views.xml',
        'views/menus.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'hitac_accounting/static/src/report_viewer/**/*',
        ],
    },
    'installable': True,
    'application': True,
    'license': 'LGPL-3',
}
