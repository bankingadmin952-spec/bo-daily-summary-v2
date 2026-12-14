import calendar
import os
import smtplib
import ssl
from pathlib import Path
from io import BytesIO
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.base import MIMEBase
from email import encoders
from dotenv import load_dotenv
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env", override=True)
load_dotenv(Path(__file__).resolve().parent / ".env", override=True)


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
    ws1.append(["Statement Date", str(tally["statement_date"]), "Opening Balance (INR)", float(tally["opening_balance"])])
    ws1.append([])

    ws1.append(["Side", "Transaction Head", "Amount (INR)"])
    for cell in ws1[5]:
        cell.fill = header_fill
        cell.font = white_bold

    # Opening Balance included at top of Receipts
    ws1.append(["Receipt", "Opening Balance (OB)", float(tally["opening_balance"])])
    for head, val in (tally.get("receipts_json") or {}).items():
        ws1.append(["Receipt", sanitize_excel_text(head), float(val)])
    ws1.append(["Receipt", "TOTAL RECEIPTS (INCL. OB)", float(tally["total_receipts"])])
    ws1[ws1.max_row][1].font = bold_font
    ws1[ws1.max_row][2].font = bold_font

    for head, val in (tally.get("payments_json") or {}).items():
        ws1.append(["Payment", sanitize_excel_text(head), float(val)])
    ws1.append(["Payment", "TOTAL PAYMENTS", float(tally["total_payments"])])
    ws1[ws1.max_row][1].font = bold_font
    ws1[ws1.max_row][2].font = bold_font

    ws1.append([])
    stamp_val = float(stamp["grand_stamp_cost"]) if stamp else 0.0
    total_stamp_qty = 0
    if stamp:
        for item in (stamp.get("revenue_items_json") or []) + (stamp.get("postage_items_json") or []):
            total_stamp_qty += int(item.get("close", 0))

    summary_rows = [
        ["Calculated Closing Balance (CB)", float(tally["calculated_cb"])],
        ["Actual Physical Cash Counted", float(tally["actual_cash"])],
        ["DARPAN / BODA Balance", float(tally.get("boda_balance", 0.0))],
        ["Excess / Shortage", float(tally["excess_shortage"])],
        ["Tally Status", sanitize_excel_text(tally["tally_status"])],
        ["Total Stamp Stock Count (Pieces)", total_stamp_qty],
        ["Total Stamp Stock Value (INR)", stamp_val],
        ["Remarks", sanitize_excel_text(tally.get("remarks") or "-")],
    ]
    for label, val in summary_rows:
        ws1.append([label, val])
        ws1[ws1.max_row][0].fill = sub_fill
        ws1[ws1.max_row][0].font = bold_font

    # Sheet 2: Stamp Stock Register
    ws2 = wb.create_sheet(title="Stamp Stock Register")
    ws2.append(["Category", "Item / Denomination", "Unit Rate (INR)", "Opening", "Addition / Recv", "Issued / Sold", "Closing Qty", "Total Value (INR)"])
    for cell in ws2[1]:
        cell.fill = header_fill
        cell.font = white_bold

    if stamp:
        for item in stamp.get("revenue_items_json") or []:
            label = sanitize_excel_text(item.get("name") or f"₹{item.get('denom', 0)}")
            ws2.append(["Revenue Ticket", label, item["denom"], item["open"], item["recv"], item["issued"], item["close"], item["cost"]])
        ws2.append(["Revenue Subtotal", "", "", "", "", "", "", stamp["revenue_total_cost"]])
        ws2[ws2.max_row][0].font = bold_font

        for item in stamp.get("postage_items_json") or []:
            label = sanitize_excel_text(item.get("name") or f"₹{item.get('denom', 0)}")
            ws2.append(["Postage / Stationery", label, item["denom"], item["open"], item["recv"], item["issued"], item["close"], item["cost"]])
        ws2.append(["Postage & Stationery Subtotal", "", "", "", "", "", "", stamp["postage_total_cost"]])
        ws2[ws2.max_row][0].font = bold_font

        ws2.append(["GRAND TOTAL STAMP VALUE", "", "", "", "", "", total_stamp_qty, stamp["grand_stamp_cost"]])
        for cell in ws2[ws2.max_row]:
            cell.fill = sub_fill
            cell.font = bold_font

    for ws in [ws1, ws2]:
        for col in ws.columns:
            ws.column_dimensions[col[0].column_letter].width = 24

    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def _connect_smtp(smtp_server: str, smtp_port: int):
    context = ssl.create_default_context()
    if smtp_port == 465:
        server = smtplib.SMTP_SSL(smtp_server, 465, timeout=15, context=context)
        server.ehlo()
        return server
    server = smtplib.SMTP(smtp_server, smtp_port, timeout=15)
    server.ehlo()
    server.starttls(context=context)
    server.ehlo()
    return server


