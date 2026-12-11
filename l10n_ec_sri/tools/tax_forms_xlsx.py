"""XLSX export of a tax return (xlsxwriter ships with the Odoo image)."""

import io

import xlsxwriter

MARKER = "por verificar"


def build_workbook(ret):
    """The bytes of the workbook of one ``l10n_ec.sri.tax.return``."""
    env = ret.env
    buffer = io.BytesIO()
    book = xlsxwriter.Workbook(buffer, {"in_memory": True})
    title = book.add_format({"bold": True, "font_size": 14})
    head = book.add_format({"bold": True, "bg_color": "#DDDDDD", "border": 1})
    section = book.add_format({"bold": True, "bg_color": "#EEEEEE"})
    money = book.add_format({"num_format": "#,##0.00"})
    ratio = book.add_format({"num_format": "0.0000"})
    manual = book.add_format({"num_format": "#,##0.00", "bg_color": "#FFF2CC"})
    warn = book.add_format({"font_color": "#9C5700", "bold": True})
    wrap = book.add_format({"text_wrap": True, "valign": "top"})

    sheet = book.add_worksheet(ret.form)
    sheet.set_column("A:A", 12)
    sheet.set_column("B:B", 90)
    sheet.set_column("C:C", 16)
    sheet.set_column("D:E", 16)
    sheet.write(0, 0, "%s %s-%s" % (ret.form, ret.year, ret.month), title)
    sheet.write(1, 0, "%s - %s" % (ret.company_id.name, ret.company_id.vat or ""))
    sheet.write(2, 0, str(ret.computed_on or ""))
    for col, name in enumerate(
        (
            env._("Casillero"),
            env._("Description"),
            env._("Value"),
            env._("To verify"),
            env._("Typed in"),
        )
    ):
        sheet.write(4, col, name, head)
    row = 5
    for block in ret._report_sections():
        sheet.write(row, 0, block["title"], section)
        row += 1
        for line in block["rows"]:
            sheet.write_string(row, 0, line.code)
            sheet.write_string(row, 1, line.label or "")
            style = ratio if line.code == "563" else money
            if line.typed_in:
                style = manual
            sheet.write_number(row, 2, line.value, style)
            if line.unverified:
                sheet.write_string(row, 3, MARKER, warn)
            if line.typed_in:
                sheet.write_string(row, 4, env._("Typed in"))
            row += 1
    if ret.warnings:
        row += 1
        sheet.write(row, 0, env._("Warnings"), head)
        for text in ret.warnings.splitlines():
            row += 1
            sheet.write_string(row, 0, text)

    if ret.form == "103":
        codes = book.add_worksheet(env._("By code"))
        codes.set_column("A:B", 14)
        codes.set_column("C:D", 16)
        for col, name in enumerate(
            (
                env._("Retention Code"),
                env._("Casillero"),
                env._("Base"),
                env._("Withheld"),
            )
        ):
            codes.write(0, col, name, head)
        for row, item in enumerate(ret.code_ids, start=1):
            codes.write_string(row, 0, item.code)
            codes.write_string(row, 1, item.casillero or "")
            codes.write_number(row, 2, item.base, money)
            codes.write_number(row, 3, item.withheld, money)

    check = book.add_worksheet(env._("ATS cross-check"))
    check.set_column("A:A", 36)
    check.set_column("B:B", 24)
    check.set_column("C:E", 16)
    check.set_column("F:F", 40)
    state = dict(ret._fields["crosscheck_state"]._description_selection(env))
    check.write(0, 0, state.get(ret.crosscheck_state, ""), title)
    if ret.crosscheck_message:
        check.write(1, 0, ret.crosscheck_message, wrap)
    for col, name in enumerate(
        (
            env._("Concept"),
            env._("Casilleros"),
            env._("Form"),
            env._("ATS"),
            env._("Difference"),
            env._("Detail"),
        )
    ):
        check.write(3, col, name, head)
    for row, item in enumerate(ret.discrepancy_ids, start=4):
        check.write_string(row, 0, item.kind_label)
        check.write_string(row, 1, item.casilleros or "")
        check.write_number(row, 2, item.form_value, money)
        check.write_number(row, 3, item.ats_value, money)
        check.write_number(row, 4, item.difference, money)
        check.write_string(row, 5, item.detail or "")
    book.close()
    return buffer.getvalue()
