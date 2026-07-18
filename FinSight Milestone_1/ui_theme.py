"""
ui_theme.py
------------------------------------------------
Central design system for the Expense Tracker.
Import `apply_theme()` once at the top of app.py and
use the small helper components below to keep every
page visually consistent.
------------------------------------------------
"""

import streamlit as st


# =========================================================
# COLOR TOKENS (single source of truth)
# =========================================================

PRIMARY = "#6366F1"       # indigo
PRIMARY_DARK = "#4F46E5"
ACCENT = "#22D3EE"        # cyan
SUCCESS = "#10B981"
WARNING = "#F59E0B"
DANGER = "#EF4444"

BG = "#0B0F19"
BG_SOFT = "#111827"
CARD = "#151B2B"
BORDER = "#242C3E"
TEXT = "#E5E7EB"
TEXT_MUTED = "#9CA3AF"


# =========================================================
# GLOBAL CSS
# =========================================================

def apply_theme():
    st.markdown(f"""
    <style>

    @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap');

    html, body, [class*="css"] {{
        font-family: 'Inter', -apple-system, sans-serif;
    }}

    /* ---------- App background ---------- */
    .stApp {{
        background: radial-gradient(circle at 20% 0%, #131a2b 0%, {BG} 45%) fixed;
        color: {TEXT};
    }}

    /* ---------- Hide default chrome ---------- */
    #MainMenu {{visibility: hidden;}}
    footer {{visibility: hidden;}}
    header[data-testid="stHeader"] {{background: transparent;}}

    .block-container {{
        padding-top: 2rem;
        padding-bottom: 5rem;
        max-width: 1200px;
    }}

    /* ---------- Sidebar ---------- */
    section[data-testid="stSidebar"] {{
        background: linear-gradient(180deg, {BG_SOFT} 0%, {BG} 100%);
        border-right: 1px solid {BORDER};
    }}
    section[data-testid="stSidebar"] .block-container {{
        padding-top: 1.5rem;
    }}

    /* Sidebar radio -> pill nav */
    section[data-testid="stSidebar"] div[role="radiogroup"] {{
        gap: 4px;
    }}
    section[data-testid="stSidebar"] div[role="radiogroup"] label {{
        background: transparent;
        border-radius: 10px;
        padding: 9px 12px !important;
        margin-bottom: 2px;
        transition: background 0.15s ease;
        width: 100%;
    }}
    section[data-testid="stSidebar"] div[role="radiogroup"] label:hover {{
        background: {BORDER};
    }}
    section[data-testid="stSidebar"] div[role="radiogroup"] label[data-checked="true"] {{
        background: linear-gradient(90deg, {PRIMARY}22, transparent);
        border-left: 3px solid {PRIMARY};
    }}

    /* ---------- Headings ---------- */
    h1 {{
        font-weight: 800 !important;
        letter-spacing: -0.02em;
    }}
    h2, h3 {{
        font-weight: 700 !important;
        letter-spacing: -0.01em;
    }}

    /* ---------- Buttons ---------- */
    .stButton > button {{
        border-radius: 10px !important;
        border: 1px solid {BORDER} !important;
        font-weight: 600 !important;
        padding: 0.5rem 1.1rem !important;
        transition: all 0.15s ease !important;
    }}
    .stButton > button[kind="primary"] {{
        background: linear-gradient(90deg, {PRIMARY}, {PRIMARY_DARK}) !important;
        border: none !important;
        box-shadow: 0 4px 14px {PRIMARY}44;
    }}
    .stButton > button[kind="primary"]:hover {{
        transform: translateY(-1px);
        box-shadow: 0 6px 18px {PRIMARY}66;
    }}
    .stButton > button:not([kind="primary"]):hover {{
        border-color: {PRIMARY} !important;
        color: {PRIMARY} !important;
    }}
    .stDownloadButton > button {{
        border-radius: 10px !important;
        font-weight: 600 !important;
    }}

    /* ---------- Inputs ---------- */
    div[data-baseweb="select"] > div,
    div[data-baseweb="input"] > div,
    textarea, .stTextArea textarea {{
        border-radius: 10px !important;
        background-color: {CARD} !important;
        border: 1px solid {BORDER} !important;
    }}
    .stNumberInput input, .stDateInput input, .stTextInput input {{
        border-radius: 10px !important;
    }}

    /* ---------- Tabs ---------- */
    .stTabs [data-baseweb="tab-list"] {{
        gap: 4px;
        border-bottom: 1px solid {BORDER};
    }}
    .stTabs [data-baseweb="tab"] {{
        border-radius: 8px 8px 0 0;
        padding: 8px 18px;
        font-weight: 600;
        color: {TEXT_MUTED};
    }}
    .stTabs [aria-selected="true"] {{
        color: {PRIMARY} !important;
        border-bottom: 2px solid {PRIMARY} !important;
    }}

    /* ---------- Containers used as cards ---------- */
    div[data-testid="stVerticalBlockBorderWrapper"] {{
        border-radius: 16px !important;
        border: 1px solid {BORDER} !important;
        background: {CARD} !important;
    }}

    /* ---------- Metrics ---------- */
    div[data-testid="stMetric"] {{
        background: {CARD};
        border: 1px solid {BORDER};
        border-radius: 14px;
        padding: 14px 16px;
    }}
    div[data-testid="stMetricLabel"] {{
        color: {TEXT_MUTED} !important;
    }}

    /* ---------- Dataframe ---------- */
    div[data-testid="stDataFrame"] {{
        border-radius: 14px;
        overflow: hidden;
        border: 1px solid {BORDER};
    }}

    /* ---------- Alerts ---------- */
    div[data-testid="stAlert"] {{
        border-radius: 12px;
    }}

    /* ---------- Divider ---------- */
    hr {{
        border-color: {BORDER} !important;
    }}

    /* ---------- Custom classes ---------- */
    .app-header {{
        display: flex;
        align-items: center;
        gap: 14px;
        margin-bottom: 4px;
    }}
    .app-header .icon-badge {{
        width: 46px; height: 46px;
        border-radius: 12px;
        display: flex; align-items: center; justify-content: center;
        font-size: 22px;
        background: linear-gradient(135deg, {PRIMARY}, {ACCENT});
        box-shadow: 0 4px 14px {PRIMARY}55;
    }}
    .app-header .title {{
        font-size: 1.6rem;
        font-weight: 800;
        margin: 0;
        line-height: 1.1;
    }}
    .app-header .subtitle {{
        color: {TEXT_MUTED};
        font-size: 0.92rem;
        margin: 0;
    }}

    .pill {{
        display: inline-block;
        padding: 3px 11px;
        border-radius: 999px;
        font-size: 0.75rem;
        font-weight: 700;
        background: {PRIMARY}22;
        color: {ACCENT};
        border: 1px solid {PRIMARY}55;
    }}

    .user-card {{
        display: flex;
        align-items: center;
        gap: 10px;
        background: {CARD};
        border: 1px solid {BORDER};
        border-radius: 12px;
        padding: 10px 12px;
        margin-bottom: 14px;
    }}
    .user-card .avatar {{
        width: 38px; height: 38px;
        border-radius: 50%;
        background: linear-gradient(135deg, {PRIMARY}, {ACCENT});
        color: white;
        display: flex; align-items: center; justify-content: center;
        font-weight: 700;
        font-size: 0.95rem;
    }}
    .user-card .name {{
        font-weight: 700;
        font-size: 0.92rem;
        line-height: 1.1;
    }}
    .user-card .email {{
        color: {TEXT_MUTED};
        font-size: 0.75rem;
    }}

    .footer-bar {{
        position: fixed;
        left: 0; bottom: 0; width: 100%;
        background: {BG_SOFT};
        border-top: 1px solid {BORDER};
        color: {TEXT_MUTED};
        text-align: center;
        padding: 10px;
        font-size: 13px;
        z-index: 999;
    }}
    .footer-bar a {{
        color: {ACCENT};
        text-decoration: none;
        margin: 0 8px;
        font-weight: 600;
    }}
    .footer-bar a:hover {{ text-decoration: underline; }}

    </style>
    """, unsafe_allow_html=True)


# =========================================================
# REUSABLE COMPONENTS
# =========================================================

def page_header(icon: str, title: str, subtitle: str = ""):
    """Consistent icon + title + subtitle header for every page."""
    st.markdown(f"""
    <div class="app-header">
        <div class="icon-badge">{icon}</div>
        <div>
            <p class="title">{title}</p>
            {f'<p class="subtitle">{subtitle}</p>' if subtitle else ''}
        </div>
    </div>
    <div style="height:14px;"></div>
    """, unsafe_allow_html=True)


def user_card(name: str, email: str):
    initials = "".join([p[0] for p in name.split()][:2]).upper() if name else "?"
    st.markdown(f"""
    <div class="user-card">
        <div class="avatar">{initials}</div>
        <div>
            <div class="name">{name}</div>
            <div class="email">{email}</div>
        </div>
    </div>
    """, unsafe_allow_html=True)


def section_title(text: str):
    st.markdown(f"##### {text}")


def footer():
    st.markdown("""
    <div style="margin-bottom:60px;"></div>
    """, unsafe_allow_html=True)