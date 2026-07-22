import streamlit as st
from datetime import date
import re
import os
import pandas as pd
from datetime import datetime

from database import (
    init_db,
    get_user_by_email,
    update_user_profile,
    get_user_count
)

from auth import (
    login_user,
    signup_user,
    reset_password,
    email_exists
)

from categories import (
    load_categories,
    get_bucket,
    add_category
)

from dashboard import show_dashboard
from utils import get_budget_map

from reports import (
    export_csv,
    export_pdf,
    send_report_email
)

from expense_service import (add_expense, delete_expense, get_user_expenses)
from reports import generate_report

from expense_db import create_expense_table

from investment_db import create_investment_tables
from investment_dashboard import (
    show_investment_dashboard,
    add_investment_form,
    manage_holdings
)

from goals_db import create_goal_tables
from goals_dashboard import (
    show_goals_dashboard,
    add_goal_form,
)

from ui_theme import apply_theme, page_header, user_card, footer

create_expense_table()
create_investment_tables()
create_goal_tables()


# ---------------- EMAIL CONFIG ----------------

GMAIL_ID = "abhishekghatmal1@gmail.com"
APP_PASSWORD = "psoe elbs urgw uztw"


# -------------------------------------------------
# INIT
# -------------------------------------------------

init_db()

st.set_page_config(
    page_title="Expense Tracker",
    page_icon="💰",
    layout="wide"
)

apply_theme()


# ---------------- SCROLL TO TOP ----------------

def scroll_to_top():
    st.markdown("""
        <script>
            window.scrollTo(0, 0);
        </script>
    """, unsafe_allow_html=True)


def show_app_intro_native():

    st.markdown("""
    <div class="pill">TRACK · SAVE · GROW</div>
    <div style="height:10px;"></div>
    """, unsafe_allow_html=True)

    st.title("💰FinSight")

    st.markdown(
        "<p style='color:#9CA3AF; font-size:1.05rem; margin-top:-6px;'>"
        "Take control of your money with smart tracking, budgeting and "
        "real-time insights — all in one clean dashboard.</p>",
        unsafe_allow_html=True
    )

    st.write("")

    features = [
        ("📊", "Smart Dashboard", "Live spending & savings snapshot"),
        ("🗂", "Category Tracking", "Custom categories & sub-categories"),
        ("📈", "Budget vs Actual", "Know exactly where you overspend"),
        ("📥", "PDF / CSV Export", "Download a report in one click"),
        ("📧", "Email Delivery", "Reports sent straight to your inbox"),
        ("🔐", "Secure Login", "Password hashing & safe reset flow"),
    ]

    for i in range(0, len(features), 2):
        c1, c2 = st.columns(2)
        for col, (icon, title, desc) in zip((c1, c2), features[i:i + 2]):
            with col:
                with st.container(border=True):
                    st.markdown(f"**{icon} {title}**")
                    st.caption(desc)

    st.write("")
    user_count = get_user_count()


# -------------------------------------------------
# SESSION INIT
# -------------------------------------------------

defaults = {
    "user": None,
    "page": "Dashboard",
    "profile_updated": False,
    "expense_added": False,
    "expense_deleted": False,
    "sel_category": "",
    "sel_subcategory": "",
}

for key, val in defaults.items():
    if key not in st.session_state:
        st.session_state[key] = val


# -------------------------------------------------
# LOGIN CHECK
# -------------------------------------------------

def require_login():

    if "user" not in st.session_state:
        st.warning("⚠️ Please login first")
        st.stop()

    if st.session_state.user is None:
        st.warning("⚠️ Session expired. Please login again.")
        st.stop()


# -------------------------------------------------
# LOGOUT
# -------------------------------------------------

def logout():

    st.session_state.user = None
    st.session_state.page = "Dashboard"

    st.rerun()


# -------------------------------------------------
# VALIDATORS
# -------------------------------------------------

def valid_name(name):
    return bool(re.match("^[A-Za-z ]+$", name))


def valid_phone(phone):
    return phone.isdigit() and len(phone) == 10


# -------------------------------------------------
# SIDEBAR (AFTER LOGIN)
# -------------------------------------------------

