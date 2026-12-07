import os
from dotenv import load_dotenv

load_dotenv(override=True)

class Settings:
    DATABASE_URL: str = os.getenv("DATABASE_URL", "mysql+pymysql://root:root@localhost:3306/bo_summary")
    JWT_SECRET_KEY: str = os.getenv("JWT_SECRET_KEY", "secret_key_2026")
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_DAYS: int = 7
    SMTP_SERVER: str = os.getenv("SMTP_SERVER", "smtp.gmail.com")
    SMTP_PORT: int = int(os.getenv("SMTP_PORT", "587"))
    SENDER_EMAIL: str = os.getenv("SENDER_EMAIL", "")
    SENDER_APP_PASSWORD: str = os.getenv("SENDER_APP_PASSWORD", "")
    COMMON_ADMIN_EMAIL: str = os.getenv("COMMON_ADMIN_EMAIL", "")
    ADMIN_INVITE_CODE: str = os.getenv("ADMIN_INVITE_CODE", "POST2026")

settings = Settings()
