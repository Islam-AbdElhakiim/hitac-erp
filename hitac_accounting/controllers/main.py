# -*- coding: utf-8 -*-
import io
import json

import xlsxwriter

from odoo import http
from odoo.http import request, content_disposition


class HitacFinancialReportController(http.Controller):

    @http.route('/hitac_accounting/export_xlsx', type='http', auth='user', methods=['POST'], csrf=True)
    def export_xlsx(self, report_key, options, **kwargs):
        options = json.loads(options)
        data = request.env['hitac.financial.report'].get_full_report(report_key, options)
        content = self._build_xlsx(data)
        filename = '%s.xlsx' % data['title']
        return request.make_response(content, headers=[
            ('Content-Type', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'),
            ('Content-Disposition', content_disposition(filename)),
        ])

    def _build_xlsx(self, data):
        output = io.BytesIO()
        workbook = xlsxwriter.Workbook(output, {'in_memory': True, 'strings_to_formulas': False})
        sheet = workbook.add_worksheet(data['title'][:31])
        digits = data['currency']['digits']
        number_format = '#,##0.%s' % ('0' * digits) if digits else '#,##0'
        styles = {
            'title': workbook.add_format({'bold': True, 'font_size': 14}),
            'subtitle': workbook.add_format({'italic': True, 'font_color': '#666666'}),
            'header': workbook.add_format({'bold': True, 'bottom': 1, 'align': 'center'}),
        }

        def style(css, kind, level):
            key = (css, kind, level)
            if key not in styles:
                fmt = {'indent': level if kind == 'name' else 0}
                if 'section' in css or 'total' in css:
                    fmt['bold'] = True
                if 'total' in css:
                    fmt['top'] = 1
                if kind == 'monetary':
                    fmt['num_format'] = number_format
                if kind == 'date':
                    fmt['num_format'] = 'yyyy-mm-dd'
                styles[key] = workbook.add_format(fmt)
            return styles[key]

        sheet.write(0, 0, data['title'], styles['title'])
        sheet.write(1, 0, '%s · %s' % (data['company_name'], data['subtitle']), styles['subtitle'])
        sheet.set_column(0, 0, 50)
        sheet.set_column(1, len(data['columns']), 18)
        row = 3
        sheet.write(row, 0, '', styles['header'])
        for col, column in enumerate(data['columns'], start=1):
            sheet.write(row, col, column['name'], styles['header'])
        for line in data['lines']:
            row += 1
            css = line.get('class') or ''
            sheet.write(row, 0, line['name'], style(css, 'name', line['level']))
            for col, cell in enumerate(line['columns'], start=1):
                kind = cell['type']
                if kind == 'monetary':
                    if cell['value'] is not None:
                        sheet.write_number(row, col, cell['value'], style(css, kind, 0))
                else:
                    sheet.write(row, col, cell['formatted'] or '', style(css, 'string', 0))
        workbook.close()
        return output.getvalue()
