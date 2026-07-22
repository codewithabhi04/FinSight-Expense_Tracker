import sqlite3
import os


DB_PATH = "data/investments.db"


def get_connection():

    os.makedirs("data", exist_ok=True)

    return sqlite3.connect(DB_PATH, check_same_thread=False)


def create_investment_tables():

    conn = get_connection()
    cur = conn.cursor()

    cur.execute("""
    CREATE TABLE IF NOT EXISTS investments (

        id INTEGER PRIMARY KEY AUTOINCREMENT,

        email TEXT NOT NULL,

        asset_type TEXT NOT NULL,
        asset_name TEXT NOT NULL,

        quantity REAL NOT NULL,

        purchase_price REAL NOT NULL,
        current_price REAL NOT NULL,

        purchase_date TEXT NOT NULL,

        notes TEXT,

        created_at TEXT DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT DEFAULT CURRENT_TIMESTAMP
    )
    """)

    # One snapshot per user per day -> used for the performance trend chart
    cur.execute("""
    CREATE TABLE IF NOT EXISTS portfolio_history (

        id INTEGER PRIMARY KEY AUTOINCREMENT,

        email TEXT NOT NULL,
        date TEXT NOT NULL,

        total_invested REAL,
        total_value REAL,

        UNIQUE(email, date)
    )
    """)

    conn.commit()
    conn.close()