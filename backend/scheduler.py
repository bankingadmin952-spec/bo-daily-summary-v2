import threading
from datetime import date, timedelta
from collections import defaultdict
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy.orm import Session

from database import SessionLocal
from models import (
    User,
    TempDailyBORecord,
    DailyBORecord,
    MonthlyBOReport,
)
from excel_email import dispatch_daily_emails

_promotion_lock = threading.Lock()


def build_stamp_dict_from_json(stamp_json: dict | None, total_cost: float = 0.0) -> dict | None:
    if not stamp_json:
        return None
    rev = stamp_json.get("revenue", [])
    pos = stamp_json.get("postage", [])
    rev_cost = round(sum(float(i.get("cost", 0)) for i in rev), 2)
    pos_cost = round(sum(float(i.get("cost", 0)) for i in pos), 2)
    return {
        "revenue_items_json": rev,
        "postage_items_json": pos,
        "revenue_total_cost": rev_cost,
        "postage_total_cost": pos_cost,
        "grand_stamp_cost": round(total_cost or (rev_cost + pos_cost), 2),
    }


def upsert_temp_into_permanent(
    db: Session, temp_row: TempDailyBORecord, send_email: bool = True
) -> tuple[DailyBORecord, dict | None]:
    """Moves/upserts a single TempDailyBORecord row into DailyBORecord (Permanent Table) and returns (perm_row, email_result)."""
    existing_perm = (
        db.query(DailyBORecord)
        .filter(
            DailyBORecord.user_id == temp_row.user_id,
            DailyBORecord.statement_date == temp_row.statement_date,
        )
        .first()
    )

    fields = {
        "statement_date": temp_row.statement_date,
        "opening_balance": temp_row.opening_balance,
        "receipts_json": temp_row.receipts_json,
        "payments_json": temp_row.payments_json,
        "total_receipts": temp_row.total_receipts,
        "total_payments": temp_row.total_payments,
        "calculated_cb": temp_row.calculated_cb,
        "actual_cash": temp_row.actual_cash,
        "boda_balance": temp_row.boda_balance,
        "excess_shortage": temp_row.excess_shortage,
        "tally_status": temp_row.tally_status,
        "stamp_stock_json": temp_row.stamp_stock_json,
        "stamp_total_count": temp_row.stamp_total_count,
        "stamp_total_cost": temp_row.stamp_total_cost,
        "remarks": temp_row.remarks,
    }

    if existing_perm:
        for k, v in fields.items():
            setattr(existing_perm, k, v)
        perm_row = existing_perm
    else:
        perm_row = DailyBORecord(user_id=temp_row.user_id, **fields)
        db.add(perm_row)

    db.flush()

    email_result = None
    if send_email:
        user = db.query(User).filter(User.id == temp_row.user_id).first()
        if user:
            user_dict = {
                "full_name": user.full_name,
                "bo_name": user.bo_name,
                "bo_code": user.bo_code,
                "email": user.email,
            }
            stamp_dict = build_stamp_dict_from_json(temp_row.stamp_stock_json, temp_row.stamp_total_cost)
            email_result = dispatch_daily_emails(user_dict, fields, stamp_dict)

    return perm_row, email_result


def promote_temp_to_permanent():
    """End-of-day (6:00 PM IST) job: inserts/updates all Temp rows into Permanent table and clears Temp table."""
    with _promotion_lock:
        db: Session = SessionLocal()
        try:
            temp_records = db.query(TempDailyBORecord).all()
            if not temp_records:
                return

            for t_rec in temp_records:
                upsert_temp_into_permanent(db, t_rec, send_email=True)

            db.commit()

            # Clear Temporary Table after end-of-day promotion
            db.query(TempDailyBORecord).delete()
            db.commit()
            print("[Scheduler] End-of-day promotion completed & temp table cleared.")
        except Exception as e:
            db.rollback()
            print(f"[Scheduler Error] Failed during end-of-day promotion: {e}")
        finally:
            db.close()