NAV_ITEMS = {
    "Dashboard": "📊  Dashboard",
    "Add Expense": "➕  Add Expense",
    "View Expenses": "📄  View Expenses",
    "Investments": "📈  Investments",
    "Goals": "🎯  Goals",
    "My Profile": "👤  My Profile",
    "Reports": "🧾  Reports",
    "Logout": "🚪  Logout",
}

if st.session_state.user:

    with st.sidebar:

        st.markdown("### 💰 Expense Tracker")
        st.caption("Personal finance, simplified")
        st.write("")

        user_card(st.session_state.user["name"], st.session_state.user["email"])

        menu_label = st.radio(
            "Menu",
            list(NAV_ITEMS.values()),
            index=list(NAV_ITEMS.keys()).index(st.session_state.page)
                  if st.session_state.page in NAV_ITEMS else 0,
            key="sidebar_menu",
            label_visibility="collapsed"
        )

        menu = [k for k, v in NAV_ITEMS.items() if v == menu_label][0]

        if menu == "Logout":
            logout()
        else:
            st.session_state.page = menu


# -------------------------------------------------
# AUTH UI (BEFORE LOGIN)
# -------------------------------------------------

if not st.session_state.user:

    left, right = st.columns([1.15, 1], gap="large")

    with left:
        show_app_intro_native()

    with right:

        st.write("")
        st.write("")

        with st.container(border=True):

            tab1, tab2, tab3 = st.tabs(
                ["🔑 Login", "🆕 Signup", "🔁 Reset"]
            )

            # ================= LOGIN =================
            with tab1:

                st.write("")
                st.markdown("**Welcome back** — log in to continue")
                st.write("")

                login_email = st.text_input(
                    "Email", key="login_email", placeholder="you@example.com"
                )

                login_pass = st.text_input(
                    "Password",
                    type="password",
                    key="login_pass",
                    placeholder="••••••••"
                )

                st.write("")

                if st.button("Login", key="login_btn", type="primary", use_container_width=True):

                    user = login_user(login_email, login_pass)

                    if user:

                        st.session_state.user = user
                        st.session_state.page = "Dashboard"

                        st.success("Login Successful ✅")

                        st.rerun()

                    else:
                        st.error("Invalid Credentials")

            # ================= SIGNUP =================
            with tab2:

                st.write("")
                st.markdown("**Create your account** — takes under a minute")
                st.write("")

                c1, c2 = st.columns(2)
                with c1:
                    su_name = st.text_input("Name", key="su_name")
                with c2:
                    su_phone = st.text_input("Phone", key="su_phone")

                su_email = st.text_input("Email", key="su_email")

                c3, c4 = st.columns(2)
                with c3:
                    su_pass = st.text_input(
                        "Password", type="password", key="su_pass"
                    )
                with c4:
                    su_confirm = st.text_input(
                        "Confirm Password", type="password", key="su_confirm"
                    )

                c5, c6 = st.columns(2)
                with c5:
                    su_dob = st.date_input(
                        "DOB",
                        min_value=date(1900, 1, 1),
                        max_value=date.today(),
                        key="signup_dob_unique"
                    )
                with c6:
                    su_salary = st.number_input(
                        "Salary", min_value=0.0, key="su_salary"
                    )

                c7, c8 = st.columns(2)
                with c7:
                    su_gender = st.selectbox(
                        "Gender",
                        ["Prefer Not", "Male", "Female"],
                        key="su_gender"
                    )
                with c8:
                    su_job = st.selectbox(
                        "Job",
                        ["Prefer Not", "Govt", "Private", "Business", "Other"],
                        key="su_job"
                    )

                su_address = st.text_area(
                    "Address",
                    key="su_address"
                )

                st.write("")

                if st.button("Create Account", key="signup_btn", type="primary", use_container_width=True):

                    if not su_name or not su_email or not su_phone or not su_dob:
                        st.error("All required fields missing")

                    elif not valid_name(su_name):
                        st.error("Invalid Name")

                    elif not valid_phone(su_phone):
                        st.error("Invalid Phone")

                    elif su_pass != su_confirm:
                        st.error("Password mismatch")

                    elif email_exists(su_email):
                        st.error("Email already exists")

                    else:

                        data = {
                            "name": su_name,
                            "email": su_email,
                            "password": su_pass,
                            "phone": su_phone,
                            "dob": str(su_dob),
                            "salary": su_salary,
                            "gender": su_gender,
                            "job": su_job,
                            "address": su_address,
                            "pic": "",
                            "notify": "21:00"
                        }

                        if signup_user(data):
                            st.success("Signup Successful ✅ You can log in now")
                        else:
                            st.error("Signup Failed")

            # ================= RESET =================
            with tab3:

                st.write("")
                st.markdown("**Forgot your password?** Verify with your DOB")
                st.write("")

                rp_email = st.text_input(
                    "Email", key="rp_email"
                )

                rp_dob = st.date_input(
                    "DOB",
                    min_value=date(1900, 1, 1),
                    max_value=date.today(),
                    key="reset_dob_unique"
                )

                c1, c2 = st.columns(2)
                with c1:
                    rp_new = st.text_input(
                        "New Password",
                        type="password",
                        key="rp_new"
                    )
                with c2:
                    rp_conf = st.text_input(
                        "Confirm",
                        type="password",
                        key="rp_conf"
                    )

                st.write("")

                if st.button("Reset Password", key="reset_btn", type="primary", use_container_width=True):

                    if not rp_new:
                        st.error("Password required")

                    elif rp_new != rp_conf:
                        st.error("Password mismatch")

                    else:

                        if reset_password(
                            rp_email,
                            str(rp_dob),
                            rp_new
                        ):
                            st.success("Reset Done ✅")

                        else:
                            st.error("Reset Failed")

    footer()
    st.stop()


