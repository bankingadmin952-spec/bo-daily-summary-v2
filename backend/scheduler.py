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
    TempStampStockRecord,
    DailyBORecord,
    StampStockRecord,
    MonthlyBOReport,
)
from excel_email import dispatch_daily_emails

_promotion_lock = threading.Lock()


def promote_temp_to_permanent():
    """Runs daily at 6:00 PM IST: moves temp records to permanent tables, sends emails, and clears temp tables."""
    with _promotion_lock:
        db: Session = SessionLocal()
        try:
            temp_records = db.query(TempDailyBORecord).all()
            if not temp_records:
                return

            temp_stamps = {s.user_id: s for s in db.query(TempStampStockRecord).all()}

            # 1. Promote Stamp Stock Records
            for user_id, t_stamp in temp_stamps.items():
                existing_stamp = db.query(StampStockRecord).filter(
                    StampStockRecord.user_id == user_id,
                    StampStockRecord.stock_date == t_stamp.stock_date,
                ).first()

                if existing_stamp:
                    existing_stamp.revenue_items_json = t_stamp.revenue_items_json
                    existing_stamp.postage_items_json = t_stamp.postage_items_json
                    existing_stamp.revenue_total_cost = t_stamp.revenue_total_cost
                    existing_stamp.postage_total_cost = t_stamp.postage_total_cost
                    existing_stamp.grand_stamp_cost = t_stamp.grand_stamp_cost
                else:
                    db.add(
                        StampStockRecord(
                            user_id=user_id,
                            stock_date=t_stamp.stock_date,
                            revenue_items_json=t_stamp.revenue_items_json,
                            postage_items_json=t_stamp.postage_items_json,
                            revenue_total_cost=t_stamp.revenue_total_cost,
                            postage_total_cost=t_stamp.postage_total_cost,
                            grand_stamp_cost=t_stamp.grand_stamp_cost,
                        )
                    )

            # 2. Promote Daily BO Records & Dispatch Emails
            for t_rec in temp_records:
                existing_rec = db.query(DailyBORecord).filter(
                    DailyBORecord.user_id == t_rec.user_id,
                    DailyBORecord.statement_date == t_rec.statement_date,
                ).first()

                fields = {
                    "statement_date": t_rec.statement_date,
                    "opening_balance": t_rec.opening_balance,
                    "receipts_json": t_rec.receipts_json,
                    "payments_json": t_rec.payments_json,
                    "total_receipts": t_rec.total_receipts,
                    "total_payments": t_rec.total_payments,
                    "calculated_cb": t_rec.calculated_cb,
                    "actual_cash": t_rec.actual_cash,
                    "boda_balance": t_rec.boda_balance,
                    "excess_shortage": t_rec.excess_shortage,
                    "tally_status": t_rec.tally_status,
                    "remarks": t_rec.remarks,
                }

                if existing_rec:
                    for k, v in fields.items():
                        setattr(existing_rec, k, v)
                else:
                    db.add(DailyBORecord(user_id=t_rec.user_id, **fields))

                user = db.query(User).filter(User.id == t_rec.user_id).first()
                stamp_obj = temp_stamps.get(t_rec.user_id)
                if user:
                    user_dict = {
                        "full_name": user.full_name,
                        "bo_name": user.bo_name,
                        "bo_code": user.bo_code,
                        "email": user.email,
                    }
                    stamp_dict = (
                        {
                            "revenue_items_json": stamp_obj.revenue_items_json,
                            "postage_items_json": stamp_obj.postage_items_json,
                            "revenue_total_cost": stamp_obj.revenue_total_cost,
                            "postage_total_cost": stamp_obj.postage_total_cost,
                            "grand_stamp_cost": stamp_obj.grand_stamp_cost,
                        }
                        if stamp_obj
                        else None
                    )
                    dispatch_daily_emails(user_dict, fields, stamp_dict)

            db.commit()

            # 3. Clear Temporary Tables completely
            db.query(TempDailyBORecord).delete()
            db.query(TempStampStockRecord).delete()
            db.commit()
            print("[Scheduler] 6:00 PM promotion completed & temp tables cleared.")
        except Exception as e:
            db.rollback()
            print(f"[Scheduler Error] Failed during 6:00 PM promotion: {e}")
        finally:
            db.close()


