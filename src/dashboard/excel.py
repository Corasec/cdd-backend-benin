"""Excel files made from the tables of the dashboard."""

from django.http import HttpResponse
from django.utils.translation import gettext
from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from authentication.activity import local_today

CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_WIDTH = 60


def excel_response(name, sheets, unavailable=0):
    """`sheets`: [(title, columns, rows)]. `unavailable`: agents that were not read."""
    sheets = list(sheets)
    if unavailable:
        text = gettext(
            "Les données de {n} agent(s) n'ont pas pu être lues : les listes "
            "sont incomplètes."
        ).format(n=unavailable)
        sheets.insert(0, (gettext("Attention"), [gettext("Attention")], [[text]]))
    workbook = Workbook()
    workbook.remove(workbook.active)
    for title, columns, rows in sheets:
        sheet = workbook.create_sheet(str(title)[:31])  # limit of Excel
        lines = [[str(column) for column in columns], *rows]
        for number, line in enumerate(lines, 1):
            for column, value in enumerate(line, 1):
                cell = sheet.cell(number, column, value)
                if isinstance(value, str):
                    cell.data_type = "s"  # a name starting with "=" is not a formula
        for column in range(1, len(columns) + 1):
            width = max(len(str(line[column - 1] or "")) for line in lines)
            letter = get_column_letter(column)
            sheet.column_dimensions[letter].width = min(width + 3, MAX_WIDTH)
            sheet.cell(1, column).font = Font(bold=True)
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
    response = HttpResponse(content_type=CONTENT_TYPE)
    response["Content-Disposition"] = (
        f'attachment; filename="{name}-{local_today():%Y-%m-%d}.xlsx"'
    )
    workbook.save(response)
    return response