# -------------------------------------------------
# MAIN APP
# -------------------------------------------------

require_login()


# ================= DASHBOARD =================

if st.session_state.page == "Dashboard":

    page_header("📊", "Dashboard", f"Welcome back, {st.session_state.user['name']} — here's your snapshot")

    budget_map = get_budget_map()

    show_dashboard(
        st.session_state.user,
        budget_map
    )


# ================= ADD EXPENSE =================

elif st.session_state.page == "Add Expense":

    require_login()

    page_header("➕", "Add Expense", "Log a new transaction to keep your budget accurate")

    if st.session_state.expense_added:
        st.success("✅ Expense Added Successfully")
        st.session_state.expense_added = False

    user = st.session_state.user

    cats = load_categories()

    cat_list = list(cats.keys()) + ["➕ Add New"]
    sub_list = []

    with st.container(border=True):

        section = st.container()
        with section:
            st.markdown("**Category**")
            c1, c2 = st.columns(2)

            with c1:
                category = st.selectbox(
                    "Category",
                    cat_list,
                    key="category_select",
                    label_visibility="collapsed"
                )

            if category != "➕ Add New" and category in cats:
                sub_list = list(cats[category].keys())

            sub_list = sub_list + ["➕ Add New"]

            with c2:
                subcategory = st.selectbox(
                    "Sub Category",
                    sub_list,
                    key="subcategory_select",
                    label_visibility="collapsed"
                )

        new_cat = None
        new_sub = None

        if category == "➕ Add New" or subcategory == "➕ Add New":
            c1, c2 = st.columns(2)
            if category == "➕ Add New":
                with c1:
                    new_cat = st.text_input(
                        "New Category Name",
                        key="new_cat_input"
                    )
            if subcategory == "➕ Add New":
                with c2:
                    new_sub = st.text_input(
                        "New Sub Category Name",
                        key="new_sub_input"
                    )

        st.divider()

        with st.form("expense_form"):

            c1, c2 = st.columns(2)
            with c1:
                exp_date = st.date_input("Date", value=date.today())
            with c2:
                amount = st.number_input(
                    "Amount (₹)",
                    min_value=1.0,
                    step=1.0
                )

            c3, c4 = st.columns(2)
            with c3:
                spent_by = st.selectbox(
                    "Spent By",
                    ["Self", "Wife", "Husband", "Child", "Parent", "Other"],
                    index=0
                )
            with c4:
                payment = st.selectbox(
                    "Payment Mode",
                    ["UPI", "Cash", "Card", "Net Banking", "Wallet"],
                    index=0
                )

            notes = st.text_area("Notes (Optional)")

            submit = st.form_submit_button(
                "💾 Save Expense", type="primary", use_container_width=True
            )

    if submit:

        if amount <= 0:
            st.error("Invalid amount")
            st.stop()

        if category == "➕ Add New" and not new_cat:
            st.error("Enter new category name")
            st.stop()

        if subcategory == "➕ Add New" and not new_sub:
            st.error("Enter new sub category name")
            st.stop()

        final_cat = new_cat if new_cat else category
        final_sub = new_sub if new_sub else subcategory

        if new_cat or new_sub:
            add_category(
                final_cat,
                final_sub,
                "Lifestyle"
            )

        cats = load_categories()

        bucket = get_bucket(final_cat, final_sub)

        data = {
            "email": user["email"],
            "name": user["name"],
            "date": str(exp_date),
            "amount": amount,
            "category": final_cat,
            "subcategory": final_sub,
            "bucket": bucket,
            "spent_by": spent_by,
            "payment_mode": payment,
            "notes": notes
        }

        add_expense(data)

        if "category_select" in st.session_state:
            del st.session_state["category_select"]

        if "subcategory_select" in st.session_state:
            del st.session_state["subcategory_select"]

        st.session_state.expense_added = True
        scroll_to_top()
        st.rerun()

