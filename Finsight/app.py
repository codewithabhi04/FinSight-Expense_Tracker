"""
FinSight - Milestone 1: Core Finance Management
------------------------------------------------
Modules covered in this file:
  1. User Authentication & Profile Management (register with OTP email
     verification, login, logout, forgot/reset password, profile setup,
     role-based access)
  2. Expense & Budget Management (categories, transactions, budgets)
  3. Dashboard (income/expense/savings summary, budget utilization,
     category breakdown, recent transactions)

Run:
    pip install -r requirements.txt

    Set environment variables before running (do NOT hardcode secrets):
        export SECRET_KEY="a-long-random-string"
        export SMTP_EMAIL="abhishekghatmal1@gmail.com"
        export SMTP_APP_PASSWORD="psoe elbs urgw uztw"

    python app.py

Then open: http://127.0.0.1:5000/register
"""

import os
import re
import json
import sqlite3
import secrets
import calendar
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import wraps
from datetime import datetime, timedelta
import smtplib
from email.mime.text import MIMEText

from dotenv import load_dotenv
load_dotenv()  # reads variables from a .env file in this folder, if present


from flask import (
    Flask, render_template, request, redirect, url_for, flash, session, g, jsonify, Response
)
import io
import csv
from werkzeug.security import generate_password_hash, check_password_hash
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address

# --- Milestone 4: report export libraries ---
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.platypus import (
    SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, PageBreak
)
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter

app = Flask(__name__)

# --- Secrets: pulled from environment, never hardcoded ---
app.secret_key = os.environ.get("SECRET_KEY", "dev-secret-key-change-me")
if app.secret_key == "dev-secret-key-change-me":
    print("[WARNING] Using default SECRET_KEY. Set the SECRET_KEY env var before deploying.")

# --- Session / cookie hardening ---
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,      # JS can't read the session cookie
    SESSION_COOKIE_SAMESITE="Lax",     # basic CSRF/cross-site mitigation
    SESSION_COOKIE_SECURE=os.environ.get("FLASK_ENV") == "production",
    PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
    MAX_CONTENT_LENGTH=5 * 1024 * 1024,  # 5MB cap on uploads (CSV imports etc.)
)


@app.after_request
def set_security_headers(response):
    """Baseline security headers on every response."""
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "same-origin"
    return response


# --- Brute-force protection on auth endpoints ---
# In-memory storage is fine for a single-process deployment (matches this
# app's single-instance SQLite setup). If you later scale to multiple
# worker processes/machines, point storage_uri at a shared Redis instance
# instead (e.g. "redis://localhost:6379") so limits are enforced globally
# rather than per-process.
limiter = Limiter(
    key_func=get_remote_address,
    app=app,
    default_limits=[],
    storage_uri="memory://",
)

CURRENCY_SYMBOLS = {"INR": "₹", "USD": "$", "EUR": "€", "GBP": "£"}


@app.template_filter("money")
def money_filter(value, currency_code=None):
    """
    Formats a number using the user's selected currency.
    Converts the stored INR amount into the selected currency
    using the latest exchange rate.
    """
    if value is None:
        value = 0

    if currency_code is None:
        currency_code = session.get("currency", "INR")

    try:
        converted = convert_currency(float(value), "INR", currency_code)
        symbol = CURRENCY_SYMBOLS.get(currency_code, "₹")
        return f"{symbol}{converted:,.2f}"
    except (TypeError, ValueError):
        return value

DB_PATH = "users.db"
TOKEN_EXPIRY_MINUTES = 30
OTP_EXPIRY_MINUTES = 10
OTP_MAX_ATTEMPTS = 5
SMTP_SERVER = "smtp.gmail.com"
SMTP_PORT = 587
SMTP_EMAIL = os.environ.get("SMTP_EMAIL")
SMTP_APP_PASSWORD = os.environ.get("SMTP_APP_PASSWORD")

# --- AI-generated insights (optional) ---
# Uses Groq (https://console.groq.com) — free tier, no credit card required.
# If GROQ_API_KEY isn't set, budget recommendations and alerts silently fall
# back to the rule-based text/logic — the app never breaks in dev mode just
# because this key is missing.
GROQ_API_KEY = os.environ.get("GROQ_API_KEY")
GROQ_MODEL = "llama-3.3-70b-versatile"
GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"


EXCHANGE_API_KEY = os.environ.get("EXCHANGE_API_KEY")


# Cache exchange rates in memory
_exchange_rate_cache = {}

def get_exchange_rates(base_currency="INR"):
    """Fetch exchange rates only once and reuse them."""
    global _exchange_rate_cache

    # Already fetched? Use cached copy.
    if base_currency in _exchange_rate_cache:
        return _exchange_rate_cache[base_currency]

    try:
        url = f"https://v6.exchangerate-api.com/v6/{EXCHANGE_API_KEY}/latest/{base_currency}"

        response = requests.get(url, timeout=10)
        response.raise_for_status()

        data = response.json()

        if data["result"] != "success":
            return None

        rates = data["conversion_rates"]

        # Save in cache
        _exchange_rate_cache[base_currency] = rates

        return rates

    except Exception as e:
        app.logger.warning(f"Exchange rate API failed: {e}")
        return None

def convert_currency(amount, from_currency, to_currency):
    """Convert amount from one currency to another using live exchange rates."""

    if amount is None:
        return 0

    if from_currency == to_currency:
        return round(amount, 2)

    rates = get_exchange_rates(from_currency)

    if not rates:
        return round(amount, 2)

    rate = rates.get(to_currency)

    if not rate:
        return round(amount, 2)

    return round(amount * rate, 2)

# How big a price move (since the last refresh) triggers an "Investment
# Update" alert. Defaults to 5%; override via env var if you want to test
# with a lower threshold (e.g. PRICE_ALERT_THRESHOLD_PCT=0.1) to confirm
# the alert mechanism fires, since real market moves rarely hit 5% between
# two refreshes done minutes apart on the same trading day.
PRICE_ALERT_THRESHOLD_PCT = float(os.environ.get("PRICE_ALERT_THRESHOLD_PCT", "5"))

# Default categories seeded for every new user
DEFAULT_EXPENSE_CATEGORIES = [
    "Housing", "Food & Dining", "Transportation", "Utilities",
    "Entertainment", "Others", "Goal Contribution",
]
DEFAULT_INCOME_CATEGORIES = ["Salary", "Other Income"]


# ----------------------------------------------------------------------
# Database helpers
# ----------------------------------------------------------------------
def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


@app.teardown_appcontext
def close_db(exception=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA foreign_keys = ON")

    conn.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'user',
            monthly_income DECIMAL(12,2) NOT NULL DEFAULT 0,
            currency TEXT NOT NULL DEFAULT 'INR',
            profile_completed INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS password_reset_tokens (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            token TEXT UNIQUE NOT NULL,
            expires_at TEXT NOT NULL,
            used INTEGER NOT NULL DEFAULT 0,
            FOREIGN KEY (user_id) REFERENCES users (id)
        )
    """)

    # Holds registration data until the user verifies the OTP sent to
    # their email. No row is ever created in `users` before that happens.
    conn.execute("""
        CREATE TABLE IF NOT EXISTS pending_registrations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            otp_code TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS categories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            type TEXT NOT NULL CHECK (type IN ('income', 'expense')),
            created_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users (id),
            UNIQUE (user_id, name, type)
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            category_id INTEGER NOT NULL,
            type TEXT NOT NULL CHECK (type IN ('income', 'expense')),
            amount DECIMAL(12,2) NOT NULL,
            description TEXT,
            transaction_date TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users (id),
            FOREIGN KEY (category_id) REFERENCES categories (id)
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS budgets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            category_id INTEGER NOT NULL,
            amount DECIMAL(12,2) NOT NULL,
            month TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users (id),
            FOREIGN KEY (category_id) REFERENCES categories (id),
            UNIQUE (user_id, category_id, month)
        )
    """)

    # ---- Milestone 2: Investment Portfolio Tracking ----
    conn.execute("""
        CREATE TABLE IF NOT EXISTS investments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            asset_type TEXT NOT NULL CHECK (asset_type IN
                ('Stock', 'Mutual Fund', 'ETF', 'Bond', 'Gold', 'Other')),
            asset_name TEXT NOT NULL,
            quantity DECIMAL(16,4) NOT NULL,
            purchase_price DECIMAL(12,2) NOT NULL,
            current_price DECIMAL(12,2) NOT NULL,
            purchase_date TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users (id)
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS investment_sales (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            investment_id INTEGER NOT NULL,
            quantity DECIMAL(16,4) NOT NULL,
            sell_price DECIMAL(12,2) NOT NULL,
            sell_date TEXT NOT NULL,
            profit DECIMAL(12,2) NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (investment_id)
                REFERENCES investments(id)
                ON DELETE CASCADE
        )
    """)

    conn.execute("""
    CREATE TABLE IF NOT EXISTS investment_transactions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,

        investment_id INTEGER,
        user_id INTEGER NOT NULL,

        asset_name TEXT NOT NULL,

        asset_type TEXT NOT NULL,

        transaction_type TEXT NOT NULL
            CHECK(transaction_type IN ('BUY','SELL')),

        quantity DECIMAL(16,4) NOT NULL,

        price DECIMAL(12,2) NOT NULL,

        profit DECIMAL(12,2) DEFAULT 0,

        transaction_date TEXT NOT NULL,

        created_at TEXT NOT NULL,

        FOREIGN KEY (investment_id)
            REFERENCES investments(id)
            ON DELETE SET NULL
    )
    """)
    # ---- Milestone 2: Financial Goal Planning ----
    conn.execute("""
        CREATE TABLE IF NOT EXISTS goals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            goal_name TEXT NOT NULL,
            goal_type TEXT NOT NULL DEFAULT 'Other',
            target_amount DECIMAL(12,2) NOT NULL,
            current_amount DECIMAL(12,2) NOT NULL DEFAULT 0,
            target_date TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'On Track',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users (id)
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS goal_transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            goal_id INTEGER NOT NULL,
            amount DECIMAL(12,2) NOT NULL,
            note TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY (goal_id) REFERENCES goals (id)
        )
    """)

    # ---- Faster data entry: recurring transaction templates ----
    conn.execute("""
        CREATE TABLE IF NOT EXISTS recurring_transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            category_id INTEGER NOT NULL,
            type TEXT NOT NULL CHECK (type IN ('income', 'expense')),
            amount DECIMAL(12,2) NOT NULL,
            description TEXT,
            day_of_month INTEGER NOT NULL DEFAULT 1,
            is_active INTEGER NOT NULL DEFAULT 1,
            last_run_month TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users (id),
            FOREIGN KEY (category_id) REFERENCES categories (id)
        )
    """)

    # ---- Milestone 3: Alerts & Notification System ----
    conn.execute("""
        CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            type TEXT NOT NULL CHECK (type IN ('budget', 'investment', 'goal', 'system')),
            title TEXT NOT NULL,
            message TEXT NOT NULL,
            dedupe_key TEXT NOT NULL,
            is_read INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users (id)
        )
    """)
    conn.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_notifications_dedupe
        ON notifications (user_id, dedupe_key)
    """)

    # ---- Milestone 4: indexes on the columns every dashboard/report/
    # analytics query filters or groups by, so those pages stay fast as a
    # user's transaction history grows. ----
    conn.execute("CREATE INDEX IF NOT EXISTS idx_txn_user_date ON transactions (user_id, transaction_date)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_txn_user_type_date ON transactions (user_id, type, transaction_date)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_txn_category ON transactions (category_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_budgets_user_month ON budgets (user_id, month)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_investments_user ON investments (user_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_goals_user_status ON goals (user_id, status)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_notifications_user_read ON notifications (user_id, is_read)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_recurring_user_active ON recurring_transactions (user_id, is_active)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_categories_user_type ON categories (user_id, type)")

    conn.commit()
    conn.close()


def migrate_db():
    """Adds new columns to existing databases without touching existing data.
    Safe to run every time the app starts, even on a users.db created before
    these columns existed."""
    conn = sqlite3.connect(DB_PATH)
    existing_cols = {row[1] for row in conn.execute("PRAGMA table_info(goals)")}

    if "monthly_contribution" not in existing_cols:
        conn.execute(
            "ALTER TABLE goals ADD COLUMN monthly_contribution DECIMAL(12,2) NOT NULL DEFAULT 0"
        )
    if "last_contribution_month" not in existing_cols:
        conn.execute("ALTER TABLE goals ADD COLUMN last_contribution_month TEXT")

    # Backfill the "Goal Contribution" category for users who registered
    # before this feature existed (seed_default_categories only runs at
    # registration time, so existing accounts would otherwise miss it).
    now = datetime.utcnow().isoformat()
    user_ids = [row[0] for row in conn.execute("SELECT id FROM users")]
    for uid in user_ids:
        conn.execute(
            "INSERT OR IGNORE INTO categories (user_id, name, type, created_at) "
            "VALUES (?, 'Goal Contribution', 'expense', ?)",
            (uid, now),
        )

    existing = {
        row[1]
        for row in conn.execute(
            "PRAGMA table_info(investment_transactions)"
        )
    }

    if "asset_name" not in existing:
        conn.execute(
            "ALTER TABLE investment_transactions "
            "ADD COLUMN asset_name TEXT"
        )

    if "asset_type" not in existing:
        conn.execute(
            "ALTER TABLE investment_transactions "
            "ADD COLUMN asset_type TEXT"
        )

    if "user_id" not in existing:
        conn.execute(
            "ALTER TABLE investment_transactions "
            "ADD COLUMN user_id INTEGER DEFAULT 0"
        )
    conn.commit()
    conn.close()


def seed_default_categories(conn, user_id):
    now = datetime.utcnow().isoformat()
    for name in DEFAULT_EXPENSE_CATEGORIES:
        conn.execute(
            "INSERT OR IGNORE INTO categories (user_id, name, type, created_at) "
            "VALUES (?, ?, 'expense', ?)",
            (user_id, name, now),
        )
    for name in DEFAULT_INCOME_CATEGORIES:
        conn.execute(
            "INSERT OR IGNORE INTO categories (user_id, name, type, created_at) "
            "VALUES (?, ?, 'income', ?)",
            (user_id, name, now),
        )


# Keyword -> category name, used to auto-guess a category from a transaction
# description. Shared by CSV import and the "smart suggest" on the manual
# expense entry form. Falls back to "Others" / "Other Income" when nothing matches.
CATEGORY_KEYWORD_MAP = {
    "swiggy": "Food & Dining", "zomato": "Food & Dining", "grocery": "Food & Dining",
    "restaurant": "Food & Dining", "dominos": "Food & Dining", "bigbasket": "Food & Dining",
    "uber": "Transportation", "ola": "Transportation", "fuel": "Transportation",
    "petrol": "Transportation", "metro": "Transportation", "diesel": "Transportation",
    "electricity": "Utilities", "water bill": "Utilities", "recharge": "Utilities",
    "wifi": "Utilities", "internet": "Utilities", "broadband": "Utilities",
    "rent": "Housing", "emi": "Housing", "maintenance": "Housing",
    "netflix": "Entertainment", "movie": "Entertainment", "spotify": "Entertainment",
    "prime video": "Entertainment", "hotstar": "Entertainment",
    "salary": "Salary", "payroll": "Salary",
}


ASSET_TYPES = ["Stock", "Mutual Fund", "ETF", "Bond", "Gold", "Other"]
GOAL_TYPES = ["Savings", "Education", "Travel", "Retirement", "Major Purchase", "Other"]

# Reused across every mutual-fund NAV lookup so repeated calls (e.g. a
# portfolio-wide price refresh) share TCP/TLS connections instead of
# renegotiating one from scratch each time — this alone cuts noticeable
# time off "Refresh All Prices" when several mutual funds are held.
import requests
_HTTP_SESSION = requests.Session()

# Asset types that support live price lookup. Gold/Bond/Other don't have a
# clean free public API, so those stay manual-entry only.
LIVE_PRICE_ASSET_TYPES = {"Stock", "ETF", "Mutual Fund"}


def lookup_stock_price(query):
    """Looks up the latest market price for a stock/ETF using yfinance
    (free, no API key required). `query` should be the exact ticker symbol,
    e.g. 'HDFCBANK', 'TCS', 'RELIANCE'. Defaults to the NSE (.NS) exchange
    if no exchange suffix is given; falls back to BSE (.BO) if NSE has no data."""
    import yfinance as yf

    raw = query.strip().upper()
    candidates = [raw] if "." in raw else [f"{raw}.NS", f"{raw}.BO"]

    for ticker in candidates:
        try:
            t = yf.Ticker(ticker)
            price = None
            try:
                price = t.fast_info.get("last_price")
            except Exception:
                pass
            if not price:
                hist = t.history(period="5d")
                if not hist.empty:
                    price = float(hist["Close"].iloc[-1])
            if price:
                return {"price": round(float(price), 2), "symbol": ticker}
        except Exception as e:
            print(f"[PRICE LOOKUP ERROR] {ticker}: {e}")
            continue
    return None


