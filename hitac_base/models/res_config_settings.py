# -*- coding: utf-8 -*-
from odoo import api, models
from odoo.exceptions import AccessError


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    # General Settings (/odoo/settings) is System Admin only. Hiding its menu
    # (views/menu_overrides.xml) is not enough: Hitac Admins hold Odoo's
    # Administration / Settings level, so the page still opened from a
    # bookmark or a typed URL. Blocking the settings model itself closes it
    # however it is reached. Internal code running as superuser (module
    # installs, crons, sudo()) is not affected.

    def _hitac_check_settings_access(self):
        if not self.env.su and not self.env.user.has_group('hitac_base.group_sys_admin'):
            raise AccessError(self.env._('Only System Admins can open or change the general settings.'))

    @api.model
    def default_get(self, fields):
        self._hitac_check_settings_access()
        return super().default_get(fields)

    @api.model_create_multi
    def create(self, vals_list):
        self._hitac_check_settings_access()
        return super().create(vals_list)

    def execute(self):
        self._hitac_check_settings_access()
        return super().execute()
