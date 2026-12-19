# TCE Coders Club Portal

> **Official web application of the Coders Club — Department of Computer Science & Engineering, Thiagarajar College of Engineering (TCE), Madurai, Tamil Nadu, India.**  
> *Motto: Duty is Life (கடமையே உயிர்) • Create • Build • Innovate*

---

## 1. Overview & Purpose

The **TCE Coders Club Portal** is a centralized digital hub designed to foster competitive programming culture, streamline contest operations, and build a peer-learning community across all engineering departments at Thiagarajar College of Engineering.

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

## 3. Quickstart & Local Windows Setup

Follow these exact steps to run the application on Windows using PowerShell:

### Step 1: Clone or Navigate to Project
```powershell
cd "c:\Users\Mohammed Sameer\Downloads\tce_codersclub-master-master"
```

### Step 2: Create and Activate Python 3.11 Virtual Environment
```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

### Step 3: Install Modernized Dependencies
```powershell
pip install -r requirements.txt
```

### Step 4: Configure Environment Variables
Copy the template configuration file:
```powershell
Copy-Item .env.example .env
```
*(Default settings in `.env` are already configured for local development).*

### Step 5: Initialize Database & Apply Migrations
```powershell
python manage.py migrate
```

### Step 6: Seed Initial Contests, Events, Forum, & Admin
Run the built-in seeding command to populate sample contests, workshops, forum boards, and create a default administrator:
```powershell
python manage.py seed_data
```
> **Default Development Admin Credentials:**  
> Username: `admin`  
> Password: `adminpassword123`

*(Alternatively, create your own admin using `python manage.py createsuperuser`).*

### Step 7: Launch the Development Server
```powershell
python manage.py runserver
```
Visit `http://127.0.0.1:8000` in your web browser.

---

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

1. **Zero Exposed Credentials**:
   * All hardcoded SMTP passwords and secret keys from legacy configuration have been completely purged.
   * `SECRET_KEY`, `DEBUG`, and database parameters are read strictly from environment variables (`.env`).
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

Expected output:
```
Ran 19 tests in ~9s
OK
```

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
