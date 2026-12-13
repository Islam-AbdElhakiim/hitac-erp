"""19.0.1.4.0: redesigned customer emails.

data/mail_template_data.xml is noupdate (so wording edited in the UI survives
upgrades), which also means a normal upgrade never applies the new design to
databases that already have these templates. Reload them once, here.
Note: this replaces any UI edits made to these six templates before 1.4.0.
"""
from odoo import SUPERUSER_ID, api
from odoo.tools import convert_file


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    # mode='init' writes records that already exist, despite noupdate
    convert_file(env, 'hitac_sales', 'data/mail_template_data.xml', None, mode='init', noupdate=True)