def lookup_mutual_fund_price(query):
    """Looks up the latest NAV for an Indian mutual fund scheme using
    mfapi.in — a free public wrapper around AMFI's daily NAV data,
    no API key required. `query` is matched against scheme names."""
    try:
        search = _HTTP_SESSION.get(
            "https://api.mfapi.in/mf/search", params={"q": query}, timeout=6
        )
        results = search.json()
        if not results:
            return None
        scheme_code = results[0]["schemeCode"]
        scheme_name = results[0]["schemeName"]

        detail = _HTTP_SESSION.get(f"https://api.mfapi.in/mf/{scheme_code}", timeout=6)
        data = detail.json()
        latest = data["data"][0]
        return {
            "price": round(float(latest["nav"]), 2),
            "symbol": scheme_name,
            "as_of": latest["date"],
        }
    except Exception as e:
        print(f"[NAV LOOKUP ERROR] {query}: {e}")
        return None


def lookup_live_price(asset_type, asset_name):
    """Dispatches to the right live-price source based on asset type.
    Returns None (never raises) if no live price could be found, so callers
    can always fall back to manual entry."""
    if not asset_name:
        return None
    if asset_type in ("Stock", "ETF"):
        return lookup_stock_price(asset_name)
    if asset_type == "Mutual Fund":
        return lookup_mutual_fund_price(asset_name)
    return None  # Bond / Gold / Other — no free live source, manual entry only


def _fetch_stock_prices_batch(stock_holdings, exchange_suffix, timeout=10):
    """Fetches prices for MANY stocks/ETFs in a single yfinance call instead of
    one call per holding.

    The old approach spun up a separate yf.Ticker(...).fast_info /
    .history() round-trip per holding (even threaded, each one still pays
    Yahoo Finance's session/cookie negotiation cost independently, which is
    the main thing making "Refresh All Prices" slow with more than a
    handful of holdings). yf.download() negotiates that once and fetches
    every requested ticker in one batched, internally-threaded call, so the
    wall-clock cost stops scaling with the number of holdings.
    """
    import yfinance as yf

    # Map ticker -> list of investment IDs, since a user can hold the same
    # stock across multiple lots/rows (e.g. bought TCS twice at different
    # prices) — all of those rows should get the same fetched price.
    ids_by_ticker = {}
    for h in stock_holdings:
        raw = h["asset_name"].strip().upper()
        ticker = raw if "." in raw else f"{raw}{exchange_suffix}"
        ids_by_ticker.setdefault(ticker, []).append(h["id"])

    results = {}
    if not ids_by_ticker:
        return results
    tickers = list(ids_by_ticker.keys())

    try:
        data = yf.download(
            tickers=tickers, period="5d", interval="1d",
            progress=False, threads=True, group_by="ticker",
            auto_adjust=False, timeout=timeout,
        )
    except Exception as e:
        print(f"[BATCH PRICE ERROR] {tickers}: {e}")
        return results

    if data is None or data.empty:
        return results

    for ticker in tickers:
        try:
            series = data[ticker]["Close"] if len(tickers) > 1 else data["Close"]
            series = series.dropna()
            if len(series):
                price_result = {"price": round(float(series.iloc[-1]), 2), "symbol": ticker}
                for inv_id in ids_by_ticker[ticker]:
                    results[inv_id] = price_result
        except Exception:
            continue
    return results


def refresh_holdings_prices(holdings):
    """Fetches live prices for many holdings at once.

    Stocks/ETFs go through one batched yfinance call (NSE first, then a
    second small batched call only for whichever ones had no NSE data,
    tried on BSE). Mutual funds go through mfapi.in in their own thread
    pool, since it's a different, already-fast API. The stock batch and
    the mutual-fund pool run concurrently with each other.

    Returns a dict of {investment_id: result_or_None}. Does not touch the
    database — callers write results back themselves.
    """
    targets = [h for h in holdings if h["asset_type"] in LIVE_PRICE_ASSET_TYPES]
    if not targets:
        return {}

    stock_targets = [h for h in targets if h["asset_type"] in ("Stock", "ETF")]
    mf_targets = [h for h in targets if h["asset_type"] == "Mutual Fund"]
    results = {}

    def fetch_all_mf():
        out = {}
        if not mf_targets:
            return out
        with ThreadPoolExecutor(max_workers=min(8, len(mf_targets))) as mf_exec:
            mf_futures = [
                mf_exec.submit(lambda h: (h["id"], lookup_mutual_fund_price(h["asset_name"])), h)
                for h in mf_targets
            ]
            for f in as_completed(mf_futures):
                inv_id, res = f.result()
                if res:
                    out[inv_id] = res
        return out

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = []
        if stock_targets:
            futures.append(executor.submit(_fetch_stock_prices_batch, stock_targets, ".NS"))
        if mf_targets:
            futures.append(executor.submit(fetch_all_mf))
        for future in as_completed(futures):
            results.update(future.result())

    # Anything without an explicit exchange suffix that the NSE batch missed
    # gets one more shot on the BSE (.BO) — still just a single extra batched
    # call, not one per holding.
    missing = [
        h for h in stock_targets
        if h["id"] not in results and "." not in h["asset_name"].strip().upper()
    ]
    if missing:
        results.update(_fetch_stock_prices_batch(missing, ".BO"))

    return results


def run_due_recurring_transactions(db, user_id):
    """Auto-creates this month's transaction for any active recurring template
    that hasn't already run for the current month. Called on dashboard load."""
    current_month = datetime.utcnow().strftime("%Y-%m")
    due = db.execute(
        """
        SELECT * FROM recurring_transactions
        WHERE user_id = ? AND is_active = 1
          AND (last_run_month IS NULL OR last_run_month != ?)
        """,
        (user_id, current_month),
    ).fetchall()

    for r in due:
        day = min(r["day_of_month"], 28)
        txn_date = f"{current_month}-{day:02d}"
        db.execute(
            "INSERT INTO transactions "
            "(user_id, category_id, type, amount, description, transaction_date, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (user_id, r["category_id"], r["type"], r["amount"],
             (r["description"] or "") + " (recurring)", txn_date, datetime.utcnow().isoformat()),
        )
        db.execute(
            "UPDATE recurring_transactions SET last_run_month = ? WHERE id = ?",
            (current_month, r["id"]),
        )
    if due:
        db.commit()


def run_due_goal_contributions(db, user_id):
    """Auto-contributes each goal's configured monthly amount, once per month.
    This is the piece that actually connects goal progress to real money:
    each contribution is recorded as a real expense transaction (category
    'Goal Contribution'), so it reduces that month's savings/dashboard totals
    exactly like any other expense would — instead of being an isolated number."""
    current_month = datetime.utcnow().strftime("%Y-%m")
    due_goals = db.execute(
        """
        SELECT * FROM goals
        WHERE user_id = ? AND status != 'Completed' AND monthly_contribution > 0
          AND (last_contribution_month IS NULL OR last_contribution_month != ?)
        """,
        (user_id, current_month),
    ).fetchall()

    if not due_goals:
        return

    category_id = db.execute(
        "SELECT id FROM categories WHERE user_id = ? AND name = 'Goal Contribution' AND type = 'expense'",
        (user_id,),
    ).fetchone()
    if not category_id:
        return  # safety net; category is seeded at registration and by migrate_db()
    category_id = category_id["id"]

    now = datetime.utcnow().isoformat()
    txn_date = f"{current_month}-01"

    for g in due_goals:
        contribution = g["monthly_contribution"]
        new_amount = g["current_amount"] + contribution
        status = "Completed" if new_amount >= g["target_amount"] else "On Track"

        db.execute(
            "INSERT INTO transactions "
            "(user_id, category_id, type, amount, description, transaction_date, created_at) "
            "VALUES (?, ?, 'expense', ?, ?, ?, ?)",
            (user_id, category_id, contribution,
             f"Monthly contribution: {g['goal_name']} (auto)", txn_date, now),
        )
        db.execute(
            "INSERT INTO goal_transactions (goal_id, amount, note, created_at) VALUES (?, ?, ?, ?)",
            (g["id"], contribution, "Auto monthly contribution", now),
        )
        db.execute(
            "UPDATE goals SET current_amount = ?, status = ?, last_contribution_month = ?, "
            "updated_at = ? WHERE id = ?",
            (new_amount, status, current_month, now, g["id"]),
        )

    db.commit()


# ----------------------------------------------------------------------
# Milestone 3: Alerts & Notification System
# ----------------------------------------------------------------------
def create_notification(db, user_id, ntype, title, message, dedupe_key):
    """Inserts a notification unless one with the same dedupe_key already
    exists for this user — e.g. "budget:12:2026-07:over" so the same alert
    isn't recreated every time the dashboard is loaded within the same month."""
    try:
        db.execute(
            "INSERT INTO notifications (user_id, type, title, message, dedupe_key, is_read, created_at) "
            "VALUES (?, ?, ?, ?, ?, 0, ?)",
            (user_id, ntype, title, message, dedupe_key, datetime.utcnow().isoformat()),
        )
    except sqlite3.IntegrityError:
        pass  # already raised for this event/period


# ----------------------------------------------------------------------
# AI-generated insights (optional layer on top of the rule-based engine)
# ----------------------------------------------------------------------

def ai_generate_json(system_prompt, user_prompt, max_tokens=1024):
    """Calls the Groq API (OpenAI-compatible chat completions) and returns
    the parsed JSON response, or None on any failure (missing key, network
    error, bad JSON, etc.) so every caller can degrade gracefully (e.g. an
    empty result or a placeholder message) instead of crashing the page.
    Never raises."""
    if not GROQ_API_KEY:
        return None
    try:
        resp = requests.post(
            GROQ_API_URL,
            headers={
                "Authorization": f"Bearer {GROQ_API_KEY}",
                "Content-Type": "application/json",
            },
            json={
                "model": GROQ_MODEL,
                "max_tokens": max_tokens,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            },
            timeout=15,
        )


        resp.raise_for_status()
        data = resp.json()
        text = data["choices"][0]["message"]["content"].strip()

        # Strip ```json ... ``` fences if the model added them despite instructions
        if text.startswith("```"):
            text = text.strip("`")
            if text.lower().startswith("json"):
                text = text[4:]
            text = text.strip()

        return json.loads(text)
    except Exception as e:
        app.logger.warning(f"AI insight generation failed: {e}")
        return None


def gather_alert_candidates(db, user_id):
    """Pulls the raw numbers the AI needs to judge what's alert-worthy: every
    active budget's amount/spent/percent-used, and every active goal's
    days-left/progress. This is data retrieval and plain arithmetic only —
    no thresholds, no if/elif branching to decide what counts as an alert.
    That judgment call belongs entirely to ai_generate_alerts()."""
    now = datetime.utcnow()
    current_month = now.strftime("%Y-%m")

    budget_rows = db.execute(
        """
        SELECT b.category_id, b.amount, c.name AS category_name,
               COALESCE((
                   SELECT SUM(t.amount) FROM transactions t
                   WHERE t.user_id = b.user_id AND t.category_id = b.category_id
                     AND t.type = 'expense' AND strftime('%Y-%m', t.transaction_date) = b.month
               ), 0) AS spent
        FROM budgets b JOIN categories c ON c.id = b.category_id
        WHERE b.user_id = ? AND b.month = ?
        """,
        (user_id, current_month),
    ).fetchall()

    budget_candidates = [
        {
            "category_id": b["category_id"],
            "category_name": b["category_name"],
            "budget_amount": round(b["amount"], 2),
            "spent_amount": round(b["spent"], 2),
            "percent_used": round(b["spent"] / b["amount"] * 100, 1) if b["amount"] else None,
        }
        for b in budget_rows
    ]

    active_goals = db.execute(
        "SELECT * FROM goals WHERE user_id = ? AND status != 'Completed'", (user_id,)
    ).fetchall()

    goal_candidates = []
    for goal in active_goals:
        try:
            target = datetime.strptime(goal["target_date"], "%Y-%m-%d")
        except (ValueError, TypeError):
            continue
        goal_candidates.append({
            "goal_id": goal["id"],
            "goal_name": goal["goal_name"],
            "days_left": (target - now).days,
            "current_amount": round(goal["current_amount"], 2),
            "target_amount": round(goal["target_amount"], 2),
            "percent_complete": round(goal["current_amount"] / goal["target_amount"] * 100, 1)
                                 if goal["target_amount"] else None,
        })

    return budget_candidates, goal_candidates


def rule_based_alerts(budget_candidates, goal_candidates):
    """Fixed-threshold alert detection used ONLY as a fallback when the AI
    call in ai_generate_alerts() fails (missing/invalid GROQ_API_KEY,
    no credit balance, network error, malformed response, etc.) — so a
    billing or connectivity hiccup on the AI side doesn't silently zero out
    alerts entirely. Mirrors the thresholds already used elsewhere in this
    codebase (e.g. PRICE_ALERT_THRESHOLD_PCT for investment alerts): a
    budget at/over 90% used, or a goal within 30 days of its target date at
    under 75% progress, is considered alert-worthy. This is intentionally
    simpler and less nuanced than the AI's judgment — it's a safety net,
    not a replacement."""
    alerts = []

    for b in budget_candidates:
        pct = b["percent_used"]
        if pct is None:
            continue
        if pct >= 100:
            title = f"{b['category_name']} budget exceeded"
            message = (
                f"You've spent {b['spent_amount']} of your {b['budget_amount']} "
                f"{b['category_name']} budget this month ({pct:.0f}%)."
            )
        elif pct >= 90:
            title = f"{b['category_name']} budget almost used up"
            message = (
                f"You've used {pct:.0f}% of your {b['category_name']} budget "
                f"({b['spent_amount']} of {b['budget_amount']}) this month."
            )
        else:
            continue
        alerts.append({"kind": "budget", "id": b["category_id"], "title": title, "message": message})

    for g in goal_candidates:
        days_left = g["days_left"]
        pct = g["percent_complete"]
        if days_left is None or pct is None:
            continue
        if days_left <= 30 and pct < 75:
            title = f"{g['goal_name']} deadline approaching"
            message = (
                f"{g['goal_name']} is {pct:.0f}% funded "
                f"({g['current_amount']} of {g['target_amount']}) with "
                f"{days_left} day(s) left until its target date."
            )
            alerts.append({"kind": "goal", "id": g["goal_id"], "title": title, "message": message})

    return alerts


def ai_generate_alerts(budget_candidates, goal_candidates):
    """Hands the raw budget/goal numbers to the AI and lets it decide, using
    its own judgment, which ones are worth alerting the user about and what
    to say. If GROQ_API_KEY isn't set or the call fails for any reason,
    falls back to rule_based_alerts() instead of silently returning nothing
    — a healthy account with no alert-worthy items still legitimately
    returns an empty list from the AI branch, so that case is NOT treated
    as a failure."""
    if not budget_candidates and not goal_candidates:
        return []

    system_prompt = (
        "You are a personal finance assistant for an app called FinSight, "
        "deciding which of the user's budgets and goals deserve an in-app "
        "alert right now. You'll be given exact numbers (already computed — "
        "never invent or change any number). Use your own judgment about "
        "what's alert-worthy: budgets that are at risk of being exceeded or "
        "already are, and goals whose deadline is close relative to their "
        "progress, are the kind of thing worth flagging; healthy ones are "
        "not. Only include items you think genuinely deserve the user's "
        "attention — it's fine to return fewer alerts than items given, or "
        "none at all. For each one you choose, write a short, specific "
        "title (max 6 words) and a one-sentence message (max 30 words) "
        "using the given numbers, encouraging in tone even when flagging a "
        "problem. Respond with ONLY a JSON array, no markdown, no preamble. "
        'Each item shaped exactly as {"kind": "budget" or "goal", "id": '
        "<the matching category_id or goal_id from the input>, \"title\": "
        '<string>, "message": <string>}.'
    )
    user_prompt = json.dumps({"budgets": budget_candidates, "goals": goal_candidates})

    result = ai_generate_json(system_prompt, user_prompt, max_tokens=1400)

    # ai_generate_json returns None specifically on failure (no key, network
    # error, non-2xx response, bad JSON) — that's the case we fall back on.
    # A successful call that legitimately decided nothing is alert-worthy
    # returns [], which is a valid list and should NOT trigger the fallback.
    if result is None or not isinstance(result, list):
        return rule_based_alerts(budget_candidates, goal_candidates)

    alerts = []
    for item in result:
        if not isinstance(item, dict):
            continue
        kind = item.get("kind")
        item_id = item.get("id")
        title = str(item.get("title", "")).strip()[:80]
        message = str(item.get("message", "")).strip()[:300]
        if kind not in ("budget", "goal") or not isinstance(item_id, int) or not title or not message:
            continue
        alerts.append({"kind": kind, "id": item_id, "title": title, "message": message})

    return alerts


