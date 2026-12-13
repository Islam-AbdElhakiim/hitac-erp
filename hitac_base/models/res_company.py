# -*- coding: utf-8 -*-
import base64

from odoo import api, models
from odoo.tools import file_open

HITAC_LOGO_PATH = 'hitac_base/static/img/hitac.png'
# The "Your logo" placeholder Odoo gives a company by default.
ODOO_PLACEHOLDER_LOGO_PATH = 'base/static/img/res_company_logo.png'


class ResCompany(models.Model):
    _inherit = 'res.company'

    @api.model
    def _hitac_set_default_logo(self):
        """Give the HITAC logo to every company still on Odoo's default.

        Without a real company logo Odoo shows its "Your logo" placeholder (or
        its own logo) on portal pages, mailing pages ("view online",
        unsubscribe), mailing logo blocks and PDF reports. Runs on
        install/upgrade (data/res_company_data.xml). Only replaces an empty
        logo or Odoo's placeholder, so a logo uploaded in Settings > Companies
        is kept.
        """
        with file_open(ODOO_PLACEHOLDER_LOGO_PATH, 'rb') as f:
            placeholder = f.read()
        companies = self.sudo().with_context(active_test=False).search([]).filtered(
            lambda c: not c.logo or base64.b64decode(c.logo) == placeholder
        )
        if companies:
            with file_open(HITAC_LOGO_PATH, 'rb') as f:
                companies.logo = base64.b64encode(f.read())
