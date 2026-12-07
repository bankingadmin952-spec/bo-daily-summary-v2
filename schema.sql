CREATE DATABASE IF NOT EXISTS bo_summary_v2 CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE bo_summary_v2;

CREATE TABLE IF NOT EXISTS users (
    id INT AUTO_INCREMENT PRIMARY KEY,
    full_name VARCHAR(120) NOT NULL,
    bo_name VARCHAR(120) NOT NULL,
    bo_code VARCHAR(50) NOT NULL UNIQUE,
    email VARCHAR(150) NOT NULL UNIQUE,
    phone VARCHAR(20) NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    role ENUM('USER', 'ADMIN') NOT NULL DEFAULT 'USER',
    initial_ob DECIMAL(12, 2) NOT NULL DEFAULT 0.00,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS daily_bo_records (
    id INT AUTO_INCREMENT PRIMARY KEY,
    user_id INT NOT NULL,
    statement_date DATE NOT NULL,
    opening_balance DECIMAL(12, 2) NOT NULL DEFAULT 0.00,
    receipts_json JSON NOT NULL,
    payments_json JSON NOT NULL,
    total_receipts DECIMAL(12, 2) NOT NULL DEFAULT 0.00,
    total_payments DECIMAL(12, 2) NOT NULL DEFAULT 0.00,
    calculated_cb DECIMAL(12, 2) NOT NULL DEFAULT 0.00,
    actual_cash DECIMAL(12, 2) NOT NULL DEFAULT 0.00,
    boda_balance DECIMAL(12, 2) NOT NULL DEFAULT 0.00,
    excess_shortage DECIMAL(12, 2) NOT NULL DEFAULT 0.00,
    tally_status VARCHAR(30) NOT NULL DEFAULT 'Pending',
    remarks TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uq_user_date (user_id, statement_date),
    CONSTRAINT fk_daily_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS stamp_stock_records (
    id INT AUTO_INCREMENT PRIMARY KEY,
    user_id INT NOT NULL,
    stock_date DATE NOT NULL,
    revenue_items_json JSON NOT NULL,
    postage_items_json JSON NOT NULL,
    revenue_total_cost DECIMAL(10, 2) NOT NULL DEFAULT 0.00,
    postage_total_cost DECIMAL(10, 2) NOT NULL DEFAULT 0.00,
    grand_stamp_cost DECIMAL(10, 2) NOT NULL DEFAULT 0.00,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uq_stamp_user_date (user_id, stock_date),
    CONSTRAINT fk_stamp_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);