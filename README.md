# Algo Geeks Club Portal

> **Official web application of Algo Geeks Club — Department of Computer Science & Engineering, Thiagarajar College of Engineering (TCE), Madurai, Tamil Nadu, India.**  
> *Motto: Duty is Life (கடமையே உயிர்) • Create • Build • Innovate*

---

[Start here for the coding platform](CONTEST_SETUP.md)

## 1. Overview & Purpose

The **Algo Geeks Club Portal** is a centralized digital hub designed to foster competitive programming culture, streamline contest operations, and build a peer-learning community across all engineering departments at Thiagarajar College of Engineering.

### Core Capabilities:
* **Contest & Event Hub**: Centralized discovery for monthly programming contests (HackerRank integration) and technical workshops.
* **College Credential Authentication**: Secure student registration with institutional email validation (`@student.tce.edu` / `@tce.edu`) and department/batch grouping.
* **Personalized Student Dashboard**: Overview of registered contests, attendance status, feedback submissions, and 1-click certificate downloads.
* **Automated PDF Certificate Generation**: Dynamic PDF generation using ReportLab and pypdf that stamps recipient names, roll numbers, contest titles, dates, and verification IDs onto official preserved college templates.
* **Public Certificate Verification**: Transparent verification portal (`/certificate/verify/<cert_id>/`) allowing recruiters and students to confirm certificate authenticity without leaking private student data.
* **Community Discussion Forum**: Multi-category discussion boards powered by `django-machina` for DSA problem discussions, interview preparation, and mentorship.
* **Organizer & Staff Administration**: Streamlined Django admin controls with bulk attendance marking, automated certificate ID assignment, and formula-injection-safe CSV export.

---

## 2. Technology Stack & Architecture

| Layer | Technology |
|---|---|
| **Language** | Python 3.11+ (recommended: 3.11 LTS) |
| **Framework** | Django 4.2 LTS / 5.x |
| **Database** | SQLite (default local development) / PostgreSQL (production-ready) |
| **Frontend** | Django Templates, Bootstrap 5.3, Bootstrap Icons, Custom Plus Jakarta Sans CSS |
| **PDF Generation** | ReportLab 5.x + pypdf 6.x (in-memory merging, thread-safe) |
| **Forum Engine** | django-machina 1.3+ |
| **Static & Media** | WhiteNoise 6.x |
| **Configuration** | python-dotenv (`.env`) |

---

## 3. Start Build-X locally

Extract the project and open Command Prompt (CMD) in the directory containing manage.py. Use 64-bit Python 3.12 if available. Python 3.11 or newer is required. Each teammate keeps their own virtual environment and SQLite database. You can develop the dashboard, registration, contest navigation and leaderboard and run Python submissions with the VM off.

### First setup on a new checkout

```cmd
python -m venv .venv
.venv\Scripts\activate.bat
python -m pip install -r requirements.txt
if not exist .env copy .env.example .env
python manage.py migrate
python manage.py arena_demo
python manage.py runserver
```

The demo command is optional. It creates a registered student and a seven-day practice contest with sample and hidden cases. Save the printed username, password and URL locally. Repeating the command creates another student and round. For dashboard administration, run `python manage.py createsuperuser` separately.

Visit http://127.0.0.1:8000/contests/ and sign in as the demo student. The first Python run can take longer while the local sandbox starts. Use this solution for the demo.

```python
n = int(input())
print(2 * n)
```

Run samples should pass three public cases. Submit should earn 30/30 for all four cases. Check My submissions and Leaderboard. Submit print(6) for a partial score. The leaderboard keeps the earlier full score.

### Every subsequent start

```cmd
.venv\Scripts\activate.bat
python manage.py runserver
```

Stop with Ctrl+C. In PowerShell you can skip activation and use `.\.venv\Scripts\python.exe` in place of python after creating the environment. Copy the settings with `if (!(Test-Path .env)) { Copy-Item .env.example .env }`.

See [CONTEST_SETUP.md](CONTEST_SETUP.md) for existing projects and the optional Judge0 VM.

## 4. Key Application Routes

| Route | Description |
|---|---|
| `/` | Landing page showcasing club highlights, about TCE, and CSE department |
| `/events/` | Technical events, bootcamps, and workshops catalog |
| `/contests/` | Monthly competitive coding challenges and HackerRank rounds |
| `/dashboard/` | Student dashboard (my registrations, attendance, feedback, certificates) |
| `/certificate/` | Certificate lookup and direct download |
| `/certificate/verify/` | Public certificate verification portal (search by Certificate ID) |
| `/certificate/verify/<cert_no>/` | Direct public verification badge page |
| `/forum/` | Community forum for problem discussions and peer learning |
| `/sign-up/` | Student registration with college domain validation |
| `/sign-in/` | Case-insensitive authentication |
| `/admin/` | Staff management dashboard with bulk attendance & CSV exports |
| `/organizer/export/registrations/` | Staff-only sanitized CSV export |

---

## 5. Security & Configuration Safeguards

1. **Environment settings**
   * Replace development defaults and keep your private values out of version control.
   * `SECRET_KEY`, `DEBUG`, and database parameters are configurable using environment variables (`.env`).
   * `.env` is ignored by Git via `.gitignore`.
2. **Safe Local Emailing**:
   * In development (`DEBUG=True`), emails are routed through Django's `console.EmailBackend`. Registration confirmations and notifications print to the terminal without attempting external connections.
3. **Formula Injection Sanitization**:
   * CSV export routes sanitize cell values starting with `=, +, -, @` to prevent spreadsheet command execution.
4. **Download Authorization**:
   * Direct certificate downloads verify user ownership (`request.user` email or roll number match) or staff privileges, and verify attendance completion before streaming PDFs.
5. **Cross-Platform Caching**:
   * Hardcoded Unix `/tmp` paths were replaced with dynamic, cross-platform cache paths via `tempfile` / `BASE_DIR / 'cache'`.

---

## 6. Running Automated Tests

Run the full automated test suite covering authentication, contest registrations, duplicate prevention, certificate generation, authorization checks, public verification, and CSV security:

```powershell
python manage.py test
```

The command includes the local WebAssembly judge integration tests.

---

## 7. Production Deployment Recommendations

1. **Environment Variables**:
   * Set `DEBUG=False`.
   * Generate a strong random `SECRET_KEY`.
   * Define authorized hostnames in `ALLOWED_HOSTS` (e.g. `ALLOWED_HOSTS=codersclub.tce.edu`).
2. **PostgreSQL**:
   * Set `DATABASE_URL=postgres://user:password@host:5432/dbname`.
3. **Static & Media Files**:
   * Run `python manage.py collectstatic --no-input`.
   * WhiteNoise serves static files directly from WSGI.
4. **WSGI Server**:
   * Deploy using `gunicorn tce_codersclub.wsgi:application` behind Nginx or a cloud container provider.
