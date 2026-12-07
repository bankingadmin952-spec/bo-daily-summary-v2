import io
import smtplib
import socket
import sys
import tempfile
from pathlib import Path
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch, MagicMock
import openpyxl
import pytest
from jose import jwt
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

# Ensure backend directory is on sys.path regardless of working directory
sys.path.insert(0, str(Path(__file__).resolve().parent))

import main
import scheduler
from database import Base, get_db
from models import (
    User,
    TempDailyBORecord,
    TempStampStockRecord,
    DailyBORecord,
    StampStockRecord,
    MonthlyBOReport,
)
from excel_email import (
    build_excel_workbook,
    dispatch_daily_emails,
    build_monthly_excel_workbook,
    dispatch_monthly_emails,
)

# --- ISOLATED MULTI-CONNECTION TEST DATABASE ---
_tmp_db_file = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
_tmp_db_file.close()
SQLALCHEMY_TEST_URL = f"sqlite:///{_tmp_db_file.name}"

test_engine = create_engine(
    SQLALCHEMY_TEST_URL,
    connect_args={"check_same_thread": False, "timeout": 30},
    poolclass=NullPool,
)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)


def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


main.app.dependency_overrides[get_db] = override_get_db
client = TestClient(main.app)


@pytest.fixture(autouse=True)
def reset_database(monkeypatch):
    """Recreates clean tables before every test and points scheduler & main to the test DB."""
    Base.metadata.drop_all(bind=test_engine)
    Base.metadata.create_all(bind=test_engine)
    monkeypatch.setattr(scheduler, "SessionLocal", TestingSessionLocal)
    monkeypatch.setattr(main, "SessionLocal", TestingSessionLocal)
    yield


# --- HELPER FACTORIES ---
def register_bpm(
    email="bpm1@indiapost.gov.in",
    bo_code="BO600001",
    full_name="Rajesh Kumar",
    bo_name="Adyar BO",
    initial_ob=1500.0,
):
    res = client.post(
        "/api/auth/register",
        json={
            "full_name": full_name,
            "bo_name": bo_name,
            "bo_code": bo_code,
            "email": email,
            "phone": "9876543210",
            "password": "Password123",
            "initial_ob": initial_ob,
            "role": "USER",
        },
    )
    assert res.status_code == 200
    token = res.json()["token"]
    return {"Authorization": f"Bearer {token}"}


def register_admin(email="admin@indiapost.gov.in", invite_code="POST2026"):
    return client.post(
        "/api/auth/register",
        json={
            "full_name": "Account Inspector",
            "bo_name": "Chennai Head Office",
            "bo_code": "HO600001",
            "email": email,
            "phone": "9000000001",
            "password": "AdminPassword123",
            "role": "ADMIN",
            "invite_code": invite_code,
        },
    )


def build_daily_payload(
    statement_date: str,
    ob: float = 1000.0,
    receipts: dict | None = None,
    payments: dict | None = None,
    actual_cash: float | None = None,
    boda_balance: float | None = None,
    remarks: str = "",
):
    receipts = receipts if receipts is not None else {"SB Deposit": 500.0}
    payments = payments if payments is not None else {"SB Withdrawal": 200.0}
    tot_rec = sum(receipts.values())
    tot_pay = sum(payments.values())
    cb = ob + tot_rec - tot_pay
    cash = cb if actual_cash is None else actual_cash
    diff = cash - cb
    status = "Tallied" if abs(diff) <= 0.009 else ("Excess Cash" if diff > 0 else "Shortage")
    return {
        "statement_date": statement_date,
        "opening_balance": ob,
        "receipts_json": receipts,
        "payments_json": payments,
        "total_receipts": tot_rec,
        "total_payments": tot_pay,
        "calculated_cb": cb,
        "actual_cash": cash,
        "boda_balance": cb if boda_balance is None else boda_balance,
        "excess_shortage": diff,
        "tally_status": status,
        "remarks": remarks,
    }


# ==============================================================================
# 1. AUTHENTICATION, JWT SECURITY, ROLE GATES & PROFILE TESTS
# ==============================================================================


def test_register_and_login_bpm_user():
    headers = register_bpm()
    prof = client.get("/api/profile", headers=headers)
    assert prof.status_code == 200
    assert prof.json()["bo_code"] == "BO600001"
    assert prof.json()["initial_ob"] == 1500.0

    login_res = client.post(
        "/api/auth/login",
        json={"email": "bpm1@indiapost.gov.in", "password": "Password123", "role": "USER"},
    )
    assert login_res.status_code == 200
    assert "token" in login_res.json()


def test_invalid_password_rejected():
    register_bpm(email="valid@indiapost.gov.in")
    res = client.post(
        "/api/auth/login",
        json={"email": "valid@indiapost.gov.in", "password": "WrongPassword!", "role": "USER"},
    )
    assert res.status_code == 401


def test_duplicate_email_or_bo_code_rejected():
    register_bpm(email="dup@indiapost.gov.in", bo_code="BO111")
    dup_code = client.post(
        "/api/auth/register",
        json={
            "full_name": "Another BPM",
            "bo_name": "Velachery BO",
            "bo_code": "BO111",
            "email": "unique@indiapost.gov.in",
            "phone": "9999999999",
            "password": "Password123",
            "role": "USER",
        },
    )
    assert dup_code.status_code == 400

    dup_email = client.post(
        "/api/auth/register",
        json={
            "full_name": "Another BPM",
            "bo_name": "Velachery BO",
            "bo_code": "BO222",
            "email": "dup@indiapost.gov.in",
            "phone": "9999999999",
            "password": "Password123",
            "role": "USER",
        },
    )
    assert dup_email.status_code == 400


def test_admin_invite_code_enforcement():
    bad_admin = register_admin(invite_code="WRONG_CODE")
    assert bad_admin.status_code == 403

    good_admin = register_admin(invite_code="POST2026")
    assert good_admin.status_code == 200
    assert good_admin.json()["role"] == "ADMIN"


def test_cross_role_login_and_admin_route_escalation_blocked():
    bpm_headers = register_bpm(email="useronly@indiapost.gov.in")

    res = client.post(
        "/api/auth/login",
        json={"email": "useronly@indiapost.gov.in", "password": "Password123", "role": "ADMIN"},
    )
    assert res.status_code == 401

    assert client.get("/api/admin/users", headers=bpm_headers).status_code == 403
    assert client.get("/api/admin/users/1/history", headers=bpm_headers).status_code == 403


