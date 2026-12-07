import calendar
import os
import smtplib
from pathlib import Path
from dotenv import load_dotenv

# MUST happen BEFORE importing backend.config
load_dotenv(Path(__file__).resolve().parent.parent / ".env", override=True)

from io import BytesIO
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.base import MIMEBase
from email import encoders
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter
from backend.config import settings


def sanitize_excel_text(val) -> str:
    """Prevents Excel formula injection (=, +, -, @) by forcing text storage."""
    if val is None:
        return ""
    s = str(val)
    if s.startswith(("=", "+", "-", "@", "\t", "\r")):
        return "'" + s
    return s


def build_excel_workbook(user: dict, tally: dict, stamp: dict | None) -> BytesIO:
    wb = openpyxl.Workbook()

    # Sheet 1: Daily BO Summary
    ws1 = wb.active
    ws1.title = "Daily BO Summary"

    header_fill = PatternFill(start_color="B91C1C", end_color="B91C1C", fill_type="solid")
    sub_fill = PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid")
    white_bold = Font(color="FFFFFF", bold=True)
    bold_font = Font(bold=True)

    ws1.append(["DAILY BO SUMMARY REPORT - INDIA POST"])
    ws1["A1"].font = Font(size=14, bold=True, color="B91C1C")
    ws1.append([
        "BPM Name",
        sanitize_excel_text(user["full_name"]),
        "Branch Office",
        sanitize_excel_text(f"{user['bo_name']} ({user['bo_code']})"),
    ])
    ws1.append(["Statement Date", str(tally["statement_date"]), "Opening Balance (INR)", tally["opening_balance"]])
    ws1.append([])

    ws1.append(["Side", "Transaction Head", "Amount (INR)"])
    for cell in ws1[5]:
        cell.fill = header_fill
        cell.font = white_bold

    for head, val in tally["receipts_json"].items():
        ws1.append(["Receipt", sanitize_excel_text(head), float(val)])
    ws1.append(["Receipt", "TOTAL RECEIPTS", tally["total_receipts"]])
    ws1[ws1.max_row][1].font = bold_font
    ws1[ws1.max_row][2].font = bold_font

    for head, val in tally["payments_json"].items():
        ws1.append(["Payment", sanitize_excel_text(head), float(val)])
    ws1.append(["Payment", "TOTAL PAYMENTS", tally["total_payments"]])
    ws1[ws1.max_row][1].font = bold_font
    ws1[ws1.max_row][2].font = bold_font

    ws1.append([])
    stamp_val = stamp["grand_stamp_cost"] if stamp else 0.0
    summary_rows = [
        ["Calculated Closing Balance (CB)", tally["calculated_cb"]],
        ["Actual Physical Cash Counted", tally["actual_cash"]],
        ["DARPAN / BODA Balance", tally["boda_balance"]],
        ["Excess / Shortage", tally["excess_shortage"]],
        ["Tally Status", sanitize_excel_text(tally["tally_status"])],
        ["Total Stamp Stock Value (INR)", stamp_val],
        ["Remarks", sanitize_excel_text(tally["remarks"] or "-")],
    ]
    for label, val in summary_rows:
        ws1.append([label, val])
        ws1[ws1.max_row][0].fill = sub_fill
        ws1[ws1.max_row][0].font = bold_font

    # Sheet 2: Stamp Stock Register
    ws2 = wb.create_sheet(title="Stamp Stock Register")
    ws2.append(["Category", "Denomination (INR)", "Opening", "Received", "Issued", "Closing", "Total Value (INR)"])
    for cell in ws2[1]:
        cell.fill = header_fill
        cell.font = white_bold

    if stamp:
        for item in stamp["revenue_items_json"]:
            ws2.append(["Revenue", item["denom"], item["open"], item["recv"], item["issued"], item["close"], item["cost"]])
        ws2.append(["Revenue Subtotal", "", "", "", "", "", stamp["revenue_total_cost"]])
        ws2[ws2.max_row][0].font = bold_font

        for item in stamp["postage_items_json"]:
            ws2.append(["Postage", item["denom"], item["open"], item["recv"], item["issued"], item["close"], item["cost"]])
        ws2.append(["Postage Subtotal", "", "", "", "", "", stamp["postage_total_cost"]])
        ws2[ws2.max_row][0].font = bold_font

        ws2.append(["GRAND TOTAL STAMP VALUE", "", "", "", "", "", stamp["grand_stamp_cost"]])
        for cell in ws2[ws2.max_row]:
            cell.fill = sub_fill
            cell.font = bold_font

    for ws in [ws1, ws2]:
        for col in ws.columns:
            ws.column_dimensions[col[0].column_letter].width = 26

    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def dispatch_daily_emails(user: dict, tally: dict, stamp: dict | None):
    if not settings.SENDER_EMAIL or not settings.SENDER_APP_PASSWORD:
        print("SMTP credentials missing in .env; skipping email dispatch.")
        return

    excel_buf = build_excel_workbook(user, tally, stamp)
    excel_bytes = excel_buf.read()
    safe_name = user["full_name"].replace(" ", "_")
    filename = f"{safe_name}_{tally['statement_date']}.xlsx"
    stamp_val = stamp["grand_stamp_cost"] if stamp else 0.0

    html_body = f"""
    <html>
    <body style="font-family: Arial, sans-serif; color: #1f2937;">
      <div style="background:#b91c1c; color:white; padding:12px 16px; border-radius:6px 6px 0 0;">
        <h2 style="margin:0;">{user['full_name']} — Daily BO Summary ({tally['statement_date']})</h2>
        <p style="margin:4px 0 0; font-size:13px;">Branch Office: {user['bo_name']} ({user['bo_code']})</p>
      </div>
      <table border="1" cellpadding="8" cellspacing="0" style="border-collapse:collapse; width:100%; border-color:#e5e7eb;">
        <tr style="background:#fef3c7;"><th>Metric</th><th>Amount / Status</th></tr>
        <tr><td><b>User / BPM Name</b></td><td>{user['full_name']}</td></tr>
        <tr><td><b>Opening Balance (OB)</b></td><td>₹{tally['opening_balance']:.2f}</td></tr>
        <tr><td><b>Total Receipts</b></td><td>₹{tally['total_receipts']:.2f}</td></tr>
        <tr><td><b>Total Payments</b></td><td>₹{tally['total_payments']:.2f}</td></tr>
        <tr><td><b>Calculated Closing Balance (CB)</b></td><td><b>₹{tally['calculated_cb']:.2f}</b></td></tr>
        <tr><td><b>Actual Physical Cash Counted</b></td><td>₹{tally['actual_cash']:.2f}</td></tr>
        <tr><td><b>Excess / Shortage</b></td><td>₹{tally['excess_shortage']:.2f} ({tally['tally_status']})</td></tr>
        <tr><td><b>Total Stamp Stock Value</b></td><td><b>₹{stamp_val:.2f}</b></td></tr>
        <tr><td><b>Remarks</b></td><td>{tally['remarks'] or 'None'}</td></tr>
      </table>
      <p style="font-size:12px; color:#6b7280;">Full itemized Excel report (.xlsx) is attached.</p>
    </body>
    </html>
    """

    recipients = [
        (user["email"], f"Your Daily BO Summary - {tally['statement_date']}"),
        (settings.COMMON_ADMIN_EMAIL, f"[{user['full_name']}] Daily BO Summary - {user['bo_name']} ({tally['statement_date']})")
    ]

    try:
        with smtplib.SMTP(settings.SMTP_SERVER, settings.SMTP_PORT) as server:
            server.starttls()
            server.login(settings.SENDER_EMAIL, settings.SENDER_APP_PASSWORD)

            for to_addr, subject in recipients:
                if not to_addr:
                    continue
                msg = MIMEMultipart()
                msg["From"] = settings.SENDER_EMAIL
                msg["To"] = to_addr
                msg["Subject"] = subject
                msg.attach(MIMEText(html_body, "html"))

                part = MIMEBase("application", "vnd.openxmlformats-officedocument.spreadsheetml.sheet")
                part.set_payload(excel_bytes)
                encoders.encode_base64(part)
                part.add_header("Content-Disposition", f'attachment; filename="{filename}"')
                msg.attach(part)

                server.sendmail(settings.SENDER_EMAIL, to_addr, msg.as_string())
                print(f"Email successfully sent to {to_addr}")
    except Exception as exc:
        print(f"Email dispatch error: {exc}")


