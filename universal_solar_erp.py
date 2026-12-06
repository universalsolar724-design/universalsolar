"""Universal Solar - Enterprise EPC & ERP Suite (Streamlit).

Run with:  streamlit run universal_solar_erp.py
Windows users: double-click START_ERP.bat in the portable setup package.

Environment variables
    US_ADMIN_PASSWORD     overrides the admin password (default: solar1234)
    US_USER_PASSWORD      overrides the standard-user password (default: 1234)
    US_DB_FILE            SQLite file path (default: universal_solar.db beside this script)
    GEMINI_API_KEY        enables the optional AI Copilot
    US_GEMINI_MODEL       optional Gemini model override
    GOOGLE_FORM_SHEET_ID  optional default Google Sheet for complaint sync
    US_BANK_NAME / US_BANK_TITLE / US_BANK_ACCOUNT  optional PDF bank details
"""
from __future__ import annotations

import hashlib
import hmac
import html
import json
import math
import os
import re
import shutil
import sqlite3
import time
import uuid
from datetime import date, datetime
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from urllib.request import urlopen

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components
from fpdf import FPDF
try:  # the AI Copilot is optional - the rest of the app must run without it
    from google import genai
except ImportError:  # pragma: no cover
    genai = None

# ==============================================================================
# CONFIGURATION & CONSTANTS
# ==============================================================================
st.set_page_config(
    page_title="Universal Solar - Enterprise EPC & ERP Suite",
    page_icon="☀️",
    layout="wide",
    initial_sidebar_state="expanded",
)

APP_DIR = Path(__file__).resolve().parent  # data lives next to the script, wherever it is launched from


def _load_settings_file() -> None:
    """Read KEY=VALUE lines from settings.env next to the script (real environment variables win)."""
    try:
        for raw in (APP_DIR / "settings.env").read_text(encoding="utf-8-sig").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            if value.strip():
                os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
    except OSError:
        pass


_load_settings_file()
# Prefer the cropped emblem (assets/logo_header.jpg); fall back to the full logo next to the script.
LOGO_FILE = next(
    (str(p) for p in (APP_DIR / "assets" / "logo_header.jpg", APP_DIR / "446820.jpg") if p.exists()),
    str(APP_DIR / "446820.jpg"),
)
_configured_db_file = os.environ.get("US_DB_FILE", str(APP_DIR / "universal_solar.db")).strip()
DB_PATH = Path(_configured_db_file).expanduser()
if not DB_PATH.is_absolute():
    DB_PATH = (APP_DIR / DB_PATH).resolve()
DB_PATH.parent.mkdir(parents=True, exist_ok=True)
DB_FILE = str(DB_PATH)
BACKUP_DIR = APP_DIR / "db_backups"
QUOTATION_DIR = APP_DIR / "quotations"
BACKUP_RETENTION_DAYS = 30
SYNC_KEEP_COUNT = 30  # newest backups kept in the synced folder
GEMINI_MODEL = os.environ.get("US_GEMINI_MODEL", "gemini-3.8-flash").strip() or "gemini-3.8-flash"
SCHEMA_VERSION = 8
GOOGLE_FORM_SHEET_ID = os.environ.get("GOOGLE_FORM_SHEET_ID", "").strip()

COMPANY_NAME = "UNIVERSAL SOLAR"
COMPANY_EMAIL = "universalsolar724@gmail.com"
COMPANY_PHONE = "+92-300-9167024"
# Shown on invoices/quotations. Leave a value empty to hide that line. Edit these to your real details.
BANK_DETAILS = {
    "Bank": os.environ.get("US_BANK_NAME", ""),
    "Account Title": os.environ.get("US_BANK_TITLE", "Universal Solar"),
    "Account No / IBAN": os.environ.get("US_BANK_ACCOUNT", ""),
}

BACKUP_DIR.mkdir(parents=True, exist_ok=True)
QUOTATION_DIR.mkdir(parents=True, exist_ok=True)

STAGES = [
    "Site Survey",
    "Quotation Approved",
    "Procurement",
    "Material Dispatch",
    "Structure & Cabling",
    "Panel & Inverter Installation",
    "Testing & Commissioning",
    "Handover",
    "Completed",
    "On Hold",
]
LEAD_STATUSES = ["New Lead", "Site Survey", "Quotation Sent", "Negotiation", "Won", "Lost"]
PAYMENT_METHODS = ["Cash", "Bank Transfer", "Cheque", "Online", "Other"]
SIDE_COLUMN = {"Electrical": "electrical_cost", "Mechanical": "mechanical_cost"}
UNIT_OPTIONS = ["Pieces", "Meters", "Sets", "Kg", "Feet", "Watt"]
LABOUR_CATEGORIES = ["Electrical", "Mechanical", "Civil", "Other"]


# This build uses Streamlit's current width="stretch" API (Streamlit >= 1.50).
STRETCH = {"width": "stretch"}

# ==============================================================================
# UI THEME
# ==============================================================================
APP_CSS = """
<style>
/* ===== Universal Solar - design system =====================================
   One consolidated theme: tokens -> layout -> sidebar -> header -> components. */
:root {
    --us-navy: #0f2540;
    --us-navy-2: #17395c;
    --us-green: #3f8d58;
    --us-green-soft: #e8f3ec;
    --us-gold: #f0b94b;
    --us-ink: #172536;
    --us-muted: #6a7889;
    --us-border: #e3e9f0;
    --us-surface: #ffffff;
    --us-bg: #f3f6fa;
    --us-radius: 12px;
    --us-shadow: 0 1px 2px rgba(15,37,64,.05), 0 6px 18px rgba(15,37,64,.06);
    --us-shadow-lg: 0 2px 4px rgba(15,37,64,.06), 0 14px 30px rgba(15,37,64,.12);
}

/* ---------- Base & layout ---------- */
html, body, [class*="css"] { font-family: Inter, "Segoe UI", system-ui, -apple-system, sans-serif; }
#MainMenu, footer, [data-testid="stAppDeployButton"] { visibility: hidden; }
[data-testid="stAppViewContainer"] { background: linear-gradient(180deg, #f6f8fc 0%, var(--us-bg) 100%); }
[data-testid="stHeader"] { background: #f6f8fc; backdrop-filter: none; box-shadow: none; }
[data-testid="stMainBlockContainer"] { padding-top: 4.5rem; padding-bottom: 3rem; max-width: 1680px; }  /* clears the fixed Streamlit header */
h1, h2, h3, h4 { color: var(--us-ink); letter-spacing: -.02em; font-weight: 750; }
[data-testid="stCaptionContainer"] { color: var(--us-muted); line-height: 1.5; }
hr { border-color: var(--us-border); }

/* ---------- Sidebar ---------- */
[data-testid="stSidebar"] { background: linear-gradient(180deg, #0a1a2e 0%, #12304b 100%); border-right: 1px solid rgba(255,255,255,.06); }
[data-testid="stSidebar"] [data-testid="stMarkdownContainer"] p,
[data-testid="stSidebar"] [data-testid="stMarkdownContainer"] h1,
[data-testid="stSidebar"] [data-testid="stMarkdownContainer"] h2,
[data-testid="stSidebar"] [data-testid="stMarkdownContainer"] h3 { color: #dbe5ef !important; line-height: 1.45; }
[data-testid="stSidebar"] [data-testid="stCaptionContainer"] { color: #8ea1b5 !important; }
[data-testid="stSidebar"] hr { border-color: rgba(255,255,255,.1); }
[data-testid="stSidebar"] [role="radiogroup"] { gap: .1rem; }
[data-testid="stSidebar"] [role="radiogroup"] label {
    color: #dbe5ef !important; padding: .5rem .7rem; border-radius: 9px;
    border-left: 3px solid transparent; transition: background .15s ease;
}
[data-testid="stSidebar"] [role="radiogroup"] label:hover { background: rgba(255,255,255,.07); }
[data-testid="stSidebar"] [role="radiogroup"] label:has(input:checked) {
    background: rgba(63,141,88,.22); border-left-color: var(--us-gold); color: #fff !important;
}
[data-testid="stSidebar"] [role="radiogroup"] label p { font-size: .9rem; font-weight: 550; }
.us-side-brand { display: flex; align-items: center; gap: 12px; padding: 10px 6px 18px; margin-bottom: 8px; border-bottom: 1px solid rgba(255,255,255,.1); }
.us-side-mark { width: 42px; height: 42px; display: flex; align-items: center; justify-content: center; border-radius: 13px;
    background: linear-gradient(145deg, #f4c562, #e59a2f); color: #14283c; font-size: 25px; box-shadow: 0 8px 20px rgba(0,0,0,.2); }
.us-side-name { color: #fff; font-size: 1rem; letter-spacing: .05em; font-weight: 800; line-height: 1.15; }
.us-side-sub { color: #8ea1b5; font-size: .66rem; letter-spacing: .14em; margin-top: 4px; }
.us-nav-label { color: #7f93a8; font-size: .65rem; letter-spacing: .15em; font-weight: 800; padding: 16px 8px 5px; }

/* ---------- Top bar ---------- */
.us-topbar { display: flex; justify-content: space-between; align-items: center; gap: 16px; padding: 6px 0 16px; margin-bottom: 20px; border-bottom: 1px solid var(--us-border); }
.us-top-brand { display: flex; align-items: center; gap: 12px; }
.us-top-mark { width: 40px; height: 40px; border-radius: 12px; background: #fff4d9; color: #a36a0d; display: flex; align-items: center; justify-content: center; font-size: 22px; }
.us-top-name { color: var(--us-navy); font-size: 1rem; font-weight: 850; letter-spacing: .06em; line-height: 1.1; }
.us-top-sub { color: var(--us-muted); font-size: .72rem; margin-top: 3px; }
.us-top-meta { text-align: right; color: var(--us-muted); font-size: .76rem; line-height: 1.5; }
.us-top-page { color: var(--us-navy); font-size: 1.15rem; font-weight: 800; letter-spacing: -.01em; }
.us-top-date { display: block; }

/* ---------- Cards, banners, KPI ---------- */
[data-testid="stMetric"] {
    background: var(--us-surface); border: 1px solid var(--us-border); border-left: 4px solid var(--us-green);
    border-radius: var(--us-radius); padding: 14px 16px; box-shadow: var(--us-shadow);
    transition: transform .15s ease, box-shadow .15s ease;
}
[data-testid="stMetric"]:hover { transform: translateY(-2px); box-shadow: var(--us-shadow-lg); }
[data-testid="stMetric"] label { color: var(--us-muted) !important; font-size: .78rem; font-weight: 600; }
[data-testid="stMetric"] [data-testid="stMetricValue"] { color: var(--us-navy) !important; font-weight: 780; font-size: 1.45rem; }
.us-banner, .us-due-bar {
    background: linear-gradient(115deg, var(--us-navy), var(--us-navy-2) 60%, #1e5a6e);
    color: #fff; border-radius: 14px; display: flex; justify-content: space-between; align-items: center; box-shadow: var(--us-shadow-lg);
}
.us-banner { padding: 16px 20px; margin-bottom: 14px; }
.us-due-bar { padding: 15px 20px; margin: 15px 0; }
.us-banner-title { font-size: 1.15rem; font-weight: 750; margin: 0; color: #fff; }
.us-banner-sub, .us-due-label { font-size: .8rem; color: #c8d8e5; margin: 3px 0 0 0; }
.us-due-label { margin: 0; }
.us-due-amount { font-size: 1.45rem; font-weight: 820; color: #fff; margin: 0; }
.us-section-card { background: var(--us-surface); border: 1px solid var(--us-border); border-left: 4px solid var(--us-gold);
    border-radius: var(--us-radius); padding: 12px 16px; margin: 14px 0 10px; color: var(--us-ink); box-shadow: var(--us-shadow); }
.us-section-title { font-size: .86rem; font-weight: 800; letter-spacing: .035em; color: var(--us-navy); margin: 0; }
.us-section-hint { font-size: .78rem; color: var(--us-muted); margin: 3px 0 0 0; }

/* ---------- Tables, tabs, expanders, forms ---------- */
[data-testid="stDataFrame"], [data-testid="stTable"] { border: 1px solid var(--us-border); border-radius: var(--us-radius); overflow: hidden; background: #fff; box-shadow: var(--us-shadow); }
[data-testid="stTabs"] [role="tablist"] { gap: 4px; border-bottom: 1px solid var(--us-border); }
[data-testid="stTabs"] button[role="tab"] { border-radius: 9px 9px 0 0; padding: .65rem 1rem; background: transparent; transition: background .15s ease; }
[data-testid="stTabs"] button[role="tab"]:hover { background: #eaf1f7; }
[data-testid="stTabs"] button[aria-selected="true"] { color: var(--us-navy) !important; font-weight: 750; background: var(--us-green-soft); border-bottom: 3px solid var(--us-green) !important; }
[data-testid="stExpander"] { border: 1px solid var(--us-border); border-radius: var(--us-radius); background: #fff; box-shadow: var(--us-shadow); }
[data-testid="stExpander"] summary { font-weight: 650; }
[data-testid="stForm"] { border: 1px solid var(--us-border); border-radius: 14px; background: #fff; box-shadow: var(--us-shadow); }
[data-testid="stAlert"] { border-radius: 11px; }

/* ---------- Inputs & buttons ---------- */
[data-testid="stTextInput"] input, [data-testid="stNumberInput"] input, [data-testid="stTextArea"] textarea,
[data-testid="stSelectbox"] div[data-baseweb="select"] > div, [data-testid="stDateInput"] input { border-radius: 9px; }
[data-testid="stTextInput"] input:focus, [data-testid="stNumberInput"] input:focus,
[data-testid="stTextArea"] textarea:focus, [data-testid="stDateInput"] input:focus {
    border-color: var(--us-green); box-shadow: 0 0 0 .14rem rgba(63,141,88,.16);
}
.stButton > button, .stDownloadButton > button, [data-testid="stFormSubmitButton"] > button {
    border-radius: 9px; font-weight: 650; border: 1px solid #d9e2ec; min-height: 2.55rem; transition: all .15s ease;
}
.stButton > button:hover { border-color: var(--us-green); color: #2e7043; }
.stButton > button[kind="primary"], [data-testid="stFormSubmitButton"] > button[kind="primary"] {
    background: linear-gradient(135deg, #4aa264, #368050); border: none; color: #fff; box-shadow: 0 4px 12px rgba(63,141,88,.28);
}
.stButton > button[kind="primary"]:hover, [data-testid="stFormSubmitButton"] > button[kind="primary"]:hover {
    filter: brightness(1.06); color: #fff; box-shadow: 0 6px 16px rgba(63,141,88,.36);
}
.stDownloadButton > button { background: linear-gradient(135deg, var(--us-navy-2), var(--us-navy)); border: none; color: #fff; }
.stDownloadButton > button:hover { filter: brightness(1.15); color: #fff; }

/* ---------- Sign-in page ---------- */
.us-login { text-align: center; padding: 48px 0 18px; }
.us-login-mark { width: 68px; height: 68px; margin: 0 auto 14px; display: flex; align-items: center; justify-content: center; border-radius: 20px;
    background: linear-gradient(145deg, #f4c562, #e59a2f); color: #14283c; font-size: 38px; box-shadow: 0 12px 28px rgba(229,154,47,.35); }
.us-login-name { color: var(--us-navy); font-size: 1.55rem; font-weight: 850; letter-spacing: .08em; }
.us-login-sub { color: var(--us-muted); font-size: .8rem; margin-top: 4px; letter-spacing: .08em; }
.us-login-note { text-align: center; color: var(--us-muted); font-size: .78rem; margin: 6px 0 14px; }

/* ---------- Desktop workspace refinement ---------- */
@media (min-width: 1100px) {
    [data-testid="stMainBlockContainer"] {
        max-width: 100% !important;
        padding: 2.1rem 2.35rem 3rem !important;
    }
    [data-testid="stSidebar"] { min-width: 285px; }
    [data-testid="stVerticalBlock"] > [data-testid="stHorizontalBlock"] {
        gap: 1.15rem;
    }
    [data-testid="stMetric"] {
        min-height: 112px;
        padding: 17px 19px;
        border-radius: 14px;
    }
    [data-testid="stMetric"] [data-testid="stMetricValue"] {
        font-size: clamp(1.25rem, 1.45vw, 1.8rem);
        line-height: 1.25;
    }
    .us-banner { padding: 20px 24px; margin-bottom: 18px; }
    .us-banner-title { font-size: 1.3rem; }
    [data-testid="stDataFrame"] { width: 100%; }
    [data-testid="stTabs"] button[role="tab"] { padding: .8rem 1.15rem; }
    [data-testid="stForm"] { padding: 1.25rem; }
}
@media (min-width: 1600px) {
    [data-testid="stMainBlockContainer"] { padding-left: 3rem !important; padding-right: 3rem !important; }
}
@media (max-width: 800px) {
    [data-testid="stMainBlockContainer"] { padding: 1rem 1rem 2rem !important; }
    .us-top-meta .us-top-date { display: none; }
    .us-banner { align-items: flex-start; flex-direction: column; gap: 8px; }
}
</style>
"""
st.markdown(APP_CSS, unsafe_allow_html=True)


# ==============================================================================
# GENERIC HELPERS
# ==============================================================================
def safe_filename(text: str, fallback: str = "Document") -> str:
    cleaned = "".join(
        ch if ch.isalnum() or ch in ("_", "-") else "_" for ch in str(text).strip()
    ).strip("_")
    return cleaned or fallback


def pdf_safe(text) -> str:
    """FPDF core fonts only support Latin-1; map common symbols and replace the rest."""
    s = str(text if text is not None else "")
    for src, dst in {
        "—": "-", "–": "-", "’": "'", "‘": "'", "“": '"', "”": '"',
        "•": "-", "…": "...", "₨": "Rs", "\u00a0": " ",
    }.items():
        s = s.replace(src, dst)
    return s.encode("latin-1", "replace").decode("latin-1")


def flash(level: str, message: str) -> None:
    """Queue a message that survives st.rerun() (st.success + rerun would erase it)."""
    st.session_state["_flash"] = (level, message)


def show_flash() -> None:
    item = st.session_state.pop("_flash", None)
    if item:
        getattr(st, item[0])(item[1])


def show_df(df: pd.DataFrame) -> None:
    st.dataframe(df, hide_index=True, **STRETCH)


def excel_download_button(df: pd.DataFrame, filename: str, key: str) -> None:
    if df.empty:
        st.caption("No records available to export.")
        return
    buf = BytesIO()
    # strings_to_formulas=False prevents user text such as "=1+1" becoming Excel formulas.
    with pd.ExcelWriter(
        buf, engine="xlsxwriter", engine_kwargs={"options": {"strings_to_formulas": False}}
    ) as writer:
        df.to_excel(writer, index=False, sheet_name="Report")
    st.download_button(
        label="📥 Export Excel (.xlsx)",
        data=buf.getvalue(),
        file_name=filename,
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        key=key,
    )


def section_card(title: str, hint: str) -> None:
    st.markdown(
        f'<div class="us-section-card"><p class="us-section-title">+ {title}</p>'
        f'<p class="us-section-hint">{hint}</p></div>',
        unsafe_allow_html=True,
    )


def doc_labels(df: pd.DataFrame, number_col: str, total_col: str) -> dict[int, str]:
    """Select-box labels for invoices / quotations: 'NO - Client - Rs total'."""
    return {
        int(row["id"]): f"{row[number_col]} — {row['client_name']} — Rs{float(row[total_col]):,.0f}"
        for _, row in df.iterrows()
    }


def invoice_status(total: float, paid: float) -> str:
    if float(total) - float(paid) <= 0.005:
        return "Paid"
    return "Partially Paid" if float(paid) > 0 else "Unpaid"


# ==============================================================================
# AI
# ==============================================================================
@st.cache_resource
def get_ai_client(api_key: str) -> genai.Client:
    return genai.Client(api_key=api_key)


AI_LANGUAGES = {
    "English": {"note": "Write the entire response in clear, professional English.", "rtl": False},
    "Urdu": {
        "note": "Write the entire response in Urdu using Urdu script. Keep technical terms and units "
                "such as kW, MCCB, SPD, DC, AC, PKR in English.",
        "rtl": True,
    },
    "Roman Urdu": {
        "note": "Write the entire response in Roman Urdu (Urdu written in English letters). "
                "Keep technical terms and units in English.",
        "rtl": False,
    },
}


def show_ai_text(text: str, language: str) -> None:
    """Render AI output; escape HTML in the RTL wrapper to avoid trusting model markup."""
    content = str(text or "")
    if AI_LANGUAGES.get(language, {}).get("rtl"):
        safe = html.escape(content).replace("\n", "<br>")
        st.markdown(
            f'<div dir="rtl" style="text-align:right;line-height:1.9">{safe}</div>',
            unsafe_allow_html=True,
        )
    else:
        # Streamlit's Markdown renderer sanitizes HTML by default.
        st.markdown(content)


def run_ai_prompt(prompt: str, language: str = "English") -> str:
    if genai is None:
        return "The google-genai package is not installed. Run:  pip install google-genai"
    api_key = (os.environ.get("GEMINI_API_KEY") or "").strip()
    if not api_key:
        return (
            "GEMINI_API_KEY is not configured in the environment. "
            "Set GEMINI_API_KEY and restart the application to enable AI Copilot."
        )
    try:
        note = AI_LANGUAGES.get(language, AI_LANGUAGES["English"])["note"]
        response = get_ai_client(api_key).models.generate_content(
            model=GEMINI_MODEL, contents=f"{prompt}\n\n{note}"
        )
        return (response.text or "No response returned.").strip()
    except Exception as exc:  # network / quota / API errors
        return f"AI Service Error: {exc}"


# ==============================================================================
# ACCESS CONTROL
# ==============================================================================
USERS = {
    "admin": {"password": os.environ.get("US_ADMIN_PASSWORD", "solar1234"), "role": "admin"},
    "user": {"password": os.environ.get("US_USER_PASSWORD", "1234"), "role": "user"},
}
# Pages hidden from each role (admin sees everything).
ROLE_BLOCKED_PAGES = {"user": {"Backup & Restore"}}


def current_role() -> str:
    return str(st.session_state.get("role", ""))


def allowed_pages(role: str) -> set[str]:
    return set(PAGES) - ROLE_BLOCKED_PAGES.get(role, set())


@lru_cache(maxsize=1)
def _login_mark_html() -> str:
    """Company logo for the sign-in page (falls back to the sun badge)."""
    try:
        import base64

        data = base64.b64encode(Path(LOGO_FILE).read_bytes()).decode()
        return f'<img src="data:image/jpeg;base64,{data}" style="height:110px;margin:0 auto 10px;display:block;border-radius:12px">'
    except OSError:
        return '<div class="us-login-mark">☀</div>'


def require_login() -> None:
    if st.session_state.get("authenticated") and st.session_state.get("role") in {u["role"] for u in USERS.values()}:
        return
    st.markdown(
        f"""<div class="us-login">{_login_mark_html()}
            <div class="us-login-name">UNIVERSAL SOLAR</div>
            <div class="us-login-sub">ENTERPRISE EPC &amp; ERP SUITE</div></div>""",
        unsafe_allow_html=True,
    )
    _, mid, _ = st.columns([1, 1.2, 1])
    with mid:
        if st.session_state.get("_login_lock", 0.0) > time.time():
            st.error("Too many wrong attempts. Please wait one minute and try again.")
            st.stop()
        st.markdown('<div class="us-login-note">Authorised staff only. Sign in to continue.</div>', unsafe_allow_html=True)
        with st.form("login_form"):
            username = st.text_input("Username")
            entered = st.text_input("Password", type="password")
            submitted = st.form_submit_button("Sign in", type="primary", **STRETCH)
        if submitted:
            name = username.strip().lower()
            account = USERS.get(name)
            # compare against a dummy value for unknown users so timing does not reveal valid names
            expected = account["password"] if account else "\x00"
            ok = hmac.compare_digest(entered.encode(), expected.encode()) and account is not None
            if ok:
                st.session_state["authenticated"] = True
                st.session_state["username"] = name
                st.session_state["role"] = account["role"]
                st.session_state["_login_fail"] = 0
                st.rerun()
            else:
                fails = int(st.session_state.get("_login_fail", 0)) + 1
                st.session_state["_login_fail"] = fails
                if fails >= 5:
                    st.session_state["_login_lock"] = time.time() + 60
                    st.session_state["_login_fail"] = 0
                time.sleep(1.0)  # slows down password guessing
                st.error("Incorrect username or password.")
    st.stop()


def logout() -> None:
    for k in ("authenticated", "username", "role", "active_page"):
        st.session_state.pop(k, None)
    st.rerun()


# ==============================================================================
# DATABASE
# ==============================================================================
COMMERCIAL_CATALOG = []  # Products are added manually by the user.