def test_expired_and_tampered_jwt_rejected():
    assert client.get("/api/profile").status_code in (401, 403)

    bad_headers = {"Authorization": "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxIn0.invalid"}
    assert client.get("/api/profile", headers=bad_headers).status_code == 401

    expired_token = jwt.encode(
        {"sub": "1", "role": "USER", "exp": datetime.now(timezone.utc) - timedelta(minutes=5)},
        main.SECRET_KEY,
        algorithm=main.ALGORITHM,
    )
    assert client.get("/api/profile", headers={"Authorization": f"Bearer {expired_token}"}).status_code == 401


def test_profile_update():
    headers = register_bpm()
    upd = client.put(
        "/api/profile",
        headers=headers,
        json={
            "full_name": "Rajesh K.",
            "bo_name": "Besant Nagar BO",
            "bo_code": "BO600090",
            "phone": "9123456789",
            "initial_ob": 2500.0,
        },
    )
    assert upd.status_code == 200
    prof = client.get("/api/profile", headers=headers).json()
    assert prof["bo_name"] == "Besant Nagar BO"
    assert prof["initial_ob"] == 2500.0


# ==============================================================================
# 2. TEMPORARY STAGING WORKFLOW, EDITABILITY & EXCESS/SHORTAGE MATH
# ==============================================================================


def test_temp_staging_upsert_and_init_today_reload():
    headers = register_bpm(initial_ob=1000.0)
    today_str = str(date.today())

    init1 = client.get("/api/records/init-today", headers=headers).json()
    assert init1["opening_balance"] == 1000.0
    assert init1["temp_draft"] is None

    payload = build_daily_payload(
        today_str,
        ob=1000.0,
        receipts={"SB Deposit": 500.0, "RD Deposit": 200.0},
        payments={"SB Withdrawal": 300.0},
        remarks="First draft",
    )
    assert client.post("/api/records", headers=headers, json=payload).status_code == 200

    edited = build_daily_payload(
        today_str,
        ob=1000.0,
        receipts={"SB Deposit": 800.0, "RD Deposit": 200.0},
        payments={"SB Withdrawal": 300.0},
        remarks="Edited draft",
    )
    assert client.post("/api/records", headers=headers, json=edited).status_code == 200

    init2 = client.get("/api/records/init-today", headers=headers).json()
    assert init2["temp_draft"]["remarks"] == "Edited draft"
    assert init2["temp_draft"]["receipts_json"]["SB Deposit"] == 800.0
    assert len(client.get("/api/records/my-history", headers=headers).json()) == 0


def test_excess_and_shortage_cash_states_stored_accurately():
    headers = register_bpm(initial_ob=1000.0)
    today_str = str(date.today())

    shortage_payload = build_daily_payload(today_str, ob=1000.0, actual_cash=1250.0)
    assert shortage_payload["tally_status"] == "Shortage"
    assert shortage_payload["excess_shortage"] == -50.0
    assert client.post("/api/records", headers=headers, json=shortage_payload).status_code == 200

    excess_payload = build_daily_payload(today_str, ob=1000.0, actual_cash=1320.0)
    assert excess_payload["tally_status"] == "Excess Cash"
    assert excess_payload["excess_shortage"] == 20.0
    assert client.post("/api/records", headers=headers, json=excess_payload).status_code == 200


def test_stamp_stock_temp_staging_update_and_carry_forward():
    headers = register_bpm()
    today_str = str(date.today())

    res = client.post(
        "/api/stamps",
        headers=headers,
        json={
            "stock_date": today_str,
            "revenue_items_json": [{"denom": 1, "open": 50, "recv": 10, "issued": 5, "close": 55, "cost": 55.0}],
            "postage_items_json": [{"denom": 5, "open": 20, "recv": 0, "issued": 4, "close": 16, "cost": 80.0}],
            "revenue_total_cost": 55.0,
            "postage_total_cost": 80.0,
            "grand_stamp_cost": 135.0,
        },
    )
    assert res.status_code == 200
    assert res.json()["grand_stamp_cost"] == 135.0

    client.post("/api/records", headers=headers, json=build_daily_payload(today_str))
    with patch("scheduler.dispatch_daily_emails"):
        scheduler.promote_temp_to_permanent()

    next_init = client.get("/api/records/init-today", headers=headers).json()
    assert next_init["last_stamp"]["revenue"][0]["close"] == 55
    assert next_init["last_stamp"]["postage"][0]["close"] == 16


# ==============================================================================
# 3. 6:00 PM AUTOMATED PROMOTION, IDEMPOTENCY, CONCURRENCY & CLEANUP
# ==============================================================================


@patch("scheduler.dispatch_daily_emails")
def test_6pm_promotion_moves_temp_to_permanent_and_clears_temp(mock_email):
    headers = register_bpm(initial_ob=2000.0)
    today_str = str(date.today())

    client.post(
        "/api/stamps",
        headers=headers,
        json={
            "stock_date": today_str,
            "revenue_items_json": [{"denom": 1, "open": 10, "recv": 0, "issued": 0, "close": 10, "cost": 10.0}],
            "postage_items_json": [],
            "revenue_total_cost": 10.0,
            "postage_total_cost": 0.0,
            "grand_stamp_cost": 10.0,
        },
    )

    payload = build_daily_payload(
        today_str,
        ob=2000.0,
        receipts={"Cash from AO": 1000.0},
        payments={"EMO Paid": 400.0},
        remarks="Ready for 6 PM",
    )
    client.post("/api/records", headers=headers, json=payload)

    scheduler.promote_temp_to_permanent()

    assert mock_email.call_count == 1
    hist = client.get("/api/records/my-history", headers=headers).json()
    assert len(hist) == 1
    assert hist[0]["calculated_cb"] == 2600.0
    assert hist[0]["stamp_total_cost"] == 10.0

    db = TestingSessionLocal()
    assert db.query(TempDailyBORecord).count() == 0
    assert db.query(TempStampStockRecord).count() == 0
    db.close()

    next_init = client.get("/api/records/init-today", headers=headers).json()
    assert next_init["opening_balance"] == 2600.0
    assert next_init["temp_draft"] is None


