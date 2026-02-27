# Job Match AI Platform

A comprehensive job matching platform that connects job seekers with employers. The system consists of a robust React frontend, an Express API backend, and a dedicated AI-powered Python microservice for resume parsing and candidate matching.

## Project Structure

This repository is divided into two main components:

- **`app/`**: Contains the React + TypeScript + Vite frontend and the Express.js backend.
- **`pipeline/`**: Contains the FastAPI Python microservice powered by spaCy NLP for resume analysis.

---

## 🚀 1. Main Application (`app/`)

The primary web application handling user interfaces, authentication (Employer/Job Seeker roles via Supabase), and core API integrations.

### Features
- **Frontend**: React, TypeScript, and Vite
- **Styling**: Tailwind CSS, Radix UI components
- **Backend API**: Express running on port `3001`
- **Authentication**: Role-based access using Supabase Auth

### Running Locally

```bash
cd app
# Install dependencies
npm install

# Run both frontend (Vite) and backend (Express) concurrently
npm run dev
```

Alternatively, run them in separate terminals:
```bash
npm run api:dev  # Starts Express server on :3001
npm run dev:web  # Starts Vite development server
```

For more detailed information, check the [App README](./app/README.md).

---

## 🧠 2. Resume Matching Pipeline (`pipeline/`)

A standalone Python FastAPI microservice that parses PDF resumes using spaCy NLP and scores candidates against job listings using a 3-factor matching algorithm (Skill, Role, and Experience).

### Features
- **Framework**: FastAPI (runs on port `8000`)
- **NLP Processing**: spaCy string matching and PyMuPDF for text extraction
- **Scoring System**: Factors in skills (50%), role title (30%), and experience (20%)
- **Integration**: Works directly with Supabase PostgreSQL to fetch job descriptions

### Running Locally

```bash
cd pipeline

# Create and activate virtual environment
python -m venv myenv
# Windows: .\myenv\Scripts\Activate.ps1
# Mac/Linux: source myenv/bin/activate

# Install dependencies
pip install -r requirements.txt
python -m spacy download en_core_web_sm

# Configure environment variables
# cp .env.example .env (and add your Supabase credentials)

# Start the server
uvicorn main:app --reload --port 8000
```

For detailed API endpoint documentation and matching logic, check the [Pipeline README](./pipeline/README.md).

---

## 🛠️ Tech Stack Overview

- **Frontend**: React, TypeScript, Vite, Tailwind CSS, Radix UI
- **Backend Integration**: Express.js
- **AI Microservice**: Python, FastAPI, spaCy, PyMuPDF
- **Database & Auth**: Supabase (PostgreSQL)
