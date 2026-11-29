# WE HUMAN BE HUMAN - AI-powered HRMS & Payroll

Streamlit + Python + SQLAlchemy (SQLite now, PostgreSQL-compatible) with an optional OpenAI-powered HR assistant.
All modules share one database and perform real operations.

## 1. Install (Windows, VS Code)

```powershell
cd WE_HUMAN_BE_HUMAN_HRMS
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env      # then edit .env (see section 2)
streamlit run app.py
```
Open **http://localhost:8501**. On first start the database (`hrms.db`) is created and filled with **synthetic** demo data
(20 employees, attendance, leave, reimbursements, recruitment, and a fully processed + locked payroll for last month with PDF payslips).

## 2. OpenAI API key (optional - HRMS works without it)

Edit `.env` (never commit it; it is git-ignored):
```
OPENAI_API_KEY=sk-...your key...
OPENAI_MODEL=gpt-5.5
```
- `OPENAI_MODEL` is read from the environment, so you can change the model with no code change (restart the app).
  Use a model name that your OpenAI account can access - the default value is what was requested in the brief and has **not** been verified against the live API.
- The key is never shown in the UI, never logged and never hard-coded. Super Admin -> Administration -> *AI settings & usage* has a **Test OpenAI connection** button.
- Uses the official `openai` SDK and the **Responses API** (`client.responses.create(..., store=False)`).
- Handled gracefully: missing/invalid key, insufficient credits, rate limits, network failures, bad model name. If the AI is down, nothing else is affected.

## 3. Demo accounts (synthetic - change/disable before any real use)

| Role | Username | Password |
|---|---|---|
| Super Admin | `superadmin` | `Super@123` |
| HR Admin | `hradmin` | `HRadmin@123` |
| Reporting Manager | `manager` | `Manager@123` |
| Employee | `employee` | `Employee@123` |

Manager `manager` (Karthik Subramanian) has 6 direct reports including the demo `employee` (Priya Raman).

## 4. What is included

Dashboard (role-based, all metrics from the DB) · Employees (CRUD, ID generation, salary structures, documents, onboarding checklist) ·
Attendance (check-in/out, WFH, late/early/half-day, monthly view, corrections with manager/HR approval) ·
Leave (types, balances, apply/approve/reject/cancel, auto balance adjustment, calendar) ·
Payroll (13-step-style workflow: preview → validate → HR review → Super Admin approval → PDF payslips → lock) ·
Payslips (PDF, own-only for employees/managers) · Reimbursements (receipt upload, manager approval, HR verification, paid via payroll) ·
Recruitment & onboarding · Reports (CSV + Excel) · AI HR Assistant · Administration (users, statutory rules, audit log, AI usage).

## 5. AI security design

`question → identify user & role → guard (block sensitive/action/other-person requests before any API call) → retrieve only permitted,
aggregated data via services/ai_context_service.py → no PAN/Aadhaar/bank/password/documents ever → OpenAI → answer → metadata-only log`.
The model has no tools and no DB access, so it cannot approve payroll, reject leave, change salary, edit or delete records.
The AI interaction log (`ai_interaction_logs`) stores role, intent, question length and outcome - **not** the question or answer text.
Chat history lives only in the browser session and is cleared on sign-out/clear.

## 6. Payroll & statutory notes (please read)

- PF, ESI and Professional Tax parameters live in the effective-dated `statutory_rules` table (Administration -> Statutory rules).
  **Seeded values are illustrative defaults, not verified legal guidance.** Professional Tax is state-specific. Have your compliance owner verify and set them.
- **TDS** is an HR-entered monthly amount on the salary structure; there is no income-tax computation engine.
- Working days = Mon-Fri excluding holidays in the `holidays` table (sample holidays seeded; edit the table/`utils/config.py` for your calendar).
- LOP deduction = fixed gross x LOP days / working days. Approved paid leave counts as paid; unpaid leave and unapproved absence count as LOP.
- For the in-progress month, remaining days are treated as payable and flagged as provisional.
- This software does not claim legal compliance.

## 7. Security features

bcrypt password hashing · password policy · login lockout (5 failures / 15 min) · session timeout (30 min, `SESSION_TIMEOUT_MINUTES`) ·
role-based menus and server-side permission checks in every service · approver cannot approve own requests ·
file-upload validation (extension, size, magic bytes, random stored names, path-traversal guard) · secure document/receipt/payslip access checks ·
audit log of sensitive actions · SQLAlchemy ORM (parameterised queries) · secrets only via environment.

**Before production:** encrypt PAN/bank fields at rest, use PostgreSQL, put the app behind HTTPS/SSO, remove demo accounts,
add backups, review DPDP Act / privacy obligations (employee data is sent to OpenAI only in minimised form), and have payroll rules verified.

## 8. PostgreSQL

`pip install psycopg2-binary`, then set `DATABASE_URL=postgresql+psycopg2://user:pass@host:5432/dbname` in `.env`. (Not tested in this delivery - only SQLite was.)

## 9. Tests

```powershell
python -m pytest tests -q
```
Covers: DB init & seed, all four role logins, lockout, password hashing, employee create/edit/validation, check-in/out (late/early/half-day/WFH),
corrections, leave workflow & balances, payroll maths, payroll workflow permissions & period lock, PDF payslip + access control,
upload validation & document access, AI data-restriction rules, OpenAI error mapping/request shape (mocked), and a Streamlit
`AppTest` that renders every page for every role. Tests use a temporary database and never call the real OpenAI API.

## 10. Layout

```
app.py  requirements.txt  .env.example  .gitignore  README.md  .streamlit/config.toml
database/  models.py session.py seed.py        authentication/  auth.py session.py
modules/   dashboard employees attendance leave payroll payslips reimbursements recruitment reports ai_assistant profile admin
services/  openai_service ai_context_service payroll_service attendance_service leave_service employee_service
           document_service report_service pdf_service audit_service
utils/     config permissions validators ui        tests/  assets/
```