def generate_monthly_reports_up_to_yesterday():
    """
    Tallies permanent records from the 1st of the month up to yesterday (today - 1 day)
    and upserts into monthly_bo_reports for every user.
    """
    db: Session = SessionLocal()
    try:
        today = date.today()
        yesterday = today - timedelta(days=1)
        period_start = yesterday.replace(day=1)
        report_month = yesterday.strftime("%Y-%m")

        users = db.query(User).filter(User.role == "USER").all()
        for user in users:
            records = (
                db.query(DailyBORecord)
                .filter(
                    DailyBORecord.user_id == user.id,
                    DailyBORecord.statement_date >= period_start,
                    DailyBORecord.statement_date <= yesterday,
                )
                .order_by(DailyBORecord.statement_date.asc())
                .all()
            )

            if not records:
                continue

            head_receipts = defaultdict(float)
            head_payments = defaultdict(float)
            total_rec = 0.0
            total_pay = 0.0

            for r in records:
                total_rec += float(r.total_receipts or 0.0)
                total_pay += float(r.total_payments or 0.0)
                for head, amt in (r.receipts_json or {}).items():
                    head_receipts[head] += float(amt or 0.0)
                for head, amt in (r.payments_json or {}).items():
                    head_payments[head] += float(amt or 0.0)

            last_stamp = (
                db.query(StampStockRecord)
                .filter(
                    StampStockRecord.user_id == user.id,
                    StampStockRecord.stock_date >= period_start,
                    StampStockRecord.stock_date <= yesterday,
                )
                .order_by(StampStockRecord.stock_date.desc())
                .first()
            )

            existing_report = db.query(MonthlyBOReport).filter(
                MonthlyBOReport.user_id == user.id,
                MonthlyBOReport.report_month == report_month,
            ).first()

            report_data = {
                "period_start": period_start,
                "period_end": yesterday,
                "days_submitted": len(records),
                "month_opening_balance": records[0].opening_balance,
                "total_receipts": round(total_rec, 2),
                "total_payments": round(total_pay, 2),
                "month_closing_balance": records[-1].calculated_cb,
                "head_wise_receipts_json": dict(head_receipts),
                "head_wise_payments_json": dict(head_payments),
                "total_stamp_closing_value": last_stamp.grand_stamp_cost if last_stamp else 0.0,
            }

            if existing_report:
                for k, v in report_data.items():
                    setattr(existing_report, k, v)
            else:
                db.add(MonthlyBOReport(user_id=user.id, report_month=report_month, **report_data))

        db.commit()
        print(f"[Scheduler] Monthly reports updated for {report_month} ({period_start} to {yesterday}).")
    except Exception as e:
        db.rollback()
        print(f"[Scheduler Error] Failed generating monthly report: {e}")
    finally:
        db.close()


scheduler = BackgroundScheduler(timezone="Asia/Kolkata")


def start_scheduler():
    # Daily at 6:00 PM (18:00): Move Temp -> Permanent and delete Temp rows
    scheduler.add_job(
        promote_temp_to_permanent,
        CronTrigger(hour=18, minute=0),
        id="daily_6pm_promotion",
        replace_existing=True,
    )
    # Daily at 12:05 AM (00:05): Auto-tally Month 1st up to yesterday (covers 1st-of-month rollover too)
    scheduler.add_job(
        generate_monthly_reports_up_to_yesterday,
        CronTrigger(hour=0, minute=5),
        id="daily_monthly_report_rollup",
        replace_existing=True,
    )
    scheduler.start()