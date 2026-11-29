import pandas as pd
import streamlit as st
from sqlalchemy import select

from database.models import Candidate, Department, Employee, JobOpening, OnboardingTask
from database.session import get_session
from services.audit_service import log_action
from utils.ui import header, show_df

STAGES = ["Applied", "Screening", "Interview", "Offer", "Hired", "Rejected"]


def render(user):
    header("Recruitment & Onboarding", "Job openings, candidate pipeline and new-joiner checklists")
    t = st.tabs(["Openings", "Candidates", "Onboarding"])
    with get_session() as s:
        deps = {d.name: d.id for d in s.scalars(select(Department))}
        with t[0]:
            jobs = s.scalars(select(JobOpening).order_by(JobOpening.created_at.desc())).all()
            show_df(pd.DataFrame([{"Title": j.title, "Department": j.department.name if j.department else "", "Positions": j.positions, "Status": j.status} for j in jobs]))
            with st.form("job_form", clear_on_submit=True):
                c = st.columns(4)
                title = c[0].text_input("Job title")
                dep = c[1].selectbox("Department", list(deps))
                pos = c[2].number_input("Positions", 1, 50, 1)
                ok = st.form_submit_button("Add opening")
            if ok and title.strip():
                s.add(JobOpening(title=title.strip()[:120], department_id=deps[dep], positions=int(pos)))
                log_action(s, user, "JOB_OPENING_ADD", "job_opening", None, title[:60])
                s.commit()
                st.rerun()
        with t[1]:
            jobs = {j.title: j.id for j in s.scalars(select(JobOpening))}
            if jobs:
                counts = pd.DataFrame([(c.stage,) for c in s.scalars(select(Candidate))], columns=["Stage"]).value_counts().reset_index(name="Candidates")
                if not counts.empty:
                    st.bar_chart(counts.set_index("Stage"))
                with st.form("cand_form", clear_on_submit=True):
                    c = st.columns(3)
                    job = c[0].selectbox("Opening", list(jobs))
                    name = c[1].text_input("Candidate name")
                    email = c[2].text_input("Email")
                    ok = st.form_submit_button("Add candidate")
                if ok and name.strip():
                    s.add(Candidate(job_id=jobs[job], name=name.strip()[:120], email=email.strip()[:150]))
                    s.commit()
                    st.rerun()
                for cd in s.scalars(select(Candidate).order_by(Candidate.created_at.desc())):
                    c = st.columns([3, 3, 2])
                    c[0].write(f"**{cd.name}**")
                    c[1].caption(cd.job.title)
                    new = c[2].selectbox("Stage", STAGES, index=STAGES.index(cd.stage), key=f"st_{cd.id}", label_visibility="collapsed")
                    if new != cd.stage:
                        cd.stage = new
                        log_action(s, user, "CANDIDATE_STAGE", "candidate", cd.id, new)
                        s.commit()
                        st.rerun()
                st.caption("When a candidate is Hired, register them in Employees to start onboarding.")
        with t[2]:
            rows = []
            for e in s.scalars(select(Employee).where(Employee.status == "Active").order_by(Employee.joining_date.desc())):
                tasks = s.scalars(select(OnboardingTask).where(OnboardingTask.employee_id == e.id)).all()
                if tasks and not all(x.is_done for x in tasks):
                    rows.append({"Emp ID": e.emp_code, "Name": e.full_name, "Joined": e.joining_date,
                                 "Progress": f"{sum(x.is_done for x in tasks)}/{len(tasks)} tasks"})
            st.caption("Employees with incomplete onboarding (tick tasks under Employees → Edit / Profile).")
            show_df(pd.DataFrame(rows))