# How long a cached AI alerts/recommendations result is reused before
# being regenerated — avoids a live AI network call on every single page
# load while still keeping alerts reasonably fresh as the user adds data.


def generate_system_alerts(db, user_id):
    """
    Generates fresh AI alerts every time the dashboard or alerts page is opened.
    The AI analyzes the latest budgets and goals and creates notifications.
    Duplicate notifications are prevented by create_notification().
    """
    now = datetime.utcnow()
    current_month = now.strftime("%Y-%m")

    budget_candidates, goal_candidates = gather_alert_candidates(db, user_id)
    
    alerts = ai_generate_alerts(budget_candidates, goal_candidates)

    for a in alerts:
        key = f"{a['kind']}:{a['id']}:{current_month}:ai"
        create_notification(db, user_id, a["kind"], a["title"], a["message"], key)

    create_notification(
        db, user_id, "system", "Monthly Summary",
        f"Your {now.strftime('%B %Y')} financial summary is ready.",
        f"summary:{current_month}",
    )

    db.commit()


# ----------------------------------------------------------------------
# Milestone 3: Analytics & Intelligence Engine
# ----------------------------------------------------------------------
def get_monthly_trend(db, user_id, months=6):
    """Income / expenses / savings for the last N months, oldest first —
    shared by the dashboard trend chart and the analytics cash-flow chart."""
    rows = db.execute(
        """
        SELECT
            strftime('%Y-%m', transaction_date) AS month,
            COALESCE(SUM(CASE WHEN type = 'income' THEN amount ELSE 0 END), 0) AS income,
            COALESCE(SUM(CASE WHEN type = 'expense' THEN amount ELSE 0 END), 0) AS expenses
        FROM transactions
        WHERE user_id = ? AND transaction_date >= date('now', ?)
        GROUP BY month
        ORDER BY month ASC
        """,
        (user_id, f"-{months} months"),
    ).fetchall()
    return {
        "labels": [r["month"] for r in rows],
        "income": [r["income"] for r in rows],
        "expenses": [r["expenses"] for r in rows],
        "savings": [r["income"] - r["expenses"] for r in rows],
    }

def get_weekly_trend(db, user_id, month):
    """Return weekly income/expense trend for a month."""

    labels = ["Week 1", "Week 2", "Week 3", "Week 4", "Week 5"]

    income = [0, 0, 0, 0, 0]
    expenses = [0, 0, 0, 0, 0]

    rows = db.execute("""
        SELECT
            amount,
            type,
            CAST((strftime('%d', transaction_date)-1)/7 AS INTEGER) AS week
        FROM transactions
        WHERE user_id = ?
        AND strftime('%Y-%m', transaction_date)=?
    """, (user_id, month)).fetchall()

    for row in rows:
        week = min(row["week"], 4)

        if row["type"] == "income":
            income[week] += row["amount"]
        else:
            expenses[week] += row["amount"]

    savings = [income[i] - expenses[i] for i in range(5)]

    return {
        "labels": labels,
        "income": income,
        "expenses": expenses,
        "savings": savings
    }

def get_yearly_trend(db, user_id, year):
    """Return Jan-Dec income, expense and savings for a selected year."""

    labels = [
        "Jan", "Feb", "Mar", "Apr", "May", "Jun",
        "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"
    ]

    income = [0] * 12
    expenses = [0] * 12

    rows = db.execute("""
        SELECT
            CAST(strftime('%m', transaction_date) AS INTEGER) AS month,
            type,
            SUM(amount) AS total
        FROM transactions
        WHERE user_id = ?
          AND strftime('%Y', transaction_date) = ?
        GROUP BY month, type
        ORDER BY month
    """, (user_id, year)).fetchall()

    for row in rows:
        index = row["month"] - 1

        if row["type"] == "income":
            income[index] = row["total"]
        else:
            expenses[index] = row["total"]

    savings = [
        income[i] - expenses[i]
        for i in range(12)
    ]

    return {
        "labels": labels,
        "income": income,
        "expenses": expenses,
        "savings": savings
    }

def compute_health_score(db, user_id, current_month):
    """A rule-based financial health score (0-100) built from four weighted
    factors. There's no single 'correct' formula for this — the weights
    below reflect common personal-finance heuristics (e.g. a 20%+ savings
    rate, keeping housing/EMI under ~30% of income) rather than a model
    trained on data, so it's best read as a directional signal, not a
    precise metric."""
    totals = db.execute(
        """
        SELECT
            COALESCE(SUM(CASE WHEN type = 'income' THEN amount ELSE 0 END), 0) AS income,
            COALESCE(SUM(CASE WHEN type = 'expense' THEN amount ELSE 0 END), 0) AS expenses
        FROM transactions WHERE user_id = ? AND strftime('%Y-%m', transaction_date) = ?
        """,
        (user_id, current_month),
    ).fetchone()
    income, expenses = totals["income"], totals["expenses"]
    savings = income - expenses
    savings_rate = (savings / income * 100) if income > 0 else 0
    expense_ratio = (expenses / income * 100) if income > 0 else 100

    # Spending: full marks up to 50% of income spent, then tapers off.
    spending_score = max(0, min(100, 100 - max(0, expense_ratio - 50) * 1.5))
    # Savings: full marks at a 30%+ savings rate.
    savings_score = max(0, min(100, (savings_rate / 30) * 100))

    inv_rows = db.execute("SELECT * FROM investments WHERE user_id = ?", (user_id,)).fetchall()
    if inv_rows:
        invested = sum(r["quantity"] * r["purchase_price"] for r in inv_rows)
        current_val = sum(r["quantity"] * r["current_price"] for r in inv_rows)
        returns_pct = ((current_val - invested) / invested * 100) if invested > 0 else 0
        diversification_score = min(100, len(set(r["asset_type"] for r in inv_rows)) * 25)
        returns_score = max(0, min(100, 50 + returns_pct * 5))
        investment_score = (diversification_score + returns_score) / 2
    else:
        investment_score = 30  # neutral-low baseline nudges the user to start investing

    housing_spend = db.execute(
        """
        SELECT COALESCE(SUM(t.amount), 0) AS s FROM transactions t
        JOIN categories c ON c.id = t.category_id
        WHERE t.user_id = ? AND t.type = 'expense' AND c.name IN ('Housing', 'Goal Contribution')
          AND strftime('%Y-%m', t.transaction_date) = ?
        """,
        (user_id, current_month),
    ).fetchone()["s"]
    housing_ratio = (housing_spend / income * 100) if income > 0 else 0
    debt_score = max(0, min(100, 100 - max(0, housing_ratio - 30) * 2))

    overall = round(
        spending_score * 0.25 + savings_score * 0.30 + investment_score * 0.25 + debt_score * 0.20
    )
    if overall >= 85:
        rating = "Excellent"
    elif overall >= 70:
        rating = "Good"
    elif overall >= 50:
        rating = "Fair"
    else:
        rating = "Needs Improvement"

    return {
        "overall": overall,
        "rating": rating,
        "factors": {
            "Spending": round(spending_score),
            "Savings": round(savings_score),
            "Investments": round(investment_score),
            "Debt Management": round(debt_score),
        },
        "income": income,
        "expenses": expenses,
        "savings": savings,
        "savings_rate": savings_rate,
    }


def gather_recommendation_facts(db, user_id, current_month):
    """Pulls the raw numbers the AI needs to write budget recommendations:
    per-category current-month spend vs. recent average, income/expenses/
    savings rate, and total invested. This is data retrieval and plain
    arithmetic only (sums and averages) — no thresholds, no if/elif
    branching to decide what's worth recommending. That judgment call
    belongs entirely to ai_generate_recommendations()."""
    rows = db.execute(
        """
        SELECT c.id AS category_id, c.name AS category_name,
               strftime('%Y-%m', t.transaction_date) AS month,
               SUM(t.amount) AS total
        FROM transactions t JOIN categories c ON c.id = t.category_id
        WHERE t.user_id = ? AND t.type = 'expense' AND t.transaction_date >= date('now', '-4 months')
        GROUP BY c.id, month
        """,
        (user_id,),
    ).fetchall()

    by_cat = defaultdict(dict)
    for r in rows:
        by_cat[(r["category_id"], r["category_name"])][r["month"]] = r["total"]

    category_facts = []
    for (category_id, category_name), months in by_cat.items():
        current = round(months.get(current_month, 0), 2)
        past = [v for m, v in months.items() if m != current_month]
        avg_past = round(sum(past) / len(past), 2) if past else None
        category_facts.append({
            "category_id": category_id,
            "category_name": category_name,
            "current_month_spend": current,
            "recent_average_spend": avg_past,
            "months_with_spending": len(months),
        })

    totals = db.execute(
        """
        SELECT
            COALESCE(SUM(CASE WHEN type = 'income' THEN amount ELSE 0 END), 0) AS income,
            COALESCE(SUM(CASE WHEN type = 'expense' THEN amount ELSE 0 END), 0) AS expenses
        FROM transactions WHERE user_id = ? AND strftime('%Y-%m', transaction_date) = ?
        """,
        (user_id, current_month),
    ).fetchone()
    income, expenses = totals["income"], totals["expenses"]
    savings_rate = round((income - expenses) / income * 100, 1) if income > 0 else None

    inv_total = db.execute(
        "SELECT COALESCE(SUM(quantity * purchase_price), 0) AS s FROM investments WHERE user_id = ?",
        (user_id,),
    ).fetchone()["s"]

    return {
        "month_income": round(income, 2),
        "month_expenses": round(expenses, 2),
        "savings_rate_pct": savings_rate,
        "total_invested": round(inv_total, 2),
        "categories": category_facts,
    }


def ai_generate_recommendations(facts):
    """Hands the raw monthly numbers to the AI and lets it decide, using its
    own judgment, what's worth recommending — there is no hardcoded percent-
    increase, savings-rate, or investment-ratio threshold in this codebase
    anymore. Returns a single explanatory item if GROQ_API_KEY isn't
    set or the call fails (there is intentionally no rule-based fallback
    for this decision), since the UI always expects at least one item to
    display as the 'top recommendation'."""
    system_prompt = (
        "You are a personal finance assistant writing budget recommendations "
        "for an app called FinSight. You'll be given the user's income, "
        "expenses, savings rate, total invested, and per-category spending "
        "for the current month plus each category's recent average (numbers "
        "are exact — never invent or change any number). Use your own "
        "judgment to decide what's worth recommending: categories spending "
        "notably above their recent average, a low savings rate, being "
        "under-invested relative to income, or anything else you notice. "
        "Write up to 6 recommendations, most important first, each with a "
        "short title (max 6 words) and a detail sentence (max 35 words) "
        "referencing the given numbers naturally. Only include "
        "potential_savings when it's a clear, calculable monthly figure "
        "(e.g. current spend minus recent average for an overspent "
        "category) — use null otherwise, never a guessed number. "
        "Never return an empty JSON array. "
        "Always return at least one recommendation. "
        "If there are no financial problems, return one positive recommendation "
        "praising the user's financial habits. "
        "Respond with ONLY a JSON array, no markdown, no preamble, each object "
        'shaped exactly as {"title": <string>, "detail": <string>, '
        '"potential_savings": <number or null>}.'
    )
    user_prompt = json.dumps(facts)

    fallback = [{
        "title": "AI insights unavailable",
        "detail": (
            "Budget recommendations are generated by AI and need GROQ_API_KEY "
            "configured — check your environment configuration."
        ),
        "potential_savings": None,
    }]
    
    result = ai_generate_json(system_prompt, user_prompt, max_tokens=1400)
    if not isinstance(result, list) or not result:
        return fallback

    cleaned = []
    for item in result:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title", "")).strip()[:100]
        detail = str(item.get("detail", "")).strip()[:400]
        if not title or not detail:
            continue
        savings = item.get("potential_savings")
        savings = round(savings, 2) if isinstance(savings, (int, float)) else None
        cleaned.append({"title": title, "detail": detail, "potential_savings": savings})

    return cleaned[:6] if cleaned else fallback

def compute_budget_recommendations(db, user_id, current_month):
    """Generate fresh AI recommendations every time Analytics is opened."""

    facts = gather_recommendation_facts(db, user_id, current_month)
    recommendations = ai_generate_recommendations(facts)

    return recommendations

def compute_spending_insights(db, user_id, current_month):
    """Category breakdown + month-over-month spend delta per category,
    used by the Spending Analysis tab."""
    prev_month_date = datetime.utcnow().replace(day=1) - timedelta(days=1)
    prev_month = prev_month_date.strftime("%Y-%m")

    current_rows = {
        r["category_name"]: r["total"]
        for r in db.execute(
            """
            SELECT c.name AS category_name, SUM(t.amount) AS total
            FROM transactions t JOIN categories c ON c.id = t.category_id
            WHERE t.user_id = ? AND t.type = 'expense' AND strftime('%Y-%m', t.transaction_date) = ?
            GROUP BY c.name
            """,
            (user_id, current_month),
        ).fetchall()
    }
    prev_rows = {
        r["category_name"]: r["total"]
        for r in db.execute(
            """
            SELECT c.name AS category_name, SUM(t.amount) AS total
            FROM transactions t JOIN categories c ON c.id = t.category_id
            WHERE t.user_id = ? AND t.type = 'expense' AND strftime('%Y-%m', t.transaction_date) = ?
            GROUP BY c.name
            """,
            (user_id, prev_month),
        ).fetchall()
    }

    breakdown = []
    for name, total in sorted(current_rows.items(), key=lambda x: -x[1]):
        prev = prev_rows.get(name, 0)
        change_pct = ((total - prev) / prev * 100) if prev > 0 else None
        breakdown.append({"category_name": name, "total": total, "prev": prev, "change_pct": change_pct})

    return breakdown


# ----------------------------------------------------------------------
# Validation helpers
# ----------------------------------------------------------------------
EMAIL_REGEX = re.compile(r"^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+$")


def is_valid_email(email: str) -> bool:
    return bool(EMAIL_REGEX.match(email or ""))


def validate_password_strength(password: str):
    if not password:
        return "Password cannot be empty."
    if len(password) < 8:
        return "Password must be at least 8 characters long."
    if not re.search(r"[A-Z]", password):
        return "Password must contain at least one uppercase letter."
    if not re.search(r"[a-z]", password):
        return "Password must contain at least one lowercase letter."
    if not re.search(r"[0-9]", password):
        return "Password must contain at least one digit."
    return None


def generate_otp_code() -> str:
    """6-digit numeric OTP, e.g. '042917'. Uses `secrets` (CSPRNG), not random."""
    return "".join(secrets.choice("0123456789") for _ in range(6))


def send_email(to_email, subject, body):
    if not SMTP_EMAIL or not SMTP_APP_PASSWORD:
        raise RuntimeError(
            "SMTP_EMAIL / SMTP_APP_PASSWORD environment variables are not set. "
            "Set them before sending real emails."
        )

    msg = MIMEText(body)
    msg["Subject"] = subject
    msg["From"] = SMTP_EMAIL
    msg["To"] = to_email

    with smtplib.SMTP(SMTP_SERVER, SMTP_PORT) as server:
        server.starttls()
        server.login(SMTP_EMAIL, SMTP_APP_PASSWORD)
        server.send_message(msg)


def send_reset_email(to_email, reset_link):
    send_email(
        to_email,
        "FinSight Password Reset",
        f"Click the link below to reset your FinSight password:\n\n{reset_link}\n\n"
        f"This link expires in {TOKEN_EXPIRY_MINUTES} minutes.",
    )


def send_otp_email(to_email, otp_code):
    send_email(
        to_email,
        "Your FinSight Verification Code",
        f"Your FinSight verification code is: {otp_code}\n\n"
        f"This code expires in {OTP_EXPIRY_MINUTES} minutes. "
        f"If you didn't try to create a FinSight account, you can ignore this email.",
    )


# ----------------------------------------------------------------------
# Auth / access-control decorators
# ----------------------------------------------------------------------
def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if "user_id" not in session:
            flash("Please log in to continue.", "error")
            return redirect(url_for("login"))
        return view(*args, **kwargs)
    return wrapped