def _send_smtp_to_recipients(recipients: list[tuple[str, str]], html_body: str, excel_bytes: bytes, filename: str) -> dict:
    load_dotenv(BASE_DIR / ".env", override=True)
    load_dotenv(Path(__file__).resolve().parent / ".env", override=True)

    sender = (os.getenv("SENDER_EMAIL") or "").strip().strip('"').strip("'")
    password = (os.getenv("SENDER_APP_PASSWORD") or "").strip().strip('"').strip("'").replace(" ", "")
    smtp_server = (os.getenv("SMTP_SERVER") or "smtp.gmail.com").strip().strip('"').strip("'")
    smtp_port = int((os.getenv("SMTP_PORT") or "587").strip().strip('"').strip("'"))

    if not sender or not password or "your_" in sender or "your_" in password:
        err_msg = "SENDER_EMAIL or SENDER_APP_PASSWORD is missing or still has placeholder text in .env"
        print(f"[Email Error] {err_msg}")
        return {"sent": [], "failed": [err_msg]}

    sent_to = []
    failed_to = []
    server = None

    try:
        try:
            server = _connect_smtp(smtp_server, smtp_port)
        except (smtplib.SMTPServerDisconnected, OSError):
            alt_port = 465 if smtp_port == 587 else 587
            server = _connect_smtp(smtp_server, alt_port)

        server.login(sender, password)

        seen = set()
        for raw_addr, subject in recipients:
            to_addr = (raw_addr or "").strip()
            if not to_addr or to_addr.lower() in seen:
                continue
            seen.add(to_addr.lower())

            try:
                msg = MIMEMultipart()
                msg["From"] = f"India Post BO Summary <{sender}>"
                msg["To"] = to_addr
                msg["Subject"] = subject
                msg.attach(MIMEText(html_body, "html"))

                part = MIMEBase("application", "vnd.openxmlformats-officedocument.spreadsheetml.sheet")
                part.set_payload(excel_bytes)
                encoders.encode_base64(part)
                part.add_header("Content-Disposition", f'attachment; filename="{filename}"')
                msg.attach(part)

                server.sendmail(sender, [to_addr], msg.as_string())
                sent_to.append(to_addr)
                print(f"[Email Success] Sent '{subject}' -> {to_addr}")
            except Exception as item_exc:
                failed_to.append(f"{to_addr}: {item_exc}")
                print(f"[Email Error] Could not send to {to_addr}: {item_exc}")
    except smtplib.SMTPAuthenticationError:
        err = "Gmail rejected login (535). Generate a fresh 16-character App Password for SENDER_EMAIL in Google Account > Security > App Passwords."
        print(f"[SMTP Auth Error] {err}")
        failed_to.append(err)
    except smtplib.SMTPServerDisconnected as disc_exc:
        err = f"SMTP connection closed ({disc_exc}). Verify 2-Step Verification & 16-char App Password in .env."
        print(f"[SMTP Disconnect Error] {err}")
        failed_to.append(err)
    except Exception as conn_exc:
        print(f"[SMTP Connection Error] {conn_exc}")
        failed_to.append(str(conn_exc))
    finally:
        if server:
            try:
                server.quit()
            except Exception:
                pass

    return {"sent": sent_to, "failed": failed_to}