# ================= VIEW EXPENSE =================

elif st.session_state.page == "View Expenses":

    require_login()

    page_header("📄", "My Expenses", "All your logged transactions in one place")

    if "expense_deleted" not in st.session_state:
        st.session_state.expense_deleted = False

    if st.session_state.expense_deleted:
        st.success("✅ Expense Deleted Successfully")
        st.session_state.expense_deleted = False

    user = st.session_state.user

    df = get_user_expenses(user["email"])

    if df.empty:
        with st.container(border=True):
            st.info("📭 No expenses yet. Head to **Add Expense** to log your first transaction.")
        footer()
        st.stop()

    df_view = df.copy()

    df_view.insert(
        0,
        "Row No",
        range(1, len(df_view) + 1)
    )

    total_spent = df_view["amount"].sum()
    c1, c2, c3 = st.columns(3)
    c1.metric("Total Entries", len(df_view))
    c2.metric("Total Spent", f"₹{total_spent:,.0f}")
    c3.metric("Avg per Entry", f"₹{(total_spent / len(df_view)):,.0f}")

    st.write("")

    with st.container(border=True):
        st.dataframe(
            df_view,
            use_container_width=True,
            hide_index=True,
            column_config={"id": None}
        )

    st.write("")

    with st.container(border=True):

        st.markdown("##### 🗑️ Delete an Expense")

        c1, c2 = st.columns([3, 1])

        with c1:
            row_no = st.number_input(
                "Enter Row Number",
                min_value=1,
                max_value=len(df_view),
                step=1,
                label_visibility="collapsed"
            )

        with c2:
            delete_clicked = st.button("Delete", use_container_width=True)

        if delete_clicked:

            selected_row = df_view.iloc[row_no - 1]

            expense_id = int(selected_row["id"])

            success = delete_expense(expense_id, user["email"])
            if success:
                st.session_state.expense_deleted = True
                scroll_to_top()
                st.rerun()
            else:
                st.error("❌ Unable to delete expense")

# ================= INVESTMENTS =================

elif st.session_state.page == "Investments":

    require_login()

    page_header("📈", "Investments", "Track your portfolio's value, allocation, and returns")

    user = st.session_state.user

    tab1, tab2, tab3 = st.tabs(["📊 Overview", "➕ Add Investment", "🔄 Manage Holdings"])

    with tab1:
        show_investment_dashboard(user)

    with tab2:
        add_investment_form(user)

    with tab3:
        manage_holdings(user)

# ================= GOALS =================

elif st.session_state.page == "Goals":

    require_login()

    page_header("🎯", "Financial Goals", "Plan, fund, and track progress toward what matters")

    user = st.session_state.user

    tab1, tab2 = st.tabs(["🎯 My Goals", "➕ Create Goal"])

    with tab1:
        show_goals_dashboard(user)

    with tab2:
        add_goal_form(user)