def role_required(*roles):
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if "user_id" not in session:
                flash("Please log in to continue.", "error")
                return redirect(url_for("login"))
            if session.get("role") not in roles:
                flash("You do not have permission to view that page.", "error")
                return redirect(url_for("dashboard"))
            return view(*args, **kwargs)
        return wrapped
    return decorator


def current_user():
    if "user_id" not in session:
        return None
    return get_db().execute(
        "SELECT * FROM users WHERE id = ?", (session["user_id"],)
    ).fetchone()


# ----------------------------------------------------------------------
# CSRF protection (lightweight, session-bound token — no extra dependency)
# ----------------------------------------------------------------------
def csrf_token():
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_hex(32)
    return session["csrf_token"]


app.jinja_env.globals["csrf_token"] = csrf_token

# Routes that legitimately receive POSTs without our token (none right now,
# kept as an explicit allow-list rather than a blanket exemption).
CSRF_EXEMPT_ENDPOINTS = set()


@app.before_request
def check_csrf():
    if request.method == "POST" and request.endpoint not in CSRF_EXEMPT_ENDPOINTS:
        sent = request.form.get("csrf_token", "")
        expected = session.get("csrf_token", "")
        if not expected or not secrets.compare_digest(sent, expected):
            flash("Your session expired or the form was resubmitted. Please try again.", "error")
            # Best-effort redirect back to where the form was; falls back to dashboard.
            ref = request.referrer
            return redirect(ref) if ref else redirect(url_for("login"))


@app.errorhandler(429)
def handle_rate_limit(e):
    flash("Too many attempts. Please wait a few minutes and try again.", "error")
    ref = request.referrer
    resp = redirect(ref) if ref else redirect(url_for("login"))
    return resp, 429


@app.route("/healthz")
def healthz():
    """Lightweight endpoint for hosting platforms (Render/Railway/etc.) to
    poll for liveness. Deliberately does no DB work so it stays fast and
    doesn't count against login-style rate limits."""
    return jsonify({"status": "ok"}), 200


@app.context_processor
def inject_user():
    user = current_user()
    unread_count = 0
    if user:
        unread_count = get_db().execute(
            "SELECT COUNT(*) AS c FROM notifications WHERE user_id = ? AND is_read = 0",
            (user["id"],),
        ).fetchone()["c"]
    return {"current_user": user, "unread_count": unread_count}


# ----------------------------------------------------------------------
# Routes: Registration (with OTP email verification) / Login / Logout
# ----------------------------------------------------------------------
@app.route("/", methods=["GET"])
def home():
    return redirect(url_for("dashboard") if "user_id" in session else url_for("login"))


@app.route("/register", methods=["GET", "POST"])
@limiter.limit("8 per hour", methods=["POST"])
def register():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        errors = []
        if not name:
            errors.append("Name is required.")
        if not email:
            errors.append("Email is required.")
        if not password:
            errors.append("Password is required.")
        if not confirm_password:
            errors.append("Please confirm your password.")
        if email and not is_valid_email(email):
            errors.append("Please enter a valid email address.")
        if password and confirm_password and password != confirm_password:
            errors.append("Password and Confirm Password do not match.")
        if password:
            pw_error = validate_password_strength(password)
            if pw_error:
                errors.append(pw_error)

        if not errors:
            db = get_db()
            existing = db.execute(
                "SELECT id FROM users WHERE email = ?", (email,)
            ).fetchone()
            if existing:
                errors.append("An account with this email already exists.")

        if not errors:
            otp_code = generate_otp_code()
            expires_at = (datetime.utcnow() + timedelta(minutes=OTP_EXPIRY_MINUTES)).isoformat()

            if SMTP_EMAIL and SMTP_APP_PASSWORD:
                try:
                    send_otp_email(email, otp_code)
                except Exception as e:
                    print(f"[EMAIL ERROR] Could not send OTP email: {e}")
                    flash(
                        "We couldn't send a verification email right now. "
                        "Please check your email address and try again.",
                        "error",
                    )
                    return render_template("register.html")
            else:
                # Dev/demo mode: no SMTP configured, so surface the code directly
                # instead of blocking registration entirely.
                print(f"[DEV MODE] OTP for {email}: {otp_code}")
                flash(f"(Dev mode — no email server configured) Your verification code is {otp_code}", "success")

            db.execute(
                """
                INSERT INTO pending_registrations
                    (name, email, password_hash, otp_code, expires_at, attempts, created_at)
                VALUES (?, ?, ?, ?, ?, 0, ?)
                ON CONFLICT(email) DO UPDATE SET
                    name = excluded.name,
                    password_hash = excluded.password_hash,
                    otp_code = excluded.otp_code,
                    expires_at = excluded.expires_at,
                    attempts = 0,
                    created_at = excluded.created_at
                """,
                (name, email, generate_password_hash(password), otp_code,
                 expires_at, datetime.utcnow().isoformat()),
            )
            db.commit()

            flash(f"We sent a verification code to {email}. Enter it below to finish creating your account.", "success")
            return redirect(url_for("verify_otp", email=email))

        for e in errors:
            flash(e, "error")

    return render_template("register.html")


@app.route("/verify-otp", methods=["GET", "POST"])
@limiter.limit("10 per 10 minutes", methods=["POST"])
def verify_otp():
    email = (request.values.get("email") or "").strip().lower()

    if not email:
        flash("Please register first.", "error")
        return redirect(url_for("register"))

    db = get_db()

    if request.method == "POST":
        entered_otp = request.form.get("otp", "").strip()
        pending = db.execute(
            "SELECT * FROM pending_registrations WHERE email = ?", (email,)
        ).fetchone()

        if not pending:
            flash("No pending registration found for this email. Please register again.", "error")
            return redirect(url_for("register"))

        expired = datetime.utcnow() > datetime.fromisoformat(pending["expires_at"])

        if expired:
            db.execute("DELETE FROM pending_registrations WHERE id = ?", (pending["id"],))
            db.commit()
            flash("That code expired. Please register again to get a new one.", "error")
            return redirect(url_for("register"))

        if not entered_otp or entered_otp != pending["otp_code"]:
            attempts = pending["attempts"] + 1
            if attempts >= OTP_MAX_ATTEMPTS:
                db.execute("DELETE FROM pending_registrations WHERE id = ?", (pending["id"],))
                db.commit()
                flash("Too many incorrect attempts. Please register again to get a new code.", "error")
                return redirect(url_for("register"))

            db.execute(
                "UPDATE pending_registrations SET attempts = ? WHERE id = ?",
                (attempts, pending["id"]),
            )
            db.commit()
            remaining = OTP_MAX_ATTEMPTS - attempts
            flash(f"Incorrect code. {remaining} attempt(s) remaining.", "error")
            return render_template("verify_otp.html", email=email)

        # OTP correct: create the real account now.
        cur = db.execute(
            "INSERT INTO users (name, email, password_hash, created_at) VALUES (?, ?, ?, ?)",
            (pending["name"], pending["email"], pending["password_hash"],
             datetime.utcnow().isoformat()),
        )
        seed_default_categories(db, cur.lastrowid)
        db.execute("DELETE FROM pending_registrations WHERE id = ?", (pending["id"],))
        db.commit()

        flash("Your email is verified and your account has been created. You can now log in.", "success")
        return redirect(url_for("login"))

    # GET: show the OTP entry form
    pending = db.execute(
        "SELECT * FROM pending_registrations WHERE email = ?", (email,)
    ).fetchone()
    if not pending:
        flash("Please register first.", "error")
        return redirect(url_for("register"))

    return render_template("verify_otp.html", email=email)


@app.route("/resend-otp", methods=["POST"])
@limiter.limit("5 per 10 minutes")
def resend_otp():
    email = (request.form.get("email") or "").strip().lower()
    if not email:
        flash("Please register first.", "error")
        return redirect(url_for("register"))

    db = get_db()
    pending = db.execute(
        "SELECT * FROM pending_registrations WHERE email = ?", (email,)
    ).fetchone()

    if not pending:
        flash("No pending registration found for this email. Please register again.", "error")
        return redirect(url_for("register"))

    otp_code = generate_otp_code()
    expires_at = (datetime.utcnow() + timedelta(minutes=OTP_EXPIRY_MINUTES)).isoformat()

    if SMTP_EMAIL and SMTP_APP_PASSWORD:
        try:
            send_otp_email(email, otp_code)
        except Exception as e:
            print(f"[EMAIL ERROR] Could not resend OTP email: {e}")
            flash("We couldn't resend the code right now. Please try again shortly.", "error")
            return redirect(url_for("verify_otp", email=email))
        flash("A new verification code has been sent.", "success")
    else:
        print(f"[DEV MODE] OTP for {email}: {otp_code}")
        flash(f"(Dev mode — no email server configured) Your verification code is {otp_code}", "success")

    db.execute(
        "UPDATE pending_registrations SET otp_code = ?, expires_at = ?, attempts = 0 WHERE id = ?",
        (otp_code, expires_at, pending["id"]),
    )
    db.commit()

    return redirect(url_for("verify_otp", email=email))