def dispatch_daily_emails(user: dict, tally: dict, stamp: dict | None) -> dict:
    load_dotenv(BASE_DIR / ".env", override=True)
    admin_email = (os.getenv("COMMON_ADMIN_EMAIL") or "").strip().strip('"').strip("'")
    user_email = (user.get("email") or "").strip()

    excel_buf = build_excel_workbook(user, tally, stamp)
    excel_bytes = excel_buf.read()
    safe_name = user["full_name"].replace(" ", "_")
    filename = f"{safe_name}_{tally['statement_date']}.xlsx"

    stamp_val = float(stamp["grand_stamp_cost"]) if stamp else 0.0
    total_stamp_qty = 0
    if stamp:
        for item in (stamp.get("revenue_items_json") or []) + (stamp.get("postage_items_json") or []):
            total_stamp_qty += int(item.get("close", 0))

    html_body = f"""
    <html>
    <body style="font-family: Arial, sans-serif; color: #1f2937;">
      <div style="background:#b91c1c; color:white; padding:14px 18px; border-radius:6px 6px 0 0; border-bottom:3px solid #f59e0b;">
        <div style="display:inline-block; background:#f59e0b; color:#111827; font-weight:800; font-size:11px; padding:2px 8px; border-radius:4px; margin-bottom:6px;">
          POSTAL BO PORTAL • INDIA POST
        </div>
        <h2 style="margin:0;">{user['full_name']} — Daily BO Summary ({tally['statement_date']})</h2>
        <p style="margin:4px 0 0; font-size:13px;">Branch Office: {user['bo_name']} ({user['bo_code']})</p>
      </div>
      <table border="1" cellpadding="8" cellspacing="0" style="border-collapse:collapse; width:100%; border-color:#e5e7eb;">
        <tr style="background:#fef3c7;"><th>Metric</th><th>Amount / Status</th></tr>
        <tr><td><b>User / BPM Name</b></td><td>{user['full_name']}</td></tr>
        <tr><td><b>Opening Balance (OB)</b></td><td>₹{float(tally['opening_balance']):.2f}</td></tr>
        <tr><td><b>Total Receipts (incl. OB)</b></td><td>₹{float(tally['total_receipts']):.2f}</td></tr>
        <tr><td><b>Total Payments</b></td><td>₹{float(tally['total_payments']):.2f}</td></tr>
        <tr><td><b>Calculated Closing Balance (CB)</b></td><td><b>₹{float(tally['calculated_cb']):.2f}</b></td></tr>
        <tr><td><b>Actual Physical Cash Counted</b></td><td>₹{float(tally['actual_cash']):.2f}</td></tr>
        <tr><td><b>Excess / Shortage</b></td><td>₹{float(tally['excess_shortage']):.2f} ({tally['tally_status']})</td></tr>
        <tr><td><b>Stamp Stock Count &amp; Value</b></td><td><b>{total_stamp_qty} pcs (₹{stamp_val:.2f})</b></td></tr>
        <tr><td><b>Remarks</b></td><td>{tally.get('remarks') or 'None'}</td></tr>
      </table>
      <p style="font-size:12px; color:#6b7280;">Full itemized Excel report (.xlsx) is attached.</p>
    </body>
    </html>
    """

    recipients = [
        (user_email, f"Your Daily BO Summary - {tally['statement_date']}"),
        (admin_email, f"[{user['full_name']}] Daily BO Summary - {user['bo_name']} ({tally['statement_date']})"),
    ]
    return _send_smtp_to_recipients(recipients, html_body, excel_bytes, filename)


