from datetime import date
from pydantic import BaseModel

class RegisterRequest(BaseModel):
    full_name: str
    bo_name: str
    bo_code: str
    email: str
    phone: str
    password: str
    initial_ob: float = 0.0
    role: str = "USER"
    invite_code: str = ""

class LoginRequest(BaseModel):
    email: str
    password: str
    role: str

class ProfileUpdateRequest(BaseModel):
    full_name: str
    bo_name: str
    bo_code: str
    phone: str
    initial_ob: float

class DailyRecordRequest(BaseModel):
    statement_date: date
    opening_balance: float
    receipts_json: dict
    payments_json: dict
    total_receipts: float
    total_payments: float
    calculated_cb: float
    actual_cash: float
    boda_balance: float = 0.0
    excess_shortage: float
    tally_status: str
    remarks: str = ""

class StampRecordRequest(BaseModel):
    stock_date: date
    revenue_items_json: list
    postage_items_json: list
    revenue_total_cost: float
    postage_total_cost: float
    grand_stamp_cost: float