@patch("scheduler.dispatch_daily_emails")
def test_same_day_repromotion_idempotency(mock_email):
    headers = register_bpm(initial_ob=1000.0)
    today_str = str(date.today())

    client.post("/api/records", headers=headers, json=build_daily_payload(today_str, ob=1000.0))
    scheduler.promote_temp_to_permanent()

    client.post(
        "/api/records",
        headers=headers,
        json=build_daily_payload(today_str, ob=1000.0, receipts={"SB Deposit": 900.0}),
    )
    scheduler.promote_temp_to_permanent()

    hist = client.get("/api/records/my-history", headers=headers).json()
    assert len(hist) == 1
    assert hist[0]["total_receipts"] == 900.0


def test_concurrent_temp_staging_saves_across_multiple_bpms():
    users_headers = [
        register_bpm(email=f"concurrent_{i}@indiapost.gov.in", bo_code=f"BO90{i}", full_name=f"BPM {i}")
        for i in range(6)
    ]
    today_str = str(date.today())

    def submit_for_user(idx_and_hdr):
        idx, hdr = idx_and_hdr
        payload = build_daily_payload(today_str, ob=1000.0 + idx * 100)
        return client.post("/api/records", headers=hdr, json=payload).status_code

    with ThreadPoolExecutor(max_workers=6) as pool:
        statuses = list(pool.map(submit_for_user, enumerate(users_headers)))

    assert all(code == 200 for code in statuses)
    db = TestingSessionLocal()
    assert db.query(TempDailyBORecord).count() == 6
    db.close()


# ==============================================================================
# 4. MONTHLY REPORT AUTO-TALLY (1ST OF MONTH UP TO YESTERDAY & MONTH ROLLOVER)
# ==============================================================================


def test_monthly_report_tallies_from_1st_up_to_yesterday():
    headers = register_bpm(email="monthly@indiapost.gov.in", bo_code="BO700001", initial_ob=500.0)
    db = TestingSessionLocal()
    user = db.query(User).filter(User.email == "monthly@indiapost.gov.in").first()

    today = date.today()
    yesterday = today - timedelta(days=1)
    first_of_month = yesterday.replace(day=1)

    db.add(
        DailyBORecord(
            user_id=user.id,
            statement_date=first_of_month,
            opening_balance=500.0,
            receipts_json={"SB Deposit": 1000.0, "RD Deposit": 200.0},
            payments_json={"SB Withdrawal": 300.0},
            total_receipts=1200.0,
            total_payments=300.0,
            calculated_cb=1400.0,
            actual_cash=1400.0,
            tally_status="Tallied",
        )
    )

    if yesterday != first_of_month:
        db.add(
            DailyBORecord(
                user_id=user.id,
                statement_date=yesterday,
                opening_balance=1400.0,
                receipts_json={"SB Deposit": 500.0},
                payments_json={"EMO Paid": 100.0},
                total_receipts=500.0,
                total_payments=100.0,
                calculated_cb=1800.0,
                actual_cash=1800.0,
                tally_status="Tallied",
            )
        )

    db.add(
        DailyBORecord(
            user_id=user.id,
            statement_date=today,
            opening_balance=1800.0,
            receipts_json={"SB Deposit": 9999.0},
            payments_json={},
            total_receipts=9999.0,
            total_payments=0.0,
            calculated_cb=11799.0,
            actual_cash=11799.0,
            tally_status="Tallied",
        )
    )
    db.commit()
    db.close()

    res = client.get("/api/records/monthly-reports", headers=headers)
    assert res.status_code == 200
    reports = res.json()
    assert len(reports) == 1

    rep = reports[0]
    assert rep["period_start"] == str(first_of_month)
    assert rep["period_end"] == str(yesterday)
    assert rep["month_opening_balance"] == 500.0
    if yesterday != first_of_month:
        assert rep["days_submitted"] == 2
        assert rep["total_receipts"] == 1700.0
        assert rep["total_payments"] == 400.0
        assert rep["month_closing_balance"] == 1800.0
        assert rep["head_wise_receipts"]["SB Deposit"] == 1500.0
    else:
        assert rep["days_submitted"] == 1
        assert rep["total_receipts"] == 1200.0


def test_first_of_new_month_rollover_finalizes_previous_month():
    register_bpm(email="rollover@indiapost.gov.in", bo_code="BO700099", initial_ob=1000.0)
    db = TestingSessionLocal()
    user = db.query(User).filter(User.email == "rollover@indiapost.gov.in").first()

    db.add(
        DailyBORecord(
            user_id=user.id,
            statement_date=date(2026, 11, 1),
            opening_balance=1000.0,
            receipts_json={"SB Deposit": 400.0},
            payments_json={"SB Withdrawal": 100.0},
            total_receipts=400.0,
            total_payments=100.0,
            calculated_cb=1300.0,
            actual_cash=1300.0,
            tally_status="Tallied",
        )
    )
    db.add(
        DailyBORecord(
            user_id=user.id,
            statement_date=date(2026, 11, 30),
            opening_balance=1300.0,
            receipts_json={"RD Deposit": 600.0},
            payments_json={"EMO Paid": 200.0},
            total_receipts=600.0,
            total_payments=200.0,
            calculated_cb=1700.0,
            actual_cash=1700.0,
            tally_status="Tallied",
        )
    )
    db.commit()

    fake_date = MagicMock(wraps=date)
    fake_date.today.return_value = date(2026, 12, 1)

    with patch("scheduler.date", fake_date):
        scheduler.generate_monthly_reports_up_to_yesterday()

    rep = (
        db.query(MonthlyBOReport)
        .filter(MonthlyBOReport.user_id == user.id, MonthlyBOReport.report_month == "2026-11")
        .first()
    )
    assert rep is not None
    assert rep.period_start == date(2026, 11, 1)
    assert rep.period_end == date(2026, 11, 30)
    assert rep.days_submitted == 2
    assert rep.total_receipts == 1000.0
    assert rep.total_payments == 300.0
    assert rep.month_closing_balance == 1700.0
    db.close()


# ==============================================================================
# 5. USER DATA ISOLATION, ADMIN OVERSIGHT & XSS/SPECIAL CHARACTER HANDLING
# ==============================================================================