def build_monthly_excel_workbook(user: dict, year: int, month: int, records_by_day: dict, stamps_by_day: dict) -> BytesIO:
    wb = openpyxl.Workbook()
    ws = wb.active
    month_name = calendar.month_name[month]
    ws.title = f"{month_name}-{year}"

    # Fills matching the monthly register layout
    yellow_fill = PatternFill(start_color="FFFF00", end_color="FFFF00", fill_type="solid")
    green_fill = PatternFill(start_color="70AD47", end_color="70AD47", fill_type="solid")
    blue_fill = PatternFill(start_color="5B9BD5", end_color="5B9BD5", fill_type="solid")
    subhdr_fill = PatternFill(start_color="D9E1F2", end_color="D9E1F2", fill_type="solid")
    peach_fill = PatternFill(start_color="F4B084", end_color="F4B084", fill_type="solid")
    cyan_fill = PatternFill(start_color="66FFFF", end_color="66FFFF", fill_type="solid")
    mint_fill = PatternFill(start_color="99FFCC", end_color="99FFCC", fill_type="solid")
    grey_fill = PatternFill(start_color="D9D9D9", end_color="D9D9D9", fill_type="solid")

    thin = Side(style="thin", color="BFBFBF")
    thick_black = Side(style="medium", color="000000")
    grid_border = Border(left=thin, right=thin, top=thin, bottom=thin)

    # Row 1: Title Banner (A1:AE1)
    ws.merge_cells("A1:AE1")
    ws["A1"] = f"{month_name}-{year}"
    ws["A1"].fill = yellow_fill
    ws["A1"].font = Font(name="Times New Roman", size=22, bold=True, color="44546A")
    ws["A1"].alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 32

    # Row 2: RECEIPTS (A2:R2) & PAYMENTS (S2:AE2)
    ws.merge_cells("A2:R2")
    ws["A2"] = "RECEIPTS"
    ws["A2"].fill = green_fill
    ws["A2"].font = Font(name="Times New Roman", size=12, bold=True, color="2F5597")
    ws["A2"].alignment = Alignment(horizontal="center", vertical="center")

    ws.merge_cells("S2:AE2")
    ws["S2"] = "PAYMENTS"
    ws["S2"].fill = blue_fill
    ws["S2"].font = Font(name="Times New Roman", size=12, bold=True, color="2F5597")
    ws["S2"].alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[2].height = 24

    # Row 3: Column Headers (A to AE)
    headers = [
        "Date", "OB", "CR", "STAMP", "SBD", "SSA", "DF", "RD", "DF",
        "RPLI", "PLI", "DF", "TD", "IPPB", "COD/VPP", "BOOKING", "UCR", "TOTAL",
        "CR", "SBW", "EMO", "COD DIGI", "SPEED DIGI", "IPPB", "RB", "TOTAL",
        "CB", "PS", "RS", "CASH BAG", ""
    ]
    ws.append(headers)
    ws.merge_cells("AD3:AE3")
    for col_idx in range(1, 32):
        cell = ws.cell(row=3, column=col_idx)
        cell.fill = subhdr_fill
        cell.font = Font(name="Times New Roman", size=10, bold=True, color="2F5597")
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = grid_border

    receipt_map = [
        ("CR", ["CR", "Cash from AO"]),
        ("STAMP", ["STAMP", "Stamp", "Stamp Sale", "Stamp Sale / Misc"]),
        ("SBD", ["SBD", "SB", "SB Deposit"]),
        ("SSA", ["SSA", "SSA Deposit"]),
        ("DF_SSA", ["SSA_DF", "SSA DF"]),
        ("RD", ["RD", "RD Deposit"]),
        ("DF_RD", ["RD_DF", "RD DF", "RD Default", "RD Default Fee", "DF"]),
        ("RPLI", ["RPLI", "RPLI / PLI"]),
        ("PLI", ["PLI"]),
        ("DF_PLI", ["PLI_DF", "PLI DF"]),
        ("TD", ["TD"]),
        ("IPPB", ["IPPB", "IPPB/AEPS", "IPPB / AEPS Deposit"]),
        ("COD/VPP", ["COD/VPP", "VPP/COD", "VPP / COD"]),
        ("BOOKING", ["BOOKING", "Speed Post", "Speed Post / Regd", "Booking"]),
        ("UCR", ["UCR", "Others", "EMO Receipt", "DLC (Digital Life Cert)"]),
    ]
    payment_map = [
        ("CR", ["CR", "Cash Remittance", "Cash Remittance to AO"]),
        ("SBW", ["SBW", "SB Withdrawal"]),
        ("EMO", ["EMO", "EMO Paid"]),
        ("COD DIGI", ["COD DIGI", "COD"]),
        ("SPEED DIGI", ["SPEED DIGI", "Speed Digi"]),
        ("IPPB", ["IPPB", "IPPB/AEPS", "IPPB / AEPS Withdrawal"]),
        ("RB", ["RB", "Others", "Other Payments"]),
    ]

    def pick_val(data_dict: dict, aliases: list[str]):
        total = 0.0
        found = False
        for key in aliases:
            if key in data_dict and data_dict[key] not in (None, ""):
                total += float(data_dict[key])
                found = True
        return total if found else None

    # Rows 4 to 34: Days 1 to 31
    for day_num in range(1, 32):
        r = day_num + 3
        rec = records_by_day.get(day_num)
        stmp = stamps_by_day.get(day_num)

        ws.cell(row=r, column=1, value=day_num).alignment = Alignment(horizontal="center")

        if rec:
            ws.cell(row=r, column=2, value=float(rec.opening_balance))
            r_json = rec.receipts_json or {}
            for idx, (_, aliases) in enumerate(receipt_map, start=3):
                val = pick_val(r_json, aliases)
                if val is not None:
                    ws.cell(row=r, column=idx, value=val)

            p_json = rec.payments_json or {}
            for idx, (_, aliases) in enumerate(payment_map, start=19):
                val = pick_val(p_json, aliases)
                if val is not None:
                    ws.cell(row=r, column=idx, value=val)

        if stmp:
            ws.cell(row=r, column=28, value=float(stmp.postage_total_cost))  # PS (Col AB)
            ws.cell(row=r, column=29, value=float(stmp.revenue_total_cost))  # RS (Col AC)

        # Dynamic Excel formulas for Totals & CB
        ws.cell(row=r, column=18, value=f"=SUM(B{r}:Q{r})")   # R: Receipts TOTAL
        ws.cell(row=r, column=26, value=f"=SUM(S{r}:Y{r})")   # Z: Payments TOTAL
        ws.cell(row=r, column=27, value=f"=R{r}-Z{r}")        # AA: CB (Closing Balance)

        for c in range(1, 32):
            cell = ws.cell(row=r, column=c)
            cell.border = grid_border
            if c > 1:
                cell.alignment = Alignment(horizontal="center")
            if c in (18, 26):
                cell.fill = peach_fill
            elif c == 27:
                cell.fill = cyan_fill
            elif c in (28, 29):
                cell.fill = mint_fill
            elif c in (30, 31):
                cell.fill = grey_fill

    # Row 35: Monthly TOTAL row
    ws.cell(row=35, column=1, value="TOTAL").alignment = Alignment(horizontal="center")
    ws.cell(row=35, column=1).font = Font(bold=True)
    for c in range(1, 32):
        cell = ws.cell(row=35, column=c)
        cell.fill = cyan_fill
        cell.border = grid_border
        if 2 <= c <= 27:
            col_ltr = get_column_letter(c)
            cell.value = f"=SUM({col_ltr}4:{col_ltr}34)"
            cell.alignment = Alignment(horizontal="center")
            cell.font = Font(bold=True)

    # Thick vertical divider between Receipts (Col R) and Payments (Col S)
    for r in range(2, 35):
        c_r = ws.cell(row=r, column=18)
        c_r.border = Border(left=c_r.border.left, right=thick_black, top=c_r.border.top, bottom=c_r.border.bottom)

    ws.column_dimensions["A"].width = 7
    for c in range(2, 32):
        ws.column_dimensions[get_column_letter(c)].width = 11

    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def dispatch_monthly_emails(user: dict, year: int, month: int, records_by_day: dict, stamps_by_day: dict):
    if not settings.SENDER_EMAIL or not settings.SENDER_APP_PASSWORD:
        print("SMTP credentials missing in .env; skipping monthly email dispatch.")
        return

    month_name = calendar.month_name[month]
    excel_buf = build_monthly_excel_workbook(user, year, month, records_by_day, stamps_by_day)
    excel_bytes = excel_buf.read()
    safe_name = user["full_name"].replace(" ", "_")
    filename = f"{safe_name}_Monthly_BO_Summary_{month_name}_{year}.xlsx"

    html_body = f"""
    <html>
    <body style="font-family: Arial, sans-serif; color: #1f2937;">
      <div style="background:#b91c1c; color:white; padding:12px 16px; border-radius:6px 6px 0 0;">
        <h2 style="margin:0;">Monthly BO Register — {month_name} {year}</h2>
        <p style="margin:4px 0 0; font-size:13px;">BPM: {user['full_name']} | Branch Office: {user['bo_name']} ({user['bo_code']})</p>
      </div>
      <div style="padding:16px; border:1px solid #e5e7eb;">
        <p>Please find attached the consolidated day-by-day <b>{month_name}-{year}</b> Branch Office Receipts &amp; Payments register (.xlsx).</p>
        <p><b>Total Days Recorded:</b> {len(records_by_day)} days</p>
      </div>
    </body>
    </html>
    """

    recipients = [
        (user["email"], f"Monthly BO Summary ({month_name}-{year}) - {user['bo_name']}"),
        (settings.COMMON_ADMIN_EMAIL, f"[{user['full_name']}] Monthly BO Summary ({month_name}-{year}) - {user['bo_name']}"),
    ]

    try:
        with smtplib.SMTP(settings.SMTP_SERVER, settings.SMTP_PORT) as server:
            server.starttls()
            server.login(settings.SENDER_EMAIL, settings.SENDER_APP_PASSWORD)
            for to_addr, subject in recipients:
                if not to_addr:
                    continue
                msg = MIMEMultipart()
                msg["From"] = settings.SENDER_EMAIL
                msg["To"] = to_addr
                msg["Subject"] = subject
                msg.attach(MIMEText(html_body, "html"))

                part = MIMEBase("application", "vnd.openxmlformats-officedocument.spreadsheetml.sheet")
                part.set_payload(excel_bytes)
                encoders.encode_base64(part)
                part.add_header("Content-Disposition", f'attachment; filename="{filename}"')
                msg.attach(part)

                server.sendmail(settings.SENDER_EMAIL, to_addr, msg.as_string())
                print(f"Monthly email successfully sent to {to_addr}")
    except Exception as exc:
        print(f"Monthly email dispatch error: {exc}")