def get_conn() -> sqlite3.Connection:
    # Each app run gets its own connection; WAL + busy_timeout help concurrent users.
    conn = sqlite3.connect(DB_FILE, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 30000")
    conn.execute("PRAGMA synchronous = NORMAL")   # safe with WAL, far fewer fsyncs per write
    conn.execute("PRAGMA temp_store = MEMORY")
    conn.execute("PRAGMA cache_size = -20000")    # ~20 MB page cache per connection
    return conn


def backup_database() -> None:
    """Daily consistent snapshot using SQLite's backup API; prunes old snapshots."""
    try:
        if not os.path.exists(DB_FILE):
            return
        target = BACKUP_DIR / f"universal_solar_{date.today():%Y%m%d}.db"
        if not target.exists():
            src, dst = sqlite3.connect(DB_FILE), sqlite3.connect(target)
            try:
                src.backup(dst)
            finally:
                dst.close()
                src.close()
        cutoff = time.time() - BACKUP_RETENTION_DAYS * 86400
        for old in BACKUP_DIR.glob("universal_solar_*.db"):
            if old.stat().st_mtime < cutoff:
                old.unlink(missing_ok=True)
    except (OSError, sqlite3.Error):
        pass  # a failed backup must never stop the application


def backup_before_schema_migration() -> None:
    """Create a one-time, timestamped snapshot before applying a new schema version."""
    if not os.path.exists(DB_FILE):
        return
    src = sqlite3.connect(DB_FILE, timeout=30)
    dst = None
    try:
        tables = {
            row[0] for row in src.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        current_version = None
        if "app_meta" in tables:
            row = src.execute(
                "SELECT value FROM app_meta WHERE key = 'schema_version'"
            ).fetchone()
            current_version = row[0] if row else None
        if current_version == str(SCHEMA_VERSION):
            return
        target = BACKUP_DIR / (
            f"universal_solar_pre_migration_{datetime.now():%Y%m%d_%H%M%S}.db"
        )
        dst = sqlite3.connect(target)
        src.backup(dst)
    except sqlite3.Error:
        # Do not continue with a schema change if a pre-migration snapshot fails.
        raise
    finally:
        if dst is not None:
            dst.close()
        src.close()


def _add_missing_columns(cur: sqlite3.Cursor, table: str, columns: dict[str, str]) -> None:
    existing = {r["name"] for r in cur.execute(f"PRAGMA table_info({table})").fetchall()}
    for name, ddl in columns.items():
        if name not in existing:
            cur.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")


@st.cache_resource
def init_db() -> bool:
    """Create / migrate the schema. Cached so it runs once per server process, not per rerun."""
    backup_database()
    backup_before_schema_migration()
    conn = get_conn()
    cur = conn.cursor()

    cur.execute(
        """CREATE TABLE IF NOT EXISTS app_meta (key TEXT PRIMARY KEY, value TEXT)"""
    )
    cur.execute(
        """CREATE TABLE IF NOT EXISTS leads (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            client_name TEXT NOT NULL, phone TEXT, location TEXT,
            system_kw REAL DEFAULT 0, system_type TEXT,
            status TEXT DEFAULT 'New Lead', estimated_value REAL DEFAULT 0,
            notes TEXT DEFAULT '', created_at TEXT)"""
    )
    _add_missing_columns(cur, "leads", {"notes": "TEXT DEFAULT ''", "external_ref": "TEXT"})

    cur.execute(
        """CREATE TABLE IF NOT EXISTS inventory (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category TEXT NOT NULL, brand_model TEXT NOT NULL,
            watt REAL DEFAULT 0, unit TEXT DEFAULT 'Pieces',
            stock_qty REAL DEFAULT 0, min_alert_qty REAL DEFAULT 5,
            unit_cost REAL DEFAULT 0, per_watt_rate REAL DEFAULT 0, sale_price REAL DEFAULT 0)"""
    )
    _add_missing_columns(cur, "inventory", {"watt": "REAL DEFAULT 0", "per_watt_rate": "REAL DEFAULT 0"})

    # No sample products are inserted. The user maintains the catalogue manually.
    # A one-time cleanup is performed later, after all inventory-linked tables exist.
    cur.execute(
        """INSERT OR IGNORE INTO app_meta(key, value)
           VALUES ('catalog_seed_disabled_v1', '1')"""
    )

    cur.execute(
        """CREATE TABLE IF NOT EXISTS serials (
            id INTEGER PRIMARY KEY AUTOINCREMENT, item_name TEXT,
            serial_number TEXT UNIQUE NOT NULL, status TEXT DEFAULT 'Installed',
            assigned_project TEXT DEFAULT '', warranty_years INTEGER DEFAULT 10)"""
    )
    cur.execute(
        """CREATE TABLE IF NOT EXISTS projects (
            id INTEGER PRIMARY KEY AUTOINCREMENT, project_name TEXT NOT NULL, client_name TEXT,
            capacity_kw REAL DEFAULT 0, stage TEXT DEFAULT 'Material Dispatch',
            net_metering_status TEXT DEFAULT 'Pending', disco_name TEXT DEFAULT 'FESCO',
            net_metering_app_no TEXT DEFAULT '', contract_type TEXT DEFAULT 'With Material',
            per_watt_rate REAL DEFAULT 0, contract_amount REAL DEFAULT 0,
            electrical_cost REAL DEFAULT 0, mechanical_cost REAL DEFAULT 0,
            total_cost REAL DEFAULT 0, received_amount REAL DEFAULT 0, start_date TEXT)"""
    )
    _add_missing_columns(
        cur,
        "projects",
        {
            "contract_type": "TEXT DEFAULT 'With Material'",
            "per_watt_rate": "REAL DEFAULT 0",
            "disco_name": "TEXT DEFAULT 'FESCO'",
            "net_metering_app_no": "TEXT DEFAULT ''",
        },
    )
    cur.execute(
        """CREATE TABLE IF NOT EXISTS project_dispatches (
            id INTEGER PRIMARY KEY AUTOINCREMENT, dispatch_date TEXT NOT NULL,
            project_id INTEGER NOT NULL REFERENCES projects(id),
            inventory_id INTEGER NOT NULL REFERENCES inventory(id),
            item_name TEXT NOT NULL, quantity REAL NOT NULL, unit_cost REAL NOT NULL,
            total_cost REAL NOT NULL, cost_side TEXT DEFAULT 'Electrical', notes TEXT DEFAULT '')"""
    )
    cur.execute(
        """CREATE TABLE IF NOT EXISTS project_costing (
            project_id INTEGER PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
            electrical_labour REAL NOT NULL DEFAULT 0 CHECK(electrical_labour >= 0),
            mechanical_labour REAL NOT NULL DEFAULT 0 CHECK(mechanical_labour >= 0),
            other_cost REAL NOT NULL DEFAULT 0 CHECK(other_cost >= 0),
            welding_structure_cost REAL NOT NULL DEFAULT 0 CHECK(welding_structure_cost >= 0),
            notes TEXT DEFAULT '', updated_at TEXT)"""
    )
    _add_missing_columns(cur, "project_costing", {"welding_structure_cost": "REAL NOT NULL DEFAULT 0"})
    cur.execute(
        """CREATE TABLE IF NOT EXISTS project_extra_costs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            slot INTEGER NOT NULL CHECK(slot BETWEEN 1 AND 4),
            cost_name TEXT NOT NULL DEFAULT '',
            amount REAL NOT NULL DEFAULT 0 CHECK(amount >= 0),
            UNIQUE(project_id, slot))"""
    )
    cur.execute(
        """CREATE TABLE IF NOT EXISTS project_cost_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            inventory_id INTEGER NOT NULL REFERENCES inventory(id) ON DELETE RESTRICT,
            item_name TEXT NOT NULL,
            quantity REAL NOT NULL CHECK(quantity > 0),
            unit_rate REAL NOT NULL CHECK(unit_rate >= 0),
            UNIQUE(project_id, inventory_id))"""
    )
    cur.execute("CREATE INDEX IF NOT EXISTS idx_cost_items_project ON project_cost_items(project_id)")
    # Retire galvanized (GI) catalogue products unless referenced by historical dispatches.
    cur.execute(
        """DELETE FROM inventory
           WHERE (LOWER(brand_model) LIKE '%galvanized%'
                  OR LOWER(brand_model) LIKE 'gi %' OR LOWER(brand_model) LIKE '% gi %')
             AND NOT EXISTS (SELECT 1 FROM project_dispatches d WHERE d.inventory_id = inventory.id)
             AND NOT EXISTS (SELECT 1 FROM project_cost_items c WHERE c.inventory_id = inventory.id)"""
    )
    cur.execute(
        """CREATE TABLE IF NOT EXISTS transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT, tx_date TEXT, project_name TEXT,
            tx_type TEXT, cost_side TEXT, category TEXT, description TEXT, amount REAL DEFAULT 0,
            project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL)"""
    )
    _add_missing_columns(
        cur, "transactions",
        {"project_id": "INTEGER REFERENCES projects(id) ON DELETE SET NULL"},
    )
    # Attach legacy ledger rows only when the project name identifies exactly one project.
    # Ambiguous historical rows are left unlinked rather than being assigned incorrectly.
    cur.execute(
        """UPDATE transactions
           SET project_id = (
               SELECT MIN(p.id) FROM projects p
               WHERE LOWER(TRIM(p.project_name)) = LOWER(TRIM(transactions.project_name))
                 AND (SELECT COUNT(*) FROM projects x
                      WHERE LOWER(TRIM(x.project_name)) = LOWER(TRIM(transactions.project_name))) = 1
           )
           WHERE project_id IS NULL"""
    )
    cur.execute(
        """CREATE TABLE IF NOT EXISTS item_rate_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            inventory_id INTEGER REFERENCES inventory(id) ON DELETE SET NULL,
            item_name TEXT NOT NULL,
            rate_type TEXT NOT NULL CHECK(rate_type IN ('Market Purchase', 'Installed / Customer')),
            rate_date TEXT NOT NULL,
            quantity REAL NOT NULL CHECK(quantity > 0),
            unit_rate REAL NOT NULL CHECK(unit_rate >= 0),
            total_amount REAL NOT NULL CHECK(total_amount >= 0),
            supplier_or_party TEXT DEFAULT '',
            project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL,
            cost_side TEXT DEFAULT 'Electrical',
            reference TEXT DEFAULT '',
            notes TEXT DEFAULT '',
            created_at TEXT NOT NULL
        )"""
    )
    cur.execute("CREATE INDEX IF NOT EXISTS idx_item_rate_history_item ON item_rate_history(inventory_id)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_item_rate_history_project ON item_rate_history(project_id)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_item_rate_history_date ON item_rate_history(rate_date)")
    # Store module is optional (see page_store). Legacy sample balances are cleared exactly once, below.

    cur.execute(
        """CREATE TABLE IF NOT EXISTS invoices (
            id INTEGER PRIMARY KEY AUTOINCREMENT, invoice_number TEXT UNIQUE NOT NULL,
            client_name TEXT NOT NULL, client_phone TEXT DEFAULT '', issue_date TEXT NOT NULL,
            total_amount REAL NOT NULL DEFAULT 0, notes TEXT, status TEXT DEFAULT 'Unpaid',
            created_at TEXT, stock_deducted INTEGER NOT NULL DEFAULT 0)"""
    )
    _add_missing_columns(
        cur, "invoices",
        {"stock_deducted": "INTEGER NOT NULL DEFAULT 0", "client_phone": "TEXT DEFAULT ''",
         "source_quotation": "TEXT DEFAULT ''"},
    )
    if not cur.execute("SELECT 1 FROM app_meta WHERE key = 'store_legacy_reset_v1'").fetchone():
        cur.execute("UPDATE inventory SET stock_qty = 0, min_alert_qty = 0")
        cur.execute("UPDATE invoices SET stock_deducted = 0")
        cur.execute("INSERT INTO app_meta(key, value) VALUES ('store_legacy_reset_v1', '1')")
    cur.execute(
        """CREATE TABLE IF NOT EXISTS invoice_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT, invoice_id INTEGER NOT NULL,
            description TEXT NOT NULL, quantity REAL DEFAULT 0, unit_rate REAL DEFAULT 0,
            line_total REAL DEFAULT 0,
            FOREIGN KEY(invoice_id) REFERENCES invoices(id) ON DELETE CASCADE)"""
    )
    # Link invoice lines to stable inventory IDs. Historical rows are linked only when
    # the exact item name identifies one and only one catalogue row.
    _add_missing_columns(
        cur, "invoice_items",
        {"inventory_id": "INTEGER REFERENCES inventory(id) ON DELETE RESTRICT"},
    )
    cur.execute(
        """UPDATE invoice_items
           SET inventory_id = (
               SELECT MIN(i.id) FROM inventory i
               WHERE i.brand_model = invoice_items.description
                 AND (SELECT COUNT(*) FROM inventory x
                      WHERE x.brand_model = invoice_items.description) = 1
           )
           WHERE inventory_id IS NULL AND description != 'Other Charges'"""
    )
    cur.execute(
        """CREATE TABLE IF NOT EXISTS stock_movements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            inventory_id INTEGER REFERENCES inventory(id) ON DELETE SET NULL,
            item_name TEXT NOT NULL,
            movement_type TEXT NOT NULL,
            quantity_change REAL NOT NULL,
            balance_after REAL NOT NULL,
            unit_cost REAL DEFAULT 0,
            reference TEXT DEFAULT '',
            notes TEXT DEFAULT '',
            created_at TEXT NOT NULL)"""
    )
    cur.execute(
        """CREATE TABLE IF NOT EXISTS invoice_payments (
            id INTEGER PRIMARY KEY AUTOINCREMENT, invoice_id INTEGER NOT NULL,
            payment_date TEXT NOT NULL, amount REAL NOT NULL CHECK(amount > 0),
            payment_method TEXT, reference TEXT, notes TEXT, created_at TEXT,
            FOREIGN KEY(invoice_id) REFERENCES invoices(id) ON DELETE CASCADE)"""
    )
    cur.execute(
        """CREATE TABLE IF NOT EXISTS tickets (
            id INTEGER PRIMARY KEY AUTOINCREMENT, client_name TEXT, issue_desc TEXT,
            priority TEXT DEFAULT 'Normal', status TEXT DEFAULT 'Open',
            reported_date TEXT, external_ref TEXT)"""
    )
    _add_missing_columns(cur, "tickets", {"external_ref": "TEXT"})
    cur.execute(
        """CREATE TABLE IF NOT EXISTS quotations (
            id INTEGER PRIMARY KEY AUTOINCREMENT, quotation_no TEXT UNIQUE NOT NULL,
            client_name TEXT NOT NULL, client_phone TEXT DEFAULT '', issue_date TEXT NOT NULL,
            grand_total REAL NOT NULL DEFAULT 0, notes TEXT DEFAULT '',
            items_json TEXT NOT NULL, pdf_path TEXT DEFAULT '', created_at TEXT)"""
    )
    cur.execute(
        """CREATE TABLE IF NOT EXISTS letterheads (
            id INTEGER PRIMARY KEY AUTOINCREMENT, ref_no TEXT DEFAULT '', letter_date TEXT NOT NULL,
            to_name TEXT DEFAULT '', to_address TEXT DEFAULT '', subject TEXT DEFAULT '',
            body TEXT NOT NULL, signatory TEXT DEFAULT '', signatory_title TEXT DEFAULT '',
            show_header INTEGER NOT NULL DEFAULT 1, created_at TEXT, updated_at TEXT)"""
    )
    cur.execute(
        """CREATE TABLE IF NOT EXISTS notes (
            id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, body TEXT DEFAULT '',
            category TEXT NOT NULL DEFAULT 'General',
            project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL,
            remind_on TEXT, pinned INTEGER NOT NULL DEFAULT 0, is_done INTEGER NOT NULL DEFAULT 0,
            created_at TEXT, updated_at TEXT)"""
    )
    cur.execute("CREATE INDEX IF NOT EXISTS idx_notes_project ON notes(project_id)")
    cur.execute(
        """CREATE TABLE IF NOT EXISTS labour_teams (
            id INTEGER PRIMARY KEY AUTOINCREMENT, team_name TEXT NOT NULL,
            work_type TEXT NOT NULL, contact TEXT DEFAULT '', notes TEXT DEFAULT '')"""
    )
    cur.execute(
        """CREATE TABLE IF NOT EXISTS labour_contracts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id INTEGER NOT NULL REFERENCES projects(id),
            team_id INTEGER NOT NULL REFERENCES labour_teams(id),
            agreed_amount REAL NOT NULL CHECK(agreed_amount >= 0),
            agreed_on TEXT NOT NULL, notes TEXT DEFAULT '', UNIQUE(project_id, team_id))"""
    )
    _add_missing_columns(cur, "labour_contracts", {
        "unit_rate": "REAL NOT NULL DEFAULT 0",
        "quantity": "REAL NOT NULL DEFAULT 0",
        "rate_unit": "TEXT NOT NULL DEFAULT 'Fixed PKR'",
    })
    cur.execute(
        """CREATE TABLE IF NOT EXISTS labour_payments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id INTEGER NOT NULL REFERENCES projects(id),
            team_id INTEGER NOT NULL REFERENCES labour_teams(id),
            payment_date TEXT NOT NULL, amount REAL NOT NULL CHECK(amount > 0),
            method TEXT DEFAULT 'Cash', reference TEXT DEFAULT '', notes TEXT DEFAULT '')"""
    )
    cur.execute(
        """CREATE TABLE IF NOT EXISTS project_boq (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
            inventory_id INTEGER NOT NULL REFERENCES inventory(id) ON DELETE CASCADE,
            planned_qty REAL NOT NULL CHECK(planned_qty > 0),
            UNIQUE(project_id, inventory_id))"""
    )
    # Empty the old sample catalogue once, while preserving products referenced by
    # historical dispatches, project costing, BOQs, or invoices.
    if not cur.execute(
        "SELECT 1 FROM app_meta WHERE key = 'inventory_catalog_cleared_v1'"
    ).fetchone():
        cur.execute(
            """DELETE FROM inventory
               WHERE NOT EXISTS (
                   SELECT 1 FROM project_dispatches d
                   WHERE d.inventory_id = inventory.id
               )
               AND NOT EXISTS (
                   SELECT 1 FROM project_cost_items c
                   WHERE c.inventory_id = inventory.id
               )
               AND NOT EXISTS (
                   SELECT 1 FROM project_boq b
                   WHERE b.inventory_id = inventory.id
               )
               AND NOT EXISTS (
                   SELECT 1 FROM invoice_items ii
                   WHERE ii.inventory_id = inventory.id
               )"""
        )
        cur.execute(
            "INSERT INTO app_meta(key, value) VALUES ('inventory_catalog_cleared_v1', '1')"
        )
    for ddl in (
        "CREATE INDEX IF NOT EXISTS idx_labour_payments_project ON labour_payments(project_id)",
        "CREATE INDEX IF NOT EXISTS idx_labour_payments_pair ON labour_payments(project_id, team_id)",
        "CREATE INDEX IF NOT EXISTS idx_labour_payments_team ON labour_payments(team_id)",
        "CREATE INDEX IF NOT EXISTS idx_labour_contracts_pair ON labour_contracts(project_id, team_id)",
        "CREATE INDEX IF NOT EXISTS idx_tickets_status ON tickets(status)",
        "CREATE INDEX IF NOT EXISTS idx_inventory_category ON inventory(category)",
        "CREATE INDEX IF NOT EXISTS idx_invoice_items_invoice ON invoice_items(invoice_id)",
        "CREATE INDEX IF NOT EXISTS idx_invoice_payments_invoice ON invoice_payments(invoice_id)",
        "CREATE INDEX IF NOT EXISTS idx_dispatches_project ON project_dispatches(project_id)",
        "CREATE INDEX IF NOT EXISTS idx_invoice_items_inventory ON invoice_items(inventory_id)",
        "CREATE INDEX IF NOT EXISTS idx_stock_movements_inventory ON stock_movements(inventory_id)",
        "CREATE INDEX IF NOT EXISTS idx_stock_movements_date ON stock_movements(created_at)",
        "CREATE INDEX IF NOT EXISTS idx_transactions_project ON transactions(project_id)",
    ):
        cur.execute(ddl)
    cur.execute(
        """INSERT INTO app_meta(key, value) VALUES ('schema_version', ?)
           ON CONFLICT(key) DO UPDATE SET value = excluded.value""",
        (str(SCHEMA_VERSION),),
    )
    conn.commit()
    conn.close()
    return True


@st.cache_resource
def run_daily_backup(day: str) -> bool:
    """Runs once per calendar day per server process (init_db only runs at start-up)."""
    backup_database()
    daily = BACKUP_DIR / f"universal_solar_{day}.db"
    if daily.exists():
        copy_to_sync_folder(daily)
    return True


def sync_invoice_status(conn: sqlite3.Connection, invoice_id: int) -> None:
    """Keep invoices.status in step with recorded payments (call inside a transaction)."""
    paid = conn.execute(
        "SELECT COALESCE(SUM(amount), 0) FROM invoice_payments WHERE invoice_id = ?", (invoice_id,)
    ).fetchone()[0]
    total = conn.execute("SELECT total_amount FROM invoices WHERE id = ?", (invoice_id,)).fetchone()[0]
    conn.execute("UPDATE invoices SET status = ? WHERE id = ?", (invoice_status(total, paid), invoice_id))


def record_invoice_payment(
    conn: sqlite3.Connection,
    invoice_id: int,
    payment_date: date,
    amount: float,
    method: str,
    reference: str = "",
    notes: str = "",
) -> None:
    """Record a payment atomically and reject overpayment against the latest balance."""
    try:
        amount = float(amount)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Payment amount must be a positive number.") from exc
    if not math.isfinite(amount) or amount <= 0:
        raise ValueError("Payment amount must be a positive number.")
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        invoice = conn.execute(
            "SELECT total_amount FROM invoices WHERE id = ?", (int(invoice_id),)
        ).fetchone()
        if invoice is None:
            raise ValueError("The selected invoice no longer exists.")
        paid = float(conn.execute(
            "SELECT COALESCE(SUM(amount), 0) FROM invoice_payments WHERE invoice_id = ?",
            (int(invoice_id),),
        ).fetchone()[0])
        balance = max(0.0, float(invoice["total_amount"]) - paid)
        if amount > balance + 0.005:
            raise ValueError(f"Payment exceeds the latest outstanding balance of PKR {balance:,.2f}.")
        conn.execute(
            """INSERT INTO invoice_payments
               (invoice_id, payment_date, amount, payment_method, reference, notes, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (int(invoice_id), str(payment_date), amount, str(method), str(reference).strip(),
             str(notes).strip(), str(date.today())),
        )
        sync_invoice_status(conn, int(invoice_id))


def delete_invoice(conn: sqlite3.Connection, invoice_id: int) -> None:
    """Delete an invoice and its payments/lines. Stock it took from the store is put back."""
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        inv = conn.execute("SELECT invoice_number FROM invoices WHERE id = ?", (int(invoice_id),)).fetchone()
        if inv is None:
            raise ValueError("Invoice not found or already deleted. Refresh and try again.")
        restore_invoice_stock(conn, int(invoice_id), str(inv["invoice_number"]), "Invoice deleted")
        conn.execute("DELETE FROM invoices WHERE id = ?", (int(invoice_id),))


def get_invoice_register(conn: sqlite3.Connection) -> pd.DataFrame:
    df = pd.read_sql(
        """SELECT i.id, i.invoice_number, i.client_name, i.issue_date, i.total_amount,
                  COALESCE(SUM(p.amount), 0) AS amount_paid
           FROM invoices i LEFT JOIN invoice_payments p ON p.invoice_id = i.id
           GROUP BY i.id ORDER BY i.id DESC""",
        conn,
    )
    if not df.empty:
        df["balance_due"] = (df["total_amount"] - df["amount_paid"]).clip(lower=0)
        df["status"] = [invoice_status(t, p) for t, p in zip(df["total_amount"], df["amount_paid"])]
    return df


def _norm_col(name) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(name).lower()).strip()


def _pick(row: dict, *aliases: str) -> str:
    """First non-empty value among columns whose normalised header contains any alias."""
    for alias in aliases:
        for key, value in row.items():
            if alias in key and str(value).strip():
                return str(value).strip()
    return ""


def fetch_google_sheet(sheet_id: str = "") -> tuple[pd.DataFrame | None, str]:
    """Download a public Google Sheet (CSV export, 10 MB cap). Returns (dataframe, "") or (None, error)."""
    target_id = (sheet_id or GOOGLE_FORM_SHEET_ID).strip()
    if not target_id:
        return None, "Google Sheet ID not configured."
    if not re.fullmatch(r"[A-Za-z0-9_-]{10,200}", target_id):
        return None, "Invalid Google Sheet ID. Paste only the ID from its URL."
    try:
        with urlopen(f"https://docs.google.com/spreadsheets/d/{target_id}/export?format=csv", timeout=20) as response:
            payload = response.read(10_000_001)
        if len(payload) > 10_000_000:
            return None, "The Google Sheet export is larger than the 10 MB safety limit."
        if not payload:
            return None, "The Google Sheet export is empty."
        return pd.read_csv(BytesIO(payload), dtype=str, keep_default_na=False), ""
    except Exception as exc:
        return None, f"Unable to fetch Google Sheet (check sharing access and the Sheet ID): {exc}"


def sync_google_form_entries(conn: sqlite3.Connection, sheet_id: str = "") -> tuple[dict, bool, str]:
    """One Google Form / Sheet feeds both Leads and Complaints.

    A column whose header contains 'type', 'category' or 'request' decides the destination:
    text containing 'complaint', 'issue', 'problem' or 'service' -> Service Tickets, anything else -> Leads.
    Columns are found by header name (Timestamp, Name, Phone, Location, Details/Issue, Priority, Capacity kW),
    so their order in the sheet does not matter. Re-syncing never creates duplicates.
    """
    result = {"leads": 0, "complaints": 0, "skipped": 0}
    df_form, error = fetch_google_sheet(sheet_id)
    if df_form is None:
        return result, False, error
    if df_form.empty:
        return result, True, "Sync completed - no rows found."

    df_form.columns = [_norm_col(c) for c in df_form.columns]
    def _is_kind_col(c: str) -> bool:
        if "system" in c:
            return False
        return any(k in c for k in ("type", "category", "request", "enquiry", "inquiry", "purpose", "regarding"))

    kind_cols = [c for c in df_form.columns if _is_kind_col(c)]
    has_type = bool(kind_cols)
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        for _, series in df_form.iterrows():
            row = {k: str(v) for k, v in series.items()}
            timestamp = _pick(row, "timestamp") or str(series.iloc[0]).strip()
            name = _pick(row, "client", "name", "site", "company")
            phone = _pick(row, "phone", "mobile", "whatsapp", "contact")
            location = _pick(row, "location", "address", "city")
            details = _pick(row, "issue", "complaint", "problem", "detail", "requirement", "message", "note", "description")
            kind_text = next((row[c].strip().lower() for c in kind_cols if row[c].strip()), "")
            priority = _pick(row, "priority").title()
            if priority not in ("Normal", "Urgent", "Critical"):
                priority = "Normal"
            if not name:
                result["skipped"] += 1
                continue
            is_complaint = any(w in kind_text for w in ("complaint", "issue", "problem", "service", "fault"))
            if not has_type or not kind_text:
                is_complaint = False if has_type else bool(_pick(row, "issue", "complaint", "problem"))
            parsed = pd.to_datetime(timestamp, errors="coerce")
            rep_date = str(parsed.date()) if pd.notna(parsed) else str(date.today())
            kind = "C" if is_complaint else "L"
            fingerprint = hashlib.sha256("\x1f".join((kind, timestamp, name, details)).encode("utf-8", "replace")).hexdigest()
            ext_ref = f"GFORM_{fingerprint}"
            if is_complaint:
                legacy_ref = f"GFORM_{timestamp}_{name[:25]}"
                legacy_hash = "GFORM_" + hashlib.sha256("\x1f".join((timestamp, name, details)).encode("utf-8", "replace")).hexdigest()
                if conn.execute("SELECT 1 FROM tickets WHERE external_ref IN (?, ?, ?) LIMIT 1",
                                (ext_ref, legacy_ref, legacy_hash)).fetchone():
                    continue
                if not details:
                    result["skipped"] += 1
                    continue
                conn.execute(
                    "INSERT INTO tickets (client_name, issue_desc, priority, reported_date, external_ref) VALUES (?, ?, ?, ?, ?)",
                    (name, details, priority, rep_date, ext_ref),
                )
                result["complaints"] += 1
            else:
                if conn.execute("SELECT 1 FROM leads WHERE external_ref = ? LIMIT 1", (ext_ref,)).fetchone():
                    continue
                kw_text = _pick(row, "capacity", "kw", "size")
                try:
                    kw = float(re.sub(r"[^0-9.]", "", kw_text) or 0)
                except ValueError:
                    kw = 0.0
                sys_type = _pick(row, "system type", "system")
                conn.execute(
                    """INSERT INTO leads (client_name, phone, location, system_kw, system_type,
                                          status, estimated_value, notes, created_at, external_ref)
                       VALUES (?, ?, ?, ?, ?, 'New Lead', 0, ?, ?, ?)""",
                    (name, phone, location, kw, sys_type, details, rep_date, ext_ref),
                )
                result["leads"] += 1
    return result, True, f"Sync completed - {result['leads']} new lead(s), {result['complaints']} new complaint(s)."


# ==============================================================================
# BUSINESS LOGIC - rate tools, quotation -> invoice, project costing sheet
# ==============================================================================
def bulk_adjust_rates(conn: sqlite3.Connection, category: str, which: str, pct: float) -> int:
    """Raise/lower catalogue rates by a percentage. which = 'purchase', 'installed' or 'both'."""
    pct = float(pct)
    if which not in ("purchase", "installed", "both"):
        raise ValueError("Choose which rate to change.")
    if not math.isfinite(pct) or pct <= -100:
        raise ValueError("Percentage must be a finite number greater than -100.")
    factor = 1 + pct / 100
    where, params = ("", ()) if category == "All" else (" WHERE category = ?", (category,))
    with conn:
        if which in ("purchase", "both"):
            conn.execute(
                "UPDATE inventory SET unit_cost = ROUND(unit_cost * ?, 2), "
                "per_watt_rate = CASE WHEN watt > 0 THEN ROUND(ROUND(unit_cost * ?, 2) / watt, 2) ELSE 0 END" + where,
                (factor, factor, *params),
            )
        if which in ("installed", "both"):
            conn.execute("UPDATE inventory SET sale_price = ROUND(sale_price * ?, 2)" + where, (factor, *params))
        return int(conn.execute("SELECT COUNT(*) FROM inventory" + where, params).fetchone()[0])


def convert_quotation_to_invoice(conn: sqlite3.Connection, quote_id: int) -> str:
    """Create an unpaid invoice from a saved quotation (same lines, same inventory links)."""
    rec = conn.execute("SELECT * FROM quotations WHERE id = ?", (int(quote_id),)).fetchone()
    if rec is None:
        raise ValueError("Quotation not found. Refresh the register.")
    done = conn.execute("SELECT invoice_number FROM invoices WHERE source_quotation = ?", (rec["quotation_no"],)).fetchone()
    if done:
        raise ValueError(f"This quotation was already converted to invoice {done[0]}.")
    try:
        items = json.loads(rec["items_json"] or "[]")
    except (json.JSONDecodeError, TypeError):
        items = []
    if not items:
        raise ValueError("This quotation has no lines to convert.")
    valid_ids = {int(r[0]) for r in conn.execute("SELECT id FROM inventory").fetchall()}
    rows, total = [], 0.0
    for it in items:
        qty = float(it.get("Qty", 0) or 0)
        rate = float(it.get("Rate (PKR)", 0) or 0)
        amount = float(it.get("Amount (PKR)", qty * rate) or 0)
        inv_id = it.get("inventory_id")
        inv_id = int(inv_id) if inv_id is not None and int(inv_id) in valid_ids else None
        rows.append((str(it.get("Item", "")), qty, rate, amount, inv_id))
        total += amount
    number = f"INV-{date.today():%Y%m%d}-{uuid.uuid4().hex[:4].upper()}"
    notes = f"{str(rec['notes'] or '').strip()}\nConverted from quotation {rec['quotation_no']}".strip()
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.execute(
            """INSERT INTO invoices
               (invoice_number, client_name, client_phone, issue_date, total_amount, notes, status,
                created_at, stock_deducted, source_quotation)
               VALUES (?, ?, ?, ?, ?, ?, 'Unpaid', ?, 0, ?)""",
            (number, rec["client_name"], rec["client_phone"] or "", str(date.today()), total, notes,
             str(date.today()), rec["quotation_no"]),
        )
        conn.executemany(
            """INSERT INTO invoice_items (invoice_id, description, quantity, unit_rate, line_total, inventory_id)
               VALUES (?, ?, ?, ?, ?, ?)""",
            [(cur.lastrowid, *r) for r in rows],
        )
    return number


# ---- Project costing sheet ----------------------------------------------------
def compute_project_costing(
    capacity_watts: float, self_rate_per_watt: float, material_cost: float,
    electrical_labour: float, mechanical_labour: float, other_cost: float,
    welding_structure_cost: float = 0.0, include_materials: bool = True,
    named_extra_costs: list[dict] | None = None, civil_labour: float = 0.0,
) -> dict:
    """All project profit maths in one place.

    contract value = System Capacity in Watts x self rate (PKR/Watt)
    total cost     = applicable materials + welding + electrical labour + mechanical labour + other
    profit         = contract value - total cost
    """
    watts = max(float(capacity_watts or 0), 0.0)
    contract = watts * float(self_rate_per_watt or 0)
    civil = float(civil_labour or 0)
    labour = float(electrical_labour or 0) + float(mechanical_labour or 0) + civil
    welding = float(welding_structure_cost or 0)
    counted_material = float(material_cost or 0) if include_materials else 0.0
    named_extra_costs = named_extra_costs or []
    named_extra_total = sum(float(x.get("amount", 0) or 0) for x in named_extra_costs)
    other_total = float(other_cost or 0) + named_extra_total
    total = counted_material + welding + labour + other_total
    profit = contract - total

    def per_watt(x: float) -> float:
        return x / watts if watts > 0 else 0.0

    return {
        "watts": watts, "contract": contract, "material": counted_material,
        "material_recorded": float(material_cost or 0),
        "electrical": float(electrical_labour or 0), "mechanical": float(mechanical_labour or 0),
        "civil": civil, "labour": labour, "welding": welding, "other": other_total,
        "base_other": float(other_cost or 0), "named_extra_total": named_extra_total,
        "named_extra_costs": named_extra_costs,
        "total_cost": total, "profit": profit, "includes_materials": bool(include_materials),
        "margin_pct": profit / contract * 100 if contract > 0 else 0.0,
        "self_rate_pw": float(self_rate_per_watt or 0), "cost_pw": per_watt(total),
        "profit_pw": per_watt(profit), "material_pw": per_watt(float(material_cost or 0)),
        "electrical_pw": per_watt(float(electrical_labour or 0)),
        "mechanical_pw": per_watt(float(mechanical_labour or 0)),
        "civil_pw": per_watt(civil),
        "welding_pw": per_watt(welding), "other_pw": per_watt(other_total),
    }


def get_cost_items(conn: sqlite3.Connection, project_id: int) -> pd.DataFrame:
    return pd.read_sql(
        """SELECT c.id, COALESCE(i.category, 'Other') AS category, c.item_name, COALESCE(i.unit, '') AS unit,
                  c.quantity, c.unit_rate, ROUND(c.quantity * c.unit_rate, 2) AS amount,
                  COALESCE(i.unit_cost, 0) AS current_inventory_rate
           FROM project_cost_items c LEFT JOIN inventory i ON i.id = c.inventory_id
           WHERE c.project_id = ? ORDER BY category, c.item_name""",
        conn, params=(int(project_id),),
    )


def add_cost_item(conn: sqlite3.Connection, project_id: int, inventory_id: int, qty: float,
                  rate: float | None = None, mode: str = "add") -> None:
    """Attach an inventory product to a project's costing sheet.
    mode 'add' increases an existing line's quantity; 'set' replaces it (used by quotation import)."""
    qty = float(qty)
    if not math.isfinite(qty) or qty <= 0:
        raise ValueError("Quantity must be greater than zero.")
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        item = conn.execute("SELECT brand_model, unit_cost FROM inventory WHERE id = ?", (int(inventory_id),)).fetchone()
        if item is None:
            raise ValueError("Product no longer exists in inventory.")
        rate = float(item["unit_cost"] or 0) if rate is None else float(rate)
        if not math.isfinite(rate) or rate < 0:
            raise ValueError("Rate must be a valid non-negative amount.")
        qty_sql = "quantity + excluded.quantity" if mode == "add" else "excluded.quantity"
        rate_sql = "excluded.unit_rate" if mode == "add" else "unit_rate"
        conn.execute(
            f"""INSERT INTO project_cost_items (project_id, inventory_id, item_name, quantity, unit_rate)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(project_id, inventory_id)
                DO UPDATE SET quantity = {qty_sql}, unit_rate = {rate_sql}, item_name = excluded.item_name""",
            (int(project_id), int(inventory_id), str(item["brand_model"]), qty, rate),
        )


def apply_cost_item_grid(conn: sqlite3.Connection, project_id: int, original: pd.DataFrame, edited: pd.DataFrame):
    """Save quantity/rate edits and deletions from the costing-sheet material grid."""
    updated = deleted = 0
    problems: list[str] = []
    old_by_id = {int(r["id"]): r for _, r in original.iterrows()}
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        for _, new in edited.iterrows():
            try:
                line_id = int(new["id"])
            except (TypeError, ValueError):
                continue
            old = old_by_id.get(line_id)
            if old is None:
                continue
            if bool(new.get("Delete", False)):
                deleted += conn.execute(
                    "DELETE FROM project_cost_items WHERE id = ? AND project_id = ?", (line_id, int(project_id))
                ).rowcount
                continue
            try:
                qty = float(pd.to_numeric(new["quantity"], errors="raise"))
                rate = float(pd.to_numeric(new["unit_rate"], errors="raise"))
                if not (math.isfinite(qty) and math.isfinite(rate)) or qty <= 0 or rate < 0:
                    raise ValueError
            except (TypeError, ValueError, OverflowError):
                problems.append(f"'{old['item_name']}': quantity must be > 0 and rate must be a valid number - not saved.")
                continue
            if abs(qty - float(old["quantity"])) < 1e-9 and abs(rate - float(old["unit_rate"])) < 1e-9:
                continue
            updated += conn.execute(
                "UPDATE project_cost_items SET quantity = ?, unit_rate = ? WHERE id = ? AND project_id = ?",
                (qty, rate, line_id, int(project_id)),
            ).rowcount
    return updated, deleted, problems


def get_costing_extras(conn: sqlite3.Connection, project_id: int) -> dict:
    row = conn.execute(
        "SELECT electrical_labour, mechanical_labour, other_cost, notes, welding_structure_cost "
        "FROM project_costing WHERE project_id = ?",
        (int(project_id),),
    ).fetchone()
    if row is None:
        return {"electrical": 0.0, "mechanical": 0.0, "other": 0.0, "welding": 0.0, "notes": ""}
    return {"electrical": float(row["electrical_labour"] or 0),
            "mechanical": float(row["mechanical_labour"] or 0),
            "other": float(row["other_cost"] or 0),
            "welding": float(row["welding_structure_cost"] or 0),
            "notes": str(row["notes"] or "")}


def save_costing_extras(conn: sqlite3.Connection, project_id: int, electrical: float,
                        mechanical: float, other: float, notes: str = "", welding: float = 0.0) -> None:
    for label, v in (("Electrical labour", electrical), ("Mechanical labour", mechanical),
                     ("Welding structure", welding), ("Other cost", other)):
        if not math.isfinite(float(v)) or float(v) < 0:
            raise ValueError(f"{label} must be a valid non-negative amount.")
    with conn:
        conn.execute(
            """INSERT INTO project_costing
               (project_id, electrical_labour, mechanical_labour, other_cost, welding_structure_cost, notes, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(project_id) DO UPDATE SET
                   electrical_labour = excluded.electrical_labour,
                   mechanical_labour = excluded.mechanical_labour,
                   other_cost = excluded.other_cost,
                   welding_structure_cost = excluded.welding_structure_cost,
                   notes = excluded.notes, updated_at = excluded.updated_at""",
            (int(project_id), float(electrical), float(mechanical), float(other), float(welding), notes.strip(),
             datetime.now().isoformat(timespec="seconds")),
        )


def get_named_extra_costs(conn: sqlite3.Connection, project_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT slot, cost_name, amount FROM project_extra_costs WHERE project_id = ? ORDER BY slot",
        (int(project_id),),
    ).fetchall()
    by_slot = {int(r["slot"]): r for r in rows}
    return [
        {"slot": slot, "name": str(by_slot[slot]["cost_name"] or "") if slot in by_slot else "",
         "amount": float(by_slot[slot]["amount"] or 0) if slot in by_slot else 0.0}
        for slot in range(1, 5)
    ]


def save_named_extra_costs(conn: sqlite3.Connection, project_id: int, rows: list[dict]) -> None:
    if len(rows) != 4:
        raise ValueError("Exactly four extra cost rows are required.")
    clean = []
    for slot, row in enumerate(rows, 1):
        name = str(row.get("name", "")).strip()[:100]
        amount = float(row.get("amount", 0) or 0)
        if not math.isfinite(amount) or amount < 0:
            raise ValueError(f"Extra Cost {slot} must be a valid non-negative amount.")
        clean.append((int(project_id), slot, name, amount))
    with conn:
        conn.executemany(
            """INSERT INTO project_extra_costs (project_id, slot, cost_name, amount)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(project_id, slot) DO UPDATE SET
                 cost_name = excluded.cost_name, amount = excluded.amount""",
            clean,
        )


def labour_module_totals(conn: sqlite3.Connection, project_id: int) -> dict:
    """Agreed / paid labour for a project from the Labour Management module, by work category."""
    agreed = dict(conn.execute(
        """SELECT t.work_type, COALESCE(SUM(lc.agreed_amount), 0) FROM labour_contracts lc
           JOIN labour_teams t ON t.id = lc.team_id WHERE lc.project_id = ? GROUP BY t.work_type""",
        (int(project_id),),
    ).fetchall())
    paid = dict(conn.execute(
        """SELECT t.work_type, COALESCE(SUM(lp.amount), 0) FROM labour_payments lp
           JOIN labour_teams t ON t.id = lp.team_id WHERE lp.project_id = ? GROUP BY t.work_type""",
        (int(project_id),),
    ).fetchall())
    return {"agreed": agreed, "paid": paid}


def costing_summary_df(calc: dict) -> pd.DataFrame:
    def share(x: float) -> float:
        return round(x / calc["total_cost"] * 100, 1) if calc["total_cost"] > 0 else 0.0

    rows = [
        ("Materials (from Inventory)" if calc["includes_materials"] else "Materials (client supplied / excluded)",
         calc["material"], calc["material_pw"], share(calc["material"])),
        ("Electrical Labour", calc["electrical"], calc["electrical_pw"], share(calc["electrical"])),
        ("Mechanical Labour", calc["mechanical"], calc["mechanical_pw"], share(calc["mechanical"])),
        ("Civil Labour", calc.get("civil", 0.0), calc.get("civil_pw", 0.0), share(calc.get("civil", 0.0))),
        ("Welding / Structure", calc["welding"], calc["welding_pw"], share(calc["welding"])),
        ("Other Costs", calc.get("base_other", calc["other"]),
         calc.get("base_other", calc["other"]) / calc["watts"] if calc["watts"] > 0 else 0.0,
         share(calc.get("base_other", calc["other"]))),
        *[(str(x.get("name") or f"Extra Cost {i+1}"), float(x.get("amount", 0) or 0),
           float(x.get("amount", 0) or 0) / calc["watts"] if calc["watts"] > 0 else 0.0,
           share(float(x.get("amount", 0) or 0)))
          for i, x in enumerate(calc.get("named_extra_costs", [])) if str(x.get("name", "")).strip() or float(x.get("amount", 0) or 0) > 0],
        ("TOTAL COST", calc["total_cost"], calc["cost_pw"], 100.0 if calc["total_cost"] > 0 else 0.0),
        ("Contract Value (Self Rate x Watts)", calc["contract"], calc["self_rate_pw"], None),
        ("NET PROFIT", calc["profit"], calc["profit_pw"], None),
    ]
    return pd.DataFrame(rows, columns=["Item", "Amount (PKR)", "Per Watt (PKR)", "Cost Share %"])


# ==============================================================================
# PDF BUILDER
# ==============================================================================
def _fit(pdf: FPDF, text, width: float) -> str:
    s = pdf_safe(text)
    if pdf.get_string_width(s) <= width - 2:
        return s
    while s and pdf.get_string_width(s + "...") > width - 2:
        s = s[:-1]
    return s.rstrip() + "..."


PDF_NAVY = (16, 36, 58)
PDF_GREEN = (63, 141, 88)
PDF_GOLD = (240, 185, 75)
PDF_SOFT = (243, 246, 250)
PDF_LINE = (222, 228, 235)
PDF_MUTED = (110, 123, 138)
PDF_RED = (192, 57, 43)
PDF_INK = (30, 40, 52)


class _DocPDF(FPDF):
    """FPDF with a branded footer repeated on every page."""

    def footer(self) -> None:
        self.set_y(-14)
        self.set_draw_color(*PDF_LINE)
        self.line(10, self.get_y(), 200, self.get_y())
        self.set_font("Helvetica", "", 8)
        self.set_text_color(*PDF_MUTED)
        self.cell(150, 6, pdf_safe(f"{COMPANY_NAME}  |  {COMPANY_EMAIL}  |  {COMPANY_PHONE}"), align="L")
        self.cell(40, 6, f"Page {self.page_no()}", align="R")


@lru_cache(maxsize=1)
def _logo_bg_color() -> tuple[int, int, int] | None:
    """Background colour of the logo image (sampled at its four corners), so the
    header band can match it exactly. Returns None if the corners disagree."""
    try:
        from PIL import Image

        with Image.open(LOGO_FILE) as im:
            im = im.convert("RGB")
            w, h = im.size
            pts = [im.getpixel(p) for p in ((2, 2), (w - 3, 2), (2, h - 3), (w - 3, h - 3))]
        avg = tuple(sum(c[i] for c in pts) // 4 for i in range(3))
        if max(abs(c[i] - avg[i]) for c in pts for i in range(3)) > 40:
            return None
        return avg  # type: ignore[return-value]
    except Exception:
        return None


def _draw_header(pdf: FPDF, title: str, subtitle: str = "") -> None:
    """Brand band with logo, company details and the document title.
    The band takes the logo's own background colour so the logo never sits in a coloured box."""
    has_logo = os.path.exists(LOGO_FILE)
    band = (_logo_bg_color() if has_logo else None) or PDF_NAVY
    light = (0.299 * band[0] + 0.587 * band[1] + 0.114 * band[2]) > 150
    ink = PDF_NAVY if light else (255, 255, 255)
    soft_ink = PDF_MUTED if light else (210, 222, 233)
    accent = PDF_GREEN if light else PDF_GOLD

    pdf.set_fill_color(*band)
    pdf.rect(0, 0, 210, 40, style="F")
    pdf.set_fill_color(*PDF_GOLD)
    pdf.rect(0, 40, 210, 2.2, style="F")
    text_x = 12.0
    if has_logo:
        try:
            try:
                pdf.image(LOGO_FILE, x=10, y=4, w=36, h=32, keep_aspect_ratio=True)
            except TypeError:  # older fpdf2 without keep_aspect_ratio
                pdf.image(LOGO_FILE, x=10, y=4, h=32)
            text_x = 50.0
        except Exception:
            text_x = 12.0
    pdf.set_text_color(*ink)
    pdf.set_font("Helvetica", "B", 19)
    pdf.set_xy(text_x, 10)
    pdf.cell(66, 9, COMPANY_NAME)
    pdf.set_font("Helvetica", "", 8.5)
    pdf.set_text_color(*accent)
    pdf.set_xy(text_x, 19.5)
    pdf.cell(66, 5, "Solar EPC & Energy Solutions")
    pdf.set_text_color(*soft_ink)
    pdf.set_xy(text_x, 26)
    pdf.cell(66, 4.5, pdf_safe(COMPANY_EMAIL))
    pdf.set_xy(text_x, 30.5)
    pdf.cell(66, 4.5, pdf_safe(COMPANY_PHONE))

    t = pdf_safe(title).upper()
    pdf.set_font("Helvetica", "B", 22 if len(t) <= 10 else 16 if len(t) <= 16 else 11)
    pdf.set_text_color(*accent)
    pdf.set_xy(120, 11)
    pdf.cell(80, 10, _fit(pdf, t, 80), align="R")
    if subtitle:
        pdf.set_font("Helvetica", "", 9.5)
        pdf.set_text_color(*ink)
        pdf.set_xy(120, 22)
        pdf.cell(80, 5, _fit(pdf, subtitle, 80), align="R")
    pdf.set_text_color(*PDF_INK)
    pdf.set_xy(10, 50)


def build_pdf_bytes(
    doc_title: str,
    client_name: str,
    rows: list[tuple[str, float, float, float]],
    grand_total: float,
    notes: str = "",
    document_no: str = "",
    client_phone: str = "",
    doc_date: date | None = None,
    show_amounts: bool = True,
    paid_amount: float | None = None,
    amount_due: float | None = None,
) -> bytes:
    pdf = _DocPDF()
    pdf.set_auto_page_break(auto=True, margin=20)
    pdf.add_page()
    kind = doc_title.lower()
    is_commercial = kind in ("invoice", "quotation")
    _draw_header(pdf, doc_title, f"No: {document_no}" if document_no else "")

    # --- client / date panels
    y0 = 50.0
    pdf.set_fill_color(*PDF_SOFT)
    pdf.rect(10, y0, 92, 27, style="F")
    pdf.rect(108, y0, 92, 27, style="F")
    pdf.set_fill_color(*PDF_GREEN)
    pdf.rect(10, y0, 1.6, 27, style="F")
    pdf.rect(108, y0, 1.6, 27, style="F")
    label = {"invoice": "BILLED TO", "quotation": "PREPARED FOR"}.get(kind, "CLIENT")
    pdf.set_text_color(*PDF_MUTED)
    pdf.set_font("Helvetica", "B", 7.5)
    pdf.set_xy(15, y0 + 3)
    pdf.cell(84, 4, label)
    pdf.set_text_color(*PDF_NAVY)
    pdf.set_font("Helvetica", "B", 12)
    pdf.set_xy(15, y0 + 8.5)
    pdf.cell(84, 6, _fit(pdf, client_name, 84))
    if client_phone:
        pdf.set_font("Helvetica", "", 9.5)
        pdf.set_text_color(*PDF_MUTED)
        pdf.set_xy(15, y0 + 16)
        pdf.cell(84, 5, pdf_safe(f"Phone: {client_phone}"))

    def kv(y: float, key: str, value: str) -> None:
        pdf.set_xy(113, y)
        pdf.set_font("Helvetica", "B", 7.5)
        pdf.set_text_color(*PDF_MUTED)
        pdf.cell(32, 4, key)
        pdf.set_xy(143, y - 0.8)
        pdf.set_font("Helvetica", "B", 10)
        pdf.set_text_color(*PDF_NAVY)
        pdf.cell(54, 5.5, _fit(pdf, value, 54))

    kv(y0 + 4, "DATE", str(doc_date or date.today()))
    if document_no:
        kv(y0 + 11.5, "DOCUMENT NO", str(document_no))
    if show_amounts:
        kv(y0 + 19, "CURRENCY", "PKR (Pakistani Rupee)")

    # --- line items
    widths = (92, 23, 35, 40) if show_amounts else (150, 40)
    heads = (
        [("DESCRIPTION", "L"), ("QTY", "C"), ("RATE (PKR)", "R"), ("AMOUNT (PKR)", "R")]
        if show_amounts else [("DESCRIPTION", "L"), ("QTY", "C")]
    )

    def table_header() -> None:
        pdf.set_fill_color(*PDF_NAVY)
        pdf.set_text_color(255, 255, 255)
        pdf.set_font("Helvetica", "B", 9)
        for i, (head, align) in enumerate(heads):
            if i == len(heads) - 1:
                pdf.cell(widths[i], 8, head, align=align, fill=True, new_x="LMARGIN", new_y="NEXT")
            else:
                pdf.cell(widths[i], 8, head, align=align, fill=True)

    pdf.set_xy(10, y0 + 27 + 8)
    table_header()
    pdf.set_draw_color(*PDF_LINE)
    for idx, (desc, qty, rate, total) in enumerate(rows):
        if pdf.get_y() + 8 > pdf.h - 24:
            pdf.add_page()
            pdf.set_y(15)
            table_header()
            pdf.set_draw_color(*PDF_LINE)
        pdf.set_fill_color(*(PDF_SOFT if idx % 2 else (255, 255, 255)))
        pdf.set_text_color(*PDF_INK)
        pdf.set_font("Helvetica", "", 9.5)
        pdf.cell(widths[0], 8, _fit(pdf, desc, widths[0]), border="B", fill=True)
        if show_amounts:
            pdf.cell(widths[1], 8, f"{qty:g}", border="B", align="C", fill=True)
            pdf.cell(widths[2], 8, f"{rate:,.0f}", border="B", align="R", fill=True)
            pdf.cell(widths[3], 8, f"{total:,.0f}", border="B", align="R", fill=True, new_x="LMARGIN", new_y="NEXT")
        else:
            pdf.cell(widths[1], 8, f"{qty:g}", border="B", align="C", fill=True, new_x="LMARGIN", new_y="NEXT")

    # --- totals
    if show_amounts:
        pdf.ln(3)

        def total_row(text: str, value: str, fill: tuple, ink: tuple = (255, 255, 255), size: float = 10.5, h: float = 9) -> None:
            if pdf.get_y() + h > pdf.h - 24:
                pdf.add_page()
                pdf.set_y(15)
            pdf.set_x(100)
            pdf.set_fill_color(*fill)
            pdf.set_text_color(*ink)
            pdf.set_font("Helvetica", "B", size)
            pdf.cell(55, h, text, align="R", fill=True)
            pdf.cell(45, h, value, align="R", fill=True, new_x="LMARGIN", new_y="NEXT")

        if paid_amount is None:
            total_row("GRAND TOTAL", f"PKR {grand_total:,.0f}", PDF_GREEN, size=11.5, h=10)
        else:
            due = amount_due if amount_due is not None else max(0.0, grand_total - paid_amount)
            total_row("GRAND TOTAL", f"PKR {grand_total:,.0f}", PDF_NAVY)
            total_row("PAID", f"PKR {paid_amount:,.0f}", PDF_SOFT, PDF_NAVY, size=10, h=8)
            total_row("AMOUNT DUE", f"PKR {due:,.0f}", PDF_GREEN if due <= 0.005 else PDF_RED, size=11.5, h=10)

    # --- notes
    if notes:
        if pdf.get_y() > pdf.h - 60:
            pdf.add_page()
            pdf.set_y(15)
        pdf.ln(7)
        pdf.set_text_color(*PDF_NAVY)
        pdf.set_font("Helvetica", "B", 9.5)
        pdf.cell(0, 6, "NOTES & TERMS", new_x="LMARGIN", new_y="NEXT")
        pdf.set_draw_color(*PDF_GOLD)
        pdf.set_line_width(0.6)
        pdf.line(10, pdf.get_y(), 32, pdf.get_y())
        pdf.set_line_width(0.2)
        pdf.ln(2)
        pdf.set_font("Helvetica", "", 9)
        pdf.set_text_color(70, 80, 92)
        for part in [p.strip() for p in str(notes).split(" | ") if p.strip()]:
            pdf.multi_cell(0, 5, pdf_safe(f"- {part}"), new_x="LMARGIN", new_y="NEXT")

    # --- bank details + signatures
    if show_amounts and is_commercial:
        bank_lines = [f"{k}: {v}" for k, v in BANK_DETAILS.items() if str(v).strip()]
        if bank_lines:
            box_h = 10 + 5 * len(bank_lines)
            if pdf.get_y() + box_h + 8 > pdf.h - 24:
                pdf.add_page()
                pdf.set_y(15)
            pdf.ln(6)
            y = pdf.get_y()
            pdf.set_fill_color(*PDF_SOFT)
            pdf.rect(10, y, 110, box_h, style="F")
            pdf.set_xy(14, y + 2.5)
            pdf.set_font("Helvetica", "B", 8.5)
            pdf.set_text_color(*PDF_MUTED)
            pdf.cell(100, 4, "PAYMENT DETAILS")
            pdf.set_font("Helvetica", "", 9.5)
            pdf.set_text_color(*PDF_INK)
            for n, line in enumerate(bank_lines):
                pdf.set_xy(14, y + 8 + 5 * n)
                pdf.cell(104, 5, pdf_safe(line))
            pdf.set_y(y + box_h)

    if is_commercial or "certificate" in kind:
        if pdf.get_y() > pdf.h - 52:
            pdf.add_page()
            pdf.set_y(15)
        pdf.ln(20)
        y = pdf.get_y()
        pdf.set_draw_color(*PDF_MUTED)
        pdf.set_font("Helvetica", "", 8.5)
        pdf.set_text_color(*PDF_MUTED)
        if is_commercial:
            pdf.line(10, y, 75, y)
            pdf.set_xy(10, y + 1)
            pdf.cell(65, 5, "Customer Signature", align="C")
        pdf.line(135, y, 200, y)
        pdf.set_xy(135, y + 1)
        pdf.cell(65, 5, f"Authorized Signature - {COMPANY_NAME.title()}", align="C")

    return bytes(pdf.output())


# ==============================================================================
# INVOICE / QUOTATION BUILDER
# ==============================================================================
_STALE_NOTE_PREFIXES = ("Paid: PKR", "Amount Due", "Due Date:", "PO No:")


def clean_notes(notes) -> str:
    """Drop stale summary fragments (old paid/due text and the retired Due Date / PO No lines)."""
    return " | ".join(
        s.strip() for s in str(notes or "").split(" | ")
        if s.strip() and not s.strip().startswith(_STALE_NOTE_PREFIXES)
    )


def compose_notes(terms: str, other_info: str) -> str:
    parts = [terms.strip()]
    if other_info.strip():
        parts.append(f"Info: {other_info.strip()}")
    return " | ".join(p for p in parts if p)


def save_invoice(conn: sqlite3.Connection, d: dict) -> None:
    """Save invoice, line items and opening payment. With Store Management ON, catalogue items leave the store."""
    number = str(d.get("number", "")).strip()
    customer = str(d.get("customer", "")).strip()
    if not number or not customer:
        raise ValueError("Invoice number and customer name are required.")
    try:
        total = float(d["grand_total"])
        paid = float(d["paid"])
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Invoice amounts must be valid numbers.") from exc
    if not math.isfinite(total) or total < 0 or not math.isfinite(paid) or paid < 0:
        raise ValueError("Invoice totals and payments must be finite non-negative numbers.")
    if paid > total + 0.005:
        raise ValueError("Initial payment cannot exceed the invoice total.")
    item_rows = []
    for line in d.get("lines", []):
        try:
            qty, rate = float(line["qty"]), float(line["rate"])
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise ValueError("Every invoice line must have a valid quantity and rate.") from exc
        if not math.isfinite(qty) or qty <= 0 or not math.isfinite(rate) or rate < 0:
            raise ValueError("Invoice quantities must be positive and rates cannot be negative.")
        item_rows.append((
            line["name"], qty, rate, float(line.get("total", qty * rate)),
            int(line["id"]) if line.get("id") is not None else None,
        ))
    if len(d.get("pdf_rows", [])) > len(d.get("lines", [])):
        desc, qty, rate, amount = d["pdf_rows"][-1]
        item_rows.append((str(desc), float(qty), float(rate), float(amount), None))

    with conn:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.execute(
            """INSERT INTO invoices
               (invoice_number, client_name, client_phone, issue_date, total_amount, notes, status, created_at, stock_deducted)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)""",
            (number, customer, d.get("customer_phone", ""), str(d["date"]), total,
             d["notes"], invoice_status(total, paid), str(date.today())),
        )
        invoice_id = cur.lastrowid
        conn.executemany(
            """INSERT INTO invoice_items
               (invoice_id, description, quantity, unit_rate, line_total, inventory_id)
               VALUES (?, ?, ?, ?, ?, ?)""",
            [(invoice_id, *row) for row in item_rows],
        )
        deduct_invoice_stock(conn, invoice_id, number)
        if paid > 0:
            conn.execute(
                """INSERT INTO invoice_payments
                   (invoice_id, payment_date, amount, payment_method, reference, notes, created_at)
                   VALUES (?, ?, ?, ?, ?, 'Initial payment at invoice creation', ?)""",
                (invoice_id, str(d["date"]), paid, d.get("initial_payment_method", "Cash"),
                 d.get("initial_payment_reference", "") or number, str(date.today())),
            )


def save_quotation(conn: sqlite3.Connection, d: dict, pdf_bytes: bytes, pdf_path: Path) -> None:
    """Save quotation lines and PDF; quotations never affect quantities or stock."""
    items = [
        {
            "Item": str(line["name"]),
            "Qty": float(line["qty"]),
            "Rate (PKR)": float(line["rate"]),
            "Amount (PKR)": float(line["total"]),
            "inventory_id": int(line["id"]) if line.get("id") is not None else None,
        }
        for line in d.get("lines", [])
    ]
    if len(d.get("pdf_rows", [])) > len(d.get("lines", [])):
        a, b, c, total = d["pdf_rows"][-1]
        items.append({"Item": str(a), "Qty": float(b), "Rate (PKR)": float(c), "Amount (PKR)": float(total), "inventory_id": None})
    with conn:
        conn.execute(
            """INSERT INTO quotations
               (quotation_no, client_name, client_phone, issue_date, grand_total, notes, items_json, pdf_path, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (d["number"], d["customer"], d.get("customer_phone", ""), str(d["date"]),
             d["grand_total"], d["notes"], json.dumps(items), str(pdf_path), str(date.today())),
        )
    try:
        pdf_path.write_bytes(pdf_bytes)
    except OSError:
        pass  # PDF can be rebuilt from items_json on demand


def render_doc_builder(conn: sqlite3.Connection, doc_type: str) -> None:
    is_invoice = doc_type == "Invoice"
    p = "inv_ui" if is_invoice else "qt_ui"
    pdf_key = f"pdf_{p}"

    # Streamlit forgets widget values when you leave a page; keep a copy so a half-filled
    # invoice/quotation survives switching to another module and back.
    keep = st.session_state.setdefault("_builder_keep", {})
    if st.session_state.pop(f"reset_{p}", False):
        # Reset all builder widgets after a successful save (must happen before widgets are created).
        for k in [k for k in st.session_state if k.startswith(f"{p}_")]:
            del st.session_state[k]
        for k in [k for k in keep if k.startswith(f"{p}_")]:
            del keep[k]
    else:
        for k, v in list(keep.items()):
            if k.startswith(f"{p}_"):
                st.session_state.setdefault(k, v)

    def _wv(key: str, default):
        """Pass value= only when no state exists yet (avoids Streamlit's default-vs-state warning)."""
        return {} if key in st.session_state else {"value": default}

    code = "INV" if is_invoice else "QT"
    defaults = {
        f"{p}_no": f"{code}-{date.today():%Y%m%d}-{uuid.uuid4().hex[:4].upper()}",
        f"{p}_info": "",
        f"{p}_cust": "",
        f"{p}_phone": "",
        f"{p}_other": 0.0,
        f"{p}_terms": "Standard warranty applies. Prices in PKR.",
        f"{p}_paid": 0.0,
        f"{p}_pay_method": "Cash",
        f"{p}_pay_ref": "",
    }
    for k, v in defaults.items():
        st.session_state.setdefault(k, v)

    st.markdown(
        f"""<div class="us-banner"><div>
            <p class="us-banner-title">Make {doc_type}</p>
            <p class="us-banner-sub">Universal Solar • {doc_type} Builder</p></div>
            <span style="font-size:.85rem;color:#e4e4e7;">{datetime.now():%d-%m-%Y}</span></div>""",
        unsafe_allow_html=True,
    )

    with st.container(border=True):
        m1, m2 = st.columns(2)
        doc_date = m1.date_input(f"{doc_type} Date", key=f"{p}_date", **_wv(f"{p}_date", date.today()))
        doc_no = m2.text_input(f"{doc_type} No", key=f"{p}_no")
        other_info = st.text_input(
            "Other Info:", placeholder="Site address, reference, or note...", key=f"{p}_info"
        )

    heading = "BILL TO (CUSTOMER)" if is_invoice else "TO (CUSTOMER)"
    section_card(heading, "Enter the customer name and phone number for the document.")
    c_customer, c_phone = st.columns(2)
    customer = c_customer.text_input(
        "Customer / Company Name *", placeholder="e.g. Ali Traders", key=f"{p}_cust"
    )
    customer_phone = c_phone.text_input(
        "Phone / WhatsApp", placeholder="e.g. 0300-1234567", key=f"{p}_phone"
    )

    section_card("PRODUCTS", "Select catalogue products and set the document quantity & rate. Remove a selected product with the × on its selection chip before generating.")
    inv_df = pd.read_sql(
        "SELECT id, category, brand_model, unit, sale_price FROM inventory ORDER BY category, brand_model",
        conn,
    )
    lines: list[dict] = []
    if inv_df.empty:
        st.info("No products in the catalogue yet. Add products in the Inventory tab first.")
    else:
        items = {int(r.id): r for r in inv_df.itertuples()}

        def fmt(item_id: int) -> str:
            r = items[item_id]
            return f"{r.brand_model} ({r.unit}) — Installed rate PKR {r.sale_price:,.0f}"

        chosen = st.multiselect("Choose Products", list(items), format_func=fmt, key=f"{p}_prod")
        for item_id in chosen:
            r = items[item_id]
            c_qty, c_rate, c_amt = st.columns([1.2, 1.5, 1.3])
            qty = c_qty.number_input(
                f"Qty ({r.unit}) • {r.brand_model}", min_value=0.01, step=1.0, key=f"{p}_q_{item_id}",
                **_wv(f"{p}_q_{item_id}", 1.0),
            )
            rate = c_rate.number_input(
                f"Rate (Rs) • {r.brand_model}", min_value=0.0, step=500.0,
                key=f"{p}_r_{item_id}", **_wv(f"{p}_r_{item_id}", float(r.sale_price)),
            )
            total = float(qty) * float(rate)
            c_amt.metric("Line Total", f"Rs{total:,.0f}")
            lines.append(
                {"id": item_id, "name": str(r.brand_model), "qty": float(qty), "rate": float(rate), "total": total}
            )

    section_card("OTHER CHARGE", "Transport, installation or any extra charge")
    other_charge = st.number_input("Other Charge (Rs)", min_value=0.0, step=5000.0, key=f"{p}_other")

    section_card("TERMS & CONDITIONS", "Warranty, delivery & payment terms")
    terms = st.text_area("Terms & Conditions", height=80, key=f"{p}_terms")

    paid = 0.0
    initial_payment_method, initial_payment_reference = "Cash", ""
    if is_invoice:
        section_card("PAID INFO", "Advance / amount already received (optional)")
        p1, p2, p3 = st.columns(3)
        paid = p1.number_input("Paid Amount (PKR)", min_value=0.0, step=5000.0, key=f"{p}_paid")
        initial_payment_method = p2.selectbox(
            "Initial Payment Method", PAYMENT_METHODS, key=f"{p}_pay_method"
        )
        initial_payment_reference = p3.text_input(
            "Payment / Cheque Reference", key=f"{p}_pay_ref"
        )

    subtotal = sum(ln["total"] for ln in lines)
    grand_total = subtotal + float(other_charge)
    amount_due = max(0.0, grand_total - float(paid)) if is_invoice else grand_total
    st.markdown(
        f"""<div class="us-due-bar"><div><p class="us-due-label">Amount Due</p>
            <p class="us-due-amount">Rs{amount_due:,.0f}</p></div>
            <div style="text-align:right;font-size:.82rem;color:#e4e4e7;">
            Total: <strong>Rs{grand_total:,.0f}</strong></div></div>""",
        unsafe_allow_html=True,
    )

    for k in [k for k in st.session_state if k.startswith(f"{p}_") and not k.endswith("_btn")]:
        keep[k] = st.session_state[k]

    if st.button("Generate", type="primary", key=f"{p}_generate_btn", **STRETCH):
        problems = []
        if not customer.strip():
            problems.append("Please enter the customer name.")
        if not doc_no.strip():
            problems.append(f"Please enter a {doc_type} number.")
        if not lines and other_charge <= 0:
            problems.append("Select at least one product or enter an Other Charge.")
        if is_invoice and paid > grand_total + 0.005:
            problems.append("Paid amount cannot exceed the invoice total.")
        if problems:
            for msg in problems:
                st.error(msg)
        else:
            pdf_rows = [(ln["name"], ln["qty"], ln["rate"], ln["total"]) for ln in lines]
            if other_charge > 0:
                pdf_rows.append(("Other Charges", 1.0, float(other_charge), float(other_charge)))
            doc = {
                "number": doc_no.strip(), "customer": customer.strip(),
                "customer_phone": customer_phone.strip(), "date": doc_date,
                "lines": lines, "pdf_rows": pdf_rows, "grand_total": float(grand_total),
                "paid": float(paid),
                "initial_payment_method": initial_payment_method,
                "initial_payment_reference": initial_payment_reference.strip(),
                "notes": compose_notes(terms, other_info),
            }
            pdf_bytes = build_pdf_bytes(
                doc_title=doc_type, client_name=doc["customer"], rows=pdf_rows, grand_total=doc["grand_total"],
                notes=doc["notes"], document_no=doc["number"], doc_date=doc_date,
                client_phone=doc["customer_phone"],
                paid_amount=doc["paid"] if is_invoice else None,
                amount_due=amount_due if is_invoice else None,
            )
            file_name = f"{safe_filename(doc['number'])}_{safe_filename(doc['customer'])}.pdf"
            try:
                if is_invoice:
                    save_invoice(conn, doc)
                else:
                    save_quotation(conn, doc, pdf_bytes, QUOTATION_DIR / file_name)
            except sqlite3.IntegrityError:
                st.error(f"{doc_type} No '{doc['number']}' already exists. Please change the number.")
            except ValueError as exc:
                st.error(str(exc))
            else:
                st.session_state[pdf_key] = (pdf_bytes, file_name)
                st.session_state[f"reset_{p}"] = True
                flash("success", f"{doc_type} {doc['number']} generated and saved. Download it below.")
                st.rerun()

    if pdf_key in st.session_state:
        data, name = st.session_state[pdf_key]
        st.download_button(
            f"📄 Download Last {doc_type} PDF", data=data, file_name=name,
            mime="application/pdf", key=f"{p}_dl_btn",
        )


def rebuild_invoice_pdf(conn: sqlite3.Connection, invoice_id: int) -> tuple[bytes, str]:
    inv = conn.execute("SELECT * FROM invoices WHERE id = ?", (invoice_id,)).fetchone()
    items = conn.execute(
        "SELECT description, quantity, unit_rate, line_total FROM invoice_items WHERE invoice_id = ? ORDER BY id",
        (invoice_id,),
    ).fetchall()
    paid = float(
        conn.execute("SELECT COALESCE(SUM(amount), 0) FROM invoice_payments WHERE invoice_id = ?", (invoice_id,)).fetchone()[0]
    )
    rows = [(r["description"], float(r["quantity"]), float(r["unit_rate"]), float(r["line_total"])) for r in items]
    # Older records stored a (now stale) paid/due summary inside the notes; drop it.
    notes = clean_notes(inv["notes"])
    try:
        issued = date.fromisoformat(str(inv["issue_date"]))
    except ValueError:
        issued = None
    total = float(inv["total_amount"])
    pdf = build_pdf_bytes(
        "Invoice", str(inv["client_name"]), rows, total, notes, str(inv["invoice_number"]),
        client_phone=str(inv["client_phone"] or ""),
        doc_date=issued, paid_amount=paid, amount_due=max(0.0, total - paid),
    )
    return pdf, f"{safe_filename(str(inv['invoice_number']))}_{safe_filename(str(inv['client_name']))}.pdf"


def _parse_date(value: str) -> date:
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return date.today()


def edit_lines_editor(initial: pd.DataFrame, key: str) -> pd.DataFrame:
    """Editable saved-document lines with an explicit Remove checkbox on every row."""
    base = initial.copy()
    for column, default in (("Description", ""), ("Qty", 1.0), ("Rate", 0.0), ("Inventory_ID", None)):
        if column not in base.columns:
            base[column] = default
    if "Remove" not in base.columns:
        base.insert(0, "Remove", False)
    else:
        base["Remove"] = base["Remove"].fillna(False).astype(bool)
    base["Inventory_ID"] = pd.to_numeric(base["Inventory_ID"], errors="coerce")
    edited = st.data_editor(
        base[["Remove", "Description", "Qty", "Rate", "Inventory_ID"]],
        num_rows="dynamic", key=key, hide_index=True,
        column_config={
            "Remove": st.column_config.CheckboxColumn("🗑️ Remove", help="Tick this line to remove it when you save changes."),
            "Description": st.column_config.TextColumn("Product / Description", required=True, width="large"),
            "Qty": st.column_config.NumberColumn("Quantity", min_value=0.01, step=1.0, format="%g"),
            "Rate": st.column_config.NumberColumn("Rate (PKR)", min_value=0.0, step=100.0, format="%.2f"),
            "Inventory_ID": st.column_config.NumberColumn("Catalogue ID", disabled=True, format="%d"),
        },
        **STRETCH,
    )
    out = edited.copy()
    out["Description"] = out["Description"].fillna("").astype(str).str.strip()
    out["Qty"] = pd.to_numeric(out["Qty"], errors="coerce").fillna(0.0)
    out["Rate"] = pd.to_numeric(out["Rate"], errors="coerce").fillna(0.0)
    out["Remove"] = out["Remove"].fillna(False).astype(bool)
    out["Amount"] = out["Qty"] * out["Rate"]
    return out[out["Description"] != ""].reset_index(drop=True)


def edit_invoice_form(conn: sqlite3.Connection, invoice_id: int) -> None:
    inv = conn.execute("SELECT * FROM invoices WHERE id = ?", (invoice_id,)).fetchone()
    if inv is None:
        st.warning("This invoice was deleted. Refresh the register.")
        return
    k = f"edit_inv_{invoice_id}"
    if st.session_state.pop(f"{k}_reset_grid", False):
        st.session_state.pop(f"{k}_grid", None)
    items = pd.read_sql(
        "SELECT description AS Description, quantity AS Qty, unit_rate AS Rate, inventory_id AS Inventory_ID "
        "FROM invoice_items WHERE invoice_id = ? ORDER BY id",
        conn, params=(invoice_id,),
    )
    paid = float(conn.execute(
        "SELECT COALESCE(SUM(amount), 0) FROM invoice_payments WHERE invoice_id = ?", (invoice_id,)
    ).fetchone()[0])
    st.info(
        "You can edit or remove any product line, even on an older invoice. "
        "Tick 🗑️ Remove next to an incorrect line, then click Save Invoice Changes. "
        f"Payments already recorded: PKR {paid:,.0f}." + (" Store balances are adjusted automatically." if store_is_on(conn) else "")
    )
    c1, c2, c3, c4 = st.columns(4)
    number = c1.text_input("Invoice No", value=str(inv["invoice_number"]), key=f"{k}_no")
    customer = c2.text_input("Customer", value=str(inv["client_name"]), key=f"{k}_cust")
    phone = c3.text_input("Phone / WhatsApp", value=str(inv["client_phone"] or ""), key=f"{k}_phone")
    issued = c4.date_input("Invoice Date", value=_parse_date(inv["issue_date"]), key=f"{k}_date")
    notes = st.text_area("Notes / Terms", value=clean_notes(inv["notes"]), key=f"{k}_notes", height=80)
    st.markdown("**Invoice products** — edit quantity/rate, or tick Remove to delete a wrong line")
    lines = edit_lines_editor(items, f"{k}_grid")
    active = lines[~lines["Remove"]].copy()
    total = float(active["Amount"].sum())
    if lines["Remove"].any():
        st.warning(f"{int(lines['Remove'].sum())} line(s) marked for removal. They will be deleted when you save.")
    st.metric("New Invoice Total", f"PKR {total:,.0f}")
    if st.button("Save Invoice Changes", type="primary", key=f"{k}_save"):
        if not number.strip() or not customer.strip():
            st.error("Invoice number and customer are required.")
        elif active.empty:
            st.error("Keep at least one invoice line. Add a line or cancel the edit.")
        elif (active["Qty"] <= 0).any():
            st.error("Every invoice line must have a quantity greater than zero.")
        elif paid > total + 0.005:
            st.error(f"New total (PKR {total:,.0f}) is lower than the amount already paid (PKR {paid:,.0f}).")
        else:
            try:
                with conn:
                    conn.execute("BEGIN IMMEDIATE")
                    was_deducted = restore_invoice_stock(conn, invoice_id, number.strip(), "Invoice edited")
                    conn.execute(
                        """UPDATE invoices SET invoice_number = ?, client_name = ?, client_phone = ?,
                               issue_date = ?, total_amount = ?, notes = ?, stock_deducted = 0 WHERE id = ?""",
                        (number.strip(), customer.strip(), phone.strip(), str(issued), total, notes.strip(), invoice_id),
                    )
                    conn.execute("DELETE FROM invoice_items WHERE invoice_id = ?", (invoice_id,))
                    conn.executemany(
                        """INSERT INTO invoice_items
                           (invoice_id, description, quantity, unit_rate, line_total, inventory_id)
                           VALUES (?, ?, ?, ?, ?, ?)""",
                        [(
                            invoice_id, str(r.Description), float(r.Qty), float(r.Rate), float(r.Amount),
                            int(r.Inventory_ID) if pd.notna(r.Inventory_ID) else None,
                        ) for r in active.itertuples()],
                    )
                    if was_deducted:
                        deduct_invoice_stock(conn, invoice_id, number.strip(), force=True)
                    sync_invoice_status(conn, invoice_id)
            except ValueError as exc:
                st.error(str(exc))
            except sqlite3.IntegrityError:
                st.error(f"Invoice No '{number.strip()}' already exists, or a catalogue link is invalid.")
            else:
                st.session_state[f"{k}_reset_grid"] = True
                st.session_state.pop("pdf_inv_ui", None)
                flash("success", "Invoice updated. Removed lines have been deleted and the total recalculated.")
                st.rerun()


def edit_quotation_form(conn: sqlite3.Connection, quote_id: int) -> None:
    rec = conn.execute("SELECT * FROM quotations WHERE id = ?", (quote_id,)).fetchone()
    if rec is None:
        st.warning("This quotation was deleted. Refresh the register.")
        return
    try:
        parsed = json.loads(rec["items_json"] or "[]")
    except (json.JSONDecodeError, TypeError):
        parsed = []
    k = f"edit_qt_{quote_id}"
    if st.session_state.pop(f"{k}_reset_grid", False):
        st.session_state.pop(f"{k}_grid", None)
    items = pd.DataFrame(
        [{
            "Description": str(i.get("Item", "")),
            "Qty": float(i.get("Qty", 0) or 0),
            "Rate": float(i.get("Rate (PKR)", 0) or 0),
            "Inventory_ID": i.get("inventory_id"),
        } for i in parsed],
        columns=["Description", "Qty", "Rate", "Inventory_ID"],
    )
    st.info("Tick 🗑️ Remove beside any incorrect product, then click Save Quotation Changes. The saved PDF is regenerated.")
    c1, c2, c3, c4 = st.columns(4)
    number = c1.text_input("Quotation No", value=str(rec["quotation_no"]), key=f"{k}_no")
    customer = c2.text_input("Customer", value=str(rec["client_name"]), key=f"{k}_cust")
    phone = c3.text_input("Phone / WhatsApp", value=str(rec["client_phone"] or ""), key=f"{k}_phone")
    issued = c4.date_input("Quotation Date", value=_parse_date(rec["issue_date"]), key=f"{k}_date")
    notes = st.text_area("Notes / Terms", value=str(rec["notes"] or ""), key=f"{k}_notes", height=80)
    st.markdown("**Quotation products** — edit quantity/rate, or tick Remove to delete a wrong line")
    lines = edit_lines_editor(items, f"{k}_grid")
    active = lines[~lines["Remove"]].copy()
    total = float(active["Amount"].sum())
    if lines["Remove"].any():
        st.warning(f"{int(lines['Remove'].sum())} line(s) marked for removal. They will be deleted when you save.")
    st.metric("New Quotation Total", f"PKR {total:,.0f}")
    if st.button("Save Quotation Changes", type="primary", key=f"{k}_save"):
        if not number.strip() or not customer.strip():
            st.error("Quotation number and customer are required.")
        elif active.empty:
            st.error("Keep at least one quotation line. Add a line or cancel the edit.")
        elif (active["Qty"] <= 0).any():
            st.error("Every quotation line must have a quantity greater than zero.")
        else:
            rows = [(str(r.Description), float(r.Qty), float(r.Rate), float(r.Amount)) for r in active.itertuples()]
            pdf_bytes = build_pdf_bytes(
                "Quotation", customer.strip(), rows, total, notes.strip(), number.strip(),
                client_phone=phone.strip(), doc_date=issued
            )
            new_path = QUOTATION_DIR / f"{safe_filename(number)}_{safe_filename(customer)}.pdf"
            items_json = json.dumps([
                {"Item": str(r.Description), "Qty": float(r.Qty), "Rate (PKR)": float(r.Rate),
                 "Amount (PKR)": float(r.Amount),
                 "inventory_id": int(r.Inventory_ID) if pd.notna(r.Inventory_ID) else None}
                for r in active.itertuples()
            ])
            try:
                with conn:
                    conn.execute("BEGIN IMMEDIATE")
                    conn.execute(
                        """UPDATE quotations SET quotation_no = ?, client_name = ?, client_phone = ?,
                               issue_date = ?, grand_total = ?, notes = ?, items_json = ?, pdf_path = ? WHERE id = ?""",
                        (number.strip(), customer.strip(), phone.strip(), str(issued), total, notes.strip(),
                         items_json, str(new_path), quote_id),
                    )
            except sqlite3.IntegrityError:
                st.error(f"Quotation No '{number.strip()}' already exists.")
            else:
                try:
                    new_path.write_bytes(pdf_bytes)
                    old = Path(rec["pdf_path"]) if rec["pdf_path"] else None
                    if old and old != new_path and old.exists():
                        old.unlink()
                except OSError:
                    pass
                st.session_state[f"{k}_reset_grid"] = True
                st.session_state.pop("pdf_qt_ui", None)
                flash("success", "Quotation updated. Removed lines have been deleted and its PDF regenerated.")
                st.rerun()


def _invoice_register_tab(conn: sqlite3.Connection) -> None:
    st.markdown("#### All Invoices")
    reg = get_invoice_register(conn)
    if reg.empty:
        st.info("No invoices created yet.")
        return
    view = reg[["invoice_number", "client_name", "issue_date", "total_amount", "amount_paid", "status"]].copy()
    view.columns = ["Invoice No", "Customer", "Invoice Date", "Total (Rs)", "Paid (Rs)", "Status"]
    show_df(view)
    labels = doc_labels(reg, "invoice_number", "total_amount")
    sel = st.selectbox("Select Invoice to Download PDF", list(labels), format_func=labels.get, key="inv_list_select")
    pdf, name = rebuild_invoice_pdf(conn, int(sel))
    st.download_button(
        "📄 Download Selected Invoice PDF", pdf, file_name=name, mime="application/pdf", key=f"inv_dl_{sel}"
    )
    st.markdown("#### Edit / Delete Selected Invoice")
    st.caption("Deleting an invoice permanently removes the invoice, its line items, and all payments recorded against it.")
    confirm_key = f"inv_delete_confirm_{sel}"
    confirm_delete = st.checkbox("I understand this invoice and its payment history will be permanently deleted", key=confirm_key)
    if st.button("🗑️ Delete Entire Invoice", key=f"inv_register_delete_{sel}", type="secondary", disabled=not confirm_delete):
        try:
            delete_invoice(conn, int(sel))
        except (ValueError, sqlite3.IntegrityError) as exc:
            st.error(str(exc))
        else:
            st.session_state.pop(confirm_key, None)
            st.session_state.pop("inv_list_select", None)
            st.session_state.pop("inv_edit_select", None)
            flash("success", f"Invoice {name.split('_')[0]} and its payment history were deleted.")
            st.rerun()


def page_make_invoice(conn: sqlite3.Connection) -> None:
    st.caption(
        "Create, review and update customer invoices. Products are selected from the catalogue. "
        + ("Store Management is ON: catalogue items on an invoice are taken out of the store, and put back if it is edited or deleted."
           if store_is_on(conn) else "Store Management is OFF: quantities are document quantities only.")
    )
    t_make, t_list, t_edit = st.tabs(["Create Invoice", "Invoice Register", "Edit Invoice"])
    with t_make:
        render_doc_builder(conn, "Invoice")
    with t_list:
        _invoice_register_tab(conn)

    with t_edit:
        reg_e = get_invoice_register(conn)
        if reg_e.empty:
            st.info("No invoices to edit yet.")
        else:
            e_labels = doc_labels(reg_e, "invoice_number", "total_amount")
            e_sel = st.selectbox("Select Invoice to Edit", list(e_labels), format_func=e_labels.get, key="inv_edit_select")
            edit_invoice_form(conn, int(e_sel))


def _quotation_register_tab(conn: sqlite3.Connection) -> None:
    st.markdown("#### All Quotations")
    qdf = pd.read_sql(
        """SELECT id, quotation_no, client_name, issue_date, grand_total
           FROM quotations ORDER BY id DESC""",
        conn,
    )
    if qdf.empty:
        st.info("No quotations created yet.")
        return
    view = qdf.drop(columns=["id"]).copy()
    view.columns = ["Quotation No", "Customer", "Quotation Date", "Total (Rs)"]
    show_df(view)
    labels = doc_labels(qdf, "quotation_no", "grand_total")
    sel = st.selectbox("Select Quotation to Download PDF", list(labels), format_func=labels.get, key="qt_list_select")
    rec = conn.execute("SELECT * FROM quotations WHERE id = ?", (int(sel),)).fetchone()
    if rec:
        path = Path(rec["pdf_path"]) if rec["pdf_path"] else None
        if path and path.exists():
            data, name = path.read_bytes(), path.name
        else:
            parsed = json.loads(rec["items_json"] or "[]")
            rows = [
                (str(i.get("Item", "")), float(i.get("Qty", 0)), float(i.get("Rate (PKR)", 0)), float(i.get("Amount (PKR)", 0)))
                for i in parsed
            ]
            try:
                issued = date.fromisoformat(str(rec["issue_date"]))
            except ValueError:
                issued = None
            data = build_pdf_bytes(
                "Quotation", str(rec["client_name"]), rows, float(rec["grand_total"]),
                str(rec["notes"] or ""), str(rec["quotation_no"]),
                client_phone=str(rec["client_phone"] or ""), doc_date=issued,
            )
            name = f"{safe_filename(str(rec['quotation_no']))}_{safe_filename(str(rec['client_name']))}.pdf"
        st.download_button(
            "📄 Download Selected Quotation PDF", data, file_name=name, mime="application/pdf",
            key=f"qt_dl_{sel}",
        )
        st.markdown("#### Edit / Delete Selected Quotation")
        st.caption("Deleting a quotation does not delete any invoice previously created from it.")
        confirm_key = f"qt_delete_confirm_{sel}"
        confirm_delete = st.checkbox("I understand this quotation will be permanently deleted", key=confirm_key)
        if st.button("🗑️ Delete Entire Quotation", key=f"qt_register_delete_{sel}", disabled=not confirm_delete):
            current = conn.execute("SELECT pdf_path, quotation_no FROM quotations WHERE id = ?", (int(sel),)).fetchone()
            if current is None:
                st.error("Quotation not found. Refresh the register and try again.")
            else:
                with conn:
                    conn.execute("BEGIN IMMEDIATE")
                    conn.execute("DELETE FROM quotations WHERE id = ?", (int(sel),))
                old_path = Path(current["pdf_path"]) if current["pdf_path"] else None
                if old_path and old_path.exists():
                    try:
                        old_path.unlink()
                    except OSError:
                        pass
                st.session_state.pop(confirm_key, None)
                st.session_state.pop("qt_list_select", None)
                st.session_state.pop("qt_edit_select", None)
                flash("success", f"Quotation {current['quotation_no']} was permanently deleted.")
                st.rerun()
        converted = conn.execute("SELECT invoice_number FROM invoices WHERE source_quotation = ?", (rec["quotation_no"],)).fetchone()
        if converted:
            st.info(f"This quotation has already been converted to invoice {converted[0]}.")
        elif st.button("🧾 Convert this Quotation to Invoice", key=f"qt_to_inv_{sel}"):
            try:
                inv_no = convert_quotation_to_invoice(conn, int(sel))
            except ValueError as exc:
                st.error(str(exc))
            else:
                flash("success", f"Invoice {inv_no} created from the quotation. Open the Invoices page to view or edit it.")
                st.rerun()


def page_make_quotation(conn: sqlite3.Connection) -> None:
    st.caption("Prepare customer proposals from the product catalogue. Quantities are quotation quantities only; no physical stock is tracked.")
    t_make, t_list, t_edit = st.tabs(["Create Quotation", "Quotation Register", "Edit Quotation"])
    with t_make:
        render_doc_builder(conn, "Quotation")
    with t_list:
        _quotation_register_tab(conn)

    with t_edit:
        q_edit = pd.read_sql("SELECT id, quotation_no, client_name, grand_total FROM quotations ORDER BY id DESC", conn)
        if q_edit.empty:
            st.info("No quotations to edit yet.")
        else:
            eq_labels = doc_labels(q_edit, "quotation_no", "grand_total")
            eq_sel = st.selectbox("Select Quotation to Edit", list(eq_labels), format_func=eq_labels.get, key="qt_edit_select")
            edit_quotation_form(conn, int(eq_sel))


def _dashboard_charts(conn: sqlite3.Connection, df_proj: pd.DataFrame) -> None:
    """Visual summary: pipeline, project money, monthly cash and lead funnel."""
    st.markdown("---")
    c1, c2 = st.columns(2)
    with c1:
        st.markdown("#### 🏗️ Projects by Execution Stage")
        if df_proj.empty:
            st.info("Create projects to see the execution pipeline.")
        else:
            counts = df_proj["stage"].value_counts()
            order = {s: i for i, s in enumerate(STAGES)}
            stage_df = pd.Series(
                {f"{order.get(s, 99) + 1:02d} {s}": int(n) for s, n in counts.items()}, name="Projects"
            ).sort_index()
            st.bar_chart(stage_df)
    with c2:
        st.markdown("#### 💰 Contract vs Received vs Cost (top 8 projects)")
        if df_proj.empty:
            st.info("No project financials yet.")
        else:
            top = df_proj.sort_values("contract_amount", ascending=False).head(8)
            money = pd.DataFrame(
                {
                    "Contract": top["contract_amount"].astype(float).values,
                    "Received": top["received_amount"].astype(float).values,
                    "Material & other cost": top["total_cost"].astype(float).values,
                },
                index=[f"{n} #{int(i)}" for n, i in zip(top["project_name"], top["id"])],
            )
            st.bar_chart(money)

    c3, c4 = st.columns(2)
    with c3:
        st.markdown("#### 💵 Invoiced vs Collected (last 6 months)")
        billed = pd.read_sql(
            "SELECT substr(issue_date, 1, 7) AS month, SUM(total_amount) AS Invoiced FROM invoices GROUP BY 1", conn
        )
        paid = pd.read_sql(
            "SELECT substr(payment_date, 1, 7) AS month, SUM(amount) AS Collected FROM invoice_payments GROUP BY 1", conn
        )
        if billed.empty and paid.empty:
            st.info("No invoices or payments yet.")
        else:
            cash = (
                billed.merge(paid, on="month", how="outer").fillna(0.0)
                .sort_values("month").tail(6).set_index("month")
            )
            st.bar_chart(cash)
    with c4:
        st.markdown("#### 🎯 Lead Pipeline")
        leads = pd.read_sql("SELECT status, COUNT(*) AS n FROM leads GROUP BY status", conn)
        if leads.empty:
            st.info("No leads recorded yet.")
        else:
            order = {s: i for i, s in enumerate(LEAD_STATUSES)}
            leads["label"] = [f"{order.get(s, 99) + 1:02d} {s}" for s in leads["status"]]
            st.bar_chart(leads.set_index("label")["n"].sort_index().rename("Leads"))


def page_dashboard(conn: sqlite3.Connection) -> None:
    df_proj = pd.read_sql("SELECT * FROM projects", conn)
    df_tix = pd.read_sql("SELECT * FROM tickets WHERE status IN ('Open', 'In Progress')", conn)
    contract_sum = float(df_proj["contract_amount"].sum()) if not df_proj.empty else 0.0
    cost_sum = float(df_proj["total_cost"].sum()) if not df_proj.empty else 0.0
    recv_sum = float(df_proj["received_amount"].sum()) if not df_proj.empty else 0.0
    active_cnt = int((~df_proj["stage"].isin(["Completed", "On Hold"])).sum()) if not df_proj.empty else 0
    total_kw = float(df_proj["capacity_kw"].sum()) if not df_proj.empty else 0.0
    catalogue_count = int(conn.execute("SELECT COUNT(*) FROM inventory").fetchone()[0])
    market_total = float(conn.execute("SELECT COALESCE(SUM(total_amount), 0) FROM item_rate_history WHERE rate_type = 'Market Purchase'").fetchone()[0])
    installed_total = float(conn.execute("SELECT COALESCE(SUM(total_amount), 0) FROM item_rate_history WHERE rate_type = 'Installed / Customer'").fetchone()[0])
    rate_count = int(conn.execute("SELECT COUNT(*) FROM item_rate_history").fetchone()[0])

    st.markdown(
        f"""<div class="us-banner"><div>
            <p class="us-banner-title">☀️ Business Overview</p>
            <p class="us-banner-sub">{active_cnt} active projects • {total_kw:,.1f} kW portfolio • {len(df_tix)} open service tickets</p></div>
            <span style="font-size:.85rem;color:#c8d8e5;">{datetime.now():%d %b %Y}</span></div>""",
        unsafe_allow_html=True,
    )
    _reminder_banner(conn)
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Total Contract Value", f"PKR {contract_sum:,.0f}")
    labour_total = float(conn.execute("SELECT COALESCE(SUM(amount), 0) FROM labour_payments").fetchone()[0])
    k2.metric("Gross Project Profit", f"PKR {contract_sum - cost_sum - labour_total:,.0f}")
    k3.metric("Receivables Outstanding", f"PKR {contract_sum - recv_sum:,.0f}")
    k4.metric("Catalogue Products", catalogue_count)
    k5, k6, k7, k8 = st.columns(4)
    k5.metric("Active Projects", active_cnt)
    k6.metric("Portfolio Capacity", f"{total_kw:,.1f} kW")
    k7.metric("Open Service Tickets", len(df_tix))
    k8.metric("Rate Records", rate_count)

    _dashboard_charts(conn, df_proj)
    st.markdown("---")
    left, right = st.columns(2)
    with left:
        st.markdown("#### 🧾 Recent Market Purchase Records")
        latest = pd.read_sql(
            """SELECT rate_date AS Date, item_name AS Product, quantity AS Quantity,
                      unit_rate AS Purchase_Rate, total_amount AS Total, supplier_or_party AS Supplier
               FROM item_rate_history WHERE rate_type = 'Market Purchase'
               ORDER BY rate_date DESC, id DESC LIMIT 8""",
            conn,
        )
        if latest.empty:
            st.info("No market purchases have been recorded yet.")
        else:
            show_df(latest)
    with right:
        st.markdown("#### 🔧 Open Service & O&M Tickets")
        if df_tix.empty:
            st.info("No open service tickets.")
        else:
            show_df(df_tix[["client_name", "issue_desc", "priority", "status", "reported_date"]])
        st.markdown("#### Installed / Customer Rate Value")
        st.metric("Recorded Installed Value", f"PKR {installed_total:,.0f}")
        st.caption(f"Recorded market purchase value: PKR {market_total:,.0f}")


def page_engineering(conn: sqlite3.Connection) -> None:
    st.subheader("⚡ Solar PV Engineering, String Sizing & ROI Calculator")
    st.caption("Quick engineering verification for commercial & industrial proposals. Final designs must be checked against datasheets and applicable codes.")
    t1, t2, t_bess, t3 = st.tabs(["PV Array & String Sizing", "Financial Payback & Yield", "BESS Sizing", "Cable & Voltage Drop"])

    with t1:
        c1, c2, c3 = st.columns(3)
        target_kw = c1.number_input("Target System Size (kW)", min_value=5.0, value=100.0, step=5.0)
        panel_watt = c2.number_input("Selected Panel Wattage (W)", min_value=300.0, value=585.0, step=5.0)
        panel_voc = c3.number_input("Panel Open-Circuit Voltage Voc (V)", min_value=30.0, value=51.8, step=0.2)
        c4, c5, c6 = st.columns(3)
        panel_vmp = c4.number_input("Panel Operating Voltage Vmp (V)", min_value=25.0, value=43.5, step=0.2)
        inv_max_v = c5.number_input("Inverter Max DC Input Voltage (V)", min_value=500.0, value=1100.0, step=50.0)
        min_temp_c = c6.number_input("Minimum Design Cell Temperature (°C)", min_value=-30.0, value=2.0, step=1.0)
        c6b, c6c, c6d = st.columns(3)
        panel_isc = c6b.number_input("Panel Short-Circuit Current Isc (A)", min_value=1.0, value=14.0, step=0.1)
        mppt_count = int(c6c.number_input("Inverter MPPT Count", min_value=1, max_value=24, value=6, step=1))
        mppt_current_limit = c6d.number_input("Max Input Current per MPPT (A)", min_value=1.0, value=32.0, step=1.0)
        c7, c8, c9 = st.columns(3)
        voc_coeff = c7.number_input(
            "Voc Temperature Coefficient (%/°C)", min_value=0.05, max_value=1.0,
            value=0.25, step=0.01,
            help="Enter the absolute magnitude of the negative Voc coefficient shown on the module datasheet.",
        )
        vmp_coeff = c8.number_input(
            "Vmp Temperature Coefficient (%/°C)", min_value=0.05, max_value=1.0,
            value=0.30, step=0.01,
            help="Enter the absolute magnitude of the negative Vmp coefficient from the panel datasheet.",
        )
        max_temp_c = c9.number_input(
            "Maximum Design Cell Temperature (°C)", min_value=25.0, max_value=90.0,
            value=70.0, step=1.0,
        )
        c10, c11 = st.columns(2)
        mppt_min_v = c10.number_input("Inverter MPPT Minimum (V)", min_value=50.0, value=200.0, step=10.0)
        mppt_max_v = c11.number_input("Inverter MPPT Maximum (V)", min_value=100.0, value=1000.0, step=25.0)

        cold_voc = panel_voc * (1 + (voc_coeff / 100.0) * (25.0 - min_temp_c))
        cold_vmp = panel_vmp * (1 + (vmp_coeff / 100.0) * (25.0 - min_temp_c))
        hot_vmp = panel_vmp * (1 - (vmp_coeff / 100.0) * (max_temp_c - 25.0))
        total_panels = int(math.ceil(target_kw * 1000 / panel_watt))
        actual_kw = total_panels * panel_watt / 1000.0
        max_by_dc = int(inv_max_v // cold_voc) if cold_voc > 0 else 0
        max_by_mppt = int(mppt_max_v // cold_vmp) if cold_vmp > 0 else 0
        max_per_string = min(max_by_dc, max_by_mppt)
        min_per_string = int(math.ceil(mppt_min_v / hot_vmp)) if hot_vmp > 0 else 1

        if max_temp_c <= min_temp_c:
            st.error("Maximum design cell temperature must be higher than minimum design cell temperature.")
        elif hot_vmp <= 0 or cold_vmp <= 0:
            st.error("The entered Vmp temperature coefficient produces an invalid operating voltage.")
        elif mppt_max_v <= mppt_min_v:
            st.error("The MPPT maximum voltage must be higher than the MPPT minimum voltage.")
        elif max_per_string < 1:
            st.error("The selected module/inverter values do not permit even one module per string.")
        else:
            total_strings = int(math.ceil(total_panels / max_per_string))
            base, extra = divmod(total_panels, total_strings)
            string_sizes = [base + 1] * extra + [base] * (total_strings - extra)
            string_config = (
                f"{extra} × {base + 1} + {total_strings - extra} × {base}"
                if extra else f"{total_strings} × {base}"
            )
            st.caption(
                "Balanced split is calculated from the voltage limits entered. Verify the final design "
                "against the exact module and inverter datasheets, MPPT input current limits, and local design temperature."
            )
            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Total PV Panels", f"{total_panels} Nos")
            m2.metric("Actual DC Capacity", f"{actual_kw:,.2f} kW")
            m3.metric("Maximum Modules / String", f"{max_per_string} Panels")
            m4.metric("Required Strings", f"{total_strings}")
            min_string_vmp = min(string_sizes) * panel_vmp
            max_string_vmp = max(string_sizes) * panel_vmp
            st.info(
                f"Cold-corrected Voc: **{cold_voc:.2f} V/module**. "
                f"Cold / hot Vmp: **{cold_vmp:.2f} / {hot_vmp:.2f} V/module**. "
                f"Balanced string split: **{string_config}**. "
                f"String Vmp range at STC: **{min_string_vmp:.1f}–{max_string_vmp:.1f} V** "
                f"(MPPT window: {mppt_min_v:.0f}–{mppt_max_v:.0f} V)."
            )
            if min(string_sizes) < min_per_string:
                st.warning(
                    f"At least {min_per_string} modules/string are needed to reach the entered MPPT minimum. "
                    "The panel count cannot be split into the shown number of strings within that range."
                )
            if any(n * hot_vmp < mppt_min_v or n * cold_vmp > mppt_max_v for n in string_sizes):
                st.warning("One or more strings may fall outside the MPPT window at the entered hot/cold cell temperatures.")
            if max(string_sizes) * cold_voc > inv_max_v + 0.001:
                st.error("A string exceeds the inverter maximum DC input voltage at the entered design temperature.")
            parallel_per_mppt = math.ceil(total_strings / mppt_count)
            design_mppt_current = panel_isc * 1.25 * parallel_per_mppt
            st.caption(f"Estimated parallel strings per MPPT (balanced): {parallel_per_mppt} · Design input current at 1.25 × Isc: {design_mppt_current:.2f} A/MPPT.")
            if design_mppt_current > mppt_current_limit:
                st.error("Estimated MPPT input current exceeds the entered inverter limit. Rework string-to-MPPT allocation or select a compatible inverter.")
            else:
                st.success("Estimated MPPT input current is within the entered limit; verify the exact inverter's per-MPPT and total-current limits.")

    with t2:
        f1, f2, f3 = st.columns(3)
        sys_cap = f1.number_input("System Capacity (kW)", min_value=5.0, value=100.0, step=5.0, key="roi_kw")
        psh = f2.number_input("Peak Sun Hours / Day (Pakistan avg: 4.5-5.2)", min_value=3.0, value=4.8, step=0.1)
        perf = f3.number_input("System Performance Ratio (%)", min_value=70.0, value=82.0, step=1.0)
        f4, f5 = st.columns(2)
        tariff = f4.number_input("Grid Electricity Tariff (PKR / kWh)", min_value=10.0, value=62.0, step=1.0)
        capex_w = f5.number_input("Turnkey Cost per Watt (PKR)", min_value=30.0, value=115.0, step=2.0)

        daily = sys_cap * psh * perf / 100.0
        annual_savings = daily * 365 * tariff
        capex = sys_cap * 1000 * capex_w
        payback = capex / annual_savings if annual_savings > 0 else 0.0
        r1, r2, r3, r4 = st.columns(4)
        r1.metric("Est. Monthly Generation", f"{daily * 30:,.0f} kWh")
        r2.metric("Annual Savings", f"PKR {annual_savings:,.0f}")
        r3.metric("Estimated Capex", f"PKR {capex:,.0f}")
        r4.metric("Simple Payback Period", f"{payback:.2f} Years")
        st.caption("Simple payback ignores panel degradation, tariff changes, O&M cost and financing.")

    with t_bess:
        st.markdown("#### Battery Energy Storage System (BESS) — Preliminary Sizing")
        st.caption("Preliminary sizing only. Final battery, PCS, protection, thermal management and fire-safety design must follow manufacturer data and applicable standards.")
        z1, z2, z3 = st.columns(3)
        bess_load = z1.number_input("Critical Load (kW)", min_value=0.1, value=50.0, step=1.0, key="bess_load_kw")
        backup_h = z2.number_input("Required Backup Duration (hours)", min_value=0.1, value=2.0, step=0.5, key="bess_backup_h")
        dod = z3.number_input("Usable Depth of Discharge (%)", min_value=10.0, max_value=100.0, value=90.0, step=1.0, key="bess_dod")
        z4, z5 = st.columns(2)
        batt_eff = z4.number_input("Battery Discharge Efficiency (%)", min_value=50.0, max_value=100.0, value=95.0, step=1.0, key="bess_eff")
        reserve = z5.number_input("Design Energy Reserve (%)", min_value=0.0, max_value=50.0, value=10.0, step=1.0, key="bess_reserve")
        required_usable = bess_load * backup_h
        nominal_bess = required_usable / (dod / 100.0) / (batt_eff / 100.0) * (1 + reserve / 100.0)
        st.metric("Indicative Battery Nominal Capacity", f"{nominal_bess:,.1f} kWh")
        st.metric("Indicative PCS / Inverter Power", f"{bess_load:,.1f} kW minimum")
        st.caption("Formula: Load × Backup Hours ÷ (DoD × Discharge Efficiency) × (1 + Reserve). Check peak/surge load, C-rate, temperature derating, battery voltage window and PCS overload capability.")

    with t3:
        st.markdown("#### DC / AC Cable Voltage-Drop Estimator")
        b1, b2, b3 = st.columns(3)
        circuit = b1.selectbox("Circuit Type", ["DC two-wire", "AC single-phase", "AC three-phase"])
        amps = b2.number_input("Circuit Current (Amps)", min_value=1.0, value=15.0, step=1.0)
        length = b3.number_input("One-Way Cable Length (Meters)", min_value=1.0, value=45.0, step=5.0)
        b4, b5, b6 = st.columns(3)
        size = b4.selectbox("Copper Conductor Size (mm²)", [4.0, 6.0, 10.0, 16.0, 25.0, 35.0, 50.0, 70.0, 95.0, 120.0, 150.0, 185.0, 240.0], index=1)
        volt = b5.selectbox("System Voltage (V)", [230, 400, 600, 750, 800, 1000], index=1)
        conductor_temp = b6.number_input("Conductor Operating Temperature (°C)", min_value=20.0, max_value=120.0, value=70.0, step=5.0)
        pf = st.number_input("Power Factor (AC only)", min_value=0.1, max_value=1.0, value=0.95, step=0.01)
        rho = 0.0175 * (1 + 0.00393 * (conductor_temp - 20.0))
        if circuit == "AC three-phase":
            v_drop = math.sqrt(3) * length * amps * rho * pf / size
        else:
            v_drop = 2 * length * amps * rho / size
        pct = v_drop / volt * 100.0
        st.metric("Estimated Voltage Drop", f"{v_drop:.2f} V ({pct:.2f}%)")
        st.caption(f"Calculation uses copper resistivity corrected from 20°C to {conductor_temp:.0f}°C. AC three-phase uses √3 × L × I × ρ × PF ÷ S; DC / single-phase uses 2 × L × I × ρ ÷ S. Reactance is not included.")
        if pct <= 1.5:
            st.success("Low voltage drop for this preliminary check. Confirm against project design criteria and cable manufacturer data.")
        elif pct <= 3.0:
            st.warning("Moderate voltage drop. Consider a larger conductor and verify equipment limits.")
        else:
            st.error("High voltage drop. Increase conductor cross-section or review the route and circuit arrangement.")


def page_crm(conn: sqlite3.Connection) -> None:
    st.subheader("Leads CRM")
    with st.form("lead_form", clear_on_submit=True):
        c1, c2, c3 = st.columns(3)
        client = c1.text_input("Client / Company Name *")
        phone = c2.text_input("Phone")
        loc = c3.text_input("Site Location")
        kw = c1.number_input("Capacity (kW)", min_value=1.0, value=50.0)
        sys_type = c2.selectbox("System Type", ["On-Grid", "Hybrid", "BESS", "Off-Grid"])
        est = c3.number_input("Estimated Value (PKR)", min_value=0.0, step=50000.0)
        notes = st.text_input("Site / Requirement Notes")
        if st.form_submit_button("Add Lead", type="primary"):
            if client.strip():
                with conn:
                    conn.execute(
                        """INSERT INTO leads (client_name, phone, location, system_kw, system_type,
                                              estimated_value, notes, created_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                        (client.strip(), phone.strip(), loc.strip(), kw, sys_type, est, notes.strip(), str(date.today())),
                    )
                flash("success", "Lead saved.")
                st.rerun()
            else:
                st.error("Client name is required.")

    leads = pd.read_sql("SELECT * FROM leads ORDER BY id DESC", conn)
    show_df(leads)
    excel_download_button(leads, "leads.xlsx", "xl_leads_btn")

    if not leads.empty:
        st.markdown("#### Update Lead Status")
        labels = {int(r.id): f"#{int(r.id)} — {r.client_name} ({r.status})" for r in leads.itertuples()}
        u1, u2 = st.columns(2)
        sel = u1.selectbox("Select Lead", list(labels), format_func=labels.get, key="lead_sel")
        new_status = u2.selectbox("New Status", LEAD_STATUSES, key="lead_status_sel")
        if st.button("Save Lead Status", type="primary"):
            with conn:
                conn.execute("UPDATE leads SET status = ? WHERE id = ?", (new_status, int(sel)))
            flash("success", "Lead status updated.")
            st.rerun()
    st.caption("Manage prospects here. Use the Quotations and Invoices pages to prepare customer documents.")


def page_invoices_payments(conn: sqlite3.Connection) -> None:
    st.subheader("Payments & Ledger")
    st.caption("Collect customer payments, monitor receivables and export the payment ledger. Create and edit invoices on the Invoices page.")
    reg = get_invoice_register(conn)
    if reg.empty:
        st.info("No invoices have been generated yet.")
    else:
        m1, m2, m3 = st.columns(3)
        m1.metric("Total Invoiced", f"PKR {reg['total_amount'].sum():,.0f}")
        m2.metric("Total Received", f"PKR {reg['amount_paid'].sum():,.0f}")
        m3.metric("Outstanding Balance", f"PKR {reg['balance_due'].sum():,.0f}")
        view = reg[["invoice_number", "client_name", "issue_date", "total_amount", "amount_paid", "balance_due", "status"]].copy()
        view.columns = ["Invoice No.", "Client", "Date", "Invoice Total (PKR)", "Paid (PKR)", "Balance (PKR)", "Status"]
        show_df(view)
        excel_download_button(view, "invoice_register.xlsx", "xl_invoice_register")

    if not reg.empty:
        with st.expander("🗑️ Delete an invoice (cannot be undone)"):
            d_labels = {
                int(r.id): f"{r.invoice_number} — {r.client_name} — PKR {r.total_amount:,.0f}"
                for r in reg.itertuples()
            }
            d_id = st.selectbox("Invoice to delete", list(d_labels), format_func=d_labels.get, key="inv_del_sel")
            st.caption("Deleting an invoice also deletes its saved product lines and payment records. It does not change product rates or quantities.")
            sure = st.checkbox("Yes, permanently delete this invoice and its payments", key="inv_del_sure")
            if st.button("Delete Invoice", disabled=not sure):
                try:
                    delete_invoice(conn, int(d_id))
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    flash("success", "Invoice and its payments deleted.")
                    st.rerun()


    st.markdown("---")
    st.markdown("#### Record Client Payment")
    open_inv = reg[reg["balance_due"] > 0.005] if not reg.empty else reg
    if open_inv.empty:
        st.info("No unpaid or partially paid invoices available.")
    else:
        labels = {
            int(r.id): f"{r.invoice_number} — {r.client_name} — Balance PKR {r.balance_due:,.0f}"
            for r in open_inv.itertuples()
        }
        inv_id = st.selectbox("Select Invoice", list(labels), format_func=labels.get)
        balance = float(open_inv.loc[open_inv["id"] == inv_id, "balance_due"].iloc[0])
        with st.form("invoice_payment_form", clear_on_submit=True):
            p1, p2, p3 = st.columns(3)
            amount = p1.number_input(
                "Amount Received (PKR)", min_value=min(1.0, balance), max_value=balance,
                value=balance, step=1000.0,
            )
            method = p2.selectbox("Payment Method", PAYMENT_METHODS)
            pay_date = p3.date_input("Payment Date", value=date.today())
            ref = st.text_input("Transaction / Cheque Reference")
            notes = st.text_input("Payment Notes")
            if st.form_submit_button("Save Payment", type="primary"):
                try:
                    record_invoice_payment(conn, int(inv_id), pay_date, float(amount), method, ref, notes)
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    flash("success", "Payment recorded successfully.")
                    st.rerun()

    st.markdown("---")
    st.markdown("#### Payment Ledger")
    pays = pd.read_sql(
        """SELECT p.payment_date, i.invoice_number, i.client_name, p.amount,
                  p.payment_method, p.reference, p.notes
           FROM invoice_payments p JOIN invoices i ON i.id = p.invoice_id
           ORDER BY p.id DESC""",
        conn,
    )
    if pays.empty:
        st.caption("No payments logged yet.")
    else:
        show_df(pays)
        excel_download_button(pays, "invoice_payments.xlsx", "xl_invoice_payments")


def apply_inventory_grid(conn: sqlite3.Connection, original: pd.DataFrame, edited: pd.DataFrame):
    """Apply product catalogue edits by stable ID; no stock quantity is consulted."""
    updated = deleted = 0
    problems: list[str] = []
    num_fields = ("watt", "unit_cost", "sale_price")
    if "id" not in edited.columns or edited["id"].duplicated().any():
        return 0, 0, ["Catalogue grid returned missing or duplicate item IDs; nothing was changed."]

    original_by_id = {int(row["id"]): row for _, row in original.iterrows()}
    submitted_ids: set[int] = set()
    for value in edited["id"].tolist():
        try:
            if pd.isna(value):
                raise ValueError
            submitted_ids.add(int(value))
        except (TypeError, ValueError, OverflowError):
            return 0, 0, ["Catalogue grid contains a missing or invalid item ID; nothing was changed."]
    if set(original_by_id) - submitted_ids:
        problems.append("Some original rows were missing from the edited grid; they were not deleted.")

    for _, new in edited.iterrows():
        try:
            item_id = int(new["id"])
        except (TypeError, ValueError, OverflowError):
            problems.append("A row contained an invalid item ID and was skipped.")
            continue
        old = original_by_id.get(item_id)
        if old is None:
            problems.append(f"Item ID {item_id} was not in the original list and was skipped.")
            continue
        old_label = str(old["brand_model"])
        if bool(new.get("Delete", False)):
            did_delete = False
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                current = conn.execute("SELECT brand_model FROM inventory WHERE id = ?", (item_id,)).fetchone()
                if current is None:
                    problems.append(f"'{old_label}' was already removed by another session.")
                else:
                    current_label = str(current["brand_model"])
                    linked = conn.execute(
                        "SELECT (SELECT COUNT(*) FROM project_dispatches WHERE inventory_id = ?) + "
                        "(SELECT COUNT(*) FROM invoice_items WHERE inventory_id = ?) + "
                        "(SELECT COUNT(*) FROM project_boq WHERE inventory_id = ?) + "
                        "(SELECT COUNT(*) FROM project_cost_items WHERE inventory_id = ?) + "
                        "(SELECT COUNT(*) FROM serials WHERE LOWER(TRIM(item_name)) = LOWER(TRIM(?)))",
                        (item_id, item_id, item_id, item_id, current_label),
                    ).fetchone()[0]
                    if linked:
                        problems.append(
                            f"'{current_label}' was not deleted because it is linked to {linked} historical project, invoice, BOQ or serial record(s)."
                        )
                    else:
                        did_delete = conn.execute("DELETE FROM inventory WHERE id = ?", (item_id,)).rowcount == 1
            if did_delete:
                deleted += 1
            continue

        category = str(new.get("category", "") or "").strip()
        name = str(new.get("brand_model", "") or "").strip()
        unit = str(new.get("unit", "") or "").strip()
        values: dict[str, float] = {}
        invalid = False
        for field in num_fields:
            try:
                value = float(pd.to_numeric(new.get(field), errors="raise"))
                if not math.isfinite(value) or value < 0:
                    raise ValueError
                values[field] = value
            except (TypeError, ValueError, OverflowError):
                problems.append(f"'{old_label}': {field.replace('_', ' ')} must be a valid non-negative number.")
                invalid = True
        if invalid:
            continue
        unchanged = (
            category == str(old["category"]).strip()
            and name == str(old["brand_model"]).strip()
            and unit == str(old["unit"])
            and all(abs(values[f] - float(old[f] or 0)) < 1e-9 for f in num_fields)
        )
        if unchanged:
            continue
        if not category or not name or not unit:
            problems.append(f"Item #{item_id}: category, name and unit are required - not saved.")
            continue
        did_update = False
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            current = conn.execute(
                "SELECT category, brand_model, unit, watt, unit_cost, sale_price FROM inventory WHERE id = ?",
                (item_id,),
            ).fetchone()
            if current is None:
                problems.append(f"'{old_label}' was removed by another session; refresh the catalogue list.")
            else:
                stale = (
                    str(current["category"]).strip() != str(old["category"]).strip()
                    or str(current["brand_model"]).strip() != str(old["brand_model"]).strip()
                    or str(current["unit"]) != str(old["unit"])
                    or any(abs(float(current[f] or 0) - float(old[f] or 0)) >= 1e-9 for f in num_fields)
                )
                duplicate = conn.execute(
                    "SELECT 1 FROM inventory WHERE id != ? AND LOWER(TRIM(category)) = LOWER(?) AND LOWER(TRIM(brand_model)) = LOWER(?)",
                    (item_id, category, name),
                ).fetchone()
                if stale:
                    problems.append(f"'{old_label}' changed in another session. Refresh before saving.")
                elif duplicate:
                    problems.append(f"'{name}' already exists in category '{category}' - not saved.")
                else:
                    did_update = conn.execute(
                        """UPDATE inventory SET category = ?, brand_model = ?, unit = ?, watt = ?,
                           unit_cost = ?, sale_price = ?, per_watt_rate = ? WHERE id = ?""",
                        (category, name, unit, values["watt"], values["unit_cost"], values["sale_price"],
                         round(values["unit_cost"] / values["watt"], 2) if values["watt"] > 0 else 0.0,
                         item_id),
                    ).rowcount == 1
                    if did_update and name != str(old["brand_model"]).strip():
                        conn.execute(
                            "UPDATE serials SET item_name = ? WHERE LOWER(TRIM(item_name)) = LOWER(TRIM(?))",
                            (name, str(old["brand_model"]).strip()),
                        )
        if did_update:
            updated += 1
    return updated, deleted, problems


def project_manage_section(conn: sqlite3.Connection) -> None:
    """Edit project details (contract value is recalculated) or delete an unused project."""
    st.markdown("#### Edit / Delete Project")
    df = pd.read_sql("SELECT * FROM projects ORDER BY id DESC", conn)
    lbl = {int(r.id): f"{r.project_name} - {r.client_name or 'No client'} (#{int(r.id)})" for r in df.itertuples()}
    pid = st.selectbox("Project", list(lbl), format_func=lbl.get, key="pm_sel")
    p = df[df["id"] == pid].iloc[0]
    types = ["With Material", "Labour Only"]
    with st.form(f"pm_form_{int(pid)}"):
        a, b, c = st.columns(3)
        name = a.text_input("Project Name *", value=str(p["project_name"]))
        client = b.text_input("Client", value=str(p["client_name"] or ""))
        watts = c.number_input("System Capacity (Watt)", min_value=1.0, value=float(p["capacity_kw"] or 0.0) * 1000, step=100.0)
        d, e = st.columns(2)
        ctype = d.selectbox("Contract Type", types, index=types.index(p["contract_type"]) if p["contract_type"] in types else 0)
        rate = e.number_input("Project Taken Rate per Watt (PKR)", min_value=0.0, value=float(p["per_watt_rate"] or 0.0), step=1.0)
        if st.form_submit_button("Save Project Changes", type="primary"):
            if not name.strip():
                st.error("Project Name is required.")
            elif watts * rate <= 0:
                st.error("Rate per watt must be greater than zero.")
            elif conn.execute(
                "SELECT 1 FROM projects WHERE id != ? AND LOWER(TRIM(project_name)) = LOWER(?) AND LOWER(TRIM(COALESCE(client_name,''))) = LOWER(?)",
                (int(pid), name.strip(), client.strip()),
            ).fetchone():
                st.error("Another project with this name and client already exists.")
            else:
                with conn:
                    old_name = str(p["project_name"])
                    old_name_count = int(conn.execute(
                        "SELECT COUNT(*) FROM projects WHERE LOWER(TRIM(project_name)) = LOWER(TRIM(?))",
                        (old_name,),
                    ).fetchone()[0])
                    conn.execute(
                        "UPDATE projects SET project_name=?, client_name=?, capacity_kw=?, contract_type=?, per_watt_rate=?, contract_amount=? WHERE id=?",
                        (name.strip(), client.strip(), watts / 1000.0, ctype, rate, watts * rate, int(pid)),
                    )
                    conn.execute(
                        "UPDATE transactions SET project_name = ? WHERE project_id = ?",
                        (name.strip(), int(pid)),
                    )
                    # Serial records store the historic site name; only update when that name was unambiguous.
                    if old_name_count == 1:
                        conn.execute(
                            "UPDATE serials SET assigned_project = ? WHERE assigned_project = ?",
                            (name.strip(), old_name),
                        )
                flash("success", "Project updated. Contract value recalculated.")
                st.rerun()
    used = conn.execute(
        """SELECT (SELECT COUNT(*) FROM project_dispatches WHERE project_id = ?) +
                  (SELECT COUNT(*) FROM project_boq WHERE project_id = ?) +
                  (SELECT COUNT(*) FROM project_cost_items WHERE project_id = ?) +
                  (SELECT COUNT(*) FROM labour_contracts WHERE project_id = ?) +
                  (SELECT COUNT(*) FROM labour_payments WHERE project_id = ?) +
                  (SELECT COUNT(*) FROM transactions
                   WHERE project_id = ? OR (project_id IS NULL
                     AND LOWER(TRIM(project_name)) = LOWER(TRIM(?)))) +
                  (SELECT COUNT(*) FROM item_rate_history WHERE project_id = ?) +
                  (SELECT COUNT(*) FROM serials
                   WHERE LOWER(TRIM(assigned_project)) = LOWER(TRIM(?)))""",
        (int(pid), int(pid), int(pid), int(pid), int(pid), int(pid), str(p["project_name"]), int(pid), str(p["project_name"])),
    ).fetchone()[0]
    if used or float(p["received_amount"] or 0) > 0:
        st.caption(f"This project has {used} dispatch/labour/ledger record(s) or received payments, so it cannot be deleted.")
    elif st.checkbox("Confirm: permanently delete this unused project", key=f"pm_sure_{int(pid)}") and st.button("Delete Project", key="pm_del"):
        with conn:
            conn.execute("DELETE FROM projects WHERE id = ?", (int(pid),))
        flash("success", "Project deleted.")
        st.rerun()


def record_item_rate(
    conn: sqlite3.Connection,
    inventory_id: int,
    rate_type: str,
    rate_date: date,
    quantity: float,
    unit_rate: float,
    supplier_or_party: str = "",
    project_id: int | None = None,
    cost_side: str = "Electrical",
    reference: str = "",
    notes: str = "",
    add_to_store: bool = False,
) -> float:
    """Log a market purchase or installed/customer rate; optionally receive the purchase into the store."""
    if rate_type not in ("Market Purchase", "Installed / Customer"):
        raise ValueError("Select a valid rate type.")
    quantity, unit_rate = float(quantity), float(unit_rate)
    if not math.isfinite(quantity) or quantity <= 0:
        raise ValueError("Quantity must be greater than zero.")
    if not math.isfinite(unit_rate) or unit_rate < 0:
        raise ValueError("Rate must be a valid non-negative amount.")
    if cost_side not in SIDE_COLUMN:
        raise ValueError("Select a valid project cost allocation side.")
    total = round(quantity * unit_rate, 2)
    if not math.isfinite(total):
        raise ValueError("Quantity multiplied by rate is too large to calculate safely.")
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        item = conn.execute("SELECT id, brand_model, watt FROM inventory WHERE id = ?", (int(inventory_id),)).fetchone()
        if item is None:
            raise ValueError("Selected catalogue item no longer exists. Refresh and try again.")
        project = None
        if project_id:
            project = conn.execute("SELECT id, project_name FROM projects WHERE id = ?", (int(project_id),)).fetchone()
            if project is None:
                raise ValueError("Selected project no longer exists. Refresh and try again.")
        conn.execute(
            """INSERT INTO item_rate_history
               (inventory_id, item_name, rate_type, rate_date, quantity, unit_rate, total_amount,
                supplier_or_party, project_id, cost_side, reference, notes, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (int(inventory_id), str(item["brand_model"]), rate_type, str(rate_date), quantity, unit_rate,
             total, supplier_or_party.strip(), int(project_id) if project_id else None,
             cost_side, reference.strip(), notes.strip(), datetime.now().isoformat(timespec="seconds")),
        )
        if rate_type == "Market Purchase":
            watt = float(item["watt"] or 0)
            conn.execute(
                "UPDATE inventory SET unit_cost = ?, per_watt_rate = ? WHERE id = ?",
                (unit_rate, round(unit_rate / watt, 2) if watt > 0 else 0.0, int(inventory_id)),
            )
            if add_to_store and store_is_on(conn):
                post_store_movement(conn, int(inventory_id), quantity, "Purchase / Receive", unit_cost=unit_rate,
                                    reference=reference or supplier_or_party or "Market purchase",
                                    notes=notes, moved_on=_parse_date(rate_date))
            if project:
                project_cost_col = SIDE_COLUMN[cost_side]
                conn.execute(
                    f"UPDATE projects SET {project_cost_col} = {project_cost_col} + ?, total_cost = total_cost + ? WHERE id = ?",
                    (total, total, int(project_id)),
                )
                conn.execute(
                    """INSERT INTO transactions
                       (tx_date, project_name, tx_type, cost_side, category, description, amount, project_id)
                       VALUES (?, ?, 'Project Expense', ?, 'Direct Market Purchase', ?, ?, ?)""",
                    (str(rate_date), str(project["project_name"]), cost_side,
                     f"Purchased {quantity:g} {item['brand_model']} @ PKR {unit_rate:,.2f} | {reference.strip()} {notes.strip()}".strip(),
                     total, int(project_id)),
                )
        else:
            conn.execute("UPDATE inventory SET sale_price = ? WHERE id = ?", (unit_rate, int(inventory_id)))
    return total


def _rate_history_df(conn: sqlite3.Connection, limit: int | None = None) -> pd.DataFrame:
    suffix = f" LIMIT {int(limit)}" if limit else ""
    return pd.read_sql(
        """SELECT h.id AS ID, h.rate_date AS Date, h.item_name AS Product,
                  h.rate_type AS Rate_Type, h.quantity AS Quantity, h.unit_rate AS Unit_Rate,
                  h.total_amount AS Total_Amount, h.supplier_or_party AS Supplier_or_Party,
                  COALESCE(p.project_name, 'General / Unassigned') AS Project,
                  h.cost_side AS Cost_Side, h.reference AS Reference, h.notes AS Notes
           FROM item_rate_history h LEFT JOIN projects p ON p.id = h.project_id
           ORDER BY h.rate_date DESC, h.id DESC""" + suffix,
        conn,
    )


def rate_entry_form(conn: sqlite3.Connection, key_prefix: str = "rate_entry") -> None:
    """Shared direct-market purchase / installed-price form for Inventory and Projects."""
    inv = pd.read_sql("SELECT id, category, brand_model, unit, unit_cost, sale_price FROM inventory ORDER BY category, brand_model", conn)
    if inv.empty:
        st.info("Add products to the catalogue first.")
        return
    projects = pd.read_sql("SELECT id, project_name, client_name, capacity_kw FROM projects ORDER BY id DESC", conn)
    item_labels = {
        int(r.id): f"{r.category} | {r.brand_model} ({r.unit}) · Last purchase PKR {r.unit_cost:,.2f} · Installed PKR {r.sale_price:,.2f}"
        for r in inv.itertuples()
    }
    project_labels = {0: "General / Not linked to a project"}
    project_labels.update({int(r.id): f"{r.project_name} — {r.client_name or 'No client'} (#{int(r.id)})" for r in projects.itertuples()})
    with st.form(f"{key_prefix}_form", clear_on_submit=True):
        a1, a2, a3 = st.columns([2, 1.2, 1])
        item_id = a1.selectbox("Product", list(item_labels), format_func=item_labels.get, key=f"{key_prefix}_item")
        rate_type = a2.selectbox("What rate are you recording?", ["Market Purchase", "Installed / Customer"] , key=f"{key_prefix}_type",
                                 format_func=lambda v: "Market purchase rate (buying price)" if v == "Market Purchase" else "Installed / customer rate (selling price)")
        qty = a3.number_input("Quantity", min_value=0.01, value=1.0, step=1.0, key=f"{key_prefix}_qty")
        b1, b2, b3 = st.columns(3)
        rate_default = float(inv.loc[inv["id"] == item_id, "unit_cost" if rate_type == "Market Purchase" else "sale_price"].iloc[0])
        unit_rate = b1.number_input("Rate per Unit (PKR)", min_value=0.0, value=rate_default, step=100.0, key=f"{key_prefix}_rate")
        entry_date = b2.date_input("Date", value=date.today(), key=f"{key_prefix}_date")
        project_id = b3.selectbox("Project (optional)", list(project_labels), format_func=project_labels.get, key=f"{key_prefix}_project")
        c1, c2, c3 = st.columns(3)
        party_label = "Supplier / Market" if rate_type == "Market Purchase" else "Customer / Installer / Party"
        party = c1.text_input(party_label, key=f"{key_prefix}_party")
        side = c2.selectbox("Cost Allocation", list(SIDE_COLUMN), key=f"{key_prefix}_side", disabled=(rate_type != "Market Purchase" or project_id == 0))
        reference = c3.text_input("Bill / Voucher / Reference", key=f"{key_prefix}_ref")
        notes = st.text_input("Notes", key=f"{key_prefix}_notes")
        add_store = False
        if store_is_on(conn):
            add_store = st.checkbox(
                "Also receive this purchase into the Store (Stock In)", value=True, key=f"{key_prefix}_to_store",
                help="Applies to market purchases. Untick it if the material went straight to a site and never entered the store.",
            )
        st.caption(f"Total value: PKR {float(qty) * float(unit_rate):,.2f}." + (
            " Tick the box above to add a market purchase to the store." if store_is_on(conn)
            else " This records the purchase/installation quantity and rate only."))
        submitted = st.form_submit_button("Save Rate Record", type="primary")
        if submitted:
            try:
                total = record_item_rate(
                    conn, int(item_id), rate_type, entry_date, float(qty), float(unit_rate), party,
                    int(project_id) if project_id else None, side, reference, notes, add_store,
                )
            except ValueError as exc:
                st.error(str(exc))
            else:
                flash("success", f"{rate_type} record saved. Total: PKR {total:,.2f}.")
                st.rerun()


# ==============================================================================
# STORE (optional stock in / out ledger, integrated with the inventory catalogue)
# ==============================================================================
# Master switch: app_meta key "store_enabled" ("1" = ON). While OFF the app behaves exactly like a
# direct-purchase workflow. While ON, inventory.stock_qty is the live store balance and every change
# is written to the stock_movements ledger.
STORE_IN_TYPES = ["Purchase / Receive", "Return from Site", "Opening Balance", "Other In"]
STORE_OUT_TYPES = ["Issue to Project", "Damaged / Lost", "Other Out"]


def store_setting(conn: sqlite3.Connection, key: str, default: str = "0") -> bool:
    row = conn.execute("SELECT value FROM app_meta WHERE key = ?", (key,)).fetchone()
    return (row["value"] if row and row["value"] is not None else default) == "1"


def set_store_setting(conn: sqlite3.Connection, key: str, on: bool) -> None:
    with conn:
        conn.execute(
            "INSERT INTO app_meta(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, "1" if on else "0"),
        )


def store_is_on(conn: sqlite3.Connection) -> bool:
    return store_setting(conn, "store_enabled")


def post_store_movement(
    conn: sqlite3.Connection, inventory_id: int, quantity_change: float, movement_type: str, *,
    unit_cost: float = 0.0, reference: str = "", notes: str = "", moved_on: date | None = None,
) -> float:
    """Change one item's store balance and log it. Call inside an open transaction; returns the new balance."""
    qty = round(float(quantity_change), 4)
    if not math.isfinite(qty) or qty == 0:
        raise ValueError("Quantity must be a non-zero number.")
    item = conn.execute(
        "SELECT id, brand_model, unit, stock_qty FROM inventory WHERE id = ?", (int(inventory_id),)
    ).fetchone()
    if item is None:
        raise ValueError("Selected catalogue item no longer exists. Refresh and try again.")
    available = float(item["stock_qty"] or 0)
    balance = round(available + qty, 4)
    if balance < 0 and not store_setting(conn, "store_allow_negative"):
        raise ValueError(
            f"Not enough store stock for '{item['brand_model']}': available {available:g} {item['unit']}, "
            f"needed {abs(qty):g}. Receive stock on the Store In / Out page first, or switch Store Management off."
        )
    conn.execute("UPDATE inventory SET stock_qty = ? WHERE id = ?", (balance, int(inventory_id)))
    stamp = datetime.combine(moved_on or date.today(), datetime.now().time()).isoformat(timespec="seconds")
    conn.execute(
        """INSERT INTO stock_movements
           (inventory_id, item_name, movement_type, quantity_change, balance_after, unit_cost, reference, notes, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (int(inventory_id), str(item["brand_model"]), movement_type, qty, balance, float(unit_cost or 0),
         reference.strip(), notes.strip(), stamp),
    )
    return balance


def _invoice_store_lines(conn: sqlite3.Connection, invoice_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        """SELECT inventory_id, SUM(quantity) AS qty FROM invoice_items
           WHERE invoice_id = ? AND inventory_id IS NOT NULL GROUP BY inventory_id""",
        (int(invoice_id),),
    ).fetchall()


def deduct_invoice_stock(conn: sqlite3.Connection, invoice_id: int, number: str, *, force: bool = False) -> None:
    """Take an invoice's catalogue items out of the store (only when Store is ON, or force=True)."""
    if not (force or store_is_on(conn)):
        return
    for line in _invoice_store_lines(conn, invoice_id):
        post_store_movement(conn, int(line["inventory_id"]), -float(line["qty"]), "Sold / Invoice",
                            reference=f"Invoice {number}")
    conn.execute("UPDATE invoices SET stock_deducted = 1 WHERE id = ?", (int(invoice_id),))


def restore_invoice_stock(conn: sqlite3.Connection, invoice_id: int, number: str, reason: str) -> bool:
    """Put back what this invoice took from the store. Returns True if anything had been deducted."""
    row = conn.execute("SELECT stock_deducted FROM invoices WHERE id = ?", (int(invoice_id),)).fetchone()
    if row is None or not int(row["stock_deducted"] or 0):
        return False
    for line in _invoice_store_lines(conn, invoice_id):
        if conn.execute("SELECT 1 FROM inventory WHERE id = ?", (int(line["inventory_id"]),)).fetchone():
            post_store_movement(conn, int(line["inventory_id"]), float(line["qty"]), "Invoice Reversal",
                                reference=f"Invoice {number}", notes=reason)
    conn.execute("UPDATE invoices SET stock_deducted = 0 WHERE id = ?", (int(invoice_id),))
    return True


def _store_item_labels(df: pd.DataFrame) -> dict[int, str]:
    return {
        int(r.id): f"{r.category} | {r.brand_model} ({r.unit}) — in store: {float(r.stock_qty or 0):g}"
        for r in df.itertuples()
    }


def _store_balances(conn: sqlite3.Connection) -> pd.DataFrame:
    df = pd.read_sql(
        """SELECT id, category, brand_model, unit, stock_qty, min_alert_qty, unit_cost
           FROM inventory ORDER BY category, brand_model""",
        conn,
    )
    df["stock_qty"] = df["stock_qty"].fillna(0.0)
    df["min_alert_qty"] = df["min_alert_qty"].fillna(0.0)
    df["stock_value"] = df["stock_qty"] * df["unit_cost"].fillna(0.0)
    df["status"] = [
        "Out of stock" if q <= 0 else ("Low" if m > 0 and q <= m else "OK")
        for q, m in zip(df["stock_qty"], df["min_alert_qty"])
    ]
    return df


def _store_history_df(conn: sqlite3.Connection, start: date, end: date, inventory_id: int = 0) -> pd.DataFrame:
    sql = """SELECT m.id AS ID, substr(m.created_at, 1, 16) AS Date_Time, m.item_name AS Product,
                    m.movement_type AS Type, m.quantity_change AS Qty_Change, m.balance_after AS Balance_After,
                    m.unit_cost AS Unit_Cost, m.reference AS Reference, m.notes AS Notes
             FROM stock_movements m
             WHERE substr(m.created_at, 1, 10) BETWEEN ? AND ?"""
    params: list = [str(start), str(end)]
    if inventory_id:
        sql += " AND m.inventory_id = ?"
        params.append(int(inventory_id))
    return pd.read_sql(sql + " ORDER BY m.created_at DESC, m.id DESC", conn, params=params)


def _store_post(conn: sqlite3.Connection, inventory_id: int, change: float, mtype: str, **kw) -> bool:
    """Run one movement in its own transaction and report errors in the UI. True on success."""
    try:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            balance = post_store_movement(conn, inventory_id, change, mtype, **kw)
    except ValueError as exc:
        st.error(str(exc))
        return False
    flash("success", f"{mtype} saved. New store balance: {balance:g}.")
    return True


def page_store(conn: sqlite3.Connection) -> None:
    is_admin = current_role() == "admin"
    enabled = store_is_on(conn)
    section_card("Store Management", "Optional store ledger. Turn it ON to track stock in / out against the Inventory catalogue.")
    c_toggle, c_text = st.columns([1.2, 3])
    wanted = c_toggle.toggle(
        "Store Management ON" if enabled else "Store Management OFF",
        value=enabled, key="store_enabled_toggle", disabled=not is_admin,
        help="Admin only. OFF = inventory works directly with no store balances.",
    )
    c_text.caption(
        "ON: catalogue items on invoices are taken out of the store automatically, and stock you receive is added back. "
        "OFF: Inventory works directly and no balances are touched. Your store history is always kept."
        + ("" if is_admin else " Only an administrator can switch this.")
    )
    if wanted != enabled:
        set_store_setting(conn, "store_enabled", wanted)
        flash("success", "Store Management is now ON. Invoices will use the store." if wanted
              else "Store Management is now OFF. Inventory works directly; store history is kept.")
        st.rerun()

    if not enabled:
        st.info(
            "Store Management is OFF — invoices, quotations and rates work directly from the Inventory catalogue. "
            "Switch it ON above to manage stock in and out."
        )
        history = _store_history_df(conn, date(2000, 1, 1), date.today())
        if not history.empty:
            with st.expander(f"Earlier store history ({len(history)} movements, read-only)"):
                show_df(history)
        return

    bal = _store_balances(conn)
    if bal.empty:
        st.info("Add products in Inventory & Rates first; they will appear here.")
        return
    today_moves = int(conn.execute(
        "SELECT COUNT(*) FROM stock_movements WHERE substr(created_at, 1, 10) = ?", (str(date.today()),)
    ).fetchone()[0])
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Items in Store", int((bal["stock_qty"] > 0).sum()))
    k2.metric("Store Value (at last purchase rate)", f"PKR {bal['stock_value'].clip(lower=0).sum():,.0f}")
    k3.metric("Low / Out of Stock", int((bal["status"] != "OK").sum()))
    k4.metric("Movements Today", today_moves)

    t_bal, t_in, t_out, t_adj, t_hist, t_set = st.tabs(
        ["Stock Balance", "Stock In", "Stock Out", "Stock Count / Adjust", "Movement History", "Alert Levels"]
    )
    labels = _store_item_labels(bal)

    with t_bal:
        f1, f2, f3 = st.columns([1, 2, 1])
        cat = f1.selectbox("Category", ["All"] + sorted(bal["category"].dropna().unique().tolist()), key="store_bal_cat")
        search = f2.text_input("Search product", key="store_bal_search").strip()
        only_low = f3.checkbox("Low / out of stock only", key="store_bal_low")
        view = bal
        if cat != "All":
            view = view[view["category"] == cat]
        if search:
            view = view[view["brand_model"].fillna("").str.contains(search, case=False, regex=False)]
        if only_low:
            view = view[view["status"] != "OK"]
        out = view.rename(columns={
            "category": "Category", "brand_model": "Product", "unit": "Unit", "stock_qty": "In Store",
            "min_alert_qty": "Alert Level", "unit_cost": "Unit Cost (PKR)", "stock_value": "Value (PKR)", "status": "Status",
        }).drop(columns=["id"])
        excel_download_button(out, "universal_solar_store_balance.xlsx", "xl_store_balance")
        show_df(out)

    with t_in:
        with st.form("store_in_form", clear_on_submit=True):
            a1, a2, a3 = st.columns([2.4, 1, 1])
            item_id = a1.selectbox("Product", list(labels), format_func=labels.get, key="store_in_item")
            qty = a2.number_input("Quantity In", min_value=0.01, value=1.0, step=1.0, key="store_in_qty")
            moved = a3.date_input("Date", value=date.today(), key="store_in_date")
            b1, b2, b3 = st.columns(3)
            mtype = b1.selectbox("Type", STORE_IN_TYPES, key="store_in_type")
            cost = b2.number_input("Unit Cost (PKR, optional)", min_value=0.0, value=0.0, key="store_in_cost")
            ref = b3.text_input("Supplier / Bill / Reference", key="store_in_ref")
            notes = st.text_input("Notes", key="store_in_notes")
            if st.form_submit_button("Add to Store", type="primary"):
                if _store_post(conn, int(item_id), float(qty), mtype, unit_cost=cost, reference=ref, notes=notes, moved_on=moved):
                    st.rerun()

    with t_out:
        projects = pd.read_sql("SELECT id, project_name, client_name FROM projects ORDER BY id DESC", conn)
        project_labels = {0: "— Not linked to a project —"}
        project_labels.update({int(r.id): f"{r.project_name} — {r.client_name or 'No client'}" for r in projects.itertuples()})
        with st.form("store_out_form", clear_on_submit=True):
            a1, a2, a3 = st.columns([2.4, 1, 1])
            item_id = a1.selectbox("Product", list(labels), format_func=labels.get, key="store_out_item")
            qty = a2.number_input("Quantity Out", min_value=0.01, value=1.0, step=1.0, key="store_out_qty")
            moved = a3.date_input("Date", value=date.today(), key="store_out_date")
            b1, b2, b3 = st.columns(3)
            mtype = b1.selectbox("Type", STORE_OUT_TYPES, key="store_out_type")
            project_id = b2.selectbox("Project (optional)", list(project_labels), format_func=project_labels.get, key="store_out_project")
            ref = b3.text_input("Reference / Issued to", key="store_out_ref")
            notes = st.text_input("Notes", key="store_out_notes")
            st.caption("Invoices take their catalogue items out of the store automatically. Use this form for site issues, damage and other usage.")
            if st.form_submit_button("Take Out of Store", type="primary"):
                reference = " | ".join(p for p in (project_labels[project_id] if project_id else "", ref.strip()) if p)
                if _store_post(conn, int(item_id), -float(qty), mtype, reference=reference, notes=notes, moved_on=moved):
                    st.rerun()

    with t_adj:
        st.caption("After a physical count, enter what is really on the shelf. The difference is posted as an adjustment.")
        with st.form("store_adj_form", clear_on_submit=True):
            a1, a2 = st.columns([2.4, 1])
            item_id = a1.selectbox("Product", list(labels), format_func=labels.get, key="store_adj_item")
            counted = a2.number_input("Counted Quantity", min_value=0.0, value=0.0, step=1.0, key="store_adj_qty")
            notes = st.text_input("Reason / Notes", key="store_adj_notes")
            if st.form_submit_button("Post Adjustment", type="primary"):
                current = float(bal.loc[bal["id"] == int(item_id), "stock_qty"].iloc[0])
                delta = round(float(counted) - current, 4)
                if delta == 0:
                    st.info("Counted quantity matches the store balance. Nothing to adjust.")
                elif _store_post(conn, int(item_id), delta, "Stock Count Adjustment", notes=notes or "Physical count"):
                    st.rerun()

    with t_hist:
        h1, h2, h3 = st.columns([1, 1, 2])
        start = h1.date_input("From", value=date.today().replace(day=1), key="store_hist_from")
        end = h2.date_input("To", value=date.today(), key="store_hist_to")
        pick = h3.selectbox("Product", [0] + list(labels), format_func=lambda v: "All products" if v == 0 else labels[v], key="store_hist_item")
        history = _store_history_df(conn, start, end, int(pick))
        excel_download_button(history, "universal_solar_store_history.xlsx", "xl_store_history")
        if history.empty:
            st.info("No store movements in this period.")
        else:
            show_df(history)

    with t_set:
        st.caption("Set the quantity at or below which an item is flagged Low. Use 0 for no alert.")
        edit = bal[["id", "category", "brand_model", "unit", "min_alert_qty"]].copy()
        edited = st.data_editor(
            edit, key="store_alert_grid", hide_index=True, num_rows="fixed",
            disabled=["id", "category", "brand_model", "unit"],
            column_config={"min_alert_qty": st.column_config.NumberColumn("Alert Level", min_value=0.0)},
            **STRETCH,
        )
        if st.button("Save Alert Levels", type="primary", key="store_alert_save"):
            with conn:
                conn.executemany(
                    "UPDATE inventory SET min_alert_qty = ? WHERE id = ?",
                    [(float(r.min_alert_qty or 0), int(r.id)) for r in edited.itertuples()],
                )
            flash("success", "Alert levels saved.")
            st.rerun()
        st.markdown("---")
        allow_neg = store_setting(conn, "store_allow_negative")
        new_neg = st.checkbox(
            "Allow stock to go below zero (warn only)", value=allow_neg, key="store_allow_neg", disabled=not is_admin,
            help="When off, an invoice or issue that needs more than the store holds is blocked.",
        )
        if new_neg != allow_neg:
            set_store_setting(conn, "store_allow_negative", new_neg)
            st.rerun()


def page_inventory(conn: sqlite3.Connection) -> None:
    st.caption(
        "Product catalogue and rate history. "
        + ("Store Management is ON — balances and stock in / out are on the Store In / Out page."
           if store_is_on(conn) else
           "Store Management is OFF — materials are bought directly and no stock balance is kept. "
           "Turn it on from the Store In / Out page if you want a store.")
    )
    t_catalogue, t_rates, t_history, t_sn = st.tabs(
        ["Product & Rate Catalogue", "Record Market / Installed Rate", "Rate History", "Equipment Serials"]
    )

    with t_catalogue:
        item_count = int(conn.execute("SELECT COUNT(*) FROM inventory").fetchone()[0])
        last_purchase = float(conn.execute(
            "SELECT COALESCE(SUM(total_amount), 0) FROM item_rate_history WHERE rate_type = 'Market Purchase'"
        ).fetchone()[0])
        installed_value = float(conn.execute(
            "SELECT COALESCE(SUM(total_amount), 0) FROM item_rate_history WHERE rate_type = 'Installed / Customer'"
        ).fetchone()[0])
        k1, k2, k3 = st.columns(3)
        k1.metric("Catalogue Products", item_count)
        k2.metric("Recorded Market Purchases", f"PKR {last_purchase:,.0f}")
        k3.metric("Recorded Installed Value", f"PKR {installed_value:,.0f}")

        with st.form("inv_form", clear_on_submit=True):
            c1, c2, c3, c4 = st.columns(4)
            cat = c1.text_input("Category *", placeholder="e.g. Solar Panels, Electrical, Civil")
            model = c2.text_input("Item Name / Brand / Model *")
            unit = c3.selectbox("Unit", UNIT_OPTIONS)
            watt = c4.number_input("Rating (Watt, optional)", min_value=0.0, value=0.0)
            c5, c6 = st.columns(2)
            cost = c5.number_input("Reference / Last Market Purchase Rate (PKR per unit)", min_value=0.0)
            price = c6.number_input("Standard Installed / Customer Rate (PKR per unit)", min_value=0.0)
            if st.form_submit_button("Add Product to Catalogue", type="primary"):
                if not cat.strip() or not model.strip():
                    st.error("Category and Item Name are required.")
                elif conn.execute(
                    "SELECT 1 FROM inventory WHERE LOWER(TRIM(category)) = LOWER(TRIM(?)) AND LOWER(TRIM(brand_model)) = LOWER(TRIM(?))",
                    (cat.strip(), model.strip()),
                ).fetchone():
                    st.error("This product already exists in this category. Edit its rates in the catalogue grid or record a new rate entry.")
                else:
                    with conn:
                        conn.execute(
                            """INSERT INTO inventory
                               (category, brand_model, watt, unit, stock_qty, min_alert_qty,
                                unit_cost, per_watt_rate, sale_price)
                               VALUES (?, ?, ?, ?, 0, 0, ?, ?, ?)""",
                            (cat.strip(), model.strip(), watt, unit, cost,
                             round(cost / watt, 2) if watt > 0 else 0.0, price),
                        )
                    st.session_state["_inv_grid_version"] = int(st.session_state.get("_inv_grid_version", 0)) + 1
                    flash("success", "Product added to catalogue. It is now available in Invoices and Quotations.")
                    st.rerun()

        inv_df = pd.read_sql(
            """SELECT id, category, brand_model, unit, watt, unit_cost, per_watt_rate, sale_price
               FROM inventory ORDER BY category, id DESC""",
            conn,
        )
        f1, f2 = st.columns([1, 2])
        categories = ["All"] + sorted(inv_df["category"].dropna().unique().tolist())
        cat_filter = f1.selectbox("Filter by Category", categories, key="catalogue_filter")
        search = f2.text_input("Search Product / Brand / Model", key="catalogue_search").strip()
        if cat_filter != "All":
            inv_df = inv_df[inv_df["category"] == cat_filter]
        if search:
            mask = inv_df["brand_model"].fillna("").str.contains(search, case=False, regex=False) | inv_df["category"].fillna("").str.contains(search, case=False, regex=False)
            inv_df = inv_df[mask]
        excel_download_button(inv_df, "universal_solar_product_rate_catalogue.xlsx", "xl_catalogue_export")
        st.markdown("#### Edit / Delete Products")
        st.caption("Edit the last market purchase rate and standard installed rate directly. Tick Delete and save to remove an unused catalogue product. Historical rate records remain saved.")
        if inv_df.empty:
            st.info("No products match this filter.")
        else:
            grid = inv_df.copy()
            unit_options = sorted(set(UNIT_OPTIONS) | set(grid["unit"].dropna().astype(str)))
            grid.insert(0, "Delete", False)
            version = int(st.session_state.get("_inv_grid_version", 0))
            grid_key = f"catalogue_grid_{version}_{cat_filter}_{search}"
            edited = st.data_editor(
                grid, key=grid_key, hide_index=True, num_rows="fixed",
                disabled=["id", "per_watt_rate"],
                column_config={
                    "Delete": st.column_config.CheckboxColumn("🗑️ Delete"),
                    "id": st.column_config.NumberColumn("ID"),
                    "category": st.column_config.TextColumn("Category", required=True),
                    "brand_model": st.column_config.TextColumn("Product / Brand / Model", required=True, width="large"),
                    "unit": st.column_config.SelectboxColumn("Unit", options=unit_options),
                    "watt": st.column_config.NumberColumn("Watt", min_value=0.0),
                    "unit_cost": st.column_config.NumberColumn("Last Purchase Rate (PKR)", min_value=0.0, format="%.2f"),
                    "per_watt_rate": st.column_config.NumberColumn("Purchase Rate / Watt", format="%.2f"),
                    "sale_price": st.column_config.NumberColumn("Installed Rate (PKR)", min_value=0.0, format="%.2f"),
                },
                **STRETCH,
            )
            remove_n = int(edited["Delete"].sum())
            confirm = True
            if remove_n:
                confirm = st.checkbox(f"Confirm permanent deletion of {remove_n} selected catalogue product(s)", key=f"catalogue_delete_confirm_{version}")
            if st.button("Save Catalogue Changes", type="primary", key="catalogue_save"):
                if not confirm:
                    st.error("Please confirm the selected product deletion.")
                else:
                    updated, deleted, problems = apply_inventory_grid(conn, inv_df, edited)
                    st.session_state["_inv_grid_version"] = version + 1
                    message = f"{updated} product(s) updated, {deleted} deleted."
                    if problems:
                        message += "\n\n" + "\n\n".join(problems)
                    flash("warning" if problems else "success", message)
                    st.rerun()

        with st.expander("⚡ Bulk rate change (increase / decrease all rates by %)"):
            all_cats = ["All"] + sorted(pd.read_sql("SELECT DISTINCT category FROM inventory", conn)["category"].dropna().tolist())
            bk1, bk2, bk3 = st.columns(3)
            bulk_cat = bk1.selectbox("Category", all_cats, key="bulk_cat")
            bulk_which = bk2.selectbox(
                "Rate to change", ["both", "purchase", "installed"], key="bulk_which",
                format_func={"both": "Both rates", "purchase": "Purchase rate only", "installed": "Installed / customer rate only"}.get,
            )
            bulk_pct = bk3.number_input("Change % (minus to decrease)", min_value=-90.0, max_value=500.0, value=0.0, step=1.0, key="bulk_pct")
            if st.button("Apply Bulk Rate Change", key="bulk_apply"):
                if bulk_pct == 0:
                    st.warning("Enter a percentage other than 0.")
                else:
                    try:
                        n_changed = bulk_adjust_rates(conn, bulk_cat, bulk_which, float(bulk_pct))
                    except ValueError as exc:
                        st.error(str(exc))
                    else:
                        st.session_state["_inv_grid_version"] = int(st.session_state.get("_inv_grid_version", 0)) + 1
                        flash("success", f"{n_changed} product(s) updated by {bulk_pct:+g}%.")
                        st.rerun()

    with t_rates:
        st.markdown("#### Record Actual Market Purchase or Installed Rate")
        st.caption("Use Market Purchase for the rate Universal Solar paid in the market. Use Installed / Customer for the rate charged when the product is installed or billed.")
        rate_entry_form(conn, "inventory_rate_entry")

    with t_history:
        rates = _rate_history_df(conn)
        if rates.empty:
            st.info("No purchase or installed-rate history has been recorded yet.")
        else:
            purchases = float(rates.loc[rates["Rate_Type"] == "Market Purchase", "Total_Amount"].sum())
            installs = float(rates.loc[rates["Rate_Type"] == "Installed / Customer", "Total_Amount"].sum())
            a, b, c = st.columns(3)
            a.metric("Market Purchase Total", f"PKR {purchases:,.0f}")
            b.metric("Installed / Customer Total", f"PKR {installs:,.0f}")
            c.metric("Rate Records", len(rates))
            filter_type = st.selectbox("Filter Rate Type", ["All", "Market Purchase", "Installed / Customer"], key="rate_history_filter")
            view = rates if filter_type == "All" else rates[rates["Rate_Type"] == filter_type]
            show_df(view.drop(columns=["ID"]))
            excel_download_button(view, "universal_solar_rate_history.xlsx", "xl_rate_history")

    with t_sn:
        with st.form("sn_form", clear_on_submit=True):
            c1, c2, c3, c4 = st.columns(4)
            iname = c1.text_input("Equipment Name (Inverter / Panel / Battery)")
            snum = c2.text_input("Serial Number *")
            proj = c3.text_input("Project / Site")
            warr = c4.number_input("Warranty (Years)", min_value=1, value=10)
            if st.form_submit_button("Register Installed Serial", type="primary"):
                if not snum.strip():
                    st.error("Serial Number is required.")
                else:
                    site = proj.strip() or "Unassigned"
                    try:
                        with conn:
                            conn.execute(
                                """INSERT INTO serials (item_name, serial_number, status, assigned_project, warranty_years)
                                   VALUES (?, ?, 'Installed', ?, ?)""",
                                (iname.strip(), snum.strip(), site, warr),
                            )
                        flash("success", "Equipment serial registered as installed.")
                        st.rerun()
                    except sqlite3.IntegrityError:
                        st.error("Duplicate serial number detected.")
        q = st.text_input("Search Serial Number or Site").strip()
        serials_df = pd.read_sql("SELECT * FROM serials ORDER BY id DESC", conn)
        if q and not serials_df.empty:
            serials_df = serials_df[
                serials_df["serial_number"].fillna("").str.contains(q, case=False, regex=False)
                | serials_df["assigned_project"].fillna("").str.contains(q, case=False, regex=False)
            ]
        show_df(serials_df)
        excel_download_button(serials_df, "installed_equipment_serials.xlsx", "xl_serials_export")


def page_projects(conn: sqlite3.Connection) -> None:
    t_list, t_rates, t_costing = st.tabs(
        ["Project Register", "Direct Market Purchase / Installed Rates", "Project Costing & Labour"]
    )
    with t_list:
        with st.form("proj_form", clear_on_submit=True):
            c1, c2, c3 = st.columns(3)
            pname = c1.text_input("Project Name *")
            pclient = c2.text_input("Client Name")
            pwatts = c3.number_input("System Capacity (Watt)", min_value=100.0, value=50000.0, step=100.0)
            c4, c5, c6 = st.columns(3)
            ctype = c4.selectbox("Contract Type", ["With Material", "Labour Only"])
            pstage = c5.selectbox("Execution Stage", STAGES, key="proj_new_stage")
            per_watt = c6.number_input("Project Taken Rate per Watt (PKR)", min_value=0.0, value=115.0, step=1.0)
            st.caption("Contract value = System Capacity (Watt) × Project Taken Rate per Watt.")
            if st.form_submit_button("Create Project", type="primary"):
                contract = pwatts * per_watt
                if not pname.strip():
                    st.error("Project Name is required.")
                elif contract <= 0:
                    st.error("Enter a rate per watt greater than zero.")
                elif conn.execute(
                    "SELECT 1 FROM projects WHERE LOWER(TRIM(project_name)) = LOWER(TRIM(?)) AND LOWER(TRIM(COALESCE(client_name, ''))) = LOWER(TRIM(?))",
                    (pname, pclient),
                ).fetchone():
                    st.error("A project with this name and client already exists.")
                else:
                    with conn:
                        conn.execute(
                            """INSERT INTO projects (project_name, client_name, capacity_kw, stage, contract_type,
                                   per_watt_rate, contract_amount, start_date)
                               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                            (pname.strip(), pclient.strip(), pwatts / 1000.0, pstage, ctype, per_watt, contract, str(date.today())),
                        )
                    flash("success", f"Project created. Contract value: PKR {contract:,.0f}")
                    st.rerun()

        proj_df = pd.read_sql("SELECT * FROM projects ORDER BY id DESC", conn)
        cols = ["id", "project_name", "client_name", "capacity_kw", "contract_type", "per_watt_rate", "contract_amount", "stage", "start_date"]
        st.markdown("#### Project Register")
        proj_view = proj_df[cols].copy()
        proj_view["capacity_kw"] = proj_view["capacity_kw"].fillna(0) * 1000
        proj_view = proj_view.rename(columns={"capacity_kw": "capacity_watt"})
        show_df(proj_view)
        excel_download_button(proj_view, "projects.xlsx", "xl_proj_btn")
        if not proj_df.empty:
            st.markdown("#### Update Project Stage")
            labels = {int(r.id): f"{r.project_name} — {r.client_name or 'No client'} (#{int(r.id)})" for r in proj_df.itertuples()}
            u1, u2 = st.columns(2)
            sel = u1.selectbox("Select Project", list(labels), format_func=labels.get, key="proj_sel")
            new_stage = u2.selectbox("Execution Stage", STAGES, key="proj_update_stage")
            if st.button("Save Project Stage", type="primary"):
                with conn:
                    conn.execute("UPDATE projects SET stage = ? WHERE id = ?", (new_stage, int(sel)))
                flash("success", "Project stage updated.")
                st.rerun()
            st.markdown("---")
            project_manage_section(conn)

    with t_rates:
        st.markdown("#### Record materials bought directly from the market or their installed/customer rate")
        st.caption("A Market Purchase record for a selected project is posted to that project's costs. An Installed / Customer record is saved as the installation/selling-rate reference. No stock is created, deducted or returned.")
        rate_entry_form(conn, "project_rate_entry")
        recent = _rate_history_df(conn, 100)
        if not recent.empty:
            st.markdown("#### Recent Purchase / Installation Rate Records")
            show_df(recent.drop(columns=["ID"]).head(25))

    with t_costing:
        st.markdown("### Project Costing Overview")
        st.caption("Project material costs come from direct market purchases assigned to that project, plus other project expenses. No warehouse valuation is used. Labour is calculated from Labour Payments.")
        costing_df = pd.read_sql(
            """SELECT p.id AS Project_ID, p.project_name AS Project, p.client_name AS Client,
                      p.contract_amount AS Contract_Value,
                      p.total_cost AS Project_Expenses,
                      COALESCE(la.agreed, 0) AS Labour_Agreed,
                      COALESCE(l.paid, 0) AS Labour_Paid,
                      p.total_cost + COALESCE(l.paid, 0) AS Total_Actual_Cost,
                      p.contract_amount - (p.total_cost + COALESCE(l.paid, 0)) AS Estimated_Profit,
                      CASE WHEN p.contract_amount > 0
                           THEN ROUND((p.contract_amount - (p.total_cost + COALESCE(l.paid, 0))) * 100.0 / p.contract_amount, 1)
                           ELSE 0 END AS Margin_Percent
               FROM projects p
               LEFT JOIN (SELECT project_id, SUM(agreed_amount) AS agreed FROM labour_contracts GROUP BY project_id) la
                 ON la.project_id = p.id
               LEFT JOIN (SELECT project_id, SUM(amount) AS paid FROM labour_payments GROUP BY project_id) l
                 ON l.project_id = p.id
               ORDER BY p.id DESC""",
            conn,
        )
        if costing_df.empty:
            st.info("Create a project to start tracking its direct purchases, expenses and labour.")
        else:
            show_df(costing_df)
            excel_download_button(costing_df, "project_costing_and_labour.xlsx", "project_costing_labour_export")
            project_ids = costing_df["Project_ID"].astype(int).tolist()
            selected_cost_project = st.selectbox(
                "View purchase and rate details for project", project_ids,
                format_func=lambda pid: f"{costing_df.loc[costing_df['Project_ID'] == pid, 'Project'].iloc[0]} (#{pid})",
                key="project_cost_detail_id",
            )
            detail_df = pd.read_sql(
                """SELECT rate_date AS Date, item_name AS Product, rate_type AS Rate_Type,
                          quantity AS Quantity, unit_rate AS Unit_Rate, total_amount AS Total_Amount,
                          supplier_or_party AS Supplier_or_Party, cost_side AS Cost_Side,
                          reference AS Reference, notes AS Notes
                   FROM item_rate_history WHERE project_id = ? ORDER BY rate_date DESC, id DESC""",
                conn, params=(int(selected_cost_project),),
            )
            st.markdown("#### Direct Market Purchases and Installed Rates")
            if detail_df.empty:
                st.caption("No purchase or installed-rate records are linked to this project yet. Add them in the Direct Market Purchase / Installed Rates tab.")
            else:
                show_df(detail_df)
                excel_download_button(detail_df, f"project_{int(selected_cost_project)}_rate_history.xlsx", f"project_rate_history_{int(selected_cost_project)}")
        st.markdown("---")
        st.markdown("### Labour Management")
        page_labour(conn)


def page_project_costing(conn: sqlite3.Connection) -> None:
    st.caption(
        "Project contract basis (With Material / Labour Only), Inventory-linked materials, welding structure, "
        "Electrical, Mechanical and Civil labour synced from Labour Management, other expenses, taken rate per Watt, actual cost per Watt and profit."
    )
    projects = pd.read_sql(
        "SELECT id, project_name, client_name, capacity_kw, contract_type, per_watt_rate, contract_amount "
        "FROM projects ORDER BY id DESC", conn
    )
    if projects.empty:
        st.info("Create a project in Projects & Execution first, then cost it here.")
        return
    labels = {int(r.id): f"{r.project_name} — {r.client_name or 'No client'} · {float(r.capacity_kw or 0) * 1000:,.0f} W (#{int(r.id)})"
              for r in projects.itertuples()}
    pid = int(st.selectbox("Project", list(labels), format_func=labels.get, key="pc_project"))
    proj = projects[projects["id"] == pid].iloc[0]
    watts = float(proj["capacity_kw"] or 0) * 1000

    items = get_cost_items(conn, pid)
    extras = get_costing_extras(conn, pid)
    named_extra_costs = get_named_extra_costs(conn, pid)
    labour_totals = labour_module_totals(conn, pid)
    labour_agreed = labour_totals["agreed"]
    # Keep pre-upgrade manually entered amounts as a fallback until a category is
    # managed through Labour Management; once a contract exists, the live agreement wins.
    labour_electrical = float(labour_agreed["Electrical"] if "Electrical" in labour_agreed else extras["electrical"])
    labour_mechanical = float(labour_agreed["Mechanical"] if "Mechanical" in labour_agreed else extras["mechanical"])
    labour_civil = float(labour_agreed.get("Civil", 0) or 0)
    labour_other = float(labour_agreed.get("Other", 0) or 0)
    calc = compute_project_costing(
        watts, float(proj["per_watt_rate"] or 0), float(items["amount"].sum()) if not items.empty else 0.0,
        labour_electrical, labour_mechanical, extras["other"] + labour_other, extras["welding"],
        include_materials=(str(proj["contract_type"] or "With Material") == "With Material"),
        named_extra_costs=named_extra_costs, civil_labour=labour_civil,
    )
    contract_type = str(proj["contract_type"] or "With Material")
    st.info(f"Contract basis: **{contract_type}** · Taken rate: **PKR {calc['self_rate_pw']:,.2f}/W**. "
            "For Labour Only jobs, enter only costs paid by Universal Solar; do not add client-supplied materials.")

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Project Taken Value", f"PKR {calc['contract']:,.0f}")
    k2.metric("Company Total Cost", f"PKR {calc['total_cost']:,.0f}")
    k3.metric("Net Project Profit", f"PKR {calc['profit']:,.0f}", delta=f"{calc['margin_pct']:.1f}% margin")
    k4.metric("System Capacity", f"{calc['watts']:,.0f} W")
    p1, p2, p3, p4 = st.columns(4)
    p1.metric("Taken Rate / Watt", f"PKR {calc['self_rate_pw']:,.2f}")
    p2.metric("Welding Structure / Watt", f"PKR {calc['welding_pw']:,.2f}")
    p3.metric("Total Cost / Watt (Done Cost)", f"PKR {calc['cost_pw']:,.2f}")
    p4.metric("Profit / Watt", f"PKR {calc['profit_pw']:,.2f}")
    q1, q2, q3 = st.columns(3)
    q1.metric("Electrical Labour / Watt", f"PKR {calc['electrical_pw']:,.2f}")
    q2.metric("Mechanical Labour / Watt", f"PKR {calc['mechanical_pw']:,.2f}")
    q3.metric("Civil Labour / Watt", f"PKR {calc['civil_pw']:,.2f}")
    st.caption(f"Materials / Watt: PKR {calc['material_pw']:,.2f}")
    if calc["contract"] <= 0:
        st.warning("Set the Self Rate (PKR/Watt) in the 'Self Rate' tab to see profit.")
    elif calc["profit"] < 0:
        st.error(f"This project is running at a LOSS of PKR {-calc['profit']:,.0f}.")

    t_mat, t_lab, t_rate, t_sum, t_all = st.tabs(
        ["📦 Materials (Inventory)", "👷 Labour & Other", "💰 Self Rate", "📊 Summary & Export", "🏗️ All Projects"]
    )

    with t_mat:
        inv = pd.read_sql("SELECT id, category, brand_model, unit, unit_cost FROM inventory ORDER BY category, brand_model", conn)
        if inv.empty:
            st.info("Add products in Inventory & Rates first.")
        else:
            inv_labels = {int(r.id): f"{r.category} | {r.brand_model} ({r.unit}) · PKR {r.unit_cost:,.2f}" for r in inv.itertuples()}
            a1, a2, a3, a4 = st.columns([3, 1, 1.4, 1])
            item_id = int(a1.selectbox("Product from Inventory", list(inv_labels), format_func=inv_labels.get, key=f"pc_item_{pid}"))
            qty = a2.number_input("Quantity", min_value=0.01, value=1.0, step=1.0, key=f"pc_qty_{pid}_{item_id}")
            default_rate = float(inv.loc[inv["id"] == item_id, "unit_cost"].iloc[0])
            rate = a3.number_input("Rate (PKR)", min_value=0.0, value=default_rate, step=100.0, key=f"pc_rate_{pid}_{item_id}")
            a4.write("")
            if a4.button("➕ Add", type="primary", key=f"pc_add_{pid}"):
                try:
                    add_cost_item(conn, pid, item_id, float(qty), float(rate))
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    flash("success", "Product added to the costing sheet.")
                    st.rerun()

            quotes = pd.read_sql("SELECT id, quotation_no, client_name, grand_total, items_json FROM quotations ORDER BY id DESC", conn)
            with st.expander("📝 Import quantities from a Quotation"):
                if quotes.empty:
                    st.caption("No quotations yet.")
                else:
                    q_labels = doc_labels(quotes, "quotation_no", "grand_total")
                    q_id = int(st.selectbox("Quotation", list(q_labels), format_func=q_labels.get, key=f"pc_quote_{pid}"))
                    st.caption("Quantities come from the quotation; rates come from your current Inventory purchase rates "
                               "(an existing line keeps its rate). Importing twice does not double the quantity.")
                    if st.button("Import products into this project", key=f"pc_import_{pid}"):
                        try:
                            q_items = json.loads(quotes.loc[quotes["id"] == q_id, "items_json"].iloc[0] or "[]")
                        except (json.JSONDecodeError, TypeError):
                            q_items = []
                        valid = set(inv["id"].astype(int))
                        n_ok = n_skip = 0
                        for it in q_items:
                            iid = it.get("inventory_id")
                            if iid is None or int(iid) not in valid or float(it.get("Qty", 0) or 0) <= 0:
                                n_skip += 1
                                continue
                            add_cost_item(conn, pid, int(iid), float(it["Qty"]), None, mode="set")
                            n_ok += 1
                        flash("success" if n_ok else "warning",
                              f"{n_ok} product(s) imported" + (f"; {n_skip} line(s) skipped (not linked to Inventory, e.g. Other Charges)." if n_skip else "."))
                        st.rerun()

            st.markdown("#### Project Materials")
            if items.empty:
                st.info("No materials added yet.")
            else:
                grid = items.copy()
                grid.insert(0, "Delete", False)
                version = int(st.session_state.get("_pc_grid_version", 0))
                edited = st.data_editor(
                    grid, key=f"pc_grid_{pid}_{version}", hide_index=True, num_rows="fixed",
                    disabled=["id", "category", "item_name", "unit", "amount", "current_inventory_rate"],
                    column_config={
                        "Delete": st.column_config.CheckboxColumn("🗑️ Delete"),
                        "id": None,
                        "category": "Category", "item_name": st.column_config.TextColumn("Product", width="large"),
                        "unit": "Unit",
                        "quantity": st.column_config.NumberColumn("Qty", min_value=0.01),
                        "unit_rate": st.column_config.NumberColumn("Rate used (PKR)", min_value=0.0, format="%.2f"),
                        "amount": st.column_config.NumberColumn("Amount (PKR)", format="%.0f"),
                        "current_inventory_rate": st.column_config.NumberColumn("Inventory rate now", format="%.2f"),
                    },
                    **STRETCH,
                )
                b1, b2 = st.columns(2)
                if b1.button("💾 Save Material Changes", type="primary", key=f"pc_save_{pid}"):
                    u, d, probs = apply_cost_item_grid(conn, pid, items, edited)
                    st.session_state["_pc_grid_version"] = version + 1
                    flash("warning" if probs else "success",
                          f"{u} line(s) updated, {d} removed." + ("\n\n" + "\n\n".join(probs) if probs else ""))
                    st.rerun()
                if b2.button("🔄 Refresh all rates from current Inventory", key=f"pc_refresh_{pid}"):
                    with conn:
                        conn.execute(
                            """UPDATE project_cost_items SET unit_rate =
                                   (SELECT unit_cost FROM inventory WHERE inventory.id = project_cost_items.inventory_id)
                               WHERE project_id = ?""", (pid,))
                    st.session_state["_pc_grid_version"] = version + 1
                    flash("success", "All material rates updated from Inventory.")
                    st.rerun()
                st.metric("Total Material Cost", f"PKR {calc['material']:,.0f}")

    with t_lab:
        lm = labour_module_totals(conn, pid)
        agreed, paid = lm["agreed"], lm["paid"]
        st.markdown("#### Labour automatically linked from Labour Management")
        st.caption("These figures are read-only here. Update contractor agreements or payments in Labour Management; Project Costing refreshes automatically and uses agreed contract amounts for job-cost estimation.")
        l1, l2, l3 = st.columns(3)
        l1.metric("Electrical Labour", f"PKR {agreed.get('Electrical', 0):,.0f}", help=f"Paid: PKR {paid.get('Electrical', 0):,.0f}")
        l2.metric("Mechanical Labour", f"PKR {agreed.get('Mechanical', 0):,.0f}", help=f"Paid: PKR {paid.get('Mechanical', 0):,.0f}")
        l3.metric("Civil Labour", f"PKR {agreed.get('Civil', 0):,.0f}", help=f"Paid: PKR {paid.get('Civil', 0):,.0f}")
        if agreed.get("Other", 0):
            st.metric("Other Labour", f"PKR {agreed.get('Other', 0):,.0f}", help=f"Paid: PKR {paid.get('Other', 0):,.0f}")
        st.markdown("#### Project expenses (entered here)")
        with st.form(f"pc_extras_{pid}"):
            e1, e2 = st.columns(2)
            welding = e1.number_input("Welding / Structure Total Cost (PKR)", min_value=0.0, value=extras["welding"], step=1000.0)
            other = e2.number_input("Other Costs - transport, net metering, etc. (PKR)", min_value=0.0, value=extras["other"], step=1000.0)
            st.markdown("#### Extra Costs (Project-specific)")
            st.caption("Add up to four additional expenses. These are added to the project total and profit calculation.")
            extra_inputs = []
            for extra in named_extra_costs:
                x1, x2 = st.columns([3, 1.5])
                x_name = x1.text_input(f"Extra Cost {extra['slot']} — Description", value=extra["name"],
                    key=f"pc_extra_name_{pid}_{extra['slot']}", placeholder="e.g. Crane, Transport, Accommodation")
                x_amount = x2.number_input(f"Amount (PKR) — Extra Cost {extra['slot']}", min_value=0.0,
                    value=float(extra["amount"]), step=500.0, key=f"pc_extra_amount_{pid}_{extra['slot']}")
                extra_inputs.append({"name": x_name, "amount": x_amount})
            notes = st.text_input("Notes", value=extras["notes"])
            if st.form_submit_button("💾 Save Project Expenses", type="primary"):
                try:
                    save_costing_extras(conn, pid, extras["electrical"], extras["mechanical"], other, notes, welding)
                    save_named_extra_costs(conn, pid, extra_inputs)
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    flash("success", "Project expenses saved. Labour remains linked automatically.")
                    st.rerun()
        if watts > 0:
            st.caption(f"Per watt → Electrical PKR {calc['electrical_pw']:,.2f} · Mechanical PKR {calc['mechanical_pw']:,.2f} · Civil PKR {calc['civil_pw']:,.2f} · Welding/Structure PKR {calc['welding_pw']:,.2f} · Other PKR {calc['other_pw']:,.2f}")

    with t_rate:
        st.markdown("#### Self Rate — the rate at which this work was taken")
        st.caption(f"System capacity: {watts:,.0f} W. Change capacity in Projects & Execution → Edit Project. "
                   "Saving here also updates the project's contract value.")
        sr = st.number_input("Self Rate (PKR per Watt)", min_value=0.0, value=float(proj["per_watt_rate"] or 0), step=1.0, key=f"pc_selfrate_{pid}")
        st.metric("Contract Value at this rate", f"PKR {watts * sr:,.0f}")
        if st.button("💾 Save Self Rate", type="primary", key=f"pc_selfrate_save_{pid}"):
            with conn:
                conn.execute("UPDATE projects SET per_watt_rate = ?, contract_amount = ? WHERE id = ?", (float(sr), watts * float(sr), pid))
            flash("success", "Self rate saved. Project contract value updated.")
            st.rerun()

    with t_sum:
        summary = costing_summary_df(calc)
        show_df(summary)
        excel_download_button(summary, f"project_{pid}_costing_summary.xlsx", f"pc_xl_summary_{pid}")
        if not items.empty:
            by_cat = items.groupby("category", as_index=False)["amount"].sum().rename(columns={"category": "Category", "amount": "Material Cost"})
            st.markdown("#### Material cost by category")
            c1, c2 = st.columns(2)
            with c1:
                show_df(by_cat)
            with c2:
                st.bar_chart(by_cat.set_index("Category")["Material Cost"])
            excel_download_button(items.drop(columns=["id"]), f"project_{pid}_materials.xlsx", f"pc_xl_items_{pid}")

    with t_all:
        rows = []
        for r in projects.itertuples():
            it = get_cost_items(conn, int(r.id))
            ex = get_costing_extras(conn, int(r.id))
            named_ex = get_named_extra_costs(conn, int(r.id))
            lm_all = labour_module_totals(conn, int(r.id))["agreed"]
            c = compute_project_costing(float(r.capacity_kw or 0) * 1000, float(r.per_watt_rate or 0),
                                        float(it["amount"].sum()) if not it.empty else 0.0,
                                        float(lm_all["Electrical"] if "Electrical" in lm_all else ex["electrical"]),
                                        float(lm_all["Mechanical"] if "Mechanical" in lm_all else ex["mechanical"]),
                                        ex["other"] + float(lm_all.get("Other", 0) or 0), ex["welding"],
                                        include_materials=(str(r.contract_type or "With Material") == "With Material"),
                                        named_extra_costs=named_ex,
                                        civil_labour=float(lm_all.get("Civil", 0) or 0))
            rows.append({
                "Project": r.project_name, "System Capacity (W)": float(r.capacity_kw or 0) * 1000, "Self Rate/W": c["self_rate_pw"],
                "Contract": c["contract"], "Materials": c["material"], "Welding/Structure": c["welding"],
                "Electrical Labour": c["electrical"], "Mechanical Labour": c["mechanical"],
                "Other": c["other"], "Extra Costs": c["named_extra_total"], "Total Cost": c["total_cost"],
                "Profit": c["profit"], "Margin %": round(c["margin_pct"], 1),
                "Cost/W": round(c["cost_pw"], 2), "Profit/W": round(c["profit_pw"], 2),
            })
        overview = pd.DataFrame(rows)
        show_df(overview)
        st.metric("Combined Profit (all projects)", f"PKR {overview['Profit'].sum():,.0f}")
        excel_download_button(overview, "all_projects_costing_sheet.xlsx", "pc_xl_all")


def page_accounts(conn: sqlite3.Connection) -> None:
    proj_df = pd.read_sql("SELECT * FROM projects ORDER BY id DESC", conn)
    if proj_df.empty:
        st.info("Create a project first under Projects & Execution.")
        return

    p_map = {int(r.id): r for r in proj_df.itertuples()}
    with st.form("tx_form", clear_on_submit=True):
        c1, c2, c3, c4, c5 = st.columns(5)
        pid = c1.selectbox(
            "Project", list(p_map), format_func=lambda k: f"{p_map[k].project_name} (#{k})"
        )
        ttype = c2.selectbox("Type", ["Payment Received", "Project Expense"])
        tside = c3.selectbox("Cost Side", list(SIDE_COLUMN))
        tcat = c4.selectbox(
            "Category",
            ["Client Payment", "Panels / Inverter / BESS", "Cables / Earthing / SPD",
             "Structure / Trusses / Welding", "Labor / Crane / Transport", "Utility / Permit Fees"],
        )
        amount = c5.number_input("Amount (PKR)", min_value=0.0, step=10000.0)
        desc = st.text_input("Notes / Voucher Ref")
        if st.form_submit_button("Record Ledger Entry", type="primary"):
            if amount <= 0:
                st.error("Amount must be greater than zero.")
            else:
                name = str(p_map[pid].project_name)
                with conn:
                    conn.execute(
                        """INSERT INTO transactions
                           (tx_date, project_name, tx_type, cost_side, category, description, amount, project_id)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                        (str(date.today()), name, ttype, tside, tcat, desc.strip(), amount, int(pid)),
                    )
                    if ttype == "Payment Received":
                        conn.execute(
                            "UPDATE projects SET received_amount = received_amount + ? WHERE id = ?", (amount, pid)
                        )
                    else:
                        col = SIDE_COLUMN[tside]
                        conn.execute(
                            f"UPDATE projects SET {col} = {col} + ?, total_cost = total_cost + ? WHERE id = ?",
                            (amount, amount, pid),
                        )
                flash("success", "Ledger entry recorded.")
                st.rerun()

    labour_paid = pd.read_sql(
        "SELECT project_id AS id, COALESCE(SUM(amount), 0) AS labour_paid FROM labour_payments GROUP BY project_id",
        conn,
    )
    pnl = proj_df.merge(labour_paid, on="id", how="left")
    pnl["labour_paid"] = pnl["labour_paid"].fillna(0.0)
    pnl["Balance_Due"] = pnl["contract_amount"] - pnl["received_amount"]
    pnl["All_In_Cost"] = pnl["total_cost"] + pnl["labour_paid"]
    pnl["Net_Profit"] = pnl["contract_amount"] - pnl["All_In_Cost"]
    pnl["Margin_%"] = [
        round(n / c * 100, 1) if c > 0 else 0.0 for n, c in zip(pnl["Net_Profit"], pnl["contract_amount"])
    ]
    cols = ["project_name", "contract_amount", "received_amount", "Balance_Due", "electrical_cost",
            "mechanical_cost", "labour_paid", "All_In_Cost", "Net_Profit", "Margin_%"]
    st.markdown("#### Project Profitability & Cashflow Summary")
    show_df(pnl[cols])
    st.caption(
        "Net profit = contract amount minus material/ledger costs minus labour payments actually made "
        "(from Labour Management). Labour is counted automatically - do not also enter it in the ledger."
    )
    excel_download_button(pnl[cols], "project_pnl.xlsx", "xl_pnl_btn")

    tx_df = pd.read_sql("SELECT * FROM transactions ORDER BY id DESC", conn)
    st.markdown("#### General Transaction Ledger")
    show_df(tx_df)
    excel_download_button(tx_df, "ledger.xlsx", "xl_tx_btn")


def record_labour_payment(
    conn: sqlite3.Connection,
    project_id: int,
    team_id: int,
    payment_date: date,
    amount: float,
    method: str,
    reference: str = "",
    notes: str = "",
) -> bool:
    """Save a contractor payment; never exceed an agreed amount."""
    try:
        amount = float(amount)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Labour payment must be a positive number.") from exc
    if not math.isfinite(amount) or amount <= 0:
        raise ValueError("Labour payment must be a positive number.")
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        contract = conn.execute(
            "SELECT agreed_amount FROM labour_contracts WHERE project_id = ? AND team_id = ?",
            (int(project_id), int(team_id)),
        ).fetchone()
        paid = float(conn.execute(
            "SELECT COALESCE(SUM(amount), 0) FROM labour_payments WHERE project_id = ? AND team_id = ?",
            (int(project_id), int(team_id)),
        ).fetchone()[0])
        if contract is not None and paid + amount > float(contract["agreed_amount"]) + 0.005:
            remaining = max(0.0, float(contract["agreed_amount"]) - paid)
            raise ValueError(
                f"Payment exceeds the remaining agreed labour balance of PKR {remaining:,.2f}."
            )
        conn.execute(
            """INSERT INTO labour_payments
               (project_id, team_id, payment_date, amount, method, reference, notes)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (int(project_id), int(team_id), str(payment_date), amount, str(method),
             str(reference).strip(), str(notes).strip()),
        )
    return contract is not None


def update_labour_payment(
    conn: sqlite3.Connection,
    payment_id: int,
    amount: float,
    payment_date: date,
    notes: str = "",
) -> None:
    """Edit a contractor payment without allowing the agreement balance to go negative."""
    try:
        amount = float(amount)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Labour payment must be a positive number.") from exc
    if not math.isfinite(amount) or amount <= 0:
        raise ValueError("Labour payment must be a positive number.")
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        current = conn.execute(
            "SELECT project_id, team_id FROM labour_payments WHERE id = ?",
            (int(payment_id),),
        ).fetchone()
        if current is None:
            raise ValueError("The selected labour payment no longer exists.")
        contract = conn.execute(
            "SELECT agreed_amount FROM labour_contracts WHERE project_id = ? AND team_id = ?",
            (int(current["project_id"]), int(current["team_id"])),
        ).fetchone()
        paid_elsewhere = float(conn.execute(
            """SELECT COALESCE(SUM(amount), 0) FROM labour_payments
               WHERE project_id = ? AND team_id = ? AND id != ?""",
            (int(current["project_id"]), int(current["team_id"]), int(payment_id)),
        ).fetchone()[0])
        if contract is not None and paid_elsewhere + amount > float(contract["agreed_amount"]) + 0.005:
            remaining = max(0.0, float(contract["agreed_amount"]) - paid_elsewhere)
            raise ValueError(
                f"Edited payment exceeds the remaining agreed labour balance of PKR {remaining:,.2f}."
            )
        conn.execute(
            "UPDATE labour_payments SET amount = ?, payment_date = ?, notes = ? WHERE id = ?",
            (amount, str(payment_date), str(notes).strip(), int(payment_id)),
        )


def page_labour(conn: sqlite3.Connection) -> None:
    st.subheader("Labour Contractors, Per-Watt / Per-Point Rates & Payment Ledger")
    # Read project capacity using the actual database schema. Older customer databases
    # may store capacity under a different column name; normalize it to project_watts.
    project_columns = {row[1] for row in conn.execute("PRAGMA table_info(projects)").fetchall()}
    capacity_candidates = ("capacity_kw", "capacity_watt", "capacity_w", "system_capacity_watt", "system_watt", "watt")
    capacity_column = next((name for name in capacity_candidates if name in project_columns), None)
    if capacity_column is None:
        p_df = pd.read_sql("SELECT id, project_name, client_name FROM projects ORDER BY id DESC", conn)
        p_df["project_watts"] = 0.0
    else:
        p_df = pd.read_sql(
            f"SELECT id, project_name, client_name, [{capacity_column}] AS _capacity_value FROM projects ORDER BY id DESC",
            conn,
        )
        # The standard Projects Register stores kW; convert to W exactly once.
        multiplier = 1000.0 if capacity_column == "capacity_kw" else 1.0
        p_df["project_watts"] = pd.to_numeric(p_df["_capacity_value"], errors="coerce").fillna(0.0) * multiplier
    teams = pd.read_sql("SELECT id, team_name, work_type FROM labour_teams ORDER BY work_type, team_name", conn)
    tab_team, tab_rate, tab_pay, tab_report, tab_manage = st.tabs(
        ["Contractor Teams", "Project Labour Rates", "Record Payment", "Balances & History", "Edit / Delete"]
    )
    proj_labels = {int(r.id): f"{r.project_name} — {r.client_name or 'No client'} (#{int(r.id)})" for r in p_df.itertuples()}
    team_labels = {int(r.id): f"{r.team_name} — {r.work_type}" for r in teams.itertuples()}

    with tab_team:
        with st.form("labour_team_form", clear_on_submit=True):
            a, b, c = st.columns(3)
            team_name = a.text_input("Team / Contractor Name *")
            work_type = b.selectbox("Work Category", ["Electrical", "Mechanical", "Civil", "Other"])
            contact = c.text_input("Contact Number")
            notes = st.text_input("Notes")
            if st.form_submit_button("Save Labour Team", type="primary"):
                if not team_name.strip():
                    st.error("Team name is required.")
                elif conn.execute(
                    "SELECT 1 FROM labour_teams WHERE LOWER(TRIM(team_name)) = LOWER(TRIM(?)) AND work_type = ?",
                    (team_name, work_type),
                ).fetchone():
                    st.error("This team already exists in that category.")
                else:
                    with conn:
                        conn.execute(
                            "INSERT INTO labour_teams(team_name, work_type, contact, notes) VALUES (?, ?, ?, ?)",
                            (team_name.strip(), work_type, contact.strip(), notes.strip()),
                        )
                    flash("success", "Labour team saved.")
                    st.rerun()
        show_df(
            pd.read_sql(
                "SELECT id, team_name AS Team, work_type AS Category, contact AS Contact, notes AS Notes "
                "FROM labour_teams ORDER BY work_type, team_name",
                conn,
            )
        )

    with tab_rate:
        if p_df.empty:
            st.info("Create a project first in Projects & Execution.")
        elif teams.empty:
            st.info("Add labour teams in the Contractor Teams tab first.")
        else:
            proj_id = st.selectbox("Project", list(proj_labels), format_func=proj_labels.get, key="lm_rate_project")
            team_id = st.selectbox("Labour Team", list(team_labels), format_func=team_labels.get, key="lm_rate_team")
            selected_project = p_df[p_df["id"] == proj_id].iloc[0]
            selected_team = teams[teams["id"] == team_id].iloc[0]
            work_type = str(selected_team["work_type"])
            project_watts = float(selected_project.get("project_watts", 0) or 0)
            st.caption(f"Project Capacity: {project_watts:,.0f} W")
            with st.form("labour_agreement_form"):
                if work_type in ("Electrical", "Mechanical"):
                    category_label = "Electrical" if work_type == "Electrical" else "Mechanical"
                    rate = st.number_input(f"{category_label} Labour Rate (PKR / Watt)", min_value=0.0, value=0.0, step=0.5, format="%.2f")
                    quantity = project_watts
                    rate_unit = "PKR / Watt"
                    st.caption(f"Total Labour = {project_watts:,.0f} W × Rate per Watt")
                elif work_type == "Civil":
                    quantity = st.number_input("Total Civil Work Points for This Project", min_value=0.0, value=0.0, step=1.0)
                    rate = st.number_input("Labour Rate per Point (PKR / Point)", min_value=0.0, value=0.0, step=10.0, format="%.2f")
                    rate_unit = "PKR / Point"
                    st.caption("Total Civil Labour = Project Points × Rate per Point")
                else:
                    rate = st.number_input("Total Labour Amount (PKR)", min_value=0.0, value=0.0, step=1000.0)
                    quantity = 1.0
                    rate_unit = "Fixed PKR"
                agreed_date = st.date_input("Agreement Date", value=date.today())
                notes = st.text_input("Agreement Notes")
                total_agreed = (float(rate) * float(quantity)) if work_type != "Other" else float(rate)
                st.metric("Calculated Total Labour", f"PKR {total_agreed:,.2f}")
                if st.form_submit_button("Save / Update Labour Rate", type="primary"):
                    try:
                        with conn:
                            conn.execute("BEGIN IMMEDIATE")
                            paid_so_far = float(conn.execute(
                                "SELECT COALESCE(SUM(amount), 0) FROM labour_payments WHERE project_id = ? AND team_id = ?",
                                (int(proj_id), int(team_id)),
                            ).fetchone()[0])
                            if not math.isfinite(total_agreed) or total_agreed < 0:
                                raise ValueError("Labour amount must be a valid non-negative number.")
                            if total_agreed + 0.005 < paid_so_far:
                                raise ValueError(f"Agreed amount cannot be lower than the PKR {paid_so_far:,.2f} already paid.")
                            conn.execute(
                                """INSERT INTO labour_contracts(project_id, team_id, agreed_amount, agreed_on, notes, unit_rate, quantity, rate_unit)
                                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                                   ON CONFLICT(project_id, team_id) DO UPDATE SET
                                       agreed_amount=excluded.agreed_amount, agreed_on=excluded.agreed_on,
                                       notes=excluded.notes, unit_rate=excluded.unit_rate,
                                       quantity=excluded.quantity, rate_unit=excluded.rate_unit""",
                                (int(proj_id), int(team_id), total_agreed, str(agreed_date), notes.strip(), float(rate), float(quantity), rate_unit),
                            )
                    except ValueError as exc:
                        st.error(str(exc))
                    else:
                        flash("success", "Labour rate and calculated project total saved.")
                        st.rerun()

    with tab_pay:
        if p_df.empty:
            st.info("Create a project first.")
        elif teams.empty:
            st.info("Add labour teams first.")
        else:
            with st.form("labour_installment_form", clear_on_submit=True):
                proj_id = st.selectbox("Project", list(proj_labels), format_func=proj_labels.get, key="lp_project")
                team_id = st.selectbox("Labour Team", list(team_labels), format_func=team_labels.get, key="lp_team")
                pay_date = st.date_input("Payment Date", value=date.today())
                amount = st.number_input("Amount Paid (PKR)", min_value=1.0, step=1000.0)
                method = st.selectbox("Payment Method", PAYMENT_METHODS)
                ref = st.text_input("Transaction / Voucher Reference")
                notes = st.text_input("Notes (Advance, Installment, Final Settlement)")
                if st.form_submit_button("Save Labour Payment", type="primary"):
                    try:
                        has_agreement = record_labour_payment(
                            conn, int(proj_id), int(team_id), pay_date, amount,
                            method, ref, notes,
                        )
                    except ValueError as exc:
                        st.error(str(exc))
                    else:
                        if has_agreement:
                            flash("success", "Labour payment recorded within the calculated labour amount.")
                        else:
                            flash("warning", "Payment recorded. No labour rate has been entered for this team on this project yet.")
                        st.rerun()


    with tab_report:
        balances = pd.read_sql(
            """SELECT p.project_name AS Project, p.client_name AS Client,
                      t.team_name AS Team, t.work_type AS Category, lc.rate_unit AS Rate_Basis,
                      lc.unit_rate AS Rate, lc.quantity AS Quantity, lc.agreed_amount AS Agreed,
                      COALESCE(SUM(lp.amount), 0) AS Paid,
                      lc.agreed_amount - COALESCE(SUM(lp.amount), 0) AS Remaining
               FROM labour_contracts lc
               JOIN projects p ON p.id = lc.project_id
               JOIN labour_teams t ON t.id = lc.team_id
               LEFT JOIN labour_payments lp ON lp.project_id = lc.project_id AND lp.team_id = lc.team_id
               GROUP BY lc.id ORDER BY p.project_name, t.team_name""",
            conn,
        )
        if balances.empty:
            st.info("No project labour rates entered yet.")
        else:
            show_df(balances)
            excel_download_button(balances, "universal_solar_labour_balances.xlsx", "labour_balance_export")
        history = pd.read_sql(
            """SELECT lp.payment_date AS Date, p.project_name AS Project, t.team_name AS Team,
                      t.work_type AS Category, lp.amount AS Amount, lp.method AS Method,
                      lp.reference AS Reference, lp.notes AS Notes
               FROM labour_payments lp
               JOIN projects p ON p.id = lp.project_id
               JOIN labour_teams t ON t.id = lp.team_id
               ORDER BY lp.payment_date DESC, lp.id DESC""",
            conn,
        )
        st.markdown("#### Labour Payment History")
        show_df(history)
        excel_download_button(history, "universal_solar_labour_payments.xlsx", "labour_history_export")

    with tab_manage:
        st.markdown("#### Edit / Delete Contractor Team")
        if teams.empty:
            st.info("No teams yet.")
        else:
            tid = st.selectbox("Team", list(team_labels), format_func=team_labels.get, key="lm_team")
            t = conn.execute("SELECT * FROM labour_teams WHERE id = ?", (int(tid),)).fetchone()
            with st.form(f"lm_team_form_{int(tid)}"):
                a, b, c = st.columns(3)
                n_name = a.text_input("Team Name", value=str(t["team_name"]))
                n_type = b.selectbox("Work Category", LABOUR_CATEGORIES,
                                     index=LABOUR_CATEGORIES.index(t["work_type"]) if t["work_type"] in LABOUR_CATEGORIES else 0)
                n_contact = c.text_input("Contact", value=str(t["contact"] or ""))
                if st.form_submit_button("Save Team Changes", type="primary"):
                    if not n_name.strip():
                        st.error("Team name is required.")
                    else:
                        with conn:
                            conn.execute("UPDATE labour_teams SET team_name = ?, work_type = ?, contact = ? WHERE id = ?",
                                         (n_name.strip(), n_type, n_contact.strip(), int(tid)))
                        flash("success", "Team updated.")
                        st.rerun()
            used = conn.execute(
                "SELECT (SELECT COUNT(*) FROM labour_contracts WHERE team_id = ?) + "
                "(SELECT COUNT(*) FROM labour_payments WHERE team_id = ?)", (int(tid), int(tid))).fetchone()[0]
            if used:
                st.caption(f"This team has {used} agreement/payment record(s), so it cannot be deleted.")
            elif st.button("Delete This Team", key="lm_team_del"):
                with conn:
                    conn.execute("DELETE FROM labour_teams WHERE id = ?", (int(tid),))
                flash("success", "Team deleted.")
                st.rerun()

        st.markdown("---")
        st.markdown("#### Edit / Delete Labour Payment")
        pays = pd.read_sql(
            """SELECT lp.id, lp.payment_date, lp.amount, lp.notes, p.project_name, t.team_name
               FROM labour_payments lp JOIN projects p ON p.id = lp.project_id
               JOIN labour_teams t ON t.id = lp.team_id ORDER BY lp.id DESC LIMIT 200""", conn)
        if pays.empty:
            st.caption("No labour payments recorded.")
        else:
            pl = {int(r.id): f"{r.payment_date} | {r.project_name} | {r.team_name} | PKR {r.amount:,.0f}" for r in pays.itertuples()}
            pid_ = st.selectbox("Payment", list(pl), format_func=pl.get, key="lm_pay")
            pr = pays[pays["id"] == pid_].iloc[0]
            with st.form(f"lm_pay_form_{int(pid_)}"):
                e1, e2, e3 = st.columns(3)
                new_amt = e1.number_input("Amount (PKR)", min_value=1.0, value=float(pr["amount"]), step=1000.0)
                new_date = e2.date_input("Date", value=_parse_date(pr["payment_date"]))
                new_notes = e3.text_input("Notes", value=str(pr["notes"] or ""))
                if st.form_submit_button("Save Payment Changes", type="primary"):
                    try:
                        update_labour_payment(conn, int(pid_), new_amt, new_date, new_notes)
                    except ValueError as exc:
                        st.error(str(exc))
                    else:
                        flash("success", "Labour payment updated.")
                        st.rerun()
            if st.checkbox("Confirm delete of this payment", key=f"lm_pay_sure_{int(pid_)}") and st.button("Delete Payment", key="lm_pay_del"):
                with conn:
                    conn.execute("DELETE FROM labour_payments WHERE id = ?", (int(pid_),))
                flash("success", "Payment deleted.")
                st.rerun()

        st.markdown("---")
        st.markdown("#### Delete Labour Agreement")
        ag = pd.read_sql(
            """SELECT lc.id, p.project_name, t.team_name, lc.agreed_amount,
                      (SELECT COUNT(*) FROM labour_payments x WHERE x.project_id = lc.project_id AND x.team_id = lc.team_id) AS n_pay
               FROM labour_contracts lc JOIN projects p ON p.id = lc.project_id
               JOIN labour_teams t ON t.id = lc.team_id ORDER BY lc.id DESC""", conn)
        if ag.empty:
            st.caption("No agreements.")
        else:
            al = {int(r.id): f"{r.project_name} | {r.team_name} | PKR {r.agreed_amount:,.0f}" for r in ag.itertuples()}
            aid = st.selectbox("Agreement", list(al), format_func=al.get, key="lm_ag")
            if int(ag.loc[ag["id"] == aid, "n_pay"].iloc[0]):
                st.caption("Payments exist for this agreement. Delete those payments first.")
            elif st.button("Delete Agreement", key="lm_ag_del"):
                with conn:
                    conn.execute("DELETE FROM labour_contracts WHERE id = ?", (int(aid),))
                flash("success", "Agreement deleted.")
                st.rerun()


def page_service(conn: sqlite3.Connection) -> None:
    t_tix, t_cert = st.tabs(["Service Tickets", "Warranty Certificate"])

    with t_tix:
        with st.form("tix_form", clear_on_submit=True):
            c1, c2, c3 = st.columns(3)
            client = c1.text_input("Client / Site Name *")
            prio = c2.selectbox("Priority", ["Normal", "Urgent", "Critical"])
            issue = c3.text_input("Issue Summary *")
            if st.form_submit_button("Log Service Ticket", type="primary"):
                if client.strip() and issue.strip():
                    with conn:
                        conn.execute(
                            "INSERT INTO tickets (client_name, issue_desc, priority, reported_date) VALUES (?, ?, ?, ?)",
                            (client.strip(), issue.strip(), prio, str(date.today())),
                        )
                    flash("success", "Service ticket logged.")
                    st.rerun()
                else:
                    st.error("Client Name and Issue Summary are required.")

        tix = pd.read_sql(
            "SELECT id, client_name, issue_desc, priority, status, reported_date FROM tickets ORDER BY id DESC", conn
        )
        show_df(tix)
        excel_download_button(tix, "tickets.xlsx", "xl_tix_btn")
        if not tix.empty:
            st.markdown("#### Update Ticket Status")
            labels = {int(r.id): f"#{int(r.id)} — {r.client_name} ({r.status})" for r in tix.itertuples()}
            tc1, tc2 = st.columns(2)
            sel = tc1.selectbox("Select Ticket", list(labels), format_func=labels.get)
            new_status = tc2.selectbox("New Status", ["Open", "In Progress", "Resolved", "Closed"])
            if st.button("Update Ticket Status"):
                with conn:
                    conn.execute("UPDATE tickets SET status = ? WHERE id = ?", (new_status, int(sel)))
                flash("success", "Ticket status updated.")
                st.rerun()

    with t_cert:
        w_client = st.text_input("Client / Site Name for Certificate *")
        w_kw = st.number_input("System Capacity (kW)", min_value=1.0, value=50.0)
        w_years = st.number_input("Workmanship Warranty (Years)", min_value=1, value=10)
        w_notes = st.text_area(
            "System & Warranty Terms",
            value="Covers installation workmanship by Universal Solar; equipment warranties apply per OEM terms.",
        )
        if w_client.strip():
            cert = build_pdf_bytes(
                "Warranty Certificate", w_client.strip(),
                [(f"Solar PV System ({w_kw:g} kW)", 1.0, 0.0, 0.0),
                 (f"Workmanship Warranty ({w_years} Years)", 1.0, 0.0, 0.0)],
                0.0, w_notes, show_amounts=False,
            )
            st.download_button(
                "📜 Download Warranty Certificate PDF", cert,
                file_name=f"Universal_Solar_Warranty_{safe_filename(w_client)}.pdf", mime="application/pdf",
            )



def render_gform_sync(conn: sqlite3.Connection) -> None:
    st.markdown("#### 🌐 Google Form → Leads & Complaints")
    st.caption(
        "One Google Form / one response sheet (shared as 'Anyone with the link can view') feeds both Leads and Complaints. "
        "Suggested form questions: Name, Phone, Location, Request Type (Lead / Complaint), Details, "
        "Priority (for complaints), Capacity kW and System Type (for leads). Columns are matched by their heading, "
        "so their order does not matter. Rows whose Request Type says complaint / issue / problem / service become "
        "Service Tickets; everything else becomes a New Lead. Syncing again never creates duplicates."
    )
    saved_sheet_id = get_setting("google_sheet_id", GOOGLE_FORM_SHEET_ID)
    sheet_input = st.text_input(
        "Google Sheet ID", value=st.session_state.get("google_sheet_id", saved_sheet_id),
        placeholder="Paste the ID from the Google Sheets URL", key="gform_sheet_id_input",
    )
    if st.button("🔄 Sync Leads & Complaints from Google Form Now", type="primary", key="gform_sync_btn"):
        st.session_state["google_sheet_id"] = sheet_input.strip()
        set_setting("google_sheet_id", sheet_input.strip())
        res, ok, msg = sync_google_form_entries(conn, sheet_input.strip())
        if not ok:
            st.error(msg)
        elif res["leads"] or res["complaints"]:
            st.success(f"Imported {res['leads']} new lead(s) into Leads and {res['complaints']} new complaint(s) into Service Tickets."
                       + (f" {res['skipped']} row(s) skipped (no name or no details)." if res["skipped"] else ""))
        else:
            st.info("Sync complete - nothing new to import.")


def page_leads_complaints(conn: sqlite3.Connection) -> None:
    """Leads, complaints / service tickets and the single Google Form sync in one workspace."""
    t_leads, t_service, t_sync = st.tabs(["👥 Leads", "🛠️ Complaints & Service", "🌐 Google Form Sync"])
    with t_leads:
        page_crm(conn)
    with t_service:
        page_service(conn)
    with t_sync:
        render_gform_sync(conn)


# ==============================================================================
# COMPANY LETTERHEAD + NOTES & REMINDERS
# ==============================================================================
LETTER_MAX_BODY = 20000
NOTE_CATEGORIES = ["General", "Project", "Reminder", "To-Do", "Idea"]
_MAPPED_SYMBOLS = set("—–’‘“”•…₨\u00a0")


def _has_non_latin(*texts) -> bool:
    """True when text holds characters (Hindi, Urdu, ...) that the PDF's built-in font cannot draw."""
    return any(ord(ch) > 255 and ch not in _MAPPED_SYMBOLS for t in texts for ch in str(t or ""))


def _clip(value, limit: int) -> str:
    return str(value or "").replace("\r\n", "\n").replace("\r", "\n").strip()[:limit]


def _break_long_words(text: str, width: int = 60) -> str:
    """Stops one very long unbroken word from crashing the PDF line wrapper."""
    return re.sub(r"(\S{%d})(?=\S)" % width, r"\1 ", text)


def next_letter_ref(conn: sqlite3.Connection) -> str:
    n = int(conn.execute("SELECT COALESCE(MAX(id), 0) FROM letterheads").fetchone()[0]) + 1
    return f"LTR-{date.today():%Y}-{n:04d}"


def save_letter(conn: sqlite3.Connection, data: dict, letter_id: int | None = None) -> int:
    body = _clip(data.get("body"), LETTER_MAX_BODY)
    if not body:
        raise ValueError("The letter body cannot be empty.")
    letter_date = data.get("letter_date") or date.today()
    vals = (
        _clip(data.get("ref_no"), 60), str(letter_date)[:10], _clip(data.get("to_name"), 150),
        _clip(data.get("to_address"), 400), _clip(data.get("subject"), 200), body,
        _clip(data.get("signatory"), 100), _clip(data.get("signatory_title"), 100),
        1 if data.get("show_header", True) else 0,
    )
    now = datetime.now().isoformat(timespec="seconds")
    with conn:
        if letter_id is None:
            cur = conn.execute(
                """INSERT INTO letterheads (ref_no, letter_date, to_name, to_address, subject, body,
                       signatory, signatory_title, show_header, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", (*vals, now, now))
            return int(cur.lastrowid)
        cur = conn.execute(
            """UPDATE letterheads SET ref_no = ?, letter_date = ?, to_name = ?, to_address = ?, subject = ?,
                   body = ?, signatory = ?, signatory_title = ?, show_header = ?, updated_at = ? WHERE id = ?""",
            (*vals, now, int(letter_id)))
        if cur.rowcount == 0:
            raise ValueError("This letter no longer exists. Refresh the page.")
        return int(letter_id)


def delete_letter(conn: sqlite3.Connection, letter_id: int) -> bool:
    with conn:
        return conn.execute("DELETE FROM letterheads WHERE id = ?", (int(letter_id),)).rowcount > 0


def build_letter_pdf(
    ref_no: str, letter_date, to_name: str, to_address: str, subject: str, body: str,
    signatory: str = "", signatory_title: str = "", show_header: bool = True,
) -> bytes:
    """A4 company letter in the same branded style as invoices and quotations (Latin text only)."""
    pdf = _DocPDF()
    pdf.set_auto_page_break(auto=True, margin=22)
    pdf.add_page()
    if show_header:
        _draw_header(pdf, "", "")
        pdf.set_xy(10, 50)
    else:  # pre-printed letterhead paper: leave the top clear
        pdf.set_xy(10, 45)
    pdf.set_font("Helvetica", "", 10)
    pdf.set_text_color(*PDF_INK)
    shown_date = str(letter_date)[:10]
    try:
        shown_date = f"{datetime.strptime(shown_date, '%Y-%m-%d'):%d %B %Y}"
    except ValueError:
        pass
    pdf.cell(95, 6, pdf_safe(f"Ref: {ref_no}" if ref_no else ""))
    pdf.cell(95, 6, pdf_safe(f"Date: {shown_date}"), align="R", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(5)
    if to_name:
        pdf.set_font("Helvetica", "B", 11)
        pdf.set_text_color(*PDF_NAVY)
        pdf.multi_cell(0, 6, pdf_safe(_break_long_words(to_name)), new_x="LMARGIN", new_y="NEXT")
    if to_address:
        pdf.set_font("Helvetica", "", 10)
        pdf.set_text_color(*PDF_INK)
        for line in to_address.split("\n"):
            pdf.multi_cell(0, 5, pdf_safe(_break_long_words(line)), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(5)
    if subject:
        pdf.set_font("Helvetica", "B", 11)
        pdf.set_text_color(*PDF_NAVY)
        pdf.multi_cell(0, 6, pdf_safe(_break_long_words(f"Subject: {subject}")), new_x="LMARGIN", new_y="NEXT")
        pdf.ln(3)
    pdf.set_font("Helvetica", "", 10.5)
    pdf.set_text_color(*PDF_INK)
    for para in str(body).split("\n"):
        if para.strip():
            pdf.multi_cell(0, 5.8, pdf_safe(_break_long_words(para)), new_x="LMARGIN", new_y="NEXT")
        else:
            pdf.ln(3.5)
    if pdf.get_y() > pdf.h - 62:
        pdf.add_page()
        pdf.set_y(20)
    pdf.ln(8)
    pdf.set_font("Helvetica", "", 10.5)
    pdf.cell(0, 6, "Yours sincerely,", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(16)
    y = pdf.get_y()
    pdf.set_draw_color(*PDF_MUTED)
    pdf.line(10, y, 70, y)
    pdf.set_xy(10, y + 1)
    pdf.set_font("Helvetica", "B", 10.5)
    pdf.set_text_color(*PDF_NAVY)
    pdf.cell(0, 5.5, pdf_safe(signatory or "Authorized Signatory"), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 9.5)
    pdf.set_text_color(*PDF_MUTED)
    if signatory_title:
        pdf.cell(0, 5, pdf_safe(signatory_title), new_x="LMARGIN", new_y="NEXT")
    pdf.cell(0, 5, pdf_safe(COMPANY_NAME.title()), new_x="LMARGIN", new_y="NEXT")
    return bytes(pdf.output())


def letter_print_html(
    ref_no: str, letter_date, to_name: str, to_address: str, subject: str, body: str,
    signatory: str = "", signatory_title: str = "", show_header: bool = True,
) -> str:
    """Browser print view. The browser draws Hindi / Urdu / English text itself, so any language prints correctly."""
    import base64
    import html as _html

    esc = lambda t: _html.escape(str(t or ""))  # noqa: E731

    def paras(text: str) -> str:
        return "".join(f'<p dir="auto">{esc(p)}</p>' if p.strip() else "<p>&nbsp;</p>" for p in str(text or "").split("\n"))

    logo_html = ""
    if os.path.exists(LOGO_FILE):
        try:
            mime = "image/png" if str(LOGO_FILE).lower().endswith(".png") else "image/jpeg"
            data = base64.b64encode(Path(LOGO_FILE).read_bytes()).decode("ascii")
            logo_html = f'<img src="data:{mime};base64,{data}" class="logo" alt="logo">'
        except OSError:
            logo_html = ""
    if show_header:
        head = (
            f'<div class="head">{logo_html}<div><div class="co">{esc(COMPANY_NAME)}</div>'
            f'<div class="tag">Solar EPC &amp; Energy Solutions</div>'
            f'<div class="ct">{esc(COMPANY_EMAIL)} &nbsp;|&nbsp; {esc(COMPANY_PHONE)}</div></div></div><div class="rule"></div>'
        )
    else:
        head = '<div style="height:34mm"></div>'
    shown_date = str(letter_date)[:10]
    try:
        shown_date = f"{datetime.strptime(shown_date, '%Y-%m-%d'):%d %B %Y}"
    except ValueError:
        pass
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>
    @page {{ size: A4; margin: 12mm; }}
    body {{ margin:0; background:#eef1f5; font-family: 'Segoe UI', Tahoma, 'Noto Sans', 'Noto Nastaliq Urdu', 'Mangal', Arial, sans-serif; color:#1e2834; }}
    .bar {{ text-align:center; padding:8px; }}
    .bar button {{ background:#3f8d58; color:#fff; border:0; border-radius:6px; padding:9px 22px; font-size:15px; cursor:pointer; }}
    .paper {{ background:#fff; width:794px; max-width:100%; min-height:1050px; margin:0 auto 16px; padding:36px 48px; box-sizing:border-box; box-shadow:0 1px 8px rgba(0,0,0,.15); }}
    .head {{ display:flex; align-items:center; gap:16px; }}
    .logo {{ height:70px; width:auto; }}
    .co {{ font-size:24px; font-weight:700; color:#10243a; }}
    .tag {{ font-size:12px; color:#3f8d58; margin-top:2px; }}
    .ct {{ font-size:12px; color:#6e7b8a; margin-top:4px; }}
    .rule {{ border-bottom:3px solid #f0b94b; margin:14px 0 22px; }}
    .meta {{ display:flex; justify-content:space-between; font-size:14px; margin-bottom:18px; }}
    .to {{ font-size:15px; line-height:1.5; margin-bottom:16px; }} .to b {{ color:#10243a; }}
    .subj {{ font-weight:700; color:#10243a; margin-bottom:12px; font-size:15px; }}
    .body p {{ margin:0 0 9px; line-height:1.6; font-size:15px; white-space:pre-wrap; }}
    .sign {{ margin-top:40px; font-size:15px; }} .sign .line {{ width:220px; border-top:1px solid #6e7b8a; margin-top:56px; padding-top:4px; }}
    @media print {{ body {{ background:#fff; }} .bar {{ display:none; }} .paper {{ box-shadow:none; margin:0; padding:0; width:auto; min-height:0; }} }}
    </style></head><body>
    <div class="bar"><button onclick="window.print()">🖨️ Print this letter</button></div>
    <div class="paper">{head}
      <div class="meta"><span>{esc('Ref: ' + ref_no) if ref_no else ''}</span><span>Date: {esc(shown_date)}</span></div>
      <div class="to"><b dir="auto">{esc(to_name)}</b><br>{'<br>'.join(f'<span dir="auto">{esc(x)}</span>' for x in str(to_address or '').split(chr(10)))}</div>
      {f'<div class="subj" dir="auto">Subject: {esc(subject)}</div>' if subject else ''}
      <div class="body">{paras(body)}</div>
      <div class="sign">Yours sincerely,<div class="line"><b>{esc(signatory or 'Authorized Signatory')}</b><br>{esc(signatory_title)}{'<br>' if signatory_title else ''}{esc(COMPANY_NAME.title())}</div></div>
    </div></body></html>"""


def _letterhead_editor(conn: sqlite3.Connection) -> None:
    letters = pd.read_sql("SELECT id, ref_no, letter_date, to_name, subject FROM letterheads ORDER BY id DESC", conn)
    options = [0] + [int(i) for i in letters["id"]]
    labels = {0: "➕ New letter"}
    for r in letters.itertuples():
        labels[int(r.id)] = f"{r.ref_no or 'No ref'} — {r.to_name or 'No recipient'} — {r.subject or 'No subject'} ({r.letter_date})"
    pending = st.session_state.pop("_lh_pending_select", None)
    if pending in options:
        st.session_state["lh_select"] = pending
    elif st.session_state.get("lh_select") not in options:
        st.session_state["lh_select"] = 0
    sel = int(st.selectbox("Open a saved letter or start a new one", options, format_func=labels.get, key="lh_select"))
    rec = conn.execute("SELECT * FROM letterheads WHERE id = ?", (sel,)).fetchone() if sel else None
    ver = int(st.session_state.get("_lh_new_ver", 0))
    k = lambda name: f"lh_{name}_{sel}_{ver if not sel else 0}"  # noqa: E731

    def dflt(col: str, fallback: str = "") -> str:
        return str(rec[col] or "") if rec is not None else fallback

    try:
        default_date = datetime.strptime(dflt("letter_date", str(date.today())), "%Y-%m-%d").date()
    except ValueError:
        default_date = date.today()
    c1, c2 = st.columns(2)
    ref_no = c1.text_input("Reference No", value=dflt("ref_no", next_letter_ref(conn)), key=k("ref"))
    letter_date = c2.date_input("Date", value=default_date, key=k("date"))
    c3, c4 = st.columns(2)
    to_name = c3.text_input("To (name / company)", value=dflt("to_name"), key=k("to"))
    subject = c4.text_input("Subject", value=dflt("subject"), key=k("subj"))
    to_address = st.text_area("Address (optional)", value=dflt("to_address"), height=80, key=k("addr"))
    body = st.text_area("Letter body — write anything you want", value=dflt("body"), height=320, max_chars=LETTER_MAX_BODY, key=k("body"))
    c5, c6 = st.columns(2)
    signatory = c5.text_input("Signatory name", value=dflt("signatory"), key=k("sig"))
    signatory_title = c6.text_input("Signatory designation", value=dflt("signatory_title"), key=k("sigt"))
    show_header = st.checkbox(
        "Print the company header (logo, name, email, phone). Untick if you print on pre-printed letterhead paper.",
        value=bool(rec["show_header"]) if rec is not None else True, key=k("hdr"),
    )
    payload = dict(ref_no=ref_no, letter_date=letter_date, to_name=to_name, to_address=to_address, subject=subject,
                   body=body, signatory=signatory, signatory_title=signatory_title, show_header=show_header)

    b1, b2, b3 = st.columns(3)
    if b1.button("💾 Update Letter" if sel else "💾 Save Letter", type="primary", key=f"lh_save_{sel}"):
        try:
            new_id = save_letter(conn, payload, sel or None)
        except ValueError as exc:
            st.error(str(exc))
        else:
            if not sel:
                st.session_state["_lh_new_ver"] = ver + 1
            st.session_state["_lh_pending_select"] = new_id
            flash("success", "Letter saved.")
            st.rerun()
    if sel and b2.button("📑 Save as New Copy", key=f"lh_copy_{sel}"):
        try:
            payload["ref_no"] = next_letter_ref(conn)
            new_id = save_letter(conn, payload, None)
        except ValueError as exc:
            st.error(str(exc))
        else:
            st.session_state["_lh_pending_select"] = new_id
            flash("success", "A new copy of the letter was saved.")
            st.rerun()
    if sel:
        confirm = b3.checkbox("Confirm delete", key=f"lh_confirm_{sel}")
        if b3.button("🗑️ Delete Letter", key=f"lh_del_{sel}", disabled=not confirm):
            delete_letter(conn, sel)
            st.session_state["_lh_pending_select"] = 0
            flash("success", "Letter deleted.")
            st.rerun()

    st.markdown("---")
    non_latin = _has_non_latin(ref_no, to_name, to_address, subject, body, signatory, signatory_title)
    if non_latin:
        st.info("This letter has Hindi/Urdu (non-English) text. Use the **Print** button in the preview below — "
                "the PDF download supports English text only.")
    if body.strip():
        try:
            pdf_bytes = build_letter_pdf(ref_no, letter_date, to_name, to_address, subject, body, signatory, signatory_title, show_header)
        except Exception as exc:  # keep the editor usable even if PDF drawing fails
            pdf_bytes = b""
            st.error(f"Could not build the PDF: {exc}")
        st.download_button("📄 Download Letter PDF", pdf_bytes, file_name=f"letter_{(ref_no or 'draft').replace('/', '-')}.pdf",
                           mime="application/pdf", key=f"lh_pdf_{sel}", disabled=non_latin or not pdf_bytes)
    else:
        st.caption("Write the letter body to enable PDF download and printing.")
    if st.checkbox("👁️ Show preview & Print button", value=True, key="lh_preview"):
        components.html(
            letter_print_html(ref_no, letter_date, to_name, to_address, subject, body, signatory, signatory_title, show_header),
            height=1150, scrolling=True,
        )
        st.caption("Click Print in the preview (or press Ctrl+P). Choose 'Save as PDF' in the print window to keep a copy in any language.")


def page_letterhead(conn: sqlite3.Connection) -> None:
    st.caption("Write any letter on the company letterhead — same branding as quotations and invoices. "
               "Save it, edit it later, delete it, download as PDF or print it.")
    t_write, t_saved = st.tabs(["✍️ Write / Edit Letter", "📚 Saved Letters"])
    with t_write:
        _letterhead_editor(conn)
    with t_saved:
        saved = pd.read_sql(
            "SELECT ref_no AS 'Ref No', letter_date AS Date, to_name AS 'To', subject AS Subject, updated_at AS 'Last Edited' "
            "FROM letterheads ORDER BY id DESC", conn)
        if saved.empty:
            st.info("No letters saved yet.")
        else:
            show_df(saved)
            st.caption("To open, edit, print or delete a letter, choose it in the first tab.")


# ---- Notes & reminders -----------------------------------------------------------
def save_note(conn: sqlite3.Connection, title: str, body: str, category: str, project_id: int | None,
              remind_on: str | None, pinned: bool, note_id: int | None = None) -> int:
    title = _clip(title, 200)
    if not title:
        raise ValueError("Please give the note a title.")
    category = category if category in NOTE_CATEGORIES else "General"
    if project_id is not None and conn.execute("SELECT 1 FROM projects WHERE id = ?", (int(project_id),)).fetchone() is None:
        project_id = None
    if remind_on:
        try:
            remind_on = str(datetime.strptime(str(remind_on)[:10], "%Y-%m-%d").date())
        except ValueError as exc:
            raise ValueError("Reminder date is not valid.") from exc
    else:
        remind_on = None
    now = datetime.now().isoformat(timespec="seconds")
    vals = (title, _clip(body, 10000), category, project_id, remind_on, 1 if pinned else 0)
    with conn:
        if note_id is None:
            cur = conn.execute(
                """INSERT INTO notes (title, body, category, project_id, remind_on, pinned, is_done, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?)""", (*vals, now, now))
            return int(cur.lastrowid)
        cur = conn.execute(
            """UPDATE notes SET title = ?, body = ?, category = ?, project_id = ?, remind_on = ?, pinned = ?,
                   updated_at = ? WHERE id = ?""", (*vals, now, int(note_id)))
        if cur.rowcount == 0:
            raise ValueError("This note no longer exists. Refresh the page.")
        return int(note_id)


def set_note_done(conn: sqlite3.Connection, note_id: int, done: bool) -> None:
    with conn:
        conn.execute("UPDATE notes SET is_done = ?, updated_at = ? WHERE id = ?",
                     (1 if done else 0, datetime.now().isoformat(timespec="seconds"), int(note_id)))


def delete_note(conn: sqlite3.Connection, note_id: int) -> bool:
    with conn:
        return conn.execute("DELETE FROM notes WHERE id = ?", (int(note_id),)).rowcount > 0


def due_reminders(conn: sqlite3.Connection) -> pd.DataFrame:
    return pd.read_sql(
        """SELECT n.id, n.title, n.remind_on, p.project_name FROM notes n
           LEFT JOIN projects p ON p.id = n.project_id
           WHERE n.is_done = 0 AND n.remind_on IS NOT NULL AND n.remind_on <= ?
           ORDER BY n.remind_on""", conn, params=(str(date.today()),))


def _reminder_banner(conn: sqlite3.Connection) -> None:
    try:
        due = due_reminders(conn)
    except sqlite3.Error:
        return
    if due.empty:
        return
    names = "; ".join(f"{r.title} ({r.remind_on})" for r in due.head(5).itertuples())
    more = f" … and {len(due) - 5} more" if len(due) > 5 else ""
    st.warning(f"🔔 {len(due)} reminder(s) due: {names}{more}. Open **Notes & Reminders** to mark them done.")


def _note_form(conn: sqlite3.Connection, note, form_key: str) -> None:
    projects = pd.read_sql("SELECT id, project_name, client_name FROM projects ORDER BY id DESC", conn)
    proj_opts = [0] + [int(i) for i in projects["id"]]
    proj_labels = {0: "— No project —"}
    proj_labels.update({int(r.id): f"{r.project_name} — {r.client_name or 'No client'} (#{int(r.id)})" for r in projects.itertuples()})
    editing = note is not None
    with st.form(form_key, clear_on_submit=not editing):
        title = st.text_input("Title", value=str(note["title"]) if editing else "")
        c1, c2 = st.columns(2)
        cat_default = str(note["category"]) if editing and note["category"] in NOTE_CATEGORIES else "General"
        category = c1.selectbox("Category", NOTE_CATEGORIES, index=NOTE_CATEGORIES.index(cat_default))
        cur_proj = int(note["project_id"]) if editing and note["project_id"] is not None and int(note["project_id"]) in proj_opts else 0
        project_id = c2.selectbox("Project (optional)", proj_opts, index=proj_opts.index(cur_proj), format_func=proj_labels.get)
        r1, r2 = st.columns(2)
        has_rem = r1.checkbox("Remind me on a date", value=bool(editing and note["remind_on"]))
        try:
            rem_default = datetime.strptime(str(note["remind_on"]), "%Y-%m-%d").date() if editing and note["remind_on"] else date.today()
        except ValueError:
            rem_default = date.today()
        rem_date = r2.date_input("Reminder date", value=rem_default)
        pinned = st.checkbox("📌 Pin to top", value=bool(editing and note["pinned"]))
        body = st.text_area("Note", value=str(note["body"] or "") if editing else "", height=160, max_chars=10000)
        if st.form_submit_button("💾 Save Note" if not editing else "💾 Update Note", type="primary"):
            try:
                save_note(conn, title, body, category, project_id or None, str(rem_date) if has_rem else None,
                          pinned, int(note["id"]) if editing else None)
            except ValueError as exc:
                st.error(str(exc))
            else:
                st.session_state.pop("note_edit_id", None)
                flash("success", "Note saved.")
                st.rerun()


def page_notes(conn: sqlite3.Connection) -> None:
    st.caption("Keep project notes, to-dos and reminders. Reminders show up on the dashboard when they are due.")
    _reminder_banner(conn)
    t_list, t_new = st.tabs(["📋 My Notes", "➕ New Note"])
    with t_new:
        _note_form(conn, None, "note_new_form")
    with t_list:
        edit_id = st.session_state.get("note_edit_id")
        if edit_id:
            note = conn.execute("SELECT * FROM notes WHERE id = ?", (int(edit_id),)).fetchone()
            if note is None:
                st.session_state.pop("note_edit_id", None)
            else:
                st.markdown("#### ✏️ Editing note")
                _note_form(conn, note, f"note_edit_form_{edit_id}")
                if st.button("Cancel editing", key="note_edit_cancel"):
                    st.session_state.pop("note_edit_id", None)
                    st.rerun()
                st.markdown("---")
        projects = pd.read_sql("SELECT id, project_name FROM projects ORDER BY id DESC", conn)
        f1, f2, f3, f4 = st.columns([2, 1.2, 1.6, 1.2])
        search = f1.text_input("Search", placeholder="Search title or text", key="note_search")
        cat_f = f2.selectbox("Category", ["All"] + NOTE_CATEGORIES, key="note_cat")
        proj_opts = [0] + [int(i) for i in projects["id"]]
        proj_names = {0: "All projects"}
        proj_names.update({int(r.id): r.project_name for r in projects.itertuples()})
        proj_f = f3.selectbox("Project", proj_opts, format_func=proj_names.get, key="note_proj")
        status_f = f4.selectbox("Show", ["Open", "Done", "All"], key="note_status")
        where, params = [], []
        if search.strip():
            where.append("(n.title LIKE ? OR n.body LIKE ?)")
            params += [f"%{search.strip()}%"] * 2
        if cat_f != "All":
            where.append("n.category = ?")
            params.append(cat_f)
        if proj_f:
            where.append("n.project_id = ?")
            params.append(proj_f)
        if status_f != "All":
            where.append("n.is_done = ?")
            params.append(1 if status_f == "Done" else 0)
        notes = pd.read_sql(
            """SELECT n.*, p.project_name FROM notes n LEFT JOIN projects p ON p.id = n.project_id"""
            + (" WHERE " + " AND ".join(where) if where else "")
            + " ORDER BY n.pinned DESC, n.is_done ASC, COALESCE(n.remind_on, '9999-12-31') ASC, n.id DESC LIMIT 200",
            conn, params=params)
        if notes.empty:
            st.info("No notes found. Use the 'New Note' tab to add one.")
            return
        today = str(date.today())
        for r in notes.itertuples():
            nid = int(r.id)
            with st.container(border=True):
                st.markdown(f"{'📌 ' if r.pinned else ''}{'✅ ' if r.is_done else ''}**{r.title}**")
                meta = [str(r.category)]
                if r.project_name:
                    meta.append(f"Project: {r.project_name}")
                if r.remind_on:
                    overdue = (not r.is_done) and str(r.remind_on) <= today
                    meta.append(f"{'🔔 DUE ' if overdue else '⏰ '}{r.remind_on}")
                st.caption(" · ".join(meta))
                if r.body:
                    st.write(r.body)
                a1, a2, a3, _sp = st.columns([1, 1, 1, 3])
                if a1.button("↩️ Reopen" if r.is_done else "✅ Done", key=f"note_done_{nid}"):
                    set_note_done(conn, nid, not r.is_done)
                    st.rerun()
                if a2.button("✏️ Edit", key=f"note_edit_{nid}"):
                    st.session_state["note_edit_id"] = nid
                    st.rerun()
                if a3.button("🗑️ Delete", key=f"note_del_{nid}"):
                    st.session_state["note_del_confirm"] = nid
                    st.rerun()
                if st.session_state.get("note_del_confirm") == nid:
                    st.warning("Delete this note permanently?")
                    y, n = st.columns(2)
                    if y.button("Yes, delete", key=f"note_del_yes_{nid}", type="primary"):
                        delete_note(conn, nid)
                        st.session_state.pop("note_del_confirm", None)
                        st.session_state.pop("note_edit_id", None) if st.session_state.get("note_edit_id") == nid else None
                        flash("success", "Note deleted.")
                        st.rerun()
                    if n.button("Cancel", key=f"note_del_no_{nid}"):
                        st.session_state.pop("note_del_confirm", None)
                        st.rerun()


def page_ai(conn: sqlite3.Connection) -> None:
    st.subheader("🤖 Universal Solar AI Engineering & Operations Copilot")
    st.caption("Uses your live inventory, project and ticket data (sent to the Gemini API when you click a button).")
    lang = st.radio("AI reply language", list(AI_LANGUAGES), horizontal=True, key="ai_lang")
    t1, t2, t3 = st.tabs(["BOQ & System Sizing", "Cost & Profit Review", "Fault & Ticket Helper"])

    with t1:
        inv = pd.read_sql("SELECT category, brand_model, unit, unit_cost AS last_market_purchase_rate, sale_price AS standard_installed_rate FROM inventory", conn)
        boq_client = st.text_input("Client Name (for PDF export)")
        target_kw = st.number_input("Target System Capacity (kW)", min_value=1.0, value=100.0, step=5.0, key="ai_kw")
        goal = st.selectbox("Configuration", ["On-Grid Commercial", "Hybrid + Battery", "Industrial / BESS"])
        site_notes = st.text_area(
            "Site & Structure Notes",
            placeholder="e.g., RCC roof / Shed, L2 structure, cable route length, inverter room ventilation...",
        )
        if st.button("Generate BOQ Suggestion", type="primary"):
            prompt = (
                "You are a senior solar engineering and estimation assistant for Universal Solar.\n"
                f"Target capacity: {target_kw} kW | Configuration: {goal}\n"
                f"Site notes: {site_notes or 'None'}\n"
                f"Current inventory:\n{inv.to_string(index=False) if not inv.empty else 'Inventory is empty.'}\n\n"
                "Provide a structured, practical BOQ outline using available inventory items, "
                "key engineering checks (DC/AC protection, earthing, structure/wind load, cable sizing), "
                "and compare the catalogue's last market purchase rates with standard installed rates. "
                "Do not assume any item is physically in stock."
            )
            with st.spinner("Analyzing system requirements..."):
                st.session_state["ai_boq_output"] = run_ai_prompt(prompt, lang)

        output = st.session_state.get("ai_boq_output", "")
        if output:
            show_ai_text(output, lang)
            a1, a2 = st.columns(2)
            with a1:
                if st.button("📌 Copy to Quotation Terms"):
                    st.session_state["qt_ui_terms"] = output[:1200]
                    st.session_state.setdefault("_builder_keep", {})["qt_ui_terms"] = output[:1200]
                    st.session_state.pop("qt_ui_terms_in", None)
                    st.success("Copied into the Quotation builder's Terms & Conditions.")
            with a2:
                if lang != "English":
                    st.caption("PDF export supports English text only (built-in PDF fonts have no Urdu glyphs).")
                else:
                    pdf_client = boq_client.strip() or f"{target_kw:g}kW_Client"
                    note_pdf = build_pdf_bytes(
                        "AI BOQ & Sizing Note", pdf_client, [(f"{goal} ({target_kw:g} kW)", 1.0, 0.0, 0.0)],
                        0.0, output[:1400], show_amounts=False,
                    )
                    st.download_button(
                        "📄 Download AI Note PDF", note_pdf,
                        file_name=f"Universal_Solar_AI_BOQ_{safe_filename(pdf_client)}.pdf", mime="application/pdf",
                    )

    with t2:
        proj = pd.read_sql("SELECT * FROM projects", conn)
        if proj.empty:
            st.info("Add projects under Projects & Execution first.")
        else:
            pnl = proj.copy()
            labour_df = pd.read_sql(
                "SELECT project_id AS id, COALESCE(SUM(amount), 0) AS labour_paid FROM labour_payments GROUP BY project_id",
                conn,
            )
            pnl = pnl.merge(labour_df, on="id", how="left")
            pnl["labour_paid"] = pnl["labour_paid"].fillna(0.0)
            pnl["Balance_Due"] = pnl["contract_amount"] - pnl["received_amount"]
            pnl["Net_Profit"] = pnl["contract_amount"] - pnl["total_cost"] - pnl["labour_paid"]
            if st.button("Analyze Project Margins & Cashflow", type="primary"):
                cols = ["project_name", "capacity_kw", "stage", "contract_amount", "received_amount",
                        "Balance_Due", "electrical_cost", "mechanical_cost", "labour_paid", "total_cost", "Net_Profit"]
                prompt = (
                    "You are a financial and project cost analyst for Universal Solar.\n"
                    "Review these project figures (amounts in PKR) and highlight:\n"
                    "1. Low-margin or loss-making projects\n2. Electrical vs. mechanical cost balance\n"
                    "3. Receivable collection priorities\n\n" + pnl[cols].to_string(index=False)
                )
                with st.spinner("Reviewing project accounts..."):
                    st.session_state["ai_cost_output"] = run_ai_prompt(prompt, lang)
            if st.session_state.get("ai_cost_output"):
                show_ai_text(st.session_state["ai_cost_output"], lang)

    with t3:
        tix = pd.read_sql(
            "SELECT id, client_name, issue_desc, priority, status, reported_date FROM tickets ORDER BY id DESC", conn
        )
        tix_client = st.text_input("Client / Site Name (optional)")
        tix_prio = st.selectbox("Ticket Priority", ["Normal", "Urgent", "Critical"])
        fault = st.text_area(
            "Describe a Fault or Maintenance Issue",
            placeholder="e.g., Inverter isolation fault / grid over-voltage trip, low string current...",
        )
        if st.button("Get Diagnostics & Client Update", type="primary"):
            prompt = (
                "You are a solar O&M technical assistant for Universal Solar.\n"
                f"Recent tickets:\n{tix.head(15).to_string(index=False) if not tix.empty else 'No recent tickets.'}\n\n"
                f"Issue to address: {fault or 'Review the most recent open/urgent ticket above.'}\n"
                "Provide safe step-by-step field checks first, followed by a clear, professional update message for the client."
            )
            with st.spinner("Preparing diagnostics..."):
                st.session_state["ai_triage_output"] = run_ai_prompt(prompt, lang)

        triage = st.session_state.get("ai_triage_output", "")
        if triage:
            show_ai_text(triage, lang)
            if st.button("🎫 Save Summary as Service Ticket"):
                client = tix_client.strip() or (str(tix.iloc[0]["client_name"]) if not tix.empty else "General Site")
                summary = (fault.strip() or "AI Triage Follow-up") + " | " + triage[:220]
                with conn:
                    conn.execute(
                        "INSERT INTO tickets (client_name, issue_desc, priority, reported_date) VALUES (?, ?, ?, ?)",
                        (client, summary, tix_prio, str(date.today())),
                    )
                st.success(f"Saved ticket for {client}.")



def get_setting(key: str, default: str = "") -> str:
    conn = get_conn()
    try:
        row = conn.execute("SELECT value FROM app_meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row and row["value"] is not None else default
    except sqlite3.Error:
        return default
    finally:
        conn.close()


def set_setting(key: str, value: str) -> None:
    conn = get_conn()
    try:
        with conn:
            conn.execute(
                "INSERT INTO app_meta(key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
    finally:
        conn.close()


def copy_to_sync_folder(backup_path: Path) -> tuple[bool, str]:
    """Copy a backup into the user's Google Drive (or any synced) folder."""
    folder = get_setting("sync_folder").strip()
    if not folder:
        return False, "No sync folder set."
    dest = Path(folder).expanduser()
    try:
        dest.mkdir(parents=True, exist_ok=True)
        shutil.copy2(backup_path, dest / backup_path.name)
        keep = sorted(dest.glob("universal_solar_*.db"), key=lambda f: f.stat().st_mtime, reverse=True)
        for old in keep[SYNC_KEEP_COUNT:]:
            old.unlink(missing_ok=True)
        return True, f"Copied to {dest}"
    except OSError as exc:
        return False, f"Could not copy to sync folder: {exc}"


def create_manual_backup() -> Path:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    target = BACKUP_DIR / f"universal_solar_manual_{stamp}.db"
    src = get_conn()
    dst = sqlite3.connect(target)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return target


def page_backup(conn: sqlite3.Connection) -> None:
    st.subheader("💾 Backup & Restore")
    st.caption("Keep at least one copy of your database on a different drive or cloud folder.")
    with st.expander("☁️ Google Drive / sync folder", expanded=not get_setting("sync_folder").strip()):
        st.caption(
            "Install Google Drive for desktop, then paste the full path of a folder inside it, "
            "for example C:\\Users\\YourName\\My Drive\\UniversalSolarBackups. "
            "Backups copied there are uploaded to Drive automatically."
        )
        folder_in = st.text_input("Sync folder path", value=get_setting("sync_folder"), key="sync_folder_in")
        s1, s2 = st.columns(2)
        if s1.button("Save Folder"):
            set_setting("sync_folder", folder_in.strip())
            flash("success", "Sync folder saved.")
            st.rerun()
        if s2.button("Test Folder"):
            test_path = Path(folder_in.strip()).expanduser()
            try:
                test_path.mkdir(parents=True, exist_ok=True)
                probe = test_path / "_write_test.tmp"
                probe.write_text("ok")
                probe.unlink()
                st.success("Folder is writable.")
            except OSError as exc:
                st.error(f"Cannot write to this folder: {exc}")

    c1, c2 = st.columns(2)
    with c1:
        st.markdown("#### Create backup")
        if st.button("Backup Now", type="primary"):
            path = create_manual_backup()
            st.session_state["last_backup_bytes"] = path.read_bytes()
            st.session_state["last_backup_name"] = path.name
            st.success(f"Backup saved: {path.name}")
            if get_setting("sync_folder").strip():
                ok, msg = copy_to_sync_folder(path)
                (st.success if ok else st.error)(msg)
        if "last_backup_bytes" in st.session_state:
            st.download_button(
                "⬇️ Download this backup",
                st.session_state["last_backup_bytes"],
                file_name=st.session_state["last_backup_name"],
                mime="application/octet-stream",
            )
    with c2:
        st.markdown("#### Restore from backup")
        st.warning("Restoring replaces ALL current data. A safety backup is taken first.")
        up = st.file_uploader("Upload a .db backup file", type=["db"])
        confirm = st.checkbox("I understand current data will be replaced")
        if up is not None and confirm and st.button("Restore Now"):
            raw = up.getvalue()
            if not raw.startswith(b"SQLite format 3"):
                st.error("This file is not a valid SQLite database.")
            else:
                tmp = BACKUP_DIR / "_restore_check.db"
                tmp.write_bytes(raw)
                try:
                    chk = sqlite3.connect(tmp)
                    tables = {r[0] for r in chk.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                    chk.close()
                except sqlite3.Error:
                    tables = set()
                if not {"invoices", "projects", "inventory"} <= tables:
                    tmp.unlink(missing_ok=True)
                    st.error("This does not look like a Universal Solar database.")
                else:
                    create_manual_backup()
                    src = sqlite3.connect(tmp)
                    target_conn = get_conn()
                    try:
                        src.backup(target_conn)
                    finally:
                        target_conn.close()
                        src.close()
                    tmp.unlink(missing_ok=True)
                    st.cache_resource.clear()
                    flash("success", "Database restored successfully.")
                    st.rerun()

    st.markdown("#### Saved backups")
    files = sorted(BACKUP_DIR.glob("universal_solar_*.db"), reverse=True)
    if files:
        show_df(pd.DataFrame(
            [{"File": f.name, "Size (KB)": round(f.stat().st_size / 1024, 1),
              "Created": datetime.fromtimestamp(f.stat().st_mtime).strftime("%Y-%m-%d %H:%M")} for f in files]
        ))
    else:
        st.caption("No backups yet.")


# ==============================================================================
# APP SHELL
# ==============================================================================
def render_global_voice_typing() -> None:
    """Create a persistent floating English voice-typing control in the app window."""
    voice_html = r"""<!doctype html>
<html><head><meta charset="utf-8"></head><body>
<script>
(()=>{
 const SR=window.SpeechRecognition||window.webkitSpeechRecognition;
 let recognition=null, lastTarget=null, listening=false, overlay=null;
 let parentDoc=null, micBtn=null, statusEl=null, langEl=null, modeEl=null;
 try {
  parentDoc=window.parent.document;
  const install=()=>{
   if(parentDoc.getElementById('us-voice-float')) return;
   const style=parentDoc.createElement('style');
   style.id='us-voice-float-style';
   style.textContent=`
    #us-voice-float{position:fixed;z-index:2147483000;left:50%;bottom:22px;transform:translateX(-50%);
      display:flex;align-items:center;gap:9px;flex-wrap:wrap;padding:10px 13px;
      background:#fff;border:1px solid #cbd6e2;border-radius:14px;
      box-shadow:0 8px 28px rgba(15,35,55,.22);font:13px Arial,sans-serif;color:#17304b;
      max-width:calc(100vw - 28px)}
    #us-voice-float button,#us-voice-float select{font-size:13px;border-radius:8px;border:1px solid #cbd6e2;
      padding:8px 10px;background:#fff;color:#17304b}
    #us-voice-float button{cursor:pointer;font-weight:700}
    #us-voice-mic{background:#17395c!important;color:white!important;border-color:#17395c!important}
    #us-voice-mic.live{background:#b42318!important;border-color:#b42318!important}
    #us-voice-status{font-size:12px;color:#64748b;min-width:140px;max-width:260px}
    @media(max-width:600px){#us-voice-float{bottom:10px;gap:6px;padding:8px}#us-voice-status{max-width:150px}}
   `;
   parentDoc.head.appendChild(style);
   overlay=parentDoc.createElement('div');
   overlay.id='us-voice-float';
   overlay.innerHTML=`
    <button id="us-voice-mic" type="button">🎙️ Start</button>
    <select id="us-voice-lang" aria-label="Speech language">
     <option value="en-PK" selected>English (Pakistan)</option>
     <option value="en-US">English (US)</option>
     <option value="en-GB">English (UK)</option>
    </select>
    <select id="us-voice-mode" aria-label="Insert mode">
     <option value="replace">Replace field</option>
     <option value="append">Append</option>
    </select>
    <span id="us-voice-status">Select a field, then press Start.</span>`;
   parentDoc.body.appendChild(overlay);
   micBtn=overlay.querySelector('#us-voice-mic');
   statusEl=overlay.querySelector('#us-voice-status');
   langEl=overlay.querySelector('#us-voice-lang');
   modeEl=overlay.querySelector('#us-voice-mode');
   parentDoc.addEventListener('focusin',e=>{
    const el=e.target;
    if(el && (el.tagName==='INPUT'||el.tagName==='TEXTAREA') &&
       el.type!=='password' && !el.disabled && !el.readOnly) lastTarget=el;
   },true);
   parentDoc.addEventListener('click',e=>{
    const el=e.target && e.target.closest ? e.target.closest('input,textarea') : null;
    if(el && el.type!=='password' && !el.disabled && !el.readOnly) lastTarget=el;
   },true);
   micBtn.addEventListener('click',toggleRecognition);
   if(!SR){micBtn.disabled=true;statusEl.textContent='Speech recognition is unavailable. Use Chrome or Edge.';}
  };
  install();
 } catch(e) { return; }

 function setStatus(s){if(statusEl) statusEl.textContent=s;}
 function parseEnglishAmount(raw){
  const small={zero:0,one:1,two:2,three:3,four:4,five:5,six:6,seven:7,eight:8,nine:9,ten:10,
   eleven:11,twelve:12,thirteen:13,fourteen:14,fifteen:15,sixteen:16,seventeen:17,eighteen:18,nineteen:19};
  const tens={twenty:20,thirty:30,forty:40,fifty:50,sixty:60,seventy:70,eighty:80,ninety:90};
  const words=String(raw).toLowerCase().replace(/[,]/g,' ')
   .replace(/\b(pkr|rs\.?|rupees?|rupee|only|and)\b/g,' ').trim().split(/\s+/).filter(Boolean);
  let total=0,current=0,found=false;
  for(const w of words){
   if(Object.prototype.hasOwnProperty.call(small,w)){current+=small[w];found=true;continue;}
   if(Object.prototype.hasOwnProperty.call(tens,w)){current+=tens[w];found=true;continue;}
   if(w==='hundred'){current=(current||1)*100;found=true;continue;}
   if(w==='thousand'){total+=(current||1)*1000;current=0;found=true;continue;}
   if(w==='million'){total+=(current||1)*1000000;current=0;found=true;continue;}
  }
  return found?String(total+current):'';
 }
 function writeText(transcript){
  if(!lastTarget){setStatus('Please select a text or price field first.');return;}
  let value=String(transcript||'').trim();
  if(lastTarget.type==='number'){
   value=value.replace(/[,]/g,'').replace(/\b(PKR|Rs\.?|rupees?)\b/gi,'').trim();
   if(!/^[-+]?\d+(\.\d+)?$/.test(value)) value=parseEnglishAmount(value);
   if(!/^[-+]?\d+(\.\d+)?$/.test(value)){
    setStatus('Amount not recognised. Please say it in English, e.g. fifty thousand.');return;
   }
  }
  const old=lastTarget.value||'';
  const next=modeEl.value==='append' && old ? old+(lastTarget.tagName==='TEXTAREA'?'\n':' ')+value : value;
  const proto=lastTarget.tagName==='TEXTAREA'?parentDoc.defaultView.HTMLTextAreaElement.prototype:parentDoc.defaultView.HTMLInputElement.prototype;
  const setter=Object.getOwnPropertyDescriptor(proto,'value')?.set;
  if(setter) setter.call(lastTarget,next); else lastTarget.value=next;
  lastTarget.dispatchEvent(new parentDoc.defaultView.Event('input',{bubbles:true}));
  lastTarget.dispatchEvent(new parentDoc.defaultView.Event('change',{bubbles:true}));
  setStatus('Entered: '+value.slice(0,90));
 }
 function toggleRecognition(){
  if(listening){try{recognition.stop()}catch(e){}return;}
  if(!SR){setStatus('Speech recognition is unavailable. Use Chrome or Edge.');return;}
  if(!lastTarget){setStatus('Click an input field first, then press Start.');return;}
  recognition=new SR();
  recognition.lang=langEl.value;
  recognition.continuous=false;recognition.interimResults=false;recognition.maxAlternatives=1;
  recognition.onstart=()=>{listening=true;micBtn.classList.add('live');micBtn.textContent='⏹ Stop';setStatus('Listening... Speak in English.');};
  recognition.onresult=e=>{
   const t=e.results&&e.results[0]&&e.results[0][0]?e.results[0][0].transcript:'';
   writeText(t);
  };
  recognition.onerror=e=>setStatus('Microphone error: '+e.error+'. Check browser permissions.');
  recognition.onend=()=>{listening=false;micBtn.classList.remove('live');micBtn.textContent='🎙️ Start';};
  try{recognition.start()}catch(e){setStatus('Could not start microphone. Please try again.');}
 }
})();
</script></body></html>"""
    components.html(voice_html, height=1, scrolling=False)


def render_brand_header(page: str) -> None:
    """Compact workspace header; the active module title lives in the page body."""
    page_group = next((group for group, items in NAV_GROUPS.items() if page in items), "Workspace")
    st.markdown(
        f"""<div class="us-topbar">
            <div class="us-top-brand">
                <div class="us-top-mark">☀</div>
                <div>
                    <div class="us-top-name">UNIVERSAL SOLAR</div>
                    <div class="us-top-sub">Enterprise EPC & Operations Workspace</div>
                </div>
            </div>
            <div class="us-top-meta"><div class="us-top-page">{page}</div>
                <span class="us-top-date"><strong>{page_group}</strong> · {datetime.now():%A, %d %b %Y}</span></div>
        </div>""",
        unsafe_allow_html=True,
    )


PAGES = {
    "Executive Dashboard": page_dashboard,
    "Leads & Complaints": page_leads_complaints,
    "Inventory & Rates": page_inventory,
    "Store In / Out": page_store,
    "Invoices": page_make_invoice,
    "Quotations": page_make_quotation,
    "Payments & Ledger": page_invoices_payments,
    "Engineering & Sizing": page_engineering,
    "Projects & Execution": page_projects,
    "Labour Management": page_labour,
    "Project Costing": page_project_costing,
    "Accounts & Cashflow": page_accounts,
    "AI Copilot": page_ai,
    "Letterhead": page_letterhead,
    "Notes & Reminders": page_notes,
    "Backup & Restore": page_backup,
}

NAV_GROUPS = {
    "Core Workflow": ["Invoices", "Quotations", "Letterhead", "Labour Management", "Project Costing", "Notes & Reminders"],
    "Overview": ["Executive Dashboard"],
    "Sales & Products": ["Leads & Complaints", "Inventory & Rates", "Store In / Out"],
    "Finance & Accounts": ["Payments & Ledger", "Accounts & Cashflow"],
    "Operations": ["Engineering & Sizing", "Projects & Execution"],
    "AI & Administration": ["AI Copilot", "Backup & Restore"],
}

NAV_LABELS = {
    "Executive Dashboard": "📊  Executive Dashboard",
    "Leads & Complaints": "👥  Leads & Complaints",
    "Inventory & Rates": "📘  Inventory & Rates",
    "Store In / Out": "🏬  Store In / Out",
    "Quotations": "📝  Quotations",
    "Invoices": "🧾  Invoices",
    "Payments & Ledger": "💳  Payments & Ledger",
    "Engineering & Sizing": "⚡  Engineering & Sizing",
    "Projects & Execution": "🏗️  Projects & Execution",
    "Project Costing": "🧮  Project Costing",
    "Accounts & Cashflow": "📒  Accounts & Cashflow",
    "Labour Management": "👷  Labour Management",
    "AI Copilot": "🤖  AI Copilot",
    "Letterhead": "✉️  Letterhead",
    "Notes & Reminders": "🗒️  Notes & Reminders",
    "Backup & Restore": "💾  Backup & Restore",
}

NAV_WIDGET_KEYS = {group: f"nav_group_{index}" for index, group in enumerate(NAV_GROUPS)}


def _select_nav_page(widget_key: str) -> None:
    selected = st.session_state.get(widget_key)
    if selected in allowed_pages(current_role()):
        st.session_state["active_page"] = selected
    for other_key in NAV_WIDGET_KEYS.values():
        if other_key != widget_key:
            st.session_state[other_key] = None


def main() -> None:
    require_login()
    init_db()
    run_daily_backup(f"{date.today():%Y%m%d}")
    conn = get_conn()
    st.session_state.setdefault("google_sheet_id", GOOGLE_FORM_SHEET_ID)
    role = current_role()
    permitted = allowed_pages(role)
    if st.session_state.get("active_page") not in permitted:  # merged page, or not allowed for this role
        st.session_state["active_page"] = "Executive Dashboard"

    with st.sidebar:
        st.markdown(
            """<div class="us-side-brand">
                <div class="us-side-mark">☀</div>
                <div><div class="us-side-name">UNIVERSAL SOLAR</div>
                     <div class="us-side-sub">ERP WORKSPACE</div></div>
            </div>""",
            unsafe_allow_html=True,
        )
        for group, all_options in NAV_GROUPS.items():
            options = [o for o in all_options if o in permitted]
            if not options:
                continue
            widget_key = NAV_WIDGET_KEYS[group]
            active = st.session_state.get("active_page", "Executive Dashboard")
            # Set radio values before the widgets are instantiated on this rerun.
            st.session_state[widget_key] = active if active in options else None
            st.markdown(f'<div class="us-nav-label">{group.upper()}</div>', unsafe_allow_html=True)
            st.radio(
                group,
                options,
                index=None,
                format_func=lambda value: NAV_LABELS.get(value, value),
                key=widget_key,
                label_visibility="collapsed",
                on_change=_select_nav_page,
                args=(widget_key,),
            )
        st.markdown("---")
        st.caption(f"👤 Signed in as **{st.session_state.get('username', '')}** ({role})")
        if st.button("Sign out", key="logout_btn", **STRETCH):
            logout()
        st.caption(f"{COMPANY_EMAIL}")
        st.caption(COMPANY_PHONE)

    page = st.session_state.get("active_page", "Executive Dashboard")
    render_brand_header(page)
    render_global_voice_typing()
    show_flash()
    try:
        PAGES[page](conn)
    finally:
        conn.close()


if __name__ == "__main__":  # Streamlit runs the script as __main__
    main()
