import streamlit as st
from datetime import date

from goals_service import (
    get_user_goals,
    add_goal,
    add_contribution,
    delete_goal,
    GOAL_TYPES
)


STATUS_ICON = {
    "On Track": "🟢",
    "At Risk": "🟡",
    "Overdue": "🔴",
    "Achieved": "🏁"
}


# --------------------------------
# GOALS OVERVIEW
# --------------------------------

def show_goals_dashboard(user):

    email = user["email"]
    df = get_user_goals(email)

    if df.empty:
        with st.container(border=True):
            st.info("🎯 No goals yet. Add your first financial goal below.")
        return

    active = len(df[df["status"] != "Achieved"])
    achieved = len(df[df["status"] == "Achieved"])

    c1, c2, c3 = st.columns(3)
    c1.metric("🎯 Total Goals", len(df))
    c2.metric("🚀 Active", active)
    c3.metric("🏁 Achieved", achieved)

    st.write("")

    for _, row in df.iterrows():

        with st.container(border=True):

            c1, c2 = st.columns([3, 1])

            with c1:
                icon = STATUS_ICON.get(row["status"], "")
                st.markdown(f"**{icon} {row['goal_name']}**")
                st.caption(f"{row['goal_type']} · Target Date: {row['target_date'].date()}")

                st.progress(min(max(row["progress_pct"] / 100, 0.0), 1.0))

                st.caption(
                    f"₹{row['current_amount']:,.0f} / ₹{row['target_amount']:,.0f} "
                    f"({row['progress_pct']:.1f}%) · "
                    f"{row['days_left']} days left"
                )

                if row["status"] == "Achieved":
                    st.success("Goal achieved 🎉")
                elif row["status"] == "Overdue":
                    st.error(f"Target date passed — ₹{row['remaining_amount']:,.0f} still remaining")
                else:
                    st.caption(f"💡 Save ~₹{row['required_monthly_saving']:,.0f}/month to stay on track")

            with c2:
                st.write("")
                amt = st.number_input(
                    "Add Funds (₹)",
                    min_value=0.0,
                    step=500.0,
                    key=f"contrib_{row['id']}",
                    label_visibility="collapsed",
                    placeholder="Amount"
                )

                if st.button("💰 Add Funds", key=f"add_btn_{row['id']}", use_container_width=True):
                    if amt > 0:
                        add_contribution(int(row["id"]), email, amt)
                        st.rerun()
                    else:
                        st.warning("Enter an amount greater than 0")

                if st.button("🗑️ Delete Goal", key=f"del_btn_{row['id']}", use_container_width=True):
                    delete_goal(int(row["id"]), email)
                    st.rerun()


# --------------------------------
# ADD GOAL FORM
# --------------------------------

def add_goal_form(user):

    with st.container(border=True):

        with st.form("goal_form"):

            goal_name = st.text_input("Goal Name", placeholder="e.g. Buy a Home, Europe Trip")

            c1, c2 = st.columns(2)
            with c1:
                goal_type = st.selectbox("Goal Type", GOAL_TYPES)
            with c2:
                target_date = st.date_input(
                    "Target Date",
                    min_value=date.today(),
                    value=date(date.today().year + 1, date.today().month, min(date.today().day, 28))
                )

            c3, c4 = st.columns(2)
            with c3:
                target_amount = st.number_input("Target Amount (₹)", min_value=1.0, step=1000.0)
            with c4:
                current_amount = st.number_input("Already Saved (₹, optional)", min_value=0.0, step=500.0)

            submit = st.form_submit_button("🎯 Create Goal", type="primary", use_container_width=True)

    if submit:

        if not goal_name.strip():
            st.error("Please enter a goal name")
            return

        if current_amount > target_amount:
            st.error("Amount already saved cannot exceed the target amount")
            return

        add_goal({
            "email": user["email"],
            "goal_name": goal_name.strip(),
            "goal_type": goal_type,
            "target_amount": target_amount,
            "current_amount": current_amount,
            "target_date": str(target_date)
        })

        st.success("✅ Goal Created Successfully")
        st.rerun()


