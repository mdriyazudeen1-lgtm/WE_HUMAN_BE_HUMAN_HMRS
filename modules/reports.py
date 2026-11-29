import calendar

import streamlit as st
from sqlalchemy import select

from database.models import Department
from database.session import get_session
from services import report_service as rs
from services.audit_service import log_action
from utils.ui import header, month_picker, show_df


def render(user):
    header("Reports", "Scoped to your permissions · export to CSV or Excel")
    with get_session() as s:
        avail = rs.available_reports(user)
        name = st.selectbox("Report", avail)
        y, m = month_picker("rep")
        deps = {d.name: d.id for d in s.scalars(select(Department))}
        dep = None
        if user.role in ("Super Admin", "HR Admin"):
            d = st.selectbox("Department", ["All"] + list(deps))
            dep = deps.get(d)
        df = rs.build_report(s, user, rs.REPORTS[name], y, m, dep)
        if df.empty:
            st.info("No data for the selected filters.")
            return
        st.caption(f"{len(df)} row(s) · {calendar.month_name[m]} {y}")
        show_df(df)
        fname = f"{rs.REPORTS[name]}_{y}-{m:02d}"
        c = st.columns(4)
        if c[0].download_button("Download CSV", rs.to_csv(df), file_name=fname + ".csv", mime="text/csv"):
            pass
        c[1].download_button("Download Excel", rs.to_excel(df, name), file_name=fname + ".xlsx",
                             mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
