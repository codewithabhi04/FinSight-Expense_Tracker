import streamlit as st
import plotly.express as px
from datetime import date

from investment_service import (
    get_user_investments,
    portfolio_summary,
    asset_allocation,
    top_holdings,
    get_portfolio_history,
    add_investment,
    update_current_price,
    delete_investment,
    ASSET_TYPES
)


# --------------------------------
# OVERVIEW DASHBOARD
# --------------------------------

def show_investment_dashboard(user):

    email = user["email"]
    df = get_user_investments(email)

    if df.empty:
        with st.container(border=True):
            st.info("📭 No investments yet. Use **Add Investment** below to start tracking your portfolio.")
        return

    summary = portfolio_summary(df)

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("💼 Total Invested", f"₹{summary['total_invested']:,.0f}")
    c2.metric("📈 Current Value", f"₹{summary['total_value']:,.0f}")
    c3.metric("💰 Total Returns", f"₹{summary['total_returns']:,.0f}")
    c4.metric("📊 Returns %", f"{summary['returns_pct']:.2f}%")

    st.write("")

    with st.container(border=True):

        st.markdown("##### 🥧 Asset Allocation")

        alloc = asset_allocation(df)

        col1, col2 = st.columns([1.2, 1])

        with col1:
            fig = px.pie(
                alloc,
                names="asset_type",
                values="current_value",
                hole=0.45
            )
            st.plotly_chart(fig, use_container_width=True)

        with col2:
            show = alloc.rename(columns={
                "asset_type": "Asset Type",
                "current_value": "Value (₹)",
                "percent": "% of Portfolio"
            })
            st.dataframe(show, use_container_width=True, hide_index=True)

    st.write("")

    hist = get_portfolio_history(email)

    if not hist.empty and len(hist) > 1:
        with st.container(border=True):
            st.markdown("##### 📈 Portfolio Performance")
            fig2 = px.line(
                hist,
                x="date",
                y=["total_invested", "total_value"],
                markers=True
            )
            fig2.update_layout(legend_title_text="")
            st.plotly_chart(fig2, use_container_width=True)
        st.write("")

    with st.container(border=True):

        st.markdown("##### 🏆 Top Holdings")

        top = top_holdings(df, 5)[[
            "asset_name", "asset_type", "quantity",
            "current_price", "current_value", "returns_pct"
        ]].copy()

        top.columns = ["Name", "Type", "Qty", "Current Price (₹)", "Current Value (₹)", "Return %"]

        st.dataframe(top, use_container_width=True, hide_index=True)


# --------------------------------
# ADD INVESTMENT FORM
# --------------------------------

def add_investment_form(user):

    with st.container(border=True):

        with st.form("investment_form"):

            c1, c2 = st.columns(2)
            with c1:
                asset_type = st.selectbox("Asset Type", ASSET_TYPES)
            with c2:
                asset_name = st.text_input("Asset Name", placeholder="e.g. HDFC Bank, Nippon Growth Fund")

            c3, c4 = st.columns(2)
            with c3:
                quantity = st.number_input("Quantity / Units", min_value=0.0001, step=1.0, format="%.4f")
            with c4:
                purchase_date = st.date_input("Purchase Date", value=date.today())

            c5, c6 = st.columns(2)
            with c5:
                purchase_price = st.number_input("Purchase Price (per unit, ₹)", min_value=0.01, step=1.0)
            with c6:
                current_price = st.number_input("Current Price (per unit, ₹)", min_value=0.01, step=1.0)

            notes = st.text_area("Notes (Optional)")

            submit = st.form_submit_button("💾 Save Investment", type="primary", use_container_width=True)

    if submit:

        if not asset_name.strip():
            st.error("Please enter an asset name")
            return

        if quantity <= 0 or purchase_price <= 0 or current_price <= 0:
            st.error("Quantity and prices must be greater than zero")
            return

        add_investment({
            "email": user["email"],
            "asset_type": asset_type,
            "asset_name": asset_name.strip(),
            "quantity": quantity,
            "purchase_price": purchase_price,
            "current_price": current_price,
            "purchase_date": str(purchase_date),
            "notes": notes
        })

        st.success("✅ Investment Added Successfully")
        st.rerun()


# --------------------------------
# MANAGE HOLDINGS (UPDATE PRICE / DELETE)
# --------------------------------

def manage_holdings(user):

    email = user["email"]
    df = get_user_investments(email)

    if df.empty:
        with st.container(border=True):
            st.info("📭 No holdings to manage yet.")
        return

    with st.container(border=True):

        st.markdown("##### 🔄 Update Current Price / Remove Holding")

        options = {
            f"{row['asset_name']} ({row['asset_type']}) — ₹{row['current_price']:.2f}/unit": int(row["id"])
            for _, row in df.iterrows()
        }

        selected_label = st.selectbox("Select Holding", list(options.keys()))
        selected_id = options[selected_label]

        selected_row = df[df["id"] == selected_id].iloc[0]

        c1, c2 = st.columns([2, 1])

        with c1:
            new_price = st.number_input(
                "New Current Price (per unit, ₹)",
                min_value=0.01,
                value=float(selected_row["current_price"]),
                step=1.0
            )

        with c2:
            st.write("")
            st.write("")
            if st.button("Update Price", use_container_width=True):
                update_current_price(selected_id, email, new_price)
                st.success("✅ Price Updated")
                st.rerun()

        if st.button("🗑️ Delete This Holding", use_container_width=True):
            delete_investment(selected_id, email)
            st.success("✅ Holding Removed")
            st.rerun()