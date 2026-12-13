# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.fields import Domain


# Default aliases per country (key = base xmlid suffix). Seeded by
# _hitac_seed_aliases() on install/upgrade, only where the field is empty,
# so aliases edited in the UI are never overwritten.
HITAC_COUNTRY_ALIASES = {
    'ae': "UAE, U.A.E., Emirates, The Emirates, Dubai, Abu Dhabi",
    'uk': "UK, U.K., Great Britain, Britain, England, Scotland, Wales, Northern Ireland, United Kingdom of Great Britain and Northern Ireland",
    'us': "USA, U.S.A., US, U.S., America, United States of America",
    'ru': "Russia",
    'sa': "KSA, K.S.A., Saudi, Kingdom of Saudi Arabia",
    'kr': "Republic of Korea, Korea Republic",
    'kp': "DPRK, Democratic People's Republic of Korea",
    'ir': "Islamic Republic of Iran, Persia",
    'sy': "Syrian Arab Republic",
    'vn': "Viet Nam",
    'la': "Lao PDR, Lao People's Democratic Republic",
    'tz': "United Republic of Tanzania",
    'md': "Republic of Moldova",
    'cz': "Czechia",
    'tr': "Turkey, Turkiye",
    'nl': "Holland, The Netherlands",
    'ci': "Ivory Coast, Cote d'Ivoire",
    'cd': "DRC, DR Congo, Democratic Republic of the Congo, Congo-Kinshasa",
    'cg': "Republic of the Congo, Congo-Brazzaville",
    'mk': "Macedonia",
    'ps': "Palestine",
    'bn': "Brunei",
    'mo': "Macao",
    'hk': "Hong Kong SAR",
    'cn': "PRC, People's Republic of China, Mainland China",
    'eg': "Arab Republic of Egypt, A.R.E.",
}


class ResCountry(models.Model):
    _inherit = 'res.country'

    hitac_alias_names = fields.Char(
        string='Also Known As',
        help="Other names this country is written as, separated by commas "
             "(e.g. UAE, U.A.E., Emirates). Imports and country searches "
             "match these as well as the official name.",
    )

    @api.model
    def _hitac_seed_aliases(self):
        for xmlid, aliases in HITAC_COUNTRY_ALIASES.items():
            country = self.env.ref(f'base.{xmlid}', raise_if_not_found=False)
            if country and not country.hitac_alias_names:
                country.hitac_alias_names = aliases

    def _hitac_aliases(self):
        self.ensure_one()
        return {
            alias.strip().casefold()
            for alias in (self.hitac_alias_names or '').split(',')
            if alias.strip()
        }

    @api.model
    def name_search(self, name='', domain=None, operator='ilike', limit=100):
        key = (name or '').strip().casefold()
        if key and operator in ('=', '=ilike'):
            # Exact lookup: this is what imports use. Don't rely on the standard
            # search here: `code` is size=2 and Odoo truncates search values to
            # the field size, so "UAE" would silently match "UA" (Ukraine).
            return self._hitac_exact_search(key, domain, limit)

        result = super().name_search(name, domain, operator, limit)
        if not key or operator != 'ilike' or (limit and len(result) >= limit):
            return result
        # Typing in a country dropdown: also suggest countries whose aliases
        # contain the text (e.g. "emir" -> United Arab Emirates).
        found = {country_id for country_id, _name in result}
        candidates = self.search(
            Domain(domain or Domain.TRUE)
            & Domain('hitac_alias_names', 'ilike', key)
            & Domain('id', 'not in', list(found))
        )
        for country in candidates:
            if any(key in alias for alias in country._hitac_aliases()):
                result.append((country.id, country.display_name))
                if limit and len(result) >= limit:
                    break
        return result

    @api.model
    def _hitac_exact_search(self, key, domain=None, limit=100):
        """Case-insensitive exact match on name, then aliases, then 2-letter code."""
        base = Domain(domain or Domain.TRUE)
        countries = self.search(base & Domain('name', '=ilike', key))
        if not countries:
            countries = self.search(base & Domain('hitac_alias_names', 'ilike', key)).filtered(
                lambda c: key in c._hitac_aliases()
            )
        if not countries and len(key) == 2:
            countries = self.search(base & Domain('code', '=', key.upper()))
        if limit:
            countries = countries[:limit]
        return [(country.id, country.display_name) for country in countries]