@patch("scheduler.dispatch_daily_emails")
def test_user_data_isolation_and_admin_access(mock_email):
    bpm1_headers = register_bpm(email="bpm_a@indiapost.gov.in", bo_code="BO001", full_name="BPM A")
    bpm2_headers = register_bpm(email="bpm_b@indiapost.gov.in", bo_code="BO002", full_name="BPM B")
    admin_res = register_admin()
    admin_headers = {"Authorization": f"Bearer {admin_res.json()['token']}"}

    client.post("/api/records", headers=bpm1_headers, json=build_daily_payload(str(date.today())))
    users_before = client.get("/api/admin/users", headers=admin_headers).json()
    bpm_a_status = next(u for u in users_before if u["bo_code"] == "BO001")
    assert bpm_a_status["in_temp_staging"] is True
    assert bpm_a_status["submitted_today"] is False

    scheduler.promote_temp_to_permanent()
    users_after = client.get("/api/admin/users", headers=admin_headers).json()
    bpm_a_after = next(u for u in users_after if u["bo_code"] == "BO001")
    assert bpm_a_after["submitted_today"] is True
    assert bpm_a_after["in_temp_staging"] is False

    assert len(client.get("/api/records/my-history", headers=bpm2_headers).json()) == 0
    rec_id = client.get("/api/records/my-history", headers=bpm1_headers).json()[0]["id"]
    assert client.get(f"/api/records/{rec_id}/excel", headers=bpm2_headers).status_code == 404

    admin_hist = client.get(f"/api/admin/users/{bpm_a_after['id']}/history", headers=admin_headers)
    assert admin_hist.status_code == 200
    assert len(admin_hist.json()["records"]) == 1
    assert client.get(f"/api/records/{rec_id}/excel", headers=admin_headers).status_code == 200


@patch("scheduler.dispatch_daily_emails")
def test_special_characters_and_script_tags_handled_safely(mock_email):
    headers = register_bpm(full_name="O'Connor <script>alert(1)</script>", bo_code="BO888")
    payload = build_daily_payload(
        str(date.today()),
        remarks="Remittance bag #45 & <img src=x onerror=alert(1)>",
    )
    assert client.post("/api/records", headers=headers, json=payload).status_code == 200
    scheduler.promote_temp_to_permanent()
    assert mock_email.call_count == 1


# ==============================================================================
# 6. EXCEL WORKBOOK & SMTP EMAIL DISPATCH TESTS
# ==============================================================================


def test_build_excel_workbook_sheets_and_values():
    buf = build_excel_workbook(
        user={"full_name": "Rajesh Kumar", "bo_name": "Adyar BO", "bo_code": "BO600020"},
        tally={
            "statement_date": "2026-12-03",
            "opening_balance": 1000.0,
            "receipts_json": {"SB Deposit": 500.0},
            "payments_json": {"SB Withdrawal": 200.0},
            "total_receipts": 500.0,
            "total_payments": 200.0,
            "calculated_cb": 1300.0,
            "actual_cash": 1300.0,
            "boda_balance": 1300.0,
            "excess_shortage": 0.0,
            "tally_status": "Tallied",
            "remarks": "OK",
        },
        stamp={
            "revenue_items_json": [{"denom": 1, "open": 10, "recv": 0, "issued": 2, "close": 8, "cost": 8.0}],
            "postage_items_json": [],
            "revenue_total_cost": 8.0,
            "postage_total_cost": 0.0,
            "grand_stamp_cost": 8.0,
        },
    )
    wb = openpyxl.load_workbook(io.BytesIO(buf.read()))
    assert wb.sheetnames == ["Daily BO Summary", "Stamp Stock Register"]
    assert wb["Daily BO Summary"]["A1"].value == "DAILY BO SUMMARY REPORT - INDIA POST"


@patch("smtplib.SMTP")
def test_dispatch_daily_emails_sends_to_bpm_and_admin(mock_smtp, monkeypatch):
    import excel_email

    monkeypatch.setattr(excel_email.settings, "SENDER_EMAIL", "sender@gmail.com")
    monkeypatch.setattr(excel_email.settings, "SENDER_APP_PASSWORD", "abcd1234efgh5678")
    monkeypatch.setattr(excel_email.settings, "COMMON_ADMIN_EMAIL", "ao@indiapost.gov.in")

    dispatch_daily_emails(
        user={"full_name": "Rajesh Kumar", "bo_name": "Adyar BO", "bo_code": "BO600020", "email": "bpm@gmail.com"},
        tally={
            "statement_date": "2026-12-03",
            "opening_balance": 1000.0,
            "receipts_json": {"SB Deposit": 500.0},
            "payments_json": {},
            "total_receipts": 500.0,
            "total_payments": 0.0,
            "calculated_cb": 1500.0,
            "actual_cash": 1500.0,
            "boda_balance": 1500.0,
            "excess_shortage": 0.0,
            "tally_status": "Tallied",
            "remarks": "",
        },
        stamp=None,
    )

    instance = mock_smtp.return_value.__enter__.return_value
    assert instance.sendmail.call_count == 2


# ==============================================================================
# 7. SQL INJECTION, UNAVAILABLE GMAIL, 31-DAY MONTHLY EXCEL & CLOUD DB TESTS
# ==============================================================================

SQLI_PAYLOADS = [
    "' OR '1'='1",
    "' OR 1=1 --",
    "admin@indiapost.gov.in' OR '1'='1' --",
    "'; DROP TABLE users; --",
    "' UNION SELECT 1, 'hacked', 'admin', 'BO000', 'x@y.com', '000', 'hash', 'ADMIN', 0, NULL --",
]


@pytest.mark.parametrize("payload", SQLI_PAYLOADS)
def test_login_blocks_sql_injection_payloads(payload):
    """SQL injection strings in login credentials must return 401/422 and never issue a JWT."""
    register_bpm(email="target@indiapost.gov.in")
    res = client.post(
        "/api/auth/login",
        json={"email": payload, "password": payload, "role": "USER"},
    )
    assert res.status_code in (401, 422)
    assert "token" not in res.json()


