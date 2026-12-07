# Open Book Exam — Objective Assessment Platform

A production-ready full-stack objective examination platform built with **Python 3.11+ (stdlib HTTP + SQLite WAL)** and a **dark/light responsive SPA frontend**.

## Features
- **Homepage & Examination Directory**: Clean platform overview, live metrics, and filterable exam catalog (Subject, Scope, Level, Search).
- **Real Google Sign-In + 3-Role Authentication**:
  1. **Gmail Users**: Real Google Identity Services OAuth 2.0 (`GOOGLE_CLIENT_ID`) with server-side ID token verification, plus secure Gmail + Password signup/login.
  2. **Institutional Students (No Gmail)**: Only students pre-inserted by the Admin can activate their account using their `Student ID` and password.
  3. **Restricted Admin Access**: Admin registration requires the secret `ADMIN_SETUP_KEY` configured in `.env`.
- **Adaptive Exam Engine**:
  - Randomized question order per section and randomized option order per attempt.
  - Supports **Single Choice**, **Multi Choice (with 1/4th partial credit & negative marking)**, **Numerical (with tolerance)**, **One-Word**, and **True/False** (one type enforced per section).
  - Supports **Per-Section Restricted Timers**, **Overall Exam Timers**, or **Unrestricted Timers**, with in-window confirmation dialogs.
- **Post-Exam Analytics & Consistent Recalculation**:
  - Score, accuracy, positive/partial/negative breakdown, detailed solutions, rank & percentile, time utilization, and peer comparison.
  - Automatic recalculation of submitted results whenever an Admin adds, edits, or removes questions or sections.
- **Admin Console**:
  - Full Exam, Section, and Question editing (prompt, options, answers, marks, negative marks, solutions) and `Draft`/`Live`/`Over` publishing.
  - Bulk Import Studio with validation preview for **JSON**, **CSV**, and **Structured TXT** ([QUESTION_FORMATS.md](QUESTION_FORMATS.md)), including bilingual (English + Hindi) fields.
  - Managed **Subject & Allowed Category List** for targeted Live tests vs unlimited Practice mode.
  - **Live Test Monitor**, **Proctoring Monitor** (fullscreen freeze/resume/finish), **Section & Question Option Response Matrix** with proportional green/red bars, and concise student response logs.
  - Student & User Registry with key-based activation, categorization, **Block/Unblock**, and **Remove** controls.
  - Deployment-ready via [Dockerfile](Dockerfile), [render.yaml](render.yaml), [Procfile](Procfile), and [DEPLOYMENT.md](DEPLOYMENT.md).

## Quick Start
1. Ensure `.env` is configured (see `.env.example` and [DEPLOYMENT.md](DEPLOYMENT.md)).
2. Start the server:
   ```powershell
   python server.py
   ```
3. Open `http://127.0.0.1:8080` (Admin credentials are stored in `ADMIN_CREDENTIALS.txt`).

## Running Automated Tests
```powershell
python -m unittest discover -s tests -v
```
