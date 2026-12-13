# -*- coding: utf-8 -*-
from odoo import api, models


class ResPartnerCategory(models.Model):
    _inherit = 'res.partner.category'

    # Imports split a Tags cell on "," without trimming, so "Fresh Fruit, Citrus"
    # looks up " Citrus" and (with "Create new values") creates a duplicate tag
    # with a leading space. Trim on lookup and on creation.

    @api.model
    def name_search(self, name='', domain=None, operator='ilike', limit=100):
        return super().name_search((name or '').strip(), domain, operator, limit)

    @api.model
    def name_create(self, name):
        return super().name_create((name or '').strip())