# ================= PROFILE =================

elif st.session_state.page == "My Profile":

    require_login()

    page_header("👤", "My Profile", "Update your personal and financial details")

    if st.session_state.profile_updated:
        st.success("✅ Profile Updated Successfully")
        st.session_state.profile_updated = False

    user = get_user_by_email(
        st.session_state.user["email"]
    )

    if not user:
        st.error("User not found")
        st.stop()

    with st.container(border=True):

        with st.form("profile_form", clear_on_submit=False):

            c1, c2 = st.columns(2)
            with c1:
                name = st.text_input(
                    "Name",
                    value=user["name"],
                    key="pf_name"
                )
            with c2:
                email = st.text_input(
                    "Email",
                    value=user["email"],
                    disabled=True,
                    key="pf_email"
                )

            c3, c4 = st.columns(2)
            with c3:
                phone = st.text_input(
                    "Phone",
                    value=user["phone"],
                    key="pf_phone"
                )
            with c4:
                dob = st.date_input(
                    "DOB",
                    value=date.fromisoformat(user["dob"]),
                    min_value=date(1900, 1, 1),
                    max_value=date.today(),
                    key="profile_dob_form"
                )

            c5, c6 = st.columns(2)
            with c5:
                salary = st.number_input(
                    "Salary",
                    value=float(user["salary"] or 0),
                    min_value=0.0,
                    key="pf_salary"
                )
            with c6:
                gender = st.selectbox(
                    "Gender",
                    ["Prefer Not", "Male", "Female"],
                    index=["Prefer Not", "Male", "Female"]
                    .index(user["gender"] or "Prefer Not"),
                    key="pf_gender"
                )

            job = st.selectbox(
                "Job",
                ["Prefer Not", "Govt", "Private", "Business", "Other"],
                index=["Prefer Not", "Govt", "Private",
                       "Business", "Other"]
                .index(user["job"] or "Prefer Not"),
                key="pf_job"
            )

            address = st.text_area(
                "Address",
                value=user["address"],
                key="pf_address"
            )

            submit_btn = st.form_submit_button(
                "💾 Save Profile", type="primary", use_container_width=True
            )

    if submit_btn:

        if not valid_name(name):
            st.error("Invalid Name (Only letters allowed)")

        elif not valid_phone(phone):
            st.error("Invalid Phone (10 digits only)")

        else:

            update_user_profile(
                email=user["email"],
                name=name,
                phone=phone,
                dob=str(dob),
                salary=salary,
                gender=gender,
                job=job,
                address=address
            )

            st.session_state.user = get_user_by_email(
                user["email"]
            )

            st.session_state.profile_updated = True

            st.rerun()

# ================= REPORTS =================

elif st.session_state.page == "Reports":

    require_login()

    page_header("🧾", "Monthly Report", "Export or email a summary of any month")

    today = date.today()

    current_month = today.month
    current_year = today.year

    with st.container(border=True):

        c1, c2 = st.columns(2)
        with c1:
            month = st.selectbox(
                "Select Month",
                list(range(1, 13)),
                index=current_month - 1
            )
        with c2:
            year = st.selectbox(
                "Select Year",
                list(range(2020, current_year + 1)),
                index=current_year - 2020
            )

        report_type = st.radio(
            "Report Format",
            ["PDF", "CSV"],
            horizontal=True
        )

        send_email = st.checkbox(
            "📧 Send to my Email"
        )

        st.write("")

        generate_clicked = st.button(
            "📥 Generate Report", type="primary", use_container_width=True
        )

    if generate_clicked:

        with st.spinner("Generating report..."):

            file, msg = generate_report(

                user=st.session_state.user,

                month=month,
                year=year,

                report_type=report_type,

                send_email=send_email,

                gmail=GMAIL_ID,
                app_password=APP_PASSWORD
            )

        if file:

            st.success("✅ Report Generated Successfully")

            with open(file, "rb") as f:

                st.download_button(
                    "⬇ Download Report",
                    f,
                    file_name=os.path.basename(file),
                    use_container_width=True
                )

            if send_email:
                st.success("📧 Email Sent Successfully")

        else:
            st.error(msg)

footer()