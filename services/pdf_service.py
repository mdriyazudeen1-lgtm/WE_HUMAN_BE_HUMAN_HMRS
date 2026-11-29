"""PDF payslip generation (ReportLab)."""
import calendar
from io import BytesIO

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from utils.config import APP_NAME

_ONES = ["", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten", "Eleven", "Twelve",
         "Thirteen", "Fourteen", "Fifteen", "Sixteen", "Seventeen", "Eighteen", "Nineteen"]
_TENS = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]


def _below_100(n):
    return _ONES[n] if n < 20 else _TENS[n // 10] + (" " + _ONES[n % 10] if n % 10 else "")


def _below_1000(n):
    s = ""
    if n >= 100:
        s = _ONES[n // 100] + " Hundred"
        n %= 100
        if n:
            s += " "
    return s + (_below_100(n) if n else "")


def amount_in_words(amount: float) -> str:
    rupees, paise = int(round(amount * 100)) // 100, int(round(amount * 100)) % 100
    if rupees == 0 and paise == 0:
        return "Zero Rupees Only"
    parts = []
    for div, name in ((10**7, "Crore"), (10**5, "Lakh"), (1000, "Thousand")):
        if rupees >= div:
            parts.append(_below_1000(rupees // div) if div != 10**7 else _below_1000(rupees // div))
            parts[-1] += " " + name
            rupees %= div
    if rupees:
        parts.append(_below_1000(rupees))
    text = " ".join(parts) + " Rupees" if parts else ""
    if paise:
        text += (" and " if text else "") + _below_100(paise) + " Paise"
    return text.strip() + " Only"


def _money(v):
    return f"{v:,.2f}"


def build_payslip_pdf(emp: dict, item: dict, year: int, month: int) -> bytes:
    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm,
                            topMargin=15 * mm, bottomMargin=15 * mm,
                            title=f"Payslip {calendar.month_name[month]} {year} - {emp['emp_code']}",
                            author=APP_NAME)
    ss = getSampleStyleSheet()
    brand = ParagraphStyle("brand", parent=ss["Title"], textColor=colors.HexColor("#3730A3"), fontSize=20, alignment=0)
    small = ParagraphStyle("small", parent=ss["Normal"], fontSize=8, textColor=colors.grey)
    body = ParagraphStyle("body", parent=ss["Normal"], fontSize=9.5)
    els = [Paragraph(APP_NAME, brand),
           Paragraph(f"<b>Payslip for {calendar.month_name[month]} {year}</b>", ss["Heading3"]), Spacer(1, 4)]

    info = [["Employee ID", emp["emp_code"], "Name", emp["name"]],
            ["Department", emp["department"], "Designation", emp["designation"]],
            ["Date of joining", str(emp["joining_date"]), "PAN", emp["pan_masked"]],
            ["Working days", f"{item['working_days']:g}", "Paid days", f"{item['paid_days']:g}"],
            ["LOP days", f"{item['lop_days']:g}", "Bank A/c", emp["bank_masked"]]]
    t = Table(info, colWidths=[32 * mm, 52 * mm, 28 * mm, 52 * mm])
    t.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, -1), 9), ("TEXTCOLOR", (0, 0), (0, -1), colors.grey),
                           ("TEXTCOLOR", (2, 0), (2, -1), colors.grey),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                           ("BOX", (0, 0), (-1, -1), 0.5, colors.lightgrey)]))
    els += [t, Spacer(1, 10)]

    earn = [("Basic", item["basic"]), ("HRA", item["hra"]), ("Allowances", item["allowances"]),
            ("Bonus", item["bonus"]), ("Incentive", item["incentive"])]
    ded = [("Provident Fund", item["pf"]), ("ESI", item["esi"]), ("Professional Tax", item["professional_tax"]),
           ("TDS", item["tds"]), ("Loss of Pay", item["lop_amount"]), ("Other deductions", item["other_deductions"])]
    rows = [["Earnings", "Amount (INR)", "Deductions", "Amount (INR)"]]
    for i in range(max(len(earn), len(ded))):
        e = earn[i] if i < len(earn) else ("", None)
        d = ded[i] if i < len(ded) else ("", None)
        rows.append([e[0], _money(e[1]) if e[1] is not None else "", d[0], _money(d[1]) if d[1] is not None else ""])
    rows.append(["Gross earnings", _money(item["gross"]), "Total deductions", _money(item["total_deductions"])])
    tbl = Table(rows, colWidths=[50 * mm, 34 * mm, 50 * mm, 34 * mm])
    tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#3730A3")), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
        ("ALIGN", (1, 0), (1, -1), "RIGHT"), ("ALIGN", (3, 0), (3, -1), "RIGHT"),
        ("FONTSIZE", (0, 0), (-1, -1), 9), ("GRID", (0, 0), (-1, -1), 0.3, colors.lightgrey),
        ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#EEF2FF")),
        ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
    els += [tbl, Spacer(1, 8)]
    if item["reimbursements"]:
        els.append(Paragraph(f"Reimbursements (non-taxable, added to net pay): <b>INR {_money(item['reimbursements'])}</b>", body))
        els.append(Spacer(1, 4))
    net = Table([["NET PAY", f"INR {_money(item['net_pay'])}"]], colWidths=[50 * mm, 118 * mm])
    net.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#4F46E5")),
                             ("TEXTCOLOR", (0, 0), (-1, -1), colors.white), ("FONTNAME", (0, 0), (-1, -1), "Helvetica-Bold"),
                             ("FONTSIZE", (0, 0), (-1, -1), 12), ("ALIGN", (1, 0), (1, 0), "RIGHT"),
                             ("TOPPADDING", (0, 0), (-1, -1), 7), ("BOTTOMPADDING", (0, 0), (-1, -1), 7)]))
    els += [net, Spacer(1, 4), Paragraph(f"Amount in words: {amount_in_words(item['net_pay'])}", body),
            Spacer(1, 18),
            Paragraph("This is a system-generated payslip. Statutory amounts are computed from the company's configured "
                      "rules; please verify against current regulations.", small)]
    doc.build(els)
    return buf.getvalue()