@app.route("/login", methods=["GET", "POST"])
@limiter.limit("15 per 10 minutes", methods=["POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        db = get_db()
        user = db.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()

        if user and check_password_hash(user["password_hash"], password):
            session.clear()
            session["user_id"] = user["id"]
            session["user_name"] = user["name"]
            session["role"] = user["role"]
            session["currency"] = user["currency"]
            flash(f"Welcome back, {user['name']}!", "success")

            if not user["profile_completed"]:
                return redirect(url_for("profile_setup"))
            return redirect(url_for("dashboard"))

        flash("Invalid email or password.", "error")

    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.", "success")
    return redirect(url_for("login"))


# ----------------------------------------------------------------------
# Routes: Forgot / Reset Password
# ----------------------------------------------------------------------
@app.route("/forgot-password", methods=["GET", "POST"])
@limiter.limit("6 per hour", methods=["POST"])
def forgot_password():
    if request.method == "POST":
        identifier = request.form.get("identifier", "").strip().lower()

        if not identifier:
            flash("Please enter your email.", "error")
            return render_template("forgot.html")

        db = get_db()
        user = db.execute("SELECT * FROM users WHERE email = ?", (identifier,)).fetchone()

        if user:
            token = secrets.token_urlsafe(32)
            expires_at = (datetime.utcnow() + timedelta(minutes=TOKEN_EXPIRY_MINUTES)).isoformat()
            db.execute(
                "INSERT INTO password_reset_tokens (user_id, token, expires_at, used) "
                "VALUES (?, ?, ?, 0)",
                (user["id"], token, expires_at),
            )
            db.commit()

            reset_link = url_for("reset_password", token=token, _external=True)
            if SMTP_EMAIL and SMTP_APP_PASSWORD:
                try:
                    send_reset_email(user["email"], reset_link)
                except Exception as e:
                    print(f"[EMAIL ERROR] Could not send reset email: {e}")
            else:
                print(f"[DEV MODE] Password reset link for {user['email']}: {reset_link}")

        # Same message whether or not the account exists, to avoid leaking
        # which emails are registered.
        flash("If that email is registered, a reset link has been sent to it.", "success")
        return redirect(url_for("forgot_password"))

    return render_template("forgot.html")


@app.route("/reset-password/<token>", methods=["GET", "POST"])
@limiter.limit("10 per hour", methods=["POST"])
def reset_password(token):
    db = get_db()
    token_row = db.execute(
        "SELECT * FROM password_reset_tokens WHERE token = ?", (token,)
    ).fetchone()

    def token_is_valid(row):
        if not row or row["used"]:
            return False
        return datetime.utcnow() <= datetime.fromisoformat(row["expires_at"])

    if not token_is_valid(token_row):
        flash("This reset link is invalid or has expired. Please request a new one.", "error")
        return redirect(url_for("forgot_password"))

    if request.method == "POST":
        new_password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        errors = []
        if not new_password:
            errors.append("Password is required.")
        if not confirm_password:
            errors.append("Please confirm your new password.")
        if new_password and confirm_password and new_password != confirm_password:
            errors.append("Passwords do not match.")
        if new_password:
            pw_error = validate_password_strength(new_password)
            if pw_error:
                errors.append(pw_error)

        if errors:
            for e in errors:
                flash(e, "error")
            return render_template("reset.html", token=token)

        db.execute(
            "UPDATE users SET password_hash = ? WHERE id = ?",
            (generate_password_hash(new_password), token_row["user_id"]),
        )
        db.execute(
            "UPDATE password_reset_tokens SET used = 1 WHERE id = ?",
            (token_row["id"],),
        )
        db.commit()

        flash("Your password has been reset. Please log in.", "success")
        return redirect(url_for("login"))

    return render_template("reset.html", token=token)


# ----------------------------------------------------------------------
# Routes: Profile Setup
# ----------------------------------------------------------------------
@app.route("/profile-setup", methods=["GET", "POST"])
@login_required
def profile_setup():
    if request.method == "POST":
        monthly_income = request.form.get("monthly_income", "0").strip()
        currency = request.form.get("currency", "INR").strip()

        errors = []
        try:
            monthly_income_val = float(monthly_income) if monthly_income else 0
            if monthly_income_val < 0:
                errors.append("Monthly income cannot be negative.")
        except ValueError:
            errors.append("Monthly income must be a valid number.")
            monthly_income_val = 0

        if not currency:
            errors.append("Please select a currency.")

        if errors:
            for e in errors:
                flash(e, "error")
            return render_template("profile_setup.html")

        db = get_db()
        db.execute(
            "UPDATE users SET monthly_income = ?, currency = ?, profile_completed = 1 "
            "WHERE id = ?",
            (monthly_income_val, currency, session["user_id"]),
        )
        db.commit()
        session["currency"] = currency
        flash("Profile setup complete!", "success")
        return redirect(url_for("dashboard"))

    return render_template("profile_setup.html")


@app.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    db = get_db()
    user = current_user()

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        monthly_income = request.form.get("monthly_income", "0").strip()
        currency = request.form.get("currency", "INR").strip()

        errors = []
        if not name:
            errors.append("Name is required.")
        try:
            monthly_income_val = float(monthly_income) if monthly_income else 0
            if monthly_income_val < 0:
                errors.append("Monthly income cannot be negative.")
        except ValueError:
            errors.append("Monthly income must be a valid number.")
            monthly_income_val = user["monthly_income"]

        if errors:
            for e in errors:
                flash(e, "error")
        else:
            db.execute(
                "UPDATE users SET name = ?, monthly_income = ?, currency = ? WHERE id = ?",
                (name, monthly_income_val, currency, session["user_id"]),
            )
            db.commit()
            session["user_name"] = name
            session["currency"] = currency
            flash("Profile updated.", "success")
            return redirect(url_for("profile"))

    stats = db.execute(
        """
        SELECT
            (SELECT COUNT(*) FROM transactions WHERE user_id = ?) AS txn_count,
            (SELECT COUNT(*) FROM investments WHERE user_id = ?) AS investment_count,
            (SELECT COUNT(*) FROM goals WHERE user_id = ? AND status != 'Completed') AS active_goal_count
        """,
        (session["user_id"], session["user_id"], session["user_id"]),
    ).fetchone()

    name_parts = user["name"].split()
    if len(name_parts) >= 2:
        initials = (name_parts[0][0] + name_parts[-1][0]).upper()
    elif name_parts:
        initials = name_parts[0][:2].upper()
    else:
        initials = "?"

    return render_template("profile.html", user=user, stats=stats, initials=initials)


@app.route("/profile/change-password", methods=["POST"])
@login_required
@limiter.limit("10 per hour")
def change_password():
    db = get_db()
    user = current_user()

    current_password = request.form.get("current_password", "")
    new_password = request.form.get("new_password", "")
    confirm_password = request.form.get("confirm_password", "")

    if not check_password_hash(user["password_hash"], current_password):
        flash("Current password is incorrect.", "error")
        return redirect(url_for("profile"))

    if new_password != confirm_password:
        flash("New passwords do not match.", "error")
        return redirect(url_for("profile"))

    strength_error = validate_password_strength(new_password)
    if strength_error:
        flash(strength_error, "error")
        return redirect(url_for("profile"))

    if check_password_hash(user["password_hash"], new_password):
        flash("New password must be different from your current password.", "error")
        return redirect(url_for("profile"))

    db.execute(
        "UPDATE users SET password_hash = ? WHERE id = ?",
        (generate_password_hash(new_password), session["user_id"]),
    )
    db.commit()
    flash("Password changed successfully.", "success")
    return redirect(url_for("profile"))


# ----------------------------------------------------------------------
# Routes: Expenses & Income (Transactions)
# ----------------------------------------------------------------------
@app.route("/expenses", methods=["GET", "POST"])
@login_required
def expenses():
    db = get_db()
    user_id = session["user_id"]

    if request.method == "POST":
        txn_type = request.form.get("type", "expense")
        category_id = request.form.get("category_id")
        amount = request.form.get("amount", "").strip()
        description = request.form.get("description", "").strip()
        txn_date = request.form.get("transaction_date", "").strip()

        errors = []
        try:
            amount_val = float(amount)
            if amount_val <= 0:
                errors.append("Amount must be greater than zero.")
        except ValueError:
            errors.append("Please enter a valid amount.")
            amount_val = None

        if not category_id:
            errors.append("Please select a category.")
        if not txn_date:
            txn_date = datetime.utcnow().strftime("%Y-%m-%d")

        if txn_type not in ("income", "expense"):
            errors.append("Invalid transaction type.")

        # Ensure the category actually belongs to this user (and matches type)
        category_row = None
        if category_id and not errors:
            category_row = db.execute(
                "SELECT * FROM categories WHERE id = ? AND user_id = ?",
                (category_id, user_id),
            ).fetchone()
            if not category_row:
                errors.append("Invalid category selected.")
            elif category_row["type"] != txn_type:
                errors.append("Selected category does not match transaction type.")

        if errors:
            for e in errors:
                flash(e, "error")
        else:
            db.execute(
                "INSERT INTO transactions "
                "(user_id, category_id, type, amount, description, transaction_date, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (user_id, category_id, txn_type, amount_val, description,
                 txn_date, datetime.utcnow().isoformat()),
            )
            db.commit()
            flash("Transaction added.", "success")

            # Overspending alert: if this is an expense and there's a budget
            # set for this category this month, warn if it's now exceeded.
            if txn_type == "expense":
                txn_month = txn_date[:7]  # "YYYY-MM"
                budget_row = db.execute(
                    "SELECT * FROM budgets WHERE user_id = ? AND category_id = ? AND month = ?",
                    (user_id, category_id, txn_month),
                ).fetchone()
                if budget_row:
                    spent_row = db.execute(
                        """
                        SELECT COALESCE(SUM(amount), 0) AS total FROM transactions
                        WHERE user_id = ? AND category_id = ? AND type = 'expense'
                          AND strftime('%Y-%m', transaction_date) = ?
                        """,
                        (user_id, category_id, txn_month),
                    ).fetchone()
                    spent = spent_row["total"]
                    budget_amount = budget_row["amount"]
                    if spent > budget_amount:
                        over_by = spent - budget_amount
                        flash(
                            f"Heads up: you've gone {over_by:.2f} over your "
                            f"{category_row['name']} budget for {txn_month} "
                            f"({spent:.2f} spent of {budget_amount:.2f}).",
                            "error",
                        )
        return redirect(url_for("expenses"))

    categories = db.execute(
        "SELECT * FROM categories WHERE user_id = ? ORDER BY type, name", (user_id,)
    ).fetchall()

    # ---- Search / filter / pagination ----
    q = request.args.get("q", "").strip()
    filter_type = request.args.get("type", "").strip()
    filter_category_id = request.args.get("category_id", "").strip()
    date_from = request.args.get("date_from", "").strip()
    date_to = request.args.get("date_to", "").strip()
    try:
        page = max(1, int(request.args.get("page", 1)))
    except ValueError:
        page = 1
    page_size = 20

    where = ["t.user_id = ?"]
    params = [user_id]
    if q:
        where.append("t.description LIKE ?")
        params.append(f"%{q}%")
    if filter_type in ("income", "expense"):
        where.append("t.type = ?")
        params.append(filter_type)
    if filter_category_id:
        where.append("t.category_id = ?")
        params.append(filter_category_id)
    if date_from:
        where.append("t.transaction_date >= ?")
        params.append(date_from)
    if date_to:
        where.append("t.transaction_date <= ?")
        params.append(date_to)
    where_clause = " AND ".join(where)

    total_count = db.execute(
        f"SELECT COUNT(*) AS c FROM transactions t WHERE {where_clause}", params
    ).fetchone()["c"]
    total_pages = max(1, (total_count + page_size - 1) // page_size)
    page = min(page, total_pages)
    offset = (page - 1) * page_size

    transactions = db.execute(
        f"""
        SELECT t.*, c.name AS category_name
        FROM transactions t
        JOIN categories c ON c.id = t.category_id
        WHERE {where_clause}
        ORDER BY t.transaction_date DESC, t.id DESC
        LIMIT ? OFFSET ?
        """,
        params + [page_size, offset],
    ).fetchall()

    has_filters = bool(q or filter_type or filter_category_id or date_from or date_to)

    return render_template(
        "expenses.html", categories=categories, transactions=transactions,
        today=datetime.utcnow().strftime("%Y-%m-%d"),
        keyword_map=CATEGORY_KEYWORD_MAP,
        q=q, filter_type=filter_type, filter_category_id=filter_category_id,
        date_from=date_from, date_to=date_to, has_filters=has_filters,
        page=page, total_pages=total_pages, total_count=total_count,
    )


def _build_transaction_filters(user_id):
    """Builds the same WHERE clause the Expenses page uses, from the current
    request's query params — shared so CSV export always matches exactly
    what's shown on screen (same search/type/category/date filters)."""
    q = request.args.get("q", "").strip()
    filter_type = request.args.get("type", "").strip()
    filter_category_id = request.args.get("category_id", "").strip()
    date_from = request.args.get("date_from", "").strip()
    date_to = request.args.get("date_to", "").strip()

    where = ["t.user_id = ?"]
    params = [user_id]
    if q:
        where.append("t.description LIKE ?")
        params.append(f"%{q}%")
    if filter_type in ("income", "expense"):
        where.append("t.type = ?")
        params.append(filter_type)
    if filter_category_id:
        where.append("t.category_id = ?")
        params.append(filter_category_id)
    if date_from:
        where.append("t.transaction_date >= ?")
        params.append(date_from)
    if date_to:
        where.append("t.transaction_date <= ?")
        params.append(date_to)
    return " AND ".join(where), params


@app.route("/expenses/export.csv")
@login_required
def export_transactions_csv():
    """Downloads all transactions matching the current filters as CSV — a
    quick backup/efficiency companion to the existing CSV import, and to
    the PDF/Excel monthly reports (this one isn't limited to a single
    month, and respects search/filter/date-range from the Expenses page)."""
    db = get_db()
    user_id = session["user_id"]
    where_clause, params = _build_transaction_filters(user_id)

    rows = db.execute(
        f"""
        SELECT t.transaction_date, t.description, c.name AS category_name, t.type, t.amount
        FROM transactions t
        JOIN categories c ON c.id = t.category_id
        WHERE {where_clause}
        ORDER BY t.transaction_date DESC, t.id DESC
        """,
        params,
    ).fetchall()

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["date", "description", "category", "type", "amount"])
    for r in rows:
        writer.writerow([r["transaction_date"], r["description"] or "", r["category_name"], r["type"], r["amount"]])

    filename = f"finsight_transactions_{datetime.utcnow().strftime('%Y%m%d')}.csv"
    return Response(
        buf.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@app.route("/expenses/delete/<int:txn_id>", methods=["POST"])
@login_required
def delete_transaction(txn_id):
    db = get_db()
    db.execute(
        "DELETE FROM transactions WHERE id = ? AND user_id = ?",
        (txn_id, session["user_id"]),
    )
    db.commit()
    flash("Transaction deleted.", "success")
    return redirect(url_for("expenses"))


# ----------------------------------------------------------------------
# Routes: Budgets
# ----------------------------------------------------------------------
@app.route("/budgets", methods=["GET", "POST"])
@login_required
def budgets():
    db = get_db()
    user_id = session["user_id"]
    current_month = datetime.utcnow().strftime("%Y-%m")

    if request.method == "POST":
        category_id = request.form.get("category_id")
        amount = request.form.get("amount", "").strip()
        month = request.form.get("month", current_month).strip()

        errors = []
        try:
            amount_val = float(amount)
            if amount_val <= 0:
                errors.append("Budget amount must be greater than zero.")
        except ValueError:
            errors.append("Please enter a valid budget amount.")
            amount_val = None

        if not category_id:
            errors.append("Please select a category.")

        # Ensure the category belongs to this user and is an expense category
        category_row = None
        if category_id and not errors:
            category_row = db.execute(
                "SELECT * FROM categories WHERE id = ? AND user_id = ? AND type = 'expense'",
                (category_id, user_id),
            ).fetchone()
            if not category_row:
                errors.append("Invalid category selected.")

        if errors:
            for e in errors:
                flash(e, "error")
        else:
            db.execute(
                """
                INSERT INTO budgets (user_id, category_id, amount, month, created_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(user_id, category_id, month)
                DO UPDATE SET amount = excluded.amount
                """,
                (user_id, category_id, amount_val, month, datetime.utcnow().isoformat()),
            )
            db.commit()
            flash("Budget saved.", "success")
        return redirect(url_for("budgets"))

    categories = db.execute(
        "SELECT * FROM categories WHERE user_id = ? AND type = 'expense' ORDER BY name",
        (user_id,),
    ).fetchall()

    budget_rows = db.execute(
        """
        SELECT b.*, c.name AS category_name,
               COALESCE((
                   SELECT SUM(t.amount) FROM transactions t
                   WHERE t.user_id = b.user_id AND t.category_id = b.category_id
                     AND t.type = 'expense' AND strftime('%Y-%m', t.transaction_date) = b.month
               ), 0) AS spent
        FROM budgets b
        JOIN categories c ON c.id = b.category_id
        WHERE b.user_id = ? AND b.month = ?
        ORDER BY c.name
        """,
        (user_id, current_month),
    ).fetchall()

    return render_template("budgets.html", categories=categories, budget_rows=budget_rows,
                            current_month=current_month)


# ----------------------------------------------------------------------
# Routes: Investments (Milestone 2)
# ----------------------------------------------------------------------
@app.route("/investments", methods=["GET", "POST"])
@login_required
def investments():
    db = get_db()
    user_id = session["user_id"]

    if request.method == "POST":
        asset_type = request.form.get("asset_type", "")
        asset_name = request.form.get("asset_name", "").strip()
        quantity = request.form.get("quantity", "").strip()
        purchase_price = request.form.get("purchase_price", "").strip()
        current_price = request.form.get("current_price", "").strip()
        purchase_date = request.form.get("purchase_date", "").strip()

        errors = []
        if asset_type not in ASSET_TYPES:
            errors.append("Please select a valid asset type.")
        if not asset_name:
            errors.append("Asset name is required.")
        if not purchase_date:
            errors.append("Purchase date is required.")

        def parse_positive(value, label):
            try:
                v = float(value)
                if v <= 0:
                    errors.append(f"{label} must be greater than zero.")
                return v
            except ValueError:
                errors.append(f"Please enter a valid {label.lower()}.")
                return None

        quantity_val = parse_positive(quantity, "Quantity")
        purchase_price_val = parse_positive(purchase_price, "Purchase price")
        current_price_val = parse_positive(current_price, "Current price")

        if errors:
            for e in errors:
                flash(e, "error")
        else:
            now = datetime.utcnow().isoformat()
            db.execute(
                """
                INSERT INTO investments
                    (user_id, asset_type, asset_name, quantity, purchase_price,
                     current_price, purchase_date, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (user_id, asset_type, asset_name, quantity_val, purchase_price_val,
                 current_price_val, purchase_date, now, now),
            )
            investment_id = db.execute(
                "SELECT last_insert_rowid()"
            ).fetchone()[0]

            db.execute(
                """
                INSERT INTO investment_transactions
                (
                    investment_id,
                    user_id,
                    asset_name,
                    asset_type,
                    transaction_type,
                    quantity,
                    price,
                    profit,
                    transaction_date,
                    created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    investment_id,
                    user_id,
                    asset_name,
                    asset_type,
                    "BUY",
                    quantity_val,
                    purchase_price_val,
                    0,
                    purchase_date,
                    datetime.utcnow().isoformat(timespec="minutes"),
                )
            )

            db.commit()
            flash("Investment added.", "success")
        return redirect(url_for("investments"))

    holdings = db.execute(
        "SELECT * FROM investments WHERE user_id = ? ORDER BY asset_type, asset_name",
        (user_id,),
    ).fetchall()

    transactions = db.execute(
        """
        SELECT *
        FROM investment_transactions
        WHERE investment_id IN (
            SELECT id
            FROM investments
            WHERE user_id = ?
        )
        ORDER BY transaction_date DESC, id DESC
        """,
        (user_id,),
    ).fetchall()

    # Per-holding + portfolio-level calculations
    enriched = []
    total_invested = 0.0
    total_current = 0.0
    allocation = {}  # asset_type -> current value

    for h in holdings:
        invested = h["quantity"] * h["purchase_price"]
        current = h["quantity"] * h["current_price"]
        gain = current - invested
        gain_pct = (gain / invested * 100) if invested > 0 else 0

        total_invested += invested
        total_current += current
        allocation[h["asset_type"]] = allocation.get(h["asset_type"], 0) + current

        enriched.append({
            "row": h,
            "invested": invested,
            "current": current,
            "gain": gain,
            "gain_pct": gain_pct,
        })
    realized_profit = db.execute(
        """
        SELECT COALESCE(SUM(profit), 0) AS total
        FROM investment_transactions
        WHERE transaction_type = 'SELL'
        AND user_id = ?
        """,
        (user_id,),
    ).fetchone()["total"]

    overall_gain = total_current - total_invested
    overall_gain_pct = (overall_gain / total_invested * 100) if total_invested > 0 else 0

    allocation_list = [
        {"asset_type": k, "value": v, "pct": (v / total_current * 100) if total_current > 0 else 0}
        for k, v in sorted(allocation.items(), key=lambda x: -x[1])
    ]

    return render_template(
        "investments.html",
        asset_types=ASSET_TYPES,
        holdings=enriched,
        transactions=transactions,
        total_invested=total_invested,
        total_current=total_current,
        overall_gain=overall_gain,
        realized_profit=realized_profit,
        overall_gain_pct=overall_gain_pct,
        allocation_list=allocation_list,
        today=datetime.utcnow().strftime("%Y-%m-%d"),
    )


@app.route("/investments/delete/<int:investment_id>", methods=["POST"])
@login_required
def delete_investment(investment_id):
    db = get_db()
    db.execute(
        "DELETE FROM investments WHERE id = ? AND user_id = ?",
        (investment_id, session["user_id"]),
    )
    db.commit()
    flash("Investment removed.", "success")
    return redirect(url_for("investments"))


@app.route("/investments/update-price/<int:investment_id>", methods=["POST"])
@login_required
def update_investment_price(investment_id):
    db = get_db()
    new_price = request.form.get("current_price", "").strip()
    try:
        price_val = float(new_price)
        if price_val <= 0:
            raise ValueError
    except ValueError:
        flash("Please enter a valid current price.", "error")
        return redirect(url_for("investments"))

    db.execute(
        "UPDATE investments SET current_price = ?, updated_at = ? WHERE id = ? AND user_id = ?",
        (price_val, datetime.utcnow().isoformat(), investment_id, session["user_id"]),
    )
    db.commit()
    flash("Current price updated.", "success")
    return redirect(url_for("investments"))


@app.route("/investments/lookup-price")
@login_required
def lookup_price():
    """JSON endpoint used by the Add Investment form to auto-fill the price
    field with today's live market price as you type an asset name."""
    asset_type = request.args.get("asset_type", "")
    asset_name = request.args.get("asset_name", "").strip()

    if not asset_name:
        return jsonify({"error": "Enter an asset name first."}), 400
    if asset_type not in LIVE_PRICE_ASSET_TYPES:
        return jsonify({
            "error": "Live lookup isn't available for this asset type — enter the price manually."
        }), 400

    result = lookup_live_price(asset_type, asset_name)
    if result:
        return jsonify(result)
    return jsonify({
        "error": "Couldn't find a live price for that name. For stocks, use the exact "
                 "NSE ticker (e.g. HDFCBANK, TCS, INFY). Otherwise enter the price manually."
    }), 404

@app.route("/investments/<int:investment_id>/sell", methods=["GET", "POST"])
@login_required
def sell_investment(investment_id):
    db = get_db()

    investment = db.execute(
        """
        SELECT *
        FROM investments
        WHERE id = ? AND user_id = ?
        """,
        (investment_id, session["user_id"]),
    ).fetchone()

    if not investment:
        flash("Investment not found.", "error")
        return redirect(url_for("investments"))

    if request.method == "POST":

        quantity = float(request.form["quantity"])
        sell_price = float(request.form["sell_price"])
        sell_date = request.form["sell_date"]

        if quantity <= 0:
            flash("Quantity must be greater than zero.", "error")
            return redirect(request.url)

        if quantity > investment["quantity"]:
            flash("You cannot sell more than you own.", "error")
            return redirect(request.url)

        profit = (sell_price - investment["purchase_price"]) * quantity

        db.execute(
            """
            INSERT INTO investment_transactions
            (
                investment_id,
                user_id,
                asset_name,
                asset_type,
                transaction_type,
                quantity,
                price,
                profit,
                transaction_date,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                investment_id,
                session["user_id"],
                investment["asset_name"],
                investment["asset_type"],
                "SELL",
                quantity,
                sell_price,
                profit,
                sell_date,
                datetime.utcnow().isoformat(timespec="minutes"),
            ),
        )

        remaining = investment["quantity"] - quantity

        if remaining == 0:

            db.execute(
                "DELETE FROM investments WHERE id = ?",
                (investment_id,),
            )

        else:

            db.execute(
                """
                UPDATE investments
                SET quantity = ?
                WHERE id = ?
                """,
                (remaining, investment_id),
            )

        db.commit()

        flash("Investment sold successfully.", "success")

        return redirect(url_for("investments"))

    return render_template(
        "sell_investment.html",
        investment=investment,
        today=datetime.utcnow().strftime("%Y-%m-%d"),
    )

@app.route(
    "/investment-transactions/<int:transaction_id>/delete",
    methods=["POST"],
)
@login_required
def delete_investment_transaction(transaction_id):

    db = get_db()

    db.execute(
        """
        DELETE FROM investment_transactions
        WHERE id = ?
        """,
        (transaction_id,),
    )

    db.commit()

    flash("Transaction deleted successfully.", "success")

    return redirect(url_for("investments"))

@app.route("/investments/refresh-prices", methods=["POST"])
@login_required
def refresh_prices():
    """Re-fetches live prices for every holding that supports it (Stock, ETF,
    Mutual Fund) and updates current_price in one click. Gold/Bond/Other are
    skipped since there's no free live source for them.

    All the network lookups happen in parallel (see refresh_holdings_prices),
    then the results are written to the database sequentially on this
    request's own connection — keeps the slow part fast and the DB writes safe."""
    db = get_db()
    user_id = session["user_id"]
    holdings = db.execute(
        "SELECT * FROM investments WHERE user_id = ?", (user_id,)
    ).fetchall()

    price_results = refresh_holdings_prices(holdings)

    updated, failed, skipped = 0, 0, 0
    now = datetime.utcnow().isoformat()
    today = now[:10]

    for h in holdings:
        if h["asset_type"] not in LIVE_PRICE_ASSET_TYPES:
            skipped += 1
            continue
        result = price_results.get(h["id"])
        if result:
            old_price = h["current_price"]
            new_price = result["price"]
            db.execute(
                "UPDATE investments SET current_price = ?, updated_at = ? WHERE id = ?",
                (new_price, now, h["id"]),
            )
            updated += 1

            if old_price and old_price > 0:
                change_pct = (new_price - old_price) / old_price * 100
                if abs(change_pct) >= PRICE_ALERT_THRESHOLD_PCT:
                    direction = "up" if change_pct > 0 else "down"
                    create_notification(
                        db, user_id, "investment", "Investment Update",
                        f"Your {h['asset_name']} price is {direction} {abs(change_pct):.1f}% "
                        f"since your last refresh.",
                        f"investment:{h['id']}:{today}",
                    )
        else:
            failed += 1

    db.commit()
    msg = f"Prices refreshed: {updated} updated"
    if failed:
        msg += f", {failed} not found"
    if skipped:
        msg += f", {skipped} skipped (manual-only asset types)"
    flash(msg + ".", "success")
    return redirect(url_for("investments"))


# ----------------------------------------------------------------------
# Routes: Financial Goals (Milestone 2)
# ----------------------------------------------------------------------
@app.route("/goals", methods=["GET", "POST"])
@login_required
def goals():
    db = get_db()
    user_id = session["user_id"]

    if request.method == "POST":
        goal_name = request.form.get("goal_name", "").strip()
        goal_type = request.form.get("goal_type", "Other")
        target_amount = request.form.get("target_amount", "").strip()
        target_date = request.form.get("target_date", "").strip()
        monthly_contribution = request.form.get("monthly_contribution", "0").strip()

        errors = []
        if not goal_name:
            errors.append("Goal name is required.")
        if goal_type not in GOAL_TYPES:
            errors.append("Please select a valid goal type.")
        if not target_date:
            errors.append("Target date is required.")
        try:
            target_amount_val = float(target_amount)
            if target_amount_val <= 0:
                errors.append("Target amount must be greater than zero.")
        except ValueError:
            errors.append("Please enter a valid target amount.")
            target_amount_val = None

        try:
            monthly_contribution_val = float(monthly_contribution) if monthly_contribution else 0
            if monthly_contribution_val < 0:
                errors.append("Monthly contribution cannot be negative.")
        except ValueError:
            errors.append("Please enter a valid monthly contribution amount.")
            monthly_contribution_val = 0

        if errors:
            for e in errors:
                flash(e, "error")
        else:
            now = datetime.utcnow().isoformat()
            db.execute(
                """
                INSERT INTO goals
                    (user_id, goal_name, goal_type, target_amount, current_amount,
                     target_date, status, monthly_contribution, last_contribution_month,
                     created_at, updated_at)
                VALUES (?, ?, ?, ?, 0, ?, 'On Track', ?, NULL, ?, ?)
                """,
                (user_id, goal_name, goal_type, target_amount_val, target_date,
                 monthly_contribution_val, now, now),
            )
            db.commit()
            if monthly_contribution_val > 0:
                flash(
                    f"Goal created. {monthly_contribution_val:.2f} will auto-contribute "
                    "from your savings each month.", "success",
                )
            else:
                flash("Goal created.", "success")
        return redirect(url_for("goals"))

    goal_rows = db.execute(
        "SELECT * FROM goals WHERE user_id = ? ORDER BY target_date ASC",
        (user_id,),
    ).fetchall()

    today = datetime.utcnow().date()
    enriched = []
    for g in goal_rows:
        pct = (g["current_amount"] / g["target_amount"] * 100) if g["target_amount"] > 0 else 0
        try:
            target_date = datetime.strptime(g["target_date"], "%Y-%m-%d").date()
            days_left = (target_date - today).days
        except ValueError:
            days_left = None
        enriched.append({"row": g, "pct": min(pct, 100), "days_left": days_left})

    user = current_user()
    return render_template("goals.html", goals=enriched, goal_types=GOAL_TYPES,
                            today=today.strftime("%Y-%m-%d"),
                            monthly_income=user["monthly_income"] if user else 0)


@app.route("/goals/<int:goal_id>/contribute", methods=["POST"])
@login_required
def contribute_to_goal(goal_id):
    db = get_db()
    user_id = session["user_id"]
    amount = request.form.get("amount", "").strip()

    goal = db.execute(
        "SELECT * FROM goals WHERE id = ? AND user_id = ?", (goal_id, user_id)
    ).fetchone()
    if not goal:
        flash("Goal not found.", "error")
        return redirect(url_for("goals"))

    try:
        amount_val = float(amount)
        if amount_val <= 0:
            raise ValueError
    except ValueError:
        flash("Please enter a valid contribution amount.", "error")
        return redirect(url_for("goals"))

    now = datetime.utcnow().isoformat()
    today_str = datetime.utcnow().strftime("%Y-%m-%d")
    new_amount = goal["current_amount"] + amount_val
    status = "Completed" if new_amount >= goal["target_amount"] else "On Track"

    category_row = db.execute(
        "SELECT id FROM categories WHERE user_id = ? AND name = 'Goal Contribution' AND type = 'expense'",
        (user_id,),
    ).fetchone()

    db.execute(
        "INSERT INTO goal_transactions (goal_id, amount, note, created_at) VALUES (?, ?, ?, ?)",
        (goal_id, amount_val, "Manual contribution", now),
    )
    db.execute(
        "UPDATE goals SET current_amount = ?, status = ?, updated_at = ? WHERE id = ?",
        (new_amount, status, now, goal_id),
    )
    # Record the contribution as a real expense so it actually reduces this
    # month's savings on the dashboard, instead of being a disconnected number.
    if category_row:
        db.execute(
            "INSERT INTO transactions "
            "(user_id, category_id, type, amount, description, transaction_date, created_at) "
            "VALUES (?, ?, 'expense', ?, ?, ?, ?)",
            (user_id, category_row["id"], amount_val,
             f"Contribution: {goal['goal_name']}", today_str, now),
        )
    db.commit()
    flash("Contribution added and recorded as an expense." +
          (" Goal completed! 🎉" if status == "Completed" else ""), "success")
    return redirect(url_for("goals"))


@app.route("/goals/delete/<int:goal_id>", methods=["POST"])
@login_required
def delete_goal(goal_id):
    db = get_db()
    db.execute("DELETE FROM goal_transactions WHERE goal_id = ?", (goal_id,))
    db.execute("DELETE FROM goals WHERE id = ? AND user_id = ?", (goal_id, session["user_id"]))
    db.commit()
    flash("Goal deleted.", "success")
    return redirect(url_for("goals"))


# ----------------------------------------------------------------------
# Routes: Faster data entry — CSV import & recurring transactions
# ----------------------------------------------------------------------
@app.route("/expenses/import", methods=["GET", "POST"])
@login_required
def import_transactions():
    db = get_db()
    user_id = session["user_id"]

    categories = db.execute(
        "SELECT * FROM categories WHERE user_id = ? ORDER BY type, name", (user_id,)
    ).fetchall()

    if request.method == "POST":
        file = request.files.get("csv_file")
        if not file or file.filename == "":
            flash("Please choose a CSV file to upload.", "error")
            return redirect(url_for("import_transactions"))

        import csv
        import io

        try:
            stream = io.StringIO(file.stream.read().decode("utf-8-sig"))
            reader = csv.DictReader(stream)
        except Exception:
            flash("Could not read that file. Please upload a valid CSV.", "error")
            return redirect(url_for("import_transactions"))

        category_by_name = {(c["name"].lower(), c["type"]): c["id"] for c in categories}

        required_cols = {"date", "description", "amount", "type"}
        if not reader.fieldnames or not required_cols.issubset(
            {f.strip().lower() for f in reader.fieldnames}
        ):
            flash(
                "CSV must have columns: date, description, amount, type "
                "(type = income or expense).",
                "error",
            )
            return redirect(url_for("import_transactions"))

        inserted, skipped = 0, 0
        now = datetime.utcnow().isoformat()

        for row in reader:
            row = {k.strip().lower(): (v or "").strip() for k, v in row.items()}
            txn_date = row.get("date", "")
            description = row.get("description", "")
            txn_type = row.get("type", "expense").lower()
            try:
                amount_val = float(row.get("amount", ""))
            except ValueError:
                skipped += 1
                continue

            if txn_type not in ("income", "expense") or amount_val <= 0 or not txn_date:
                skipped += 1
                continue

            # Guess category from description keywords
            guessed_name = None
            desc_lower = description.lower()
            for keyword, cat_name in CATEGORY_KEYWORD_MAP.items():
                if keyword in desc_lower:
                    guessed_name = cat_name
                    break
            fallback_name = "Other Income" if txn_type == "income" else "Others"
            category_id = category_by_name.get(
                ((guessed_name or fallback_name).lower(), txn_type),
                category_by_name.get((fallback_name.lower(), txn_type)),
            )
            if not category_id:
                skipped += 1
                continue

            db.execute(
                "INSERT INTO transactions "
                "(user_id, category_id, type, amount, description, transaction_date, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (user_id, category_id, txn_type, amount_val, description, txn_date, now),
            )
            inserted += 1

        db.commit()
        flash(f"Import complete: {inserted} transaction(s) added, {skipped} skipped.", "success")
        return redirect(url_for("expenses"))

    return render_template("import_transactions.html")


@app.route("/recurring", methods=["GET", "POST"])
@login_required
def recurring():
    db = get_db()
    user_id = session["user_id"]

    if request.method == "POST":
        txn_type = request.form.get("type", "expense")
        category_id = request.form.get("category_id")
        amount = request.form.get("amount", "").strip()
        description = request.form.get("description", "").strip()
        day_of_month = request.form.get("day_of_month", "1").strip()

        errors = []
        try:
            amount_val = float(amount)
            if amount_val <= 0:
                errors.append("Amount must be greater than zero.")
        except ValueError:
            errors.append("Please enter a valid amount.")
            amount_val = None
        try:
            day_val = int(day_of_month)
            if not (1 <= day_val <= 28):
                errors.append("Day of month must be between 1 and 28.")
        except ValueError:
            errors.append("Please enter a valid day of month.")
            day_val = 1
        if not category_id:
            errors.append("Please select a category.")

        if errors:
            for e in errors:
                flash(e, "error")
        else:
            db.execute(
                """
                INSERT INTO recurring_transactions
                    (user_id, category_id, type, amount, description, day_of_month,
                     is_active, last_run_month, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 1, NULL, ?)
                """,
                (user_id, category_id, txn_type, amount_val, description, day_val,
                 datetime.utcnow().isoformat()),
            )
            db.commit()
            flash("Recurring transaction saved. It will auto-post each month.", "success")
        return redirect(url_for("recurring"))

    categories = db.execute(
        "SELECT * FROM categories WHERE user_id = ? ORDER BY type, name", (user_id,)
    ).fetchall()
    templates = db.execute(
        """
        SELECT r.*, c.name AS category_name
        FROM recurring_transactions r
        JOIN categories c ON c.id = r.category_id
        WHERE r.user_id = ?
        ORDER BY r.is_active DESC, r.day_of_month
        """,
        (user_id,),
    ).fetchall()

    return render_template("recurring.html", categories=categories, templates=templates)


@app.route("/recurring/toggle/<int:template_id>", methods=["POST"])
@login_required
def toggle_recurring(template_id):
    db = get_db()
    db.execute(
        "UPDATE recurring_transactions SET is_active = 1 - is_active WHERE id = ? AND user_id = ?",
        (template_id, session["user_id"]),
    )
    db.commit()
    return redirect(url_for("recurring"))


@app.route("/recurring/delete/<int:template_id>", methods=["POST"])
@login_required
def delete_recurring(template_id):
    db = get_db()
    db.execute(
        "DELETE FROM recurring_transactions WHERE id = ? AND user_id = ?",
        (template_id, session["user_id"]),
    )
    db.commit()
    flash("Recurring transaction deleted.", "success")
    return redirect(url_for("recurring"))


# ----------------------------------------------------------------------
# Custom category management (add/rename/delete) — categories used to be
# fixed at signup with no way to add your own (e.g. "Pets", "Subscriptions").
# ----------------------------------------------------------------------
@app.route("/categories", methods=["GET", "POST"])
@login_required
def categories():
    db = get_db()
    user_id = session["user_id"]

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        cat_type = request.form.get("type", "").strip()

        errors = []
        if not name:
            errors.append("Please enter a category name.")
        elif len(name) > 50:
            errors.append("Category name is too long (max 50 characters).")
        if cat_type not in ("income", "expense"):
            errors.append("Please choose a valid type.")

        if not errors:
            existing = db.execute(
                "SELECT id FROM categories WHERE user_id = ? AND name = ? AND type = ?",
                (user_id, name, cat_type),
            ).fetchone()
            if existing:
                errors.append(f'A {cat_type} category named "{name}" already exists.')

        if errors:
            for e in errors:
                flash(e, "error")
        else:
            db.execute(
                "INSERT INTO categories (user_id, name, type, created_at) VALUES (?, ?, ?, ?)",
                (user_id, name, cat_type, datetime.utcnow().isoformat()),
            )
            db.commit()
            flash(f'Category "{name}" added.', "success")
        return redirect(url_for("categories"))

    rows = db.execute(
        """
        SELECT c.*,
               (SELECT COUNT(*) FROM transactions t WHERE t.category_id = c.id) AS txn_count,
               (SELECT COUNT(*) FROM budgets b WHERE b.category_id = c.id) AS budget_count,
               (SELECT COUNT(*) FROM recurring_transactions r WHERE r.category_id = c.id) AS recurring_count
        FROM categories c
        WHERE c.user_id = ?
        ORDER BY c.type, c.name
        """,
        (user_id,),
    ).fetchall()
    income_categories = [r for r in rows if r["type"] == "income"]
    expense_categories = [r for r in rows if r["type"] == "expense"]

    return render_template(
        "categories.html",
        income_categories=income_categories,
        expense_categories=expense_categories,
    )


@app.route("/categories/delete/<int:category_id>", methods=["POST"])
@login_required
def delete_category(category_id):
    db = get_db()
    user_id = session["user_id"]
    cat = db.execute(
        "SELECT * FROM categories WHERE id = ? AND user_id = ?", (category_id, user_id)
    ).fetchone()
    if not cat:
        flash("Category not found.", "error")
        return redirect(url_for("categories"))

    in_use = db.execute(
        """
        SELECT
            (SELECT COUNT(*) FROM transactions WHERE category_id = ?) +
            (SELECT COUNT(*) FROM budgets WHERE category_id = ?) +
            (SELECT COUNT(*) FROM recurring_transactions WHERE category_id = ?) AS total
        """,
        (category_id, category_id, category_id),
    ).fetchone()["total"]

    if in_use > 0:
        flash(
            f'"{cat["name"]}" is used by {in_use} existing record(s) and can\'t be deleted. '
            "Reassign or delete those first, or just stop using this category going forward.",
            "error",
        )
    else:
        db.execute("DELETE FROM categories WHERE id = ? AND user_id = ?", (category_id, user_id))
        db.commit()
        flash(f'Category "{cat["name"]}" deleted.', "success")
    return redirect(url_for("categories"))


# ----------------------------------------------------------------------
# Milestone 4: Reporting & Exports
# ----------------------------------------------------------------------
BRAND_COLOR = colors.HexColor("#4f46e5")
BRAND_DARK = colors.HexColor("#312e81")
LIGHT_GREY = colors.HexColor("#f6f7fb")
BORDER_GREY = colors.HexColor("#e8eaf0")


def _fmt_money(value, currency_code):
    symbol = CURRENCY_SYMBOLS.get(currency_code, "")
    try:
        return f"{symbol}{float(value):,.2f}"
    except (TypeError, ValueError):
        return str(value)


# ReportLab's built-in Helvetica font only supports WinAnsi/Latin-1, which
# has no ₹ glyph (it renders as a black box) — use an ASCII-safe prefix for
# PDF exports specifically. The web UI keeps the real ₹ symbol since browsers
# render Unicode fine.
PDF_CURRENCY_SYMBOLS = {"INR": "Rs. ", "USD": "$", "EUR": "EUR ", "GBP": "GBP "}


def _fmt_money_pdf(value, currency_code):
    symbol = PDF_CURRENCY_SYMBOLS.get(currency_code, "")
    try:
        return f"{symbol}{float(value):,.2f}"
    except (TypeError, ValueError):
        return str(value)


def render_report_pdf(data):
    """Builds a polished multi-section PDF financial report and returns raw bytes."""
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=A4,
        topMargin=18 * mm, bottomMargin=16 * mm, leftMargin=16 * mm, rightMargin=16 * mm,
        title=f"FinSight Report {data['month']}",
    )
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle("TitleBrand", parent=styles["Title"], textColor=BRAND_DARK, fontSize=22, spaceAfter=2)
    subtitle_style = ParagraphStyle("Subtitle", parent=styles["Normal"], textColor=colors.HexColor("#6b7280"), fontSize=10)
    section_style = ParagraphStyle("Section", parent=styles["Heading2"], textColor=BRAND_DARK, fontSize=13, spaceBefore=16, spaceAfter=8)
    note_style = ParagraphStyle("Note", parent=styles["Normal"], textColor=colors.HexColor("#9ca3af"), fontSize=8, spaceBefore=10)

    currency = data["user"]["currency"]
    money = lambda v: _fmt_money_pdf(v, currency)
    month_label = datetime.strptime(data["month"], "%Y-%m").strftime("%B %Y")

    story = []
    story.append(Paragraph("FinSight", title_style))
    story.append(Paragraph(f"Financial Report — {month_label}", subtitle_style))
    story.append(Paragraph(
        f"Prepared for {data['user']['name']} · Generated {datetime.utcnow().strftime('%d %b %Y, %H:%M UTC')}",
        subtitle_style,
    ))
    story.append(Spacer(1, 14))

    summary_data = [
        ["Total Income", "Total Expenses", "Savings", "Savings Rate", "Financial Health"],
        [money(data["income"]), money(data["expenses"]), money(data["savings"]),
         f"{data['savings_rate']}%", f"{data['health']['overall']}/100 ({data['health']['rating']})"],
    ]
    t = Table(summary_data, colWidths=[103] * 5)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), BRAND_COLOR),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTSIZE", (0, 0), (-1, 0), 8.5),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 1), (-1, 1), 11),
        ("FONTNAME", (0, 1), (-1, 1), "Helvetica-Bold"),
        ("BACKGROUND", (0, 1), (-1, 1), LIGHT_GREY),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
        ("GRID", (0, 0), (-1, -1), 0.5, BORDER_GREY),
    ]))
    story.append(t)

    def section_table(headers, rows, col_widths, empty_msg):
        if not rows:
            story.append(Paragraph(empty_msg, styles["Normal"]))
            return
        table_data = [headers] + rows
        tbl = Table(table_data, colWidths=col_widths, repeatRows=1)
        tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef2ff")),
            ("TEXTCOLOR", (0, 0), (-1, 0), BRAND_DARK),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 9),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT_GREY]),
            ("GRID", (0, 0), (-1, -1), 0.4, BORDER_GREY),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ]))
        story.append(tbl)

    story.append(Paragraph("Spending by Category", section_style))
    cat_rows = [[r["category_name"], money(r["total"])] for r in data["category_breakdown"]]
    section_table(["Category", "Amount"], cat_rows, [340, 120], "No expenses recorded this month.")

    story.append(Paragraph("Budget Utilization", section_style))
    budget_rows = []
    for b in data["budget_rows"]:
        pct = (b["spent"] / b["amount"] * 100) if b["amount"] > 0 else 0
        budget_rows.append([b["category_name"], money(b["amount"]), money(b["spent"]), f"{pct:.0f}%"])
    section_table(["Category", "Budget", "Spent", "Utilization"], budget_rows,
                   [180, 100, 100, 80], "No budgets set for this month.")

    story.append(Paragraph("Investment Portfolio", section_style))
    inv_summary = [[
        "Total Invested", "Current Value", "Overall Returns"], [
        money(data["total_invested"]), money(data["total_current"]),
        f"{money(data['overall_gain'])} ({data['overall_gain_pct']}%)",
    ]]
    it = Table(inv_summary, colWidths=[171, 171, 171])
    it.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef2ff")),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTNAME", (0, 1), (-1, 1), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("GRID", (0, 0), (-1, -1), 0.4, BORDER_GREY),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    story.append(it)
    story.append(Spacer(1, 8))
    holding_rows = [
        [h["row"]["asset_name"], h["row"]["asset_type"], money(h["invested"]),
         money(h["current"]), f"{h['gain_pct']:.1f}%"]
        for h in sorted(data["holdings"], key=lambda x: -x["current"])
    ]
    section_table(["Asset", "Type", "Invested", "Current Value", "Return"], holding_rows,
                   [140, 90, 100, 100, 65], "No investments added yet.")

    story.append(Paragraph("Financial Goals", section_style))
    goal_rows = [
        [g["row"]["goal_name"], g["row"]["goal_type"],
         f"{money(g['row']['current_amount'])} / {money(g['row']['target_amount'])}",
         f"{g['pct']:.0f}%", g["row"]["status"]]
        for g in data["goal_rows"]
    ]
    section_table(["Goal", "Type", "Progress", "%", "Status"], goal_rows,
                   [130, 90, 155, 50, 70], "No goals created yet.")

    story.append(PageBreak())
    story.append(Paragraph(f"All Transactions — {month_label}", section_style))
    txn_rows = [
        [t["transaction_date"], (t["description"] or "—")[:32], t["category_name"],
         t["type"].capitalize(), money(t["amount"])]
        for t in data["transactions"]
    ]
    section_table(["Date", "Description", "Category", "Type", "Amount"], txn_rows,
                   [65, 155, 100, 65, 90], "No transactions recorded this month.")

    story.append(Paragraph(
        "This report is generated automatically from your FinSight data and is a directional "
        "guide only — not financial advice.",
        note_style,
    ))

    doc.build(story)
    return buf.getvalue()