def generate_monthly_reports_up_to_yesterday():
    """
    Tallies Permanent records from the 1st of the month up to yesterday
    (or includes today if today's record has already been committed to Permanent Table).
    Matches Excel Row 35 formulas:
      - month_opening_balance = Day 1 OB (=B4)
      - total_receipts = Day 1 OB + sum of pure receipt heads (=SUM(B35:Q35))
      - total_payments = sum of payment heads (=SUM(T35:Z35))
      - month_closing_balance = total_receipts - total_payments (=R35-AA35)
    """
    db: Session = SessionLocal()
    try:
        today = date.today()
        yesterday = today - timedelta(days=1)
        period_start = yesterday.replace(day=1)
        report_month = yesterday.strftime("%Y-%m")

        users = db.query(User).filter(User.role == "USER").all()
        for user in users:
            today_perm = (
                db.query(DailyBORecord)
                .filter(DailyBORecord.user_id == user.id, DailyBORecord.statement_date == today)
                .first()
            )
            effective_end = today if (today_perm and today.month == period_start.month) else yesterday

            records = (
                db.query(DailyBORecord)
                .filter(
                    DailyBORecord.user_id == user.id,
                    DailyBORecord.statement_date >= period_start,
                    DailyBORecord.statement_date <= effective_end,
                )
                .order_by(DailyBORecord.statement_date.asc())
                .all()
            )

            if not records:
                continue

            head_receipts = defaultdict(float)
            head_payments = defaultdict(float)
            pure_rec_sum = 0.0
            total_pay = 0.0

            for r in records:
                for head, amt in (r.receipts_json or {}).items():
                    val = float(amt or 0.0)
                    head_receipts[head] += val
                    pure_rec_sum += val
                for head, amt in (r.payments_json or {}).items():
                    val = float(amt or 0.0)
                    head_payments[head] += val
                    total_pay += val

            month_ob = float(records[0].opening_balance or 0.0)
            total_rec_with_first_ob = round(month_ob + pure_rec_sum, 2)
            total_pay = round(total_pay, 2)
            month_cb = round(total_rec_with_first_ob - total_pay, 2)

            existing_report = (
                db.query(MonthlyBOReport)
                .filter(
                    MonthlyBOReport.user_id == user.id,
                    MonthlyBOReport.report_month == report_month,
                )
                .first()
            )

            report_data = {
                "period_start": period_start,
                "period_end": effective_end,
                "days_submitted": len(records),
                "month_opening_balance": month_ob,
                "total_receipts": total_rec_with_first_ob,
                "total_payments": total_pay,
                "month_closing_balance": month_cb,
                "head_wise_receipts_json": dict(head_receipts),
                "head_wise_payments_json": dict(head_payments),
                "total_stamp_closing_value": records[-1].stamp_total_cost or 0.0,
            }

            if existing_report:
                for k, v in report_data.items():
                    setattr(existing_report, k, v)
            else:
                db.add(MonthlyBOReport(user_id=user.id, report_month=report_month, **report_data))

        db.commit()
        print(f"[Scheduler] Monthly reports updated for {report_month} ({period_start} to {effective_end}).")
    except Exception as e:
        db.rollback()
        print(f"[Scheduler Error] Failed generating monthly report: {e}")
    finally:
        db.close()


scheduler = BackgroundScheduler(timezone="Asia/Kolkata")


def start_scheduler():
    scheduler.add_job(
        promote_temp_to_permanent,
        CronTrigger(hour=18, minute=0),
        id="daily_6pm_promotion",
        replace_existing=True,
    )
    scheduler.add_job(
        generate_monthly_reports_up_to_yesterday,
        CronTrigger(hour=0, minute=5),
        id="daily_monthly_report_rollup",
        replace_existing=True,
    )
    scheduler.start()