import pandas as pd
from datetime import date

from investment_db import get_connection


ASSET_TYPES = ["Stock", "Mutual Fund", "ETF", "Bond", "Gold", "Cash", "Other"]


# --------------------------------
# ADD INVESTMENT
# --------------------------------

def add_investment(data):

    conn = get_connection()
    cur = conn.cursor()

    cur.execute("""
        INSERT INTO investments (
            email, asset_type, asset_name,
            quantity, purchase_price, current_price,
            purchase_date, notes
        )
        VALUES (?,?,?,?,?,?,?,?)
    """, (
        data["email"],
        data["asset_type"],
        data["asset_name"],

        float(data["quantity"]),
        float(data["purchase_price"]),
        float(data["current_price"]),

        data["purchase_date"],
        data.get("notes", "")
    ))

    conn.commit()
    conn.close()

    log_portfolio_snapshot(data["email"])


# --------------------------------
# GET USER INVESTMENTS (WITH DERIVED METRICS)
# --------------------------------

def get_user_investments(email):

    conn = get_connection()

    df = pd.read_sql_query("""
        SELECT * FROM investments
        WHERE email=?
        ORDER BY purchase_date DESC
    """, conn, params=(email,))

    conn.close()

    if not df.empty:

        df["invested_amount"] = df["quantity"] * df["purchase_price"]
        df["current_value"] = df["quantity"] * df["current_price"]

        df["returns_amount"] = df["current_value"] - df["invested_amount"]

        df["returns_pct"] = df.apply(
            lambda r: round((r["returns_amount"] / r["invested_amount"]) * 100, 2)
            if r["invested_amount"] else 0.0,
            axis=1
        )

    return df


# --------------------------------
# UPDATE CURRENT PRICE (MARK-TO-MARKET)
# --------------------------------

def update_current_price(investment_id, email, new_price):

    conn = get_connection()
    cur = conn.cursor()

    cur.execute("""
        UPDATE investments
        SET current_price=?, updated_at=CURRENT_TIMESTAMP
        WHERE id=? AND email=?
    """, (float(new_price), investment_id, email))

    conn.commit()
    conn.close()

    log_portfolio_snapshot(email)


# --------------------------------
# DELETE INVESTMENT
# --------------------------------

def delete_investment(investment_id, email):

    conn = get_connection()
    cur = conn.cursor()

    cur.execute("""
        DELETE FROM investments
        WHERE id=? AND email=?
    """, (investment_id, email))

    conn.commit()

    rows = cur.rowcount

    conn.close()

    log_portfolio_snapshot(email)

    return rows > 0


# --------------------------------
# PORTFOLIO SUMMARY
# --------------------------------

def portfolio_summary(df):

    if df.empty:
        return {
            "total_invested": 0,
            "total_value": 0,
            "total_returns": 0,
            "returns_pct": 0
        }

    total_invested = df["invested_amount"].sum()
    total_value = df["current_value"].sum()

    total_returns = total_value - total_invested

    returns_pct = (total_returns / total_invested * 100) if total_invested else 0

    return {
        "total_invested": round(total_invested, 2),
        "total_value": round(total_value, 2),
        "total_returns": round(total_returns, 2),
        "returns_pct": round(returns_pct, 2)
    }


# --------------------------------
# ASSET ALLOCATION
# --------------------------------

def asset_allocation(df):

    if df.empty:
        return pd.DataFrame(columns=["asset_type", "current_value", "percent"])

    alloc = df.groupby("asset_type")["current_value"].sum().reset_index()

    total = alloc["current_value"].sum()

    alloc["percent"] = (alloc["current_value"] / total * 100).round(1) if total else 0

    return alloc.sort_values("current_value", ascending=False)


# --------------------------------
# TOP HOLDINGS
# --------------------------------

def top_holdings(df, n=5):

    if df.empty:
        return df

    return df.sort_values("current_value", ascending=False).head(n)


# --------------------------------
# PORTFOLIO HISTORY (PERFORMANCE TREND)
# --------------------------------

def log_portfolio_snapshot(email):

    df = get_user_investments(email)
    summary = portfolio_summary(df)

    conn = get_connection()
    cur = conn.cursor()

    cur.execute("""
        INSERT INTO portfolio_history (email, date, total_invested, total_value)
        VALUES (?,?,?,?)
        ON CONFLICT(email, date) DO UPDATE SET
            total_invested = excluded.total_invested,
            total_value = excluded.total_value
    """, (email, str(date.today()), summary["total_invested"], summary["total_value"]))

    conn.commit()
    conn.close()


def get_portfolio_history(email):

    conn = get_connection()

    df = pd.read_sql_query("""
        SELECT date, total_invested, total_value
        FROM portfolio_history
        WHERE email=?
        ORDER BY date ASC
    """, conn, params=(email,))

    conn.close()

    if not df.empty:
        df["date"] = pd.to_datetime(df["date"])

    return df