def render_report_excel(data):
    """Builds a multi-sheet Excel workbook and returns raw bytes."""
    currency = data["user"]["currency"]
    symbol = CURRENCY_SYMBOLS.get(currency, "")
    month_label = datetime.strptime(data["month"], "%Y-%m").strftime("%B %Y")

    header_fill = PatternFill("solid", fgColor="4F46E5")
    header_font = Font(color="FFFFFF", bold=True, size=11)
    title_font = Font(bold=True, size=15, color="312E81")
    sub_font = Font(size=10, color="6B7280")

    def style_header(ws, row, ncols):
        for col in range(1, ncols + 1):
            c = ws.cell(row=row, column=col)
            c.fill = header_fill
            c.font = header_font
            c.alignment = Alignment(horizontal="center", vertical="center")

    def autosize(ws, widths):
        for i, w in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(i)].width = w

    wb = Workbook()

    ws = wb.active
    ws.title = "Overview"
    ws["A1"] = "💰 FinSight — Financial Report"
    ws["A1"].font = title_font
    ws["A2"] = f"{month_label} · Prepared for {data['user']['name']}"
    ws["A2"].font = sub_font
    ws["A3"] = f"Generated {datetime.utcnow().strftime('%d %b %Y, %H:%M UTC')}"
    ws["A3"].font = sub_font

    money_fmt = f'"{symbol}"#,##0.00'
    summary = [
        ("Total Income", data["income"]), ("Total Expenses", data["expenses"]),
        ("Savings", data["savings"]), ("Net Worth", data["net_worth"]),
    ]
    r = 5
    ws.cell(row=r, column=1, value="Metric").font = header_font
    ws.cell(row=r, column=2, value="Value").font = header_font
    ws.cell(row=r, column=1).fill = header_fill
    ws.cell(row=r, column=2).fill = header_fill
    for label, val in summary:
        r += 1
        ws.cell(row=r, column=1, value=label)
        c = ws.cell(row=r, column=2, value=val)
        c.number_format = money_fmt
    r += 1
    ws.cell(row=r, column=1, value="Savings Rate")
    ws.cell(row=r, column=2, value=f"{data['savings_rate']}%")
    r += 1
    ws.cell(row=r, column=1, value="Financial Health Score")
    ws.cell(row=r, column=2, value=f"{data['health']['overall']}/100 ({data['health']['rating']})")
    autosize(ws, [28, 22])

    ws2 = wb.create_sheet("Transactions")
    headers = ["Date", "Description", "Category", "Type", "Amount"]
    ws2.append(headers)
    style_header(ws2, 1, len(headers))
    for t in data["transactions"]:
        ws2.append([t["transaction_date"], t["description"] or "—", t["category_name"],
                    t["type"].capitalize(), t["amount"]])
        ws2.cell(row=ws2.max_row, column=5).number_format = money_fmt
    autosize(ws2, [13, 34, 20, 12, 14])

    ws3 = wb.create_sheet("Budgets")
    headers = ["Category", "Budget", "Spent", "Utilization %"]
    ws3.append(headers)
    style_header(ws3, 1, len(headers))
    for b in data["budget_rows"]:
        pct = round((b["spent"] / b["amount"] * 100), 1) if b["amount"] > 0 else 0
        ws3.append([b["category_name"], b["amount"], b["spent"], pct])
        ws3.cell(row=ws3.max_row, column=2).number_format = money_fmt
        ws3.cell(row=ws3.max_row, column=3).number_format = money_fmt
    autosize(ws3, [24, 16, 16, 16])

    ws4 = wb.create_sheet("Investments")
    headers = ["Asset", "Type", "Quantity", "Invested", "Current Value", "Return %"]
    ws4.append(headers)
    style_header(ws4, 1, len(headers))
    for h in data["holdings"]:
        ws4.append([h["row"]["asset_name"], h["row"]["asset_type"], h["row"]["quantity"],
                    h["invested"], h["current"], round(h["gain_pct"], 2)])
        ws4.cell(row=ws4.max_row, column=4).number_format = money_fmt
        ws4.cell(row=ws4.max_row, column=5).number_format = money_fmt
    autosize(ws4, [22, 14, 12, 16, 16, 12])

    ws5 = wb.create_sheet("Goals")
    headers = ["Goal", "Type", "Current", "Target", "Progress %", "Target Date", "Status"]
    ws5.append(headers)
    style_header(ws5, 1, len(headers))
    for g in data["goal_rows"]:
        ws5.append([g["row"]["goal_name"], g["row"]["goal_type"], g["row"]["current_amount"],
                    g["row"]["target_amount"], round(g["pct"], 1), g["row"]["target_date"], g["row"]["status"]])
        ws5.cell(row=ws5.max_row, column=3).number_format = money_fmt
        ws5.cell(row=ws5.max_row, column=4).number_format = money_fmt
    autosize(ws5, [24, 16, 14, 14, 12, 14, 16])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def build_report_data(db, user_id, month):
    """Gathers everything needed for the Reports page and both PDF/Excel
    exports in one place, so the on-screen report and the downloaded files
    can never drift out of sync with each other."""
    user = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()

    totals = db.execute(
        """
        SELECT
            COALESCE(SUM(CASE WHEN type = 'income' THEN amount ELSE 0 END), 0) AS income,
            COALESCE(SUM(CASE WHEN type = 'expense' THEN amount ELSE 0 END), 0) AS expenses
        FROM transactions WHERE user_id = ? AND strftime('%Y-%m', transaction_date) = ?
        """,
        (user_id, month),
    ).fetchone()
    income, expenses = totals["income"], totals["expenses"]
    savings = income - expenses
    savings_rate = round((savings / income) * 100, 1) if income > 0 else 0

    category_breakdown = db.execute(
        """
        SELECT c.name AS category_name, SUM(t.amount) AS total
        FROM transactions t JOIN categories c ON c.id = t.category_id
        WHERE t.user_id = ? AND t.type = 'expense' AND strftime('%Y-%m', t.transaction_date) = ?
        GROUP BY c.name ORDER BY total DESC
        """,
        (user_id, month),
    ).fetchall()

    budget_rows = db.execute(
        """
        SELECT c.name AS category_name, b.amount,
               COALESCE((
                   SELECT SUM(t.amount) FROM transactions t
                   WHERE t.user_id = b.user_id AND t.category_id = b.category_id
                     AND t.type = 'expense' AND strftime('%Y-%m', t.transaction_date) = b.month
               ), 0) AS spent
        FROM budgets b JOIN categories c ON c.id = b.category_id
        WHERE b.user_id = ? AND b.month = ? ORDER BY c.name
        """,
        (user_id, month),
    ).fetchall()

    transactions = db.execute(
        """
        SELECT t.*, c.name AS category_name
        FROM transactions t JOIN categories c ON c.id = t.category_id
        WHERE t.user_id = ? AND strftime('%Y-%m', t.transaction_date) = ?
        ORDER BY t.transaction_date DESC, t.id DESC
        """,
        (user_id, month),
    ).fetchall()

    investment_rows = db.execute("SELECT * FROM investments WHERE user_id = ?", (user_id,)).fetchall()
    holdings = []
    total_invested = total_current = 0
    for r in investment_rows:
        invested = r["quantity"] * r["purchase_price"]
        current = r["quantity"] * r["current_price"]
        total_invested += invested
        total_current += current
        gain_pct = ((current - invested) / invested * 100) if invested > 0 else 0
        holdings.append({"row": r, "invested": invested, "current": current, "gain_pct": gain_pct})
    overall_gain = total_current - total_invested
    overall_gain_pct = round((overall_gain / total_invested) * 100, 2) if total_invested > 0 else 0

    goals = db.execute(
        "SELECT * FROM goals WHERE user_id = ? ORDER BY target_date ASC", (user_id,)
    ).fetchall()
    goal_rows = [
        {"row": g, "pct": min((g["current_amount"] / g["target_amount"] * 100) if g["target_amount"] > 0 else 0, 100)}
        for g in goals
    ]

    health = compute_health_score(db, user_id, month)
    net_worth = total_current + savings

    return {
        "user": user, "month": month,
        "income": income, "expenses": expenses, "savings": savings, "savings_rate": savings_rate,
        "category_breakdown": category_breakdown, "budget_rows": budget_rows,
        "transactions": transactions, "holdings": holdings,
        "total_invested": total_invested, "total_current": total_current,
        "overall_gain": overall_gain, "overall_gain_pct": overall_gain_pct,
        "goal_rows": goal_rows, "health": health, "net_worth": net_worth,
    }


