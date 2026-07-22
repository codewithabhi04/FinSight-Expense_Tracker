import pandas as pd
from datetime import date

from goals_db import get_connection


GOAL_TYPES = ["Short-Term", "Long-Term"]


# --------------------------------
# ADD GOAL
# --------------------------------

def add_goal(data):

    conn = get_connection()
    cur = conn.cursor()

    cur.execute("""
        INSERT INTO goals (
            email, goal_name, goal_type,
            target_amount, current_amount, target_date
        )
        VALUES (?,?,?,?,?,?)
    """, (
        data["email"],
        data["goal_name"],
        data["goal_type"],

        float(data["target_amount"]),
        float(data.get("current_amount", 0)),

        data["target_date"]
    ))

    conn.commit()
    conn.close()


# --------------------------------
# GET USER GOALS (WITH DERIVED METRICS)
# --------------------------------

def get_user_goals(email):

    conn = get_connection()

    df = pd.read_sql_query("""
        SELECT * FROM goals
        WHERE email=?
        ORDER BY target_date ASC
    """, conn, params=(email,))

    conn.close()

    if not df.empty:

        df["target_date"] = pd.to_datetime(df["target_date"])

        today = pd.Timestamp(date.today())

        df["days_left"] = (df["target_date"] - today).dt.days

        df["progress_pct"] = (
            df["current_amount"] / df["target_amount"] * 100
        ).clip(upper=100).round(1)

        df["remaining_amount"] = (
            df["target_amount"] - df["current_amount"]
        ).clip(lower=0)

        months_left = (df["days_left"] / 30).clip(lower=1)

        df["required_monthly_saving"] = (
            df["remaining_amount"] / months_left
        ).round(2)

        df["status"] = df.apply(_compute_status, axis=1)

    return df


def _compute_status(row):

    if row["progress_pct"] >= 100:
        return "Achieved"

    if row["days_left"] < 0:
        return "Overdue"

    if row["days_left"] < 30 and row["progress_pct"] < 90:
        return "At Risk"

    return "On Track"


# --------------------------------
# ADD CONTRIBUTION
# --------------------------------

def add_contribution(goal_id, email, amount, notes=""):

    conn = get_connection()
    cur = conn.cursor()

    cur.execute("""
        INSERT INTO goal_transactions (goal_id, email, amount, date, notes)
        VALUES (?,?,?,?,?)
    """, (goal_id, email, float(amount), str(date.today()), notes))

    cur.execute("""
        UPDATE goals
        SET current_amount = current_amount + ?
        WHERE id=? AND email=?
    """, (float(amount), goal_id, email))

    conn.commit()
    conn.close()


# --------------------------------
# DELETE GOAL
# --------------------------------

def delete_goal(goal_id, email):

    conn = get_connection()
    cur = conn.cursor()

    cur.execute("""
        DELETE FROM goal_transactions
        WHERE goal_id=? AND email=?
    """, (goal_id, email))

    cur.execute("""
        DELETE FROM goals
        WHERE id=? AND email=?
    """, (goal_id, email))

    conn.commit()

    rows = cur.rowcount

    conn.close()

    return rows > 0


# --------------------------------
# GOAL CONTRIBUTION HISTORY
# --------------------------------

def get_goal_transactions(goal_id, email):

    conn = get_connection()

    df = pd.read_sql_query("""
        SELECT * FROM goal_transactions
        WHERE goal_id=? AND email=?
        ORDER BY date DESC
    """, conn, params=(goal_id, email))

    conn.close()

    return df


