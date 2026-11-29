import streamlit as st

from utils.config import APP_NAME, APP_TAGLINE

CSS = """
<style>
html, body, [class*="css"] { font-family: 'Inter', 'Segoe UI', sans-serif; }
[data-testid="stSidebar"] { background: linear-gradient(180deg,#312E81 0%,#4F46E5 100%); }
[data-testid="stSidebar"] * { color: #EEF2FF !important; }
[data-testid="stMetric"] { background:#fff; border:1px solid #E2E8F0; border-radius:14px; padding:14px 16px;
  box-shadow:0 1px 3px rgba(15,23,42,.06); }
[data-testid="stMetricLabel"] p { color:#64748B !important; font-size:.82rem; }
.whbh-header { padding: 4px 0 14px 0; border-bottom: 1px solid #E2E8F0; margin-bottom: 18px; }
.whbh-header h1 { margin:0; font-size:1.7rem; color:#1E1B4B; }
.whbh-header p { margin:2px 0 0 0; color:#64748B; }
.whbh-brand { font-weight:800; letter-spacing:.5px; font-size:1.05rem; }
.badge { display:inline-block; padding:2px 10px; border-radius:999px; font-size:.75rem; font-weight:600; }
.badge-ok { background:#DCFCE7; color:#166534; } .badge-warn { background:#FEF3C7; color:#92400E; }
.badge-bad { background:#FEE2E2; color:#991B1B; } .badge-info { background:#E0E7FF; color:#3730A3; }
</style>
"""


def inject_css():
    st.markdown(CSS, unsafe_allow_html=True)


def header(title: str, subtitle: str = ""):
    st.markdown(f'<div class="whbh-header"><h1>{title}</h1><p>{subtitle}</p></div>', unsafe_allow_html=True)


def show_df(df, **kw):
    """Version-tolerant full-width dataframe."""
    try:
        st.dataframe(df, width="stretch", hide_index=True, **kw)
    except Exception:  # older Streamlit
        st.dataframe(df, use_container_width=True, hide_index=True, **kw)


def badge(text: str, kind: str = "info") -> str:
    return f'<span class="badge badge-{kind}">{text}</span>'


def brand_sidebar():
    st.sidebar.markdown(f'<div class="whbh-brand">🧑‍🤝‍🧑 {APP_NAME}</div><div style="opacity:.8;font-size:.8rem">{APP_TAGLINE}</div>',
                        unsafe_allow_html=True)
    st.sidebar.divider()


def month_picker(key: str, default_back: int = 0):
    from datetime import date
    import calendar
    t = date.today()
    y_opts = [t.year, t.year - 1, t.year - 2]
    c1, c2 = st.columns(2)
    m = c1.selectbox("Month", list(range(1, 13)), index=((t.month - 1 - default_back) % 12),
                     format_func=lambda i: calendar.month_name[i], key=f"{key}_m")
    y = c2.selectbox("Year", y_opts, index=0 if t.month - default_back > 0 else 1, key=f"{key}_y")
    return y, m