def available_report_months(db, user_id):
    """Distinct months that have at least one transaction, most recent first —
    used to populate the report period dropdown."""
    rows = db.execute(
        """
        SELECT DISTINCT strftime('%Y-%m', transaction_date) AS month
        FROM transactions WHERE user_id = ? ORDER BY month DESC
        """,
        (user_id,),
    ).fetchall()
    months = [r["month"] for r in rows]
    current = datetime.utcnow().strftime("%Y-%m")
    if current not in months:
        months.insert(0, current)
    return months


@app.route("/reports")
@login_required
def reports():
    db = get_db()
    user_id = session["user_id"]
    month = request.args.get("month") or datetime.utcnow().strftime("%Y-%m")
    data = build_report_data(db, user_id, month)
    months = available_report_months(db, user_id)
    return render_template("reports.html", months=months, selected_month=month, **data)


@app.route("/reports/export/pdf")
@login_required
def export_report_pdf():
    db = get_db()
    user_id = session["user_id"]
    month = request.args.get("month") or datetime.utcnow().strftime("%Y-%m")
    data = build_report_data(db, user_id, month)
    pdf_bytes = render_report_pdf(data)
    filename = f"FinSight_Report_{month}.pdf"
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@app.route("/reports/export/excel")
@login_required
def export_report_excel():
    db = get_db()
    user_id = session["user_id"]
    month = request.args.get("month") or datetime.utcnow().strftime("%Y-%m")
    data = build_report_data(db, user_id, month)
    xlsx_bytes = render_report_excel(data)
    filename = f"FinSight_Report_{month}.xlsx"
    return Response(
        xlsx_bytes,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


# ----------------------------------------------------------------------
# Routes: Dashboard
# ----------------------------------------------------------------------
@app.route("/dashboard")
@login_required
def dashboard():
    db = get_db()
    user_id = session["user_id"]

    # User selected currency (INR, USD, EUR, GBP)
    currency = session.get("currency", "INR")
    
    real_current_month = datetime.utcnow().strftime("%Y-%m")

    # Auto-post any due recurring transactions for this month
    run_due_recurring_transactions(db, user_id)
    # Auto-post any due goal contributions for this month (linked to real transactions)
    run_due_goal_contributions(db, user_id)
    # Milestone 3: refresh budget/goal/summary alerts for the notification bell
    generate_system_alerts(db, user_id)

    # Which month's numbers to display — defaults to the real current month,
    # but the dashboard lets you look back at any month you have data for.
    current_month = request.args.get("month") or real_current_month
    period = request.args.get("period", "this_month")

    if period == "this_month":
        current_month = real_current_month

    elif period == "last_month":
        current_month = (
            datetime.strptime(real_current_month, "%Y-%m").replace(day=1)
            - timedelta(days=1)
        ).strftime("%Y-%m")

    elif period == "3_months":
        current_month = real_current_month

    elif period == "6_months":
        current_month = real_current_month

    else:
        current_month = real_current_month
    is_current_month = current_month == real_current_month

    totals = db.execute(
        """
        SELECT
            COALESCE(SUM(CASE WHEN type = 'income' THEN amount ELSE 0 END), 0) AS total_income,
            COALESCE(SUM(CASE WHEN type = 'expense' THEN amount ELSE 0 END), 0) AS total_expenses
        FROM transactions
        WHERE user_id = ? AND strftime('%Y-%m', transaction_date) = ?
        """,
        (user_id, current_month),
    ).fetchone()

    total_income = totals["total_income"]
    total_expenses = totals["total_expenses"]
    savings = total_income - total_expenses

    budget_total = db.execute(
        "SELECT COALESCE(SUM(amount), 0) AS total FROM budgets WHERE user_id = ? AND month = ?",
        (user_id, current_month),
    ).fetchone()["total"]

    budget_utilization = round((total_expenses / budget_total) * 100, 1) if budget_total > 0 else 0

    category_breakdown = db.execute(
        """
        SELECT c.name AS category_name, SUM(t.amount) AS total
        FROM transactions t
        JOIN categories c ON c.id = t.category_id
        WHERE t.user_id = ? AND t.type = 'expense' AND strftime('%Y-%m', t.transaction_date) = ?
        GROUP BY c.name
        ORDER BY total DESC
        """,
        (user_id, current_month),
    ).fetchall()

    category_breakdown = [
        {
            **dict(row),
            "total": convert_currency(row["total"], "INR", currency)
        }
        for row in category_breakdown
    ]

    recent_transactions = db.execute(
        """
        SELECT t.*, c.name AS category_name
        FROM transactions t
        JOIN categories c ON c.id = t.category_id
        WHERE t.user_id = ?
        ORDER BY t.transaction_date DESC, t.id DESC
        LIMIT 5
        """,
        (user_id,),
    ).fetchall()

    # Month-over-month comparison — income, expenses, and savings all get a
    # trend arrow on the dashboard, not just expenses.
    viewed_month_date = datetime.strptime(current_month, "%Y-%m")
    prev_month_date = (viewed_month_date.replace(day=1) - timedelta(days=1))
    prev_month = prev_month_date.strftime("%Y-%m")
    prev_totals = db.execute(
        """
        SELECT
            COALESCE(SUM(CASE WHEN type = 'income' THEN amount ELSE 0 END), 0) AS income,
            COALESCE(SUM(CASE WHEN type = 'expense' THEN amount ELSE 0 END), 0) AS expenses
        FROM transactions WHERE user_id = ? AND strftime('%Y-%m', transaction_date) = ?
        """,
        (user_id, prev_month),
    ).fetchone()
    prev_expenses = prev_totals["expenses"]
    prev_income = prev_totals["income"]
    prev_savings = prev_income - prev_expenses

    def pct_change(current, previous):
        if previous > 0:
            return round(((current - previous) / previous) * 100, 1)
        return None  # no prior data to compare against

    expense_change_pct = pct_change(total_expenses, prev_expenses)
    income_change_pct = pct_change(total_income, prev_income)
    savings_change_pct = pct_change(savings, prev_savings) if prev_savings > 0 else None

    # Last 6 months of income vs expenses, for the trend chart
    if period == "this_month":
        trend = get_weekly_trend(db, user_id, current_month)

    elif period == "last_month":
        trend = get_weekly_trend(db, user_id, current_month)

    elif period == "3_months":
        trend = get_monthly_trend(db, user_id, months=3)

    elif period == "6_months":
        trend = get_monthly_trend(db, user_id, months=6)

    else:
        trend = get_monthly_trend(db, user_id, months=6)
    trend_labels = trend["labels"]
    trend_income = trend["income"]
    trend_expenses = trend["expenses"]

    currency = session.get("currency", "INR")

    trend_income = [
        convert_currency(v, "INR", currency) for v in trend_income
    ]

    trend_expenses = [
        convert_currency(v, "INR", currency) for v in trend_expenses
    ]

    # Months with data, for the dashboard's month picker (always includes
    # the real current month even if it has no transactions yet).
    month_rows = db.execute(
        """
        SELECT DISTINCT strftime('%Y-%m', transaction_date) AS month
        FROM transactions WHERE user_id = ? ORDER BY month DESC
        """,
        (user_id,),
    ).fetchall()
    available_months = [r["month"] for r in month_rows]
    if real_current_month not in available_months:
        available_months.insert(0, real_current_month)

    # Time-of-day greeting for the dashboard header
    hour = datetime.utcnow().hour
    if hour < 12:
        greeting = "Good morning"
    elif hour < 17:
        greeting = "Good afternoon"
    else:
        greeting = "Good evening"

    # ---- Milestone 2: investment + goal summaries for the dashboard ----
    investment_totals = db.execute(
        """
        SELECT
            COALESCE(SUM(quantity * purchase_price), 0) AS invested,
            COALESCE(SUM(quantity * current_price), 0) AS current_value
        FROM investments WHERE user_id = ?
        """,
        (user_id,),
    ).fetchone()
    total_invested = investment_totals["invested"]
    total_investment_value = investment_totals["current_value"]
    investment_returns = total_investment_value - total_invested
    investment_returns_pct = (
        round((investment_returns / total_invested) * 100, 2) if total_invested > 0 else 0
    )

    # Asset allocation (by current value) for the dashboard donut chart
    investment_rows = db.execute(
        "SELECT * FROM investments WHERE user_id = ?", (user_id,)
    ).fetchall()
    allocation = {}
    for h in investment_rows:
        current_val = h["quantity"] * h["current_price"]
        allocation[h["asset_type"]] = allocation.get(h["asset_type"], 0) + current_val
    asset_allocation = [
        {"asset_type": k, "value": v, "pct": (v / total_investment_value * 100) if total_investment_value > 0 else 0}
        for k, v in sorted(allocation.items(), key=lambda x: -x[1])
    ]

    # Top 5 holdings by current value, with per-holding returns
    top_holdings = []
    for h in sorted(investment_rows, key=lambda r: r["quantity"] * r["current_price"], reverse=True)[:5]:
        invested = h["quantity"] * h["purchase_price"]
        current_val = h["quantity"] * h["current_price"]
        gain_pct = ((current_val - invested) / invested * 100) if invested > 0 else 0
        top_holdings.append({"row": h, "current_value": current_val, "gain_pct": gain_pct})

    active_goals = db.execute(
        "SELECT * FROM goals WHERE user_id = ? AND status != 'Completed' "
        "ORDER BY target_date ASC LIMIT 4",
        (user_id,),
    ).fetchall()
    goal_summaries = [
        {"row": g, "pct": min((g["current_amount"] / g["target_amount"] * 100) if g["target_amount"] > 0 else 0, 100)}
        for g in active_goals
    ]
    active_goal_count = db.execute(
        "SELECT COUNT(*) AS c FROM goals WHERE user_id = ? AND status != 'Completed'",
        (user_id,),
    ).fetchone()["c"]

    return render_template(
        "dashboard.html",
        total_income=total_income,
        total_expenses=total_expenses,
        savings=savings,
        budget_utilization=budget_utilization,
        category_breakdown=category_breakdown,
        recent_transactions=recent_transactions,
        current_month=current_month,
        is_current_month=is_current_month,
        available_months=available_months,
        greeting=greeting,
        expense_change_pct=expense_change_pct,
        income_change_pct=income_change_pct,
        savings_change_pct=savings_change_pct,
        trend_labels=trend_labels,
        trend_income=trend_income,
        trend_expenses=trend_expenses,
        total_invested=total_invested,
        total_investment_value=total_investment_value,
        investment_returns=investment_returns,
        investment_returns_pct=investment_returns_pct,
        asset_allocation=asset_allocation,
        top_holdings=top_holdings,
        goal_summaries=goal_summaries,
        active_goal_count=active_goal_count,
        period=period,
    )


# ----------------------------------------------------------------------
# Routes: Analytics & Intelligence (Milestone 3)
# ----------------------------------------------------------------------
@app.route("/analytics")
@login_required
def analytics():
    db = get_db()
    user_id = session["user_id"]
    currency = session.get("currency", "INR")
    real_current_month = datetime.utcnow().strftime("%Y-%m")
    current_month = request.args.get("month") or real_current_month

    selected_year = request.args.get(
        "year",
        datetime.utcnow().strftime("%Y")
    )

    generate_system_alerts(db, user_id)

    health = compute_health_score(db, user_id, current_month)

    health["income"] = convert_currency(health["income"], "INR", currency)
    health["expenses"] = convert_currency(health["expenses"], "INR", currency)
    health["savings"] = convert_currency(health["savings"], "INR", currency)
    recommendations = compute_budget_recommendations(db, user_id, current_month)

    for r in recommendations:
        if "potential_savings" in r:
            r["potential_savings"] = convert_currency(
                r["potential_savings"], "INR", currency
            )
    
    spending_breakdown = compute_spending_insights(db, user_id, current_month)
    trend = get_yearly_trend(
        db,
        user_id,
        selected_year
    )

    trend["income"] = [
        convert_currency(v, "INR", currency)
        for v in trend["income"]
    ]

    trend["expenses"] = [
        convert_currency(v, "INR", currency)
        for v in trend["expenses"]
    ]

    trend["savings"] = [
        convert_currency(v, "INR", currency)
        for v in trend["savings"]
    ]

    selected_date = datetime.strptime(current_month, "%Y-%m")
    days_in_month = calendar.monthrange(selected_date.year, selected_date.month)[1]
    now = datetime.utcnow()
    days_elapsed = now.day if current_month == real_current_month else days_in_month
    daily_avg_expense = (health["expenses"] / days_elapsed) if days_elapsed else 0
    projected_expenses = daily_avg_expense * days_in_month
    projected_balance = health["income"] - projected_expenses

    prev_month_date = selected_date.replace(day=1) - timedelta(days=1)
    prev_month = prev_month_date.strftime("%Y-%m")
    prev_expenses = db.execute(
        "SELECT COALESCE(SUM(amount), 0) AS s FROM transactions "
        "WHERE user_id = ? AND type = 'expense' AND strftime('%Y-%m', transaction_date) = ?",
        (user_id, prev_month),
    ).fetchone()["s"]
    expense_change_pct = (
        round(((health["expenses"] - prev_expenses) / prev_expenses) * 100, 1)
        if prev_expenses > 0 else None
    )

    recent_notifications = db.execute(
        "SELECT * FROM notifications WHERE user_id = ? ORDER BY created_at DESC LIMIT 6",
        (user_id,),
    ).fetchall()

    active_goal_count = db.execute(
        "SELECT COUNT(*) AS c FROM goals WHERE user_id = ? AND status != 'Completed'",
        (user_id,),
    ).fetchone()["c"]

    available_years = [
        row["year"]
        for row in db.execute(
            """
            SELECT DISTINCT strftime('%Y', transaction_date) AS year
            FROM transactions
            WHERE user_id = ?
            ORDER BY year DESC
            """,
            (user_id,),
        ).fetchall()
    ]

    if selected_year not in available_years:
        available_years.insert(0, selected_year)

    return render_template(
        "analytics.html",
        health=health,
        recommendations=recommendations,
        spending_breakdown=spending_breakdown,
        trend_labels=trend["labels"],
        trend_income=trend["income"],
        trend_expenses=trend["expenses"],
        trend_savings=trend["savings"],
        selected_year=selected_year,
        available_years=available_years,
        projected_balance=projected_balance,
        expense_change_pct=expense_change_pct,
        recent_notifications=recent_notifications,
        active_goal_count=active_goal_count,
    )


# ----------------------------------------------------------------------
# Routes: Alerts & Notifications (Milestone 3)
# ----------------------------------------------------------------------
@app.route("/alerts")
@login_required
def alerts():
    db = get_db()
    user_id = session["user_id"]
    generate_system_alerts(db, user_id)
    notifications = db.execute(
        "SELECT * FROM notifications WHERE user_id = ? ORDER BY created_at DESC LIMIT 100",
        (user_id,),
    ).fetchall()
    return render_template("alerts.html", notifications=notifications)


@app.route("/alerts/read/<int:notification_id>", methods=["POST"])
@login_required
def mark_alert_read(notification_id):
    db = get_db()
    db.execute(
        "UPDATE notifications SET is_read = 1 WHERE id = ? AND user_id = ?",
        (notification_id, session["user_id"]),
    )
    db.commit()
    return redirect(url_for("alerts"))


@app.route("/alerts/read-all", methods=["POST"])
@login_required
def mark_all_alerts_read():
    db = get_db()
    db.execute(
        "UPDATE notifications SET is_read = 1 WHERE user_id = ?", (session["user_id"],)
    )
    db.commit()
    flash("All notifications marked as read.", "success")
    return redirect(url_for("alerts"))


# ----------------------------------------------------------------------
# Routes: Admin (role-based access control)
# ----------------------------------------------------------------------
@app.route("/admin")
@role_required("admin")
def admin_users():
    db = get_db()
    users = db.execute(
        """
        SELECT u.*,
               (SELECT COUNT(*) FROM transactions t WHERE t.user_id = u.id) AS transaction_count,
               (SELECT COALESCE(SUM(amount), 0) FROM transactions t
                WHERE t.user_id = u.id AND t.type = 'expense') AS total_expenses,
               (SELECT COALESCE(SUM(amount), 0) FROM transactions t
                WHERE t.user_id = u.id AND t.type = 'income') AS total_income
        FROM users u
        ORDER BY u.created_at DESC
        """
    ).fetchall()
    return render_template("admin_users.html", users=users)


# Runs on import (not just "python app.py") so DB setup also happens when
# served by a production WSGI server like gunicorn, which imports this
# module and calls `app` directly without ever executing __main__.
init_db()
migrate_db()

if __name__ == "__main__":
    # debug=True is fine here — this branch only runs under the local dev
    # server (`python app.py`). gunicorn imports the module and calls `app`
    # directly, so it never executes this block or gets the debugger.
    # threaded=True lets the dev server handle more than one request at a
    # time (e.g. a background fetch while a page is still loading) instead
    # of serializing everything behind a single request.
    app.run(debug=True, threaded=True)