def build_monthly_excel_workbook(user: dict, year: int, month: int, records_by_day: dict, stamps_by_day: dict) -> BytesIO:
    wb = openpyxl.Workbook()
    ws = wb.active
    month_name = calendar.month_name[month]
    ws.title = f"{month_name}-{year}"

    # Exact colors matching September / October / November monthly registers
    yellow_banner_fill = PatternFill(start_color="FFFF00", end_color="FFFF00", fill_type="solid")
    green_hdr_fill = PatternFill(start_color="70AD47", end_color="70AD47", fill_type="solid")
    blue_hdr_fill = PatternFill(start_color="5B9BD5", end_color="5B9BD5", fill_type="solid")
    rec_subhdr_fill = PatternFill(start_color="C6DEB5", end_color="C6DEB5", fill_type="solid")
    pay_subhdr_fill = PatternFill(start_color="BDD7EE", end_color="BDD7EE", fill_type="solid")
    spacer_fill = PatternFill(start_color="F2F2F2", end_color="F2F2F2", fill_type="solid")
    peach_total_fill = PatternFill(start_color="F4B183", end_color="F4B183", fill_type="solid")
    cb_gold_fill = PatternFill(start_color="FFE699", end_color="FFE699", fill_type="solid")
    mint_stamp_fill = PatternFill(start_color="99FFCC", end_color="99FFCC", fill_type="solid")
    grey_bag_fill = PatternFill(start_color="C9C9C9", end_color="C9C9C9", fill_type="solid")
    cyan_total_fill = PatternFill(start_color="66FFFF", end_color="66FFFF", fill_type="solid")

    thin = Side(style="thin", color="BFBFBF")
    grid_border = Border(left=thin, right=thin, top=thin, bottom=thin)

    # Row 1: Title Banner (A1:AE1) -> "(September)-2026"
    ws.merge_cells("A1:AE1")
    ws["A1"] = f"({month_name})-{year}"
    ws["A1"].fill = yellow_banner_fill
    ws["A1"].font = Font(name="Times New Roman", size=36, bold=True, color="000000")
    ws["A1"].alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 44

    # Row 2: RECEIPTS (A2:R2) | Spacer (S2) | PAYMENTS (T2:AE2)
    ws.merge_cells("A2:R2")
    ws["A2"] = "RECEIPTS"
    ws["A2"].fill = green_hdr_fill
    ws["A2"].font = Font(name="Times New Roman", size=15, bold=True, color="000000")
    ws["A2"].alignment = Alignment(horizontal="center", vertical="center")

    ws["S2"].fill = spacer_fill

    ws.merge_cells("T2:AE2")
    ws["T2"] = "PAYMENTS"
    ws["T2"].fill = blue_hdr_fill
    ws["T2"].font = Font(name="Times New Roman", size=15, bold=True, color="000000")
    ws["T2"].alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[2].height = 35

    # Row 3: Exact 31-Column Headers (A3:AE3) with Column S as blank divider
    headers = [
        "Date", "OB", "CR", "STAMP", "SBD", "SSA", "DF", "RD", "DF",
        "RPLI", "PLI", "DF", "TD", "IPPB", "COD/VPP", "BOOKING", "UCR", "TOTAL",
        "",  # Col S: narrow divider column
        "CR", "SBW", "EMO", "COD DIGI", "SPEED DIGI", "IPPB", "RB", "TOTAL",
        "CB", "PS", "RS", "CASH BAG"
    ]
    ws.append(headers)
    ws.row_dimensions[3].height = 20
    for col_idx in range(1, 32):
        cell = ws.cell(row=3, column=col_idx)
        cell.font = Font(name="Times New Roman", size=13, bold=True, color="000000")
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = grid_border
        if 1 <= col_idx <= 18:
            cell.fill = rec_subhdr_fill
        elif col_idx == 19:
            cell.fill = spacer_fill
        else:
            cell.fill = pay_subhdr_fill

    # Receipt columns C (3) through Q (17)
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

    # Payment columns T (20) through Z (26)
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

    # Rows 4 to 34: Dates 1 to 31
    for day_num in range(1, 32):
        r = day_num + 3
        rec = records_by_day.get(day_num)
        stmp = stamps_by_day.get(day_num)

        ws.cell(row=r, column=1, value=day_num).alignment = Alignment(horizontal="center", vertical="center")

        if rec:
            ws.cell(row=r, column=2, value=float(rec.opening_balance))
            r_json = rec.receipts_json or {}
            for idx, (_, aliases) in enumerate(receipt_map, start=3):  # Col C (3) to Q (17)
                val = pick_val(r_json, aliases)
                if val is not None:
                    ws.cell(row=r, column=idx, value=val)

            p_json = rec.payments_json or {}
            for idx, (_, aliases) in enumerate(payment_map, start=20):  # Col T (20) to Z (26)
                val = pick_val(p_json, aliases)
                if val is not None:
                    ws.cell(row=r, column=idx, value=val)

            if getattr(rec, "remarks", None):
                ws.cell(row=r, column=31, value=sanitize_excel_text(rec.remarks))  # Col AE: CASH BAG

        if stmp:
            ws.cell(row=r, column=29, value=float(stmp.postage_total_cost))  # Col AC: PS
            ws.cell(row=r, column=30, value=float(stmp.revenue_total_cost))  # Col AD: RS

        # Exact formulas matching sample registers
        ws.cell(row=r, column=18, value=f"=SUM(B{r}:Q{r})")   # Col R: Receipts TOTAL
        ws.cell(row=r, column=27, value=f"=SUM(T{r}:Z{r})")   # Col AA: Payments TOTAL
        ws.cell(row=r, column=28, value=f"=R{r}-AA{r}")       # Col AB: CB (Closing Balance)

        for c in range(1, 32):
            cell = ws.cell(row=r, column=c)
            cell.font = Font(name="Times New Roman", size=11, color="000000")
            cell.border = grid_border
            cell.alignment = Alignment(horizontal="center", vertical="center")
            if c in (18, 27):       # Col R & Col AA (TOTALs)
                cell.fill = peach_total_fill
            elif c == 19:           # Col S (Spacer)
                cell.fill = spacer_fill
            elif c == 28:           # Col AB (CB)
                cell.fill = cb_gold_fill
            elif c in (29, 30):     # Col AC (PS) & Col AD (RS)
                cell.fill = mint_stamp_fill
            elif c == 31:           # Col AE (CASH BAG)
                cell.fill = grey_bag_fill

    # Row 35: Monthly TOTAL row (Cyan #66FFFF)
    ws.cell(row=35, column=1, value="TOTAL").alignment = Alignment(horizontal="center", vertical="center")
    for c in range(1, 32):
        cell = ws.cell(row=35, column=c)
        cell.fill = spacer_fill if c == 19 else cyan_total_fill
        cell.border = grid_border
        cell.font = Font(name="Times New Roman", size=11, bold=True, color="000000")
        cell.alignment = Alignment(horizontal="center", vertical="center")

    # B35 takes the 1st day's Opening Balance (=B4)
    ws.cell(row=35, column=2, value="=B4")

    # C35:Q35 and T35:Z35 sum down rows 4..34
    for c in list(range(3, 18)) + list(range(20, 27)):
        col_ltr = get_column_letter(c)
        ws.cell(row=35, column=c, value=f"=SUM({col_ltr}4:{col_ltr}34)")

    ws.cell(row=35, column=18, value="=SUM(B35:Q35)")   # R35: Month Receipts Total (1st OB + Month Receipts)
    ws.cell(row=35, column=27, value="=SUM(T35:Z35)")   # AA35: Month Payments Total
    ws.cell(row=35, column=28, value="=R35-AA35")       # AB35: Month Closing Balance

    col_widths = {
        "A": 9, "B": 10, "C": 10, "D": 13, "E": 13, "F": 13, "G": 13, "H": 13, "I": 13,
        "J": 13, "K": 13, "L": 13, "M": 13, "N": 13, "O": 13, "P": 13, "Q": 13, "R": 13,
        "S": 1.2,  # Narrow divider column
        "T": 13, "U": 13, "V": 13, "W": 13, "X": 15, "Y": 13, "Z": 13, "AA": 13,
        "AB": 13, "AC": 13, "AD": 13, "AE": 21
    }
    for col_ltr, width in col_widths.items():
        ws.column_dimensions[col_ltr].width = width

    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def dispatch_monthly_emails(user: dict, year: int, month: int, records_by_day: dict, stamps_by_day: dict) -> dict:
    load_dotenv(BASE_DIR / ".env", override=True)
    admin_email = (os.getenv("COMMON_ADMIN_EMAIL") or "").strip().strip('"').strip("'")
    user_email = (user.get("email") or "").strip()

    month_name = calendar.month_name[month]
    excel_buf = build_monthly_excel_workbook(user, year, month, records_by_day, stamps_by_day)
    excel_bytes = excel_buf.read()
    safe_name = user["full_name"].replace(" ", "_")
    filename = f"{safe_name}_Monthly_BO_Summary_{month_name}_{year}.xlsx"

    html_body = f"""
    <html>
    <body style="font-family: Arial, sans-serif; color: #1f2937;">
      <div style="background:#b91c1c; color:white; padding:14px 18px; border-radius:6px 6px 0 0; border-bottom:3px solid #f59e0b;">
        <div style="display:inline-block; background:#f59e0b; color:#111827; font-weight:800; font-size:11px; padding:2px 8px; border-radius:4px; margin-bottom:6px;">
          POSTAL BO PORTAL • INDIA POST
        </div>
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
        (user_email, f"Monthly BO Summary ({month_name}-{year}) - {user['bo_name']}"),
        (admin_email, f"[{user['full_name']}] Monthly BO Summary ({month_name}-{year}) - {user['bo_name']}"),
    ]
    return _send_smtp_to_recipients(recipients, html_body, excel_bytes, filename)


def send_password_reset_otp_email(to_email: str, full_name: str, bo_code: str, otp_code: str) -> None:
    """Sends a styled 6-digit password reset OTP email using configured SMTP credentials."""
    load_dotenv(BASE_DIR / ".env", override=True)
    load_dotenv(Path(__file__).resolve().parent / ".env", override=True)

    sender = (os.getenv("SENDER_EMAIL") or "").strip().strip('"').strip("'")
    password = (os.getenv("SENDER_APP_PASSWORD") or "").strip().strip('"').strip("'").replace(" ", "")
    smtp_server = (os.getenv("SMTP_SERVER") or "smtp.gmail.com").strip().strip('"').strip("'")
    smtp_port = int((os.getenv("SMTP_PORT") or "587").strip().strip('"').strip("'"))

    if not sender or not password or "your_" in sender or "your_" in password:
        raise RuntimeError("SENDER_EMAIL or SENDER_APP_PASSWORD is missing or invalid on the server.")

    html_body = f"""
    <html>
    <body style="font-family: Arial, sans-serif; color: #1f2937;">
      <div style="background:#b91c1c; color:white; padding:14px 18px; border-radius:6px 6px 0 0; border-bottom:3px solid #f59e0b;">
        <div style="display:inline-block; background:#f59e0b; color:#111827; font-weight:800; font-size:11px; padding:2px 8px; border-radius:4px; margin-bottom:6px;">
          POSTAL BO PORTAL • INDIA POST
        </div>
        <h2 style="margin:0;">Password Reset Verification</h2>
        <p style="margin:4px 0 0; font-size:13px;">BPM: {full_name} ({bo_code})</p>
      </div>
      <div style="padding:18px; border:1px solid #e5e7eb; border-top:none;">
        <p>Dear <b>{full_name}</b>,</p>
        <p>Use the following One-Time Password (OTP) to reset your Daily BO Summary account password:</p>
        <div style="margin:16px 0; padding:14px; background:#fef3c7; border:1px dashed #b91c1c; border-radius:6px; text-align:center;">
          <span style="font-size:26px; font-weight:800; letter-spacing:6px; color:#b91c1c;">{otp_code}</span>
        </div>
        <p style="font-size:13px; color:#4b5563;">This OTP expires in <b>10 minutes</b>. If you did not request a password reset, you can safely ignore this email.</p>
      </div>
    </body>
    </html>
    """

    msg = MIMEMultipart("alternative")
    msg["From"] = f"India Post BO Summary <{sender}>"
    msg["To"] = to_email.strip()
    msg["Subject"] = f"Password Reset OTP ({otp_code}) — Daily BO Summary"
    msg.attach(MIMEText(
        f"Dear {full_name} ({bo_code}),\n\nYour Password Reset OTP is: {otp_code}\nValid for 10 minutes.\n",
        "plain",
    ))
    msg.attach(MIMEText(html_body, "html"))

    server = None
    try:
        try:
            server = _connect_smtp(smtp_server, smtp_port)
        except (smtplib.SMTPServerDisconnected, OSError):
            alt_port = 465 if smtp_port == 587 else 587
            server = _connect_smtp(smtp_server, alt_port)

        server.login(sender, password)
        server.sendmail(sender, [to_email.strip()], msg.as_string())
    finally:
        if server:
            try:
                server.quit()
            except Exception:
                pass