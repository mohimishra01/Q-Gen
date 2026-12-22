# Q-Gen: AI Quiz Management System

Teachers generate multiple-choice quizzes with AI, review them, and assign them to a batch. Students attempt the quizzes and get an instant score.

**Stack:** Streamlit · FastAPI · SQLAlchemy · PostgreSQL · Redis (Valkey) · LangChain + Groq · PyMuPDF · Render

## Contents

- [Features](#features)
- [Architecture](#architecture)
- [User flow](#user-flow)
- [How a quiz is generated](#how-a-quiz-is-generated)
- [Database](#database)
- [Security and rate limits](#security-and-rate-limits)
- [Project structure](#project-structure)
- [Run it locally](#run-it-locally)
- [Tests](#tests)
- [Deployment](#deployment)
- [API reference](#api-reference)
- [Scope and next steps](#scope-and-next-steps)
- [Design notes](#design-notes)

## Features

| Teacher | Student |
|---|---|
| Complete a profile | Complete a profile and choose a batch |
| Create or join batches | See unattempted quizzes for that batch |
| Generate a quiz three ways, preview it, then save it | Attempt each quiz once |
| List their own quizzes | Get the score on submission |
| View a leaderboard per quiz | View past scores |

**Three ways to generate a quiz**

1. **General topic:** questions on any topic you type.
2. **From study material:** questions based only on a chosen page range of a PDF.
3. **From a quiz paper:** extracts questions on your topic from an existing PDF.

## Architecture

```mermaid
flowchart TD
    U["Students and teachers<br/>(browser)"] --> F["Streamlit frontend<br/>(Render web service)"]
    F -->|"HTTPS REST, JSON and multipart<br/>JWT bearer token"| B["FastAPI backend<br/>(Render web service, Uvicorn)"]
    B -->|"SQLAlchemy ORM"| D[("PostgreSQL")]
    B -->|"rate-limit counters"| R[("Redis / Valkey")]
    B -->|"LangChain (ChatGroq)"| G["Groq API<br/>openai/gpt-oss-120b"]
```

- **The browser only talks to Streamlit.** Streamlit calls the backend from the server side using `requests`, so the backend needs no CORS setup.
- **The frontend keeps the JWT in Streamlit session state** and pings the backend on first load, because a sleeping server takes time to wake.
- **The backend does all the checks:** validation, authentication, roles and ownership.

## User flow

```mermaid
flowchart TD
    A["Sign up / Log in"] --> Role{Role}
    Role -->|Teacher| TP["Teacher profile"]
    Role -->|Student| SP["Student profile + batch"]

    TP --> MB["Manage batches"]
    MB --> CQ["Create quiz<br/>(3 modes)"]
    CQ --> PV["Generate preview"]
    PV --> SV["Save quiz to a batch"]
    SV --> LB["Leaderboard"]

    SP --> LQ["Live quizzes"]
    LQ --> AT["Attempt and submit"]
    AT --> MS["My scores"]

    SV -.->|"visible to that batch"| LQ
    AT -.->|"score"| LB
```

Nothing is stored when a preview is generated. The quiz is saved only after the teacher confirms it.

## How a quiz is generated

```mermaid
flowchart TD
    I["Teacher request"] --> C{"PDF mode?"}
    C -->|Yes| P["PyMuPDF extracts text<br/>first 10,000 characters"]
    C -->|No| L
    P --> L["LLM returns structured output<br/>(Pydantic schema)"]
    L --> V["Validate each question"]
    V --> DD["Remove near-duplicates (difflib)"]
    DD --> N{"Enough questions<br/>and rounds left?"}
    N -->|"Need more"| L
    N -->|Done| O["Preview shown to teacher"]
```

- **Up to 2 rounds** fill the gap when questions are rejected. Quiz-paper extraction uses 1 round, so it does not pad the list.
- **Each question must have** 4 distinct options and exactly one matching answer.
- **Rejected:** "All of the above" style options, near-identical options, and a correct answer that is much longer than the others.
- **Options are shuffled** after validation.
- **PDF limits:** 15 MB maximum. Scanned (image-only) PDFs are not supported.

## Database

Eight tables, managed through SQLAlchemy.

```mermaid
erDiagram
    USERS ||--o| STUDENTS : "has profile"
    USERS ||--o| TEACHERS : "has profile"
    BATCHES ||--o{ STUDENTS : enrolls
    TEACHERS ||--o{ TEACHER_BATCHES : assigned
    BATCHES ||--o{ TEACHER_BATCHES : has
    TEACHERS ||--o{ QUIZZES : creates
    BATCHES ||--o{ QUIZZES : receives
    QUIZZES ||--|{ QUESTIONS : contains
    STUDENTS ||--o{ ATTEMPTS : submits
    QUIZZES ||--o{ ATTEMPTS : "evaluated on"
```

| Table | Key columns |
|---|---|
| `users` | username (unique), hashed_password, role |
| `students` | user_id (unique), student_name, email, contact, batch_id |
| `teachers` | user_id (unique), teacher_name, email, contact, department |
| `batches` | batch_name (unique) |
| `teacher_batches` | teacher_id, batch_id (unique pair) |
| `quizzes` | title, teacher_id, batch_id |
| `questions` | quiz_id, question_text, options (JSON), correct_answer |
| `attempts` | student_id, quiz_id (unique pair), score |

## Security and rate limits

- Passwords are hashed with **bcrypt** (through passlib).
- Login returns a **JWT** that expires after 30 minutes.
- **Role checks** separate teacher and student endpoints.
- **Ownership checks:** teachers act only on their own batches and quizzes, and students see only their batch's quizzes.
- **Correct answers are never sent** to a student who is attempting a quiz.
- A database constraint allows **one attempt** per student per quiz.

Rate limits are handled by SlowAPI, with counters in Redis and an in-memory fallback if Redis is unreachable.

| Action | Limit | Counted per |
|---|---|---|
| Generate preview | 2/minute, 15/hour | teacher |
| Generate preview | 10/minute, 200/day | whole app |
| Save quiz | 3/minute, 30/hour | teacher |
| Submit quiz | 5/minute | student |
| Open a quiz | 10/minute | student |
| Leaderboard | 30/minute | teacher |
| Assign batch | 10/minute | teacher |
| Complete profile | 5/hour (teacher), 10/hour (student) | user |
| Read endpoints (shared) | 120/minute | user |
| Register | 60/minute, 300/hour | whole app |
| Login | 600/minute | whole app |
| All requests | 1000/minute | whole app |

## Project structure

```
Q-Gen/
├── backend/
│   ├── app/
│   │   ├── main.py              # API routes, auth, access checks
│   │   ├── dtos.py              # Request and response schemas
│   │   ├── rate_limiter.py      # SlowAPI limiters
│   │   ├── db/
│   │   │   ├── database.py      # Engine and session
│   │   │   └── models.py        # Tables
│   │   └── services/
│   │       ├── quiz_generator.py  # PDF text + LLM pipeline
│   │       └── mcq_validator.py   # Question checks
│   └── tests/
├── frontend/
│   └── frontend.py              # Streamlit UI
├── Docs/images/                 # Handwritten design notes
├── requirements.txt
└── requirements-dev.txt
```

## Run it locally

**You need:** Python (developed on 3.13) and a [Groq API key](https://console.groq.com/keys). PostgreSQL and Redis are optional for local use.

**1. Clone and install**

```bash
git clone https://github.com/mohimishra01/Q-Gen.git
cd Q-Gen
python -m venv env
```

Activate the environment with `env\Scripts\Activate.ps1` (Windows PowerShell) or `source env/bin/activate` (macOS/Linux), then:

```bash
pip install -r requirements.txt -r requirements-dev.txt
```

**2. Create a `.env` file in the project root**

```env
GROQ_API_KEY=your_groq_api_key
SECRET_KEY=a_long_random_string
ALGORITHM=HS256
DATABASE_URL=sqlite:///quizapp.db
REDIS_URL=memory://
API_URL=http://127.0.0.1:8000
```

Generate a secret key with `python -c "import secrets; print(secrets.token_hex(32))"`. For PostgreSQL or Redis, replace the two URLs. Tables are created automatically on startup.

**3. Start both apps** in two terminals, from the project root:

```bash
uvicorn app.main:app --app-dir backend --reload
```

```bash
streamlit run frontend/frontend.py
```

The UI opens at `http://localhost:8501`, and the API docs are at `http://127.0.0.1:8000/docs`.

**First use:** sign up as a teacher and add a batch. Then sign up as a student and pick that batch.

## Tests

```bash
cd backend
python -m pytest -v
```

The tests cover authentication, access control, scoring and the question validator. They use a temporary SQLite database and dummy keys, and do not call Groq.

## Deployment

The app runs on **Render** as two web services, with a Render Key Value (Valkey) instance for rate limiting and an external PostgreSQL database.

Both services use a blank Root Directory and the build command `pip install -r requirements.txt`.

| Service | Start command | Environment variables |
|---|---|---|
| Backend | `uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port $PORT` | `GROQ_API_KEY`, `SECRET_KEY`, `ALGORITHM`, `DATABASE_URL`, `REDIS_URL` |
| Frontend | `streamlit run frontend/frontend.py --server.port $PORT --server.address 0.0.0.0` | `API_URL` (backend URL, no trailing slash) |

## API reference

Full request and response schemas are at `/docs` on a running backend.

| Method | Endpoint | Access | Purpose |
|---|---|---|---|
| GET | `/` | Public | Health check |
| POST | `/register` | Public | Create an account |
| POST | `/login` | Public | Get a token |
| GET | `/teacher/check_profile` | Teacher | Is the profile complete? |
| POST | `/teacher/complete_profile` | Teacher | Save profile |
| GET | `/teacher/me` | Teacher | View profile |
| POST | `/teacher/assign-batch` | Teacher | Create or join a batch |
| GET | `/teacher/my-batches` | Teacher | List own batches |
| POST | `/generate_preview` | Teacher | Generate questions |
| POST | `/save_quiz` | Teacher | Save a reviewed quiz |
| GET | `/my-quizzes` | Teacher | List own quizzes |
| GET | `/quiz/{quiz_id}/leaderboard` | Teacher | Ranked scores |
| GET | `/student/check_profile` | Student | Is the profile complete? |
| POST | `/student/complete_profile` | Student | Save profile and batch |
| GET | `/student/me` | Student | View profile |
| GET | `/all-batches` | Student | List batches |
| GET | `/available-quizzes` | Student | Unattempted quizzes |
| GET | `/quiz/{quiz_id}` | Student | Questions without answers |
| POST | `/submit-quiz` | Student | Submit and score |
| GET | `/my-scores` | Student | Past scores |

## Scope and next steps

- **Text-based PDFs only.** OCR for scanned documents is a possible addition.
- **Up to 10,000 characters are read from the selected pages,** which keeps requests within Groq's token limits. Choosing a focused page range gives the best results.
- **Tables are created on startup.** Migrations (for example with Alembic) would be the next step for schema changes.
- **Sessions last 30 minutes.** Refresh tokens would allow longer sessions.

## Design notes

These are my handwritten notes from designing the project. They were drawn **before the Redis layer was added**, so the diagrams above are the current reference.

<details>
<summary><b>Architecture</b></summary>

![Handwritten architecture diagram](Docs/images/architecture-notes.jpg)

</details>

<details>
<summary><b>User flow</b></summary>

![Handwritten user flow diagram](Docs/images/user-flow-notes.jpg)

</details>

<details>
<summary><b>Entity relationship diagram</b></summary>

In the code, `teacher_batches` has its own `id` plus a unique `(teacher_id, batch_id)` pair.

![Handwritten ER diagram](Docs/images/erd-notes.jpg)

</details>
