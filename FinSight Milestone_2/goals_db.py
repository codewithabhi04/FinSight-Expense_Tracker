import sqlite3
import os


DB_PATH = "data/goals.db"


def get_connection():

    os.makedirs("data", exist_ok=True)

    return sqlite3.connect(DB_PATH, check_same_thread=False)


def create_goal_tables():

    conn = get_connection()
    cur = conn.cursor()

    cur.execute("""
    CREATE TABLE IF NOT EXISTS goals (

        id INTEGER PRIMARY KEY AUTOINCREMENT,

        email TEXT NOT NULL,

        goal_name TEXT NOT NULL,
        goal_type TEXT NOT NULL,

        target_amount REAL NOT NULL,
        current_amount REAL DEFAULT 0,

        target_date TEXT NOT NULL,

        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS goal_transactions (

        id INTEGER PRIMARY KEY AUTOINCREMENT,

        goal_id INTEGER NOT NULL,
        email TEXT NOT NULL,

        amount REAL NOT NULL,
        date TEXT NOT NULL,

        notes TEXT,

        FOREIGN KEY (goal_id) REFERENCES goals (id)
    )
    """)

    conn.commit()
    conn.close()