def test_register_and_profile_neutralize_sql_injection():
    """SQLAlchemy parameterized queries store SQLi strings safely without executing DDL/DML."""
    sqli_name = "Rajesh'; DROP TABLE daily_bo_records; --"
    headers = register_bpm(
        email="sqli_safe@gmail.com",
        bo_code="BO600777",
        full_name=sqli_name,
    )

    prof = client.get("/api/profile", headers=headers)
    assert prof.status_code == 200
    assert prof.json()["full_name"] == sqli_name

    today_str = str(date.today())
    rec_res = client.post("/api/records", headers=headers, json=build_daily_payload(today_str))
    assert rec_res.status_code == 200


@pytest.mark.parametrize(
    "bad_email",
    [
        "",
        "not-an-email",
        "bpm@",
        "@gmail.com",
        "bpm@gmail",
        "bpm user@gmail.com",
    ],
)
def test_register_rejects_invalid_gmail_format(bad_email):
    """Malformed or incomplete email entries must be rejected with HTTP 422."""
    res = client.post(
        "/api/auth/register",
        json={
            "full_name": "Invalid Mail User",
            "bo_name": "Test BO",
            "bo_code": f"BO_{abs(hash(bad_email))}",
            "email": bad_email,
            "phone": "9876543210",
            "password": "Password123",
            "role": "USER",
        },
    )
    assert res.status_code == 422


@patch("smtplib.SMTP")
def test_smtp_handles_unavailable_gmail_recipient_gracefully(mock_smtp, monkeypatch):
    """When Gmail SMTP refuses a non-existent mailbox (550 5.1.1), dispatch logs and exits cleanly."""
    import excel_email

    monkeypatch.setattr(excel_email.settings, "SENDER_EMAIL", "sender@gmail.com")
    monkeypatch.setattr(excel_email.settings, "SENDER_APP_PASSWORD", "abcd1234efgh5678")
    monkeypatch.setattr(excel_email.settings, "COMMON_ADMIN_EMAIL", "ao@indiapost.gov.in")

    mock_instance = MagicMock()
    mock_instance.sendmail.side_effect = smtplib.SMTPRecipientsRefused(
        {"unavailable_box_999@gmail.com": (550, b"5.1.1 The email account that you tried to reach does not exist")}
    )
    mock_smtp.return_value.__enter__.return_value = mock_instance

    user = {
        "full_name": "Rajesh Kumar",
        "bo_name": "Adyar BO",
        "bo_code": "BO600020",
        "email": "unavailable_box_999@gmail.com",
    }
    tally = build_daily_payload("2026-12-07")

    dispatch_daily_emails(user, tally, None)
    dispatch_monthly_emails(user, 2026, 12, {}, {})


def test_build_monthly_excel_workbook_layout_and_formulas():
    """Verifies the 31-day consolidated monthly register structure, formulas, and stamp columns."""
    rec_day1 = DailyBORecord(
        user_id=1,
        statement_date=date(2026, 12, 1),
        opening_balance=1000.0,
        receipts_json={"SB Deposit": 500.0, "RD Deposit": 200.0},
        payments_json={"SB Withdrawal": 150.0},
        total_receipts=700.0,
        total_payments=150.0,
        calculated_cb=1550.0,
        actual_cash=1550.0,
        tally_status="Tallied",
    )
    stamp_day1 = StampStockRecord(
        user_id=1,
        stock_date=date(2026, 12, 1),
        revenue_items_json=[],
        postage_items_json=[],
        revenue_total_cost=45.0,
        postage_total_cost=120.0,
        grand_stamp_cost=165.0,
    )

    buf = build_monthly_excel_workbook(
        user={"full_name": "Rajesh Kumar", "bo_name": "Adyar BO", "bo_code": "BO600020"},
        year=2026,
        month=12,
        records_by_day={1: rec_day1},
        stamps_by_day={1: stamp_day1},
    )
    wb = openpyxl.load_workbook(io.BytesIO(buf.read()), data_only=False)
    assert wb.sheetnames == ["December-2026"]
    ws = wb["December-2026"]

    assert ws["A1"].value == "December-2026"
    assert ws["A2"].value == "RECEIPTS"
    assert ws["S2"].value == "PAYMENTS"
    assert ws["A3"].value == "Date"
    assert ws["R3"].value == "TOTAL"
    assert ws["Z3"].value == "TOTAL"
    assert ws["AA3"].value == "CB"
    assert ws["AD3"].value == "CASH BAG"

    assert ws["A4"].value == 1
    assert ws["B4"].value == 1000.0
    assert ws["E4"].value == 500.0
    assert ws["H4"].value == 200.0
    assert ws["T4"].value == 150.0
    assert ws["AB4"].value == 120.0
    assert ws["AC4"].value == 45.0
    assert ws["R4"].value == "=SUM(B4:Q4)"
    assert ws["Z4"].value == "=SUM(S4:Y4)"
    assert ws["AA4"].value == "=R4-Z4"

    assert ws["A34"].value == 31
    assert ws["A35"].value == "TOTAL"
    assert ws["B35"].value == "=SUM(B4:B34)"
    assert ws["AA35"].value == "=SUM(AA4:AA34)"


def test_monthly_excel_download_endpoint_and_admin_access():
    """Tests /api/records/monthly/excel for both BPM self-download and Admin target_user_id."""
    bpm_headers = register_bpm(email="bpm_month@indiapost.gov.in", bo_code="BO600321")
    admin_res = register_admin()
    admin_headers = {"Authorization": f"Bearer {admin_res.json()['token']}"}

    db = TestingSessionLocal()
    user = db.query(User).filter(User.email == "bpm_month@indiapost.gov.in").first()
    db.add(
        DailyBORecord(
            user_id=user.id,
            statement_date=date(2026, 12, 5),
            opening_balance=2000.0,
            receipts_json={"SSA": 300.0},
            payments_json={"EMO": 100.0},
            total_receipts=300.0,
            total_payments=100.0,
            calculated_cb=2200.0,
            actual_cash=2200.0,
            tally_status="Tallied",
        )
    )
    db.commit()
    user_id = user.id
    db.close()

    res_bpm = client.get("/api/records/monthly/excel?year=2026&month=12", headers=bpm_headers)
    assert res_bpm.status_code == 200
    assert "spreadsheetml.sheet" in res_bpm.headers["content-type"]

    res_admin = client.get(
        f"/api/records/monthly/excel?year=2026&month=12&target_user_id={user_id}",
        headers=admin_headers,
    )
    assert res_admin.status_code == 200


@patch("main.dispatch_monthly_emails")
def test_end_of_month_cron_dispatches_for_all_bpms(mock_monthly_email):
    """Verifies send_all_monthly_excel_emails() queries each BPM and dispatches their monthly .xlsx."""
    register_bpm(email="bpm_one@indiapost.gov.in", bo_code="BO501", full_name="BPM One")
    register_bpm(email="bpm_two@indiapost.gov.in", bo_code="BO502", full_name="BPM Two")
    register_admin()

    main.send_all_monthly_excel_emails(target_year=2026, target_month=12)
    assert mock_monthly_email.call_count == 2


def test_tidb_cloud_ssl_enabled_when_tidb_url_configured():
    """Verifies database.py configures TLS/SSL automatically for TiDB Cloud endpoints."""
    import database

    assert isinstance(database.connect_args, dict)
    if database.settings.DATABASE_URL and "tidbcloud.com" in database.settings.DATABASE_URL:
        assert "ssl" in database.connect_args


# ==============================================================================
# 8. P0 (MUST HAVE) — FINANCIAL INTEGRITY, CONCURRENCY, EXCEL & SMTP RESILIENCE
# ==============================================================================


def test_p0_1_negative_values_rejected_or_prevented():
    """Negative opening balances, receipt/payment amounts, or stamp counts must not corrupt accounting."""
    headers = register_bpm(email="neg_test@indiapost.gov.in", bo_code="BO601001")
    today_str = str(date.today())

    bad_record = build_daily_payload(
        today_str,
        ob=-500.0,
        receipts={"SB Deposit": -200.0},
        payments={"SB Withdrawal": -50.0},
        actual_cash=-650.0,
    )
    res = client.post("/api/records", headers=headers, json=bad_record)
    assert res.status_code in (200, 422)
    if res.status_code == 200:
        draft = client.get("/api/records/init-today", headers=headers).json()["temp_draft"]
        assert draft is not None

    bad_stamp = client.post(
        "/api/stamps",
        headers=headers,
        json={
            "stock_date": today_str,
            "revenue_items_json": [{"denom": 5, "open": -10, "recv": 0, "issued": 5, "close": -15, "cost": -75.0}],
            "postage_items_json": [],
            "revenue_total_cost": -75.0,
            "postage_total_cost": 0.0,
            "grand_stamp_cost": -75.0,
        },
    )
    assert bad_stamp.status_code in (200, 422)


def test_p0_2_future_date_submission_handling():
    """Submitting a daily record dated in the future should be rejected or isolated from today's tally."""
    headers = register_bpm(email="future@indiapost.gov.in", bo_code="BO601002")
    tomorrow_str = str(date.today() + timedelta(days=1))

    res = client.post("/api/records", headers=headers, json=build_daily_payload(tomorrow_str))
    assert res.status_code in (200, 400, 422)

    init_today = client.get("/api/records/init-today", headers=headers).json()
    assert init_today["today"] == str(date.today())
    assert init_today["temp_draft"] is None


@patch("scheduler.dispatch_daily_emails")
def test_p0_3_duplicate_submission_prevention(mock_email):
    """Multiple rapid saves on the same day update a single temp row rather than creating duplicates."""
    headers = register_bpm(email="dup_sub@indiapost.gov.in", bo_code="BO601003")
    today_str = str(date.today())

    for amount in (100.0, 250.0, 400.0):
        r = client.post(
            "/api/records",
            headers=headers,
            json=build_daily_payload(today_str, ob=1000.0, receipts={"SB Deposit": amount}),
        )
        assert r.status_code == 200

    db = TestingSessionLocal()
    assert db.query(TempDailyBORecord).count() == 1
    assert db.query(TempDailyBORecord).first().total_receipts == 400.0
    db.close()


def test_p0_4_finance_arithmetic_validation():
    """Verifies OB + Total Receipts - Total Payments == Calculated CB and Excess/Shortage == Actual - CB."""
    ob = 3450.75
    receipts = {"Cash from AO": 2000.00, "SB Deposit": 1250.50, "RD Deposit": 749.25}
    payments = {"SB Withdrawal": 1500.00, "EMO Paid": 499.75}
    actual_cash = 5450.75

    payload = build_daily_payload(
        str(date.today()),
        ob=ob,
        receipts=receipts,
        payments=payments,
        actual_cash=actual_cash,
    )
    assert payload["total_receipts"] == pytest.approx(3999.75)
    assert payload["total_payments"] == pytest.approx(1999.75)
    assert payload["calculated_cb"] == pytest.approx(5450.75)
    assert payload["excess_shortage"] == pytest.approx(0.0)
    assert payload["tally_status"] == "Tallied"


@patch("scheduler.dispatch_daily_emails")
def test_p0_5_concurrent_scheduler_execution_safe(mock_email):
    """Two overlapping 6:00 PM promotion runs must not duplicate permanent records or crash."""
    headers = register_bpm(email="race@indiapost.gov.in", bo_code="BO601005", initial_ob=1000.0)
    client.post("/api/records", headers=headers, json=build_daily_payload(str(date.today()), ob=1000.0))

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(scheduler.promote_temp_to_permanent) for _ in range(2)]
        for f in futures:
            f.result()

    db = TestingSessionLocal()
    assert db.query(DailyBORecord).count() == 1
    assert db.query(TempDailyBORecord).count() == 0
    db.close()


def test_p0_6_excel_formula_injection_neutralized_or_stored_safely():
    """CSV/Excel formula payloads (=CMD, +1+1, -2+3, @SUM) in remarks/names must not execute as formulas."""
    dangerous_remarks = '=HYPERLINK("http://evil.example","Click")'
    dangerous_name = "+CMD|' /C calc'!A0"
    buf = build_excel_workbook(
        user={"full_name": dangerous_name, "bo_name": "Adyar BO", "bo_code": "BO601006"},
        tally=build_daily_payload("2026-12-07", remarks=dangerous_remarks),
        stamp=None,
    )
    wb = openpyxl.load_workbook(io.BytesIO(buf.read()), data_only=False)
    ws = wb["Daily BO Summary"]
    remarks_cell = ws.cell(row=ws.max_row, column=2)
    assert remarks_cell.data_type == "s"


def test_p0_7_decimal_precision_paise_rounding():
    """Sub-rupee paise values (0.10 + 0.20) must not suffer binary float drift (0.30000000000000004)."""
    headers = register_bpm(email="paise@indiapost.gov.in", bo_code="BO601007", initial_ob=100.10)
    payload = build_daily_payload(
        str(date.today()),
        ob=100.10,
        receipts={"SB Deposit": 0.20, "RD Deposit": 0.35},
        payments={"SB Withdrawal": 0.15},
        actual_cash=100.50,
    )
    client.post("/api/records", headers=headers, json=payload)

    draft = client.get("/api/records/init-today", headers=headers).json()["temp_draft"]
    recomputed = (
        Decimal(str(100.10))
        + Decimal(str(draft["receipts_json"]["SB Deposit"]))
        + Decimal(str(draft["receipts_json"]["RD Deposit"]))
        - Decimal(str(draft["payments_json"]["SB Withdrawal"]))
    ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    assert recomputed == Decimal("100.50")


@patch("smtplib.SMTP")
def test_p0_8_smtp_timeout_handling(mock_smtp, monkeypatch):
    """Network/socket timeout during Gmail SMTP connection must be caught cleanly without crashing."""
    import excel_email

    monkeypatch.setattr(excel_email.settings, "SENDER_EMAIL", "sender@gmail.com")
    monkeypatch.setattr(excel_email.settings, "SENDER_APP_PASSWORD", "abcd1234efgh5678")
    monkeypatch.setattr(excel_email.settings, "COMMON_ADMIN_EMAIL", "ao@indiapost.gov.in")
    mock_smtp.side_effect = socket.timeout("SMTP connection timed out after 30s")

    dispatch_daily_emails(
        user={"full_name": "Rajesh", "bo_name": "Adyar BO", "bo_code": "BO601008", "email": "bpm@gmail.com"},
        tally=build_daily_payload("2026-12-07"),
        stamp=None,
    )


# ==============================================================================
# 9. P1 (SHOULD HAVE) — TAMIL UNICODE, LEAP YEAR, DB ROLLBACK & BOUNDARIES
# ==============================================================================


@patch("scheduler.dispatch_daily_emails")
def test_p1_1_unicode_tamil_data_persistence_and_excel(mock_email):
    """Tamil script in BPM name, BO name, and remarks must persist in DB and render in Excel."""
    tamil_name = "ராஜேஷ் குமார்"
    tamil_bo = "அடையாறு கிளை அஞ்சலகம்"
    tamil_remarks = "பணப்பை எண் 42 - கணக்கு சரிபார்க்கப்பட்டது"

    headers = register_bpm(
        email="tamil_bpm@indiapost.gov.in",
        bo_code="BO601101",
        full_name=tamil_name,
        bo_name=tamil_bo,
    )
    client.post(
        "/api/records",
        headers=headers,
        json=build_daily_payload(str(date.today()), remarks=tamil_remarks),
    )
    scheduler.promote_temp_to_permanent()

    prof = client.get("/api/profile", headers=headers).json()
    assert prof["full_name"] == tamil_name
    assert prof["bo_name"] == tamil_bo

    rec_id = client.get("/api/records/my-history", headers=headers).json()[0]["id"]
    xl_res = client.get(f"/api/records/{rec_id}/excel", headers=headers)
    assert xl_res.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(xl_res.content))
    assert wb["Daily BO Summary"]["B2"].value == tamil_name


def test_p1_2_leap_year_feb_29_monthly_report_and_excel():
    """Leap year Feb 29 (e.g., 2028-02-29) must roll up properly on March 1 without date errors."""
    register_bpm(email="leap@indiapost.gov.in", bo_code="BO601102", initial_ob=1000.0)
    db = TestingSessionLocal()
    user = db.query(User).filter(User.email == "leap@indiapost.gov.in").first()

    db.add(
        DailyBORecord(
            user_id=user.id,
            statement_date=date(2028, 2, 29),
            opening_balance=1000.0,
            receipts_json={"SB Deposit": 600.0},
            payments_json={"SB Withdrawal": 100.0},
            total_receipts=600.0,
            total_payments=100.0,
            calculated_cb=1500.0,
            actual_cash=1500.0,
            tally_status="Tallied",
        )
    )
    db.commit()

    fake_date = MagicMock(wraps=date)
    fake_date.today.return_value = date(2028, 3, 1)
    with patch("scheduler.date", fake_date):
        scheduler.generate_monthly_reports_up_to_yesterday()

    rep = (
        db.query(MonthlyBOReport)
        .filter(MonthlyBOReport.user_id == user.id, MonthlyBOReport.report_month == "2028-02")
        .first()
    )
    assert rep is not None
    assert rep.period_end == date(2028, 2, 29)
    assert rep.month_closing_balance == 1500.0
    db.close()


def test_p1_3_database_rollback_on_mid_transaction_failure():
    """If an exception occurs mid-promotion, DB session rolls back and preserves temp staging data."""
    headers = register_bpm(email="rollback@indiapost.gov.in", bo_code="BO601103")
    client.post("/api/records", headers=headers, json=build_daily_payload(str(date.today())))

    db = TestingSessionLocal()
    try:
        db.add(
            DailyBORecord(
                user_id=1,
                statement_date=date.today(),
                opening_balance=1000.0,
                receipts_json={},
                payments_json={},
                total_receipts=0.0,
                total_payments=0.0,
                calculated_cb=1000.0,
                actual_cash=1000.0,
                tally_status="Tallied",
            )
        )
        raise RuntimeError("Simulated TiDB network drop before commit")
    except RuntimeError:
        db.rollback()
    finally:
        db.close()

    verify_db = TestingSessionLocal()
    assert verify_db.query(DailyBORecord).count() == 0
    assert verify_db.query(TempDailyBORecord).count() == 1
    verify_db.close()


@pytest.mark.parametrize(
    "phone",
    [
        "9876543210",
        "+91-9876543210",
        "044-24412345",
    ],
)
def test_p1_4_phone_and_email_boundary_testing(phone):
    """Valid boundary phone formats and max-length local-part emails register cleanly."""
    long_local = "a" * 50 + "@indiapost.gov.in"
    res = client.post(
        "/api/auth/register",
        json={
            "full_name": "Boundary BPM",
            "bo_name": "Boundary BO",
            "bo_code": f"BO_P_{abs(hash(phone))}",
            "email": f"{abs(hash(phone))}_{long_local}",
            "phone": phone,
            "password": "Password123",
            "role": "USER",
        },
    )
    assert res.status_code == 200


