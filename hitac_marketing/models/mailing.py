# -*- coding: utf-8 -*-
from odoo import api, models

# System parameter holding the address new mailings send from and reply to.
# Seeded by data/ir_config_parameter_data.xml; change it in
# Settings > Technical > System Parameters without touching code.
HITAC_MAILING_EMAIL_PARAM = 'hitac_marketing.mailing_email'


class MailingMailing(models.Model):
    _inherit = 'mailing.mailing'

    @api.model
    def _hitac_mailing_email(self):
        return self.env['ir.config_parameter'].sudo().get_param(HITAC_MAILING_EMAIL_PARAM)

    def _compute_email_from(self):
        # New mailings get the HITAC address instead of the creator's email.
        # A value already set (typed by the user, or an existing mailing) is kept.
        hitac_email = self._hitac_mailing_email()
        if not hitac_email:
            return super()._compute_email_from()
        for mailing in self:
            mailing.email_from = mailing.email_from or hitac_email

    def _compute_reply_to(self):
        # Same for Reply To, when replies go to an email address ("Specified
        # Email Address" mode, the default for contacts and mailing lists).
        # In "Recipient Followers" mode replies go to the document's chatter
        # and the field stays empty, as in standard Odoo.
        super()._compute_reply_to()
        hitac_email = self._hitac_mailing_email()
        if not hitac_email:
            return
        current_user_email = self.env.user.email_formatted
        for mailing in self:
            if mailing.reply_to_mode == 'new' and (not mailing.reply_to or mailing.reply_to == current_user_email):
                mailing.reply_to = hitac_email