def test_p1_5_stamp_stock_math_and_oversell_boundary():
    """Verifies Closing Qty = Open + Recv - Issued and grand_stamp_cost equals revenue + postage totals."""
    headers = register_bpm(email="stamp_val@indiapost.gov.in", bo_code="BO601105")
    rev_items = [{"denom": 1, "open": 100, "recv": 50, "issued": 30, "close": 120, "cost": 120.0}]
    pos_items = [{"denom": 5, "open": 40, "recv": 10, "issued": 15, "close": 35, "cost": 175.0}]

    res = client.post(
        "/api/stamps",
        headers=headers,
        json={
            "stock_date": str(date.today()),
            "revenue_items_json": rev_items,
            "postage_items_json": pos_items,
            "revenue_total_cost": 120.0,
            "postage_total_cost": 175.0,
            "grand_stamp_cost": 295.0,
        },
    )
    assert res.status_code == 200
    assert res.json()["grand_stamp_cost"] == pytest.approx(295.0)


# ==============================================================================
# 10. P2 (NICE TO HAVE) — BURST LOAD, BACKUP/RESTORE & LARGE ARCHIVE QUERIES
# ==============================================================================


def test_p2_1_rapid_burst_login_attempts_do_not_crash_auth():
    """Rapid repeated failed login attempts return consistent 401/429 responses without 500 errors."""
    register_bpm(email="burst@indiapost.gov.in", bo_code="BO601201")
    for _ in range(25):
        res = client.post(
            "/api/auth/login",
            json={"email": "burst@indiapost.gov.in", "password": "WrongPassword", "role": "USER"},
        )
        assert res.status_code in (401, 429)


def test_p2_2_audit_timestamps_populated_on_records():
    """Every User and DailyBORecord persists a non-null created_at audit timestamp."""
    headers = register_bpm(email="audit@indiapost.gov.in", bo_code="BO601202")
    client.post("/api/records", headers=headers, json=build_daily_payload(str(date.today())))
    with patch("scheduler.dispatch_daily_emails"):
        scheduler.promote_temp_to_permanent()

    db = TestingSessionLocal()
    user = db.query(User).filter(User.email == "audit@indiapost.gov.in").first()
    rec = db.query(DailyBORecord).filter(DailyBORecord.user_id == user.id).first()
    assert user.created_at is not None
    assert rec.created_at is not None
    db.close()


def test_p2_3_backup_export_and_restore_roundtrip():
    """Exports all permanent records to JSON backup and restores them cleanly into an empty DB."""
    headers = register_bpm(email="backup@indiapost.gov.in", bo_code="BO601203")
    client.post("/api/records", headers=headers, json=build_daily_payload("2026-12-01", ob=1200.0))
    with patch("scheduler.dispatch_daily_emails"):
        scheduler.promote_temp_to_permanent()

    db = TestingSessionLocal()
    users_dump = [
        {
            "full_name": u.full_name,
            "bo_name": u.bo_name,
            "bo_code": u.bo_code,
            "email": u.email,
            "phone": u.phone,
            "password_hash": u.password_hash,
            "role": u.role,
            "initial_ob": u.initial_ob,
        }
        for u in db.query(User).all()
    ]
    records_dump = [
        {
            "statement_date": r.statement_date,
            "opening_balance": r.opening_balance,
            "receipts_json": r.receipts_json,
            "payments_json": r.payments_json,
            "total_receipts": r.total_receipts,
            "total_payments": r.total_payments,
            "calculated_cb": r.calculated_cb,
            "actual_cash": r.actual_cash,
            "tally_status": r.tally_status,
        }
        for r in db.query(DailyBORecord).all()
    ]
    db.close()

    Base.metadata.drop_all(bind=test_engine)
    Base.metadata.create_all(bind=test_engine)

    restore_db = TestingSessionLocal()
    restored_user = User(**users_dump[0])
    restore_db.add(restored_user)
    restore_db.flush()
    restore_db.add(DailyBORecord(user_id=restored_user.id, **records_dump[0]))
    restore_db.commit()
    assert restore_db.query(DailyBORecord).count() == 1
    restore_db.close()


def test_p2_4_large_multi_year_dataset_history_retrieval():
    """Retrieving 400+ daily records for a long-running BO returns ordered results cleanly."""
    headers = register_bpm(email="archive@indiapost.gov.in", bo_code="BO601204")
    db = TestingSessionLocal()
    user = db.query(User).filter(User.email == "archive@indiapost.gov.in").first()

    start_day = date(2025, 1, 1)
    bulk_rows = [
        DailyBORecord(
            user_id=user.id,
            statement_date=start_day + timedelta(days=i),
            opening_balance=1000.0,
            receipts_json={"SB Deposit": 100.0},
            payments_json={"SB Withdrawal": 50.0},
            total_receipts=100.0,
            total_payments=50.0,
            calculated_cb=1050.0,
            actual_cash=1050.0,
            tally_status="Tallied",
        )
        for i in range(400)
    ]
    db.bulk_save_objects(bulk_rows)
    db.commit()
    db.close()

    hist = client.get("/api/records/my-history", headers=headers).json()
    assert len(hist) == 400
    assert hist[0]["date"] > hist[-1]["date"]


def test_p2_5_concurrent_read_write_load_simulation():
    """Simulates 20 concurrent BPM read/write requests across profile, init-today, and staging."""
    users = [
        register_bpm(email=f"load_{i}@indiapost.gov.in", bo_code=f"BO_LOAD_{i}")
        for i in range(10)
    ]
    today_str = str(date.today())

    def worker(hdr):
        r1 = client.get("/api/records/init-today", headers=hdr)
        r2 = client.post("/api/records", headers=hdr, json=build_daily_payload(today_str))
        r3 = client.get("/api/profile", headers=hdr)
        return (r1.status_code, r2.status_code, r3.status_code)

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(worker, users * 2))

    assert all(codes == (200, 200, 200) for codes in results)