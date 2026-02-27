"""
main.py — FastAPI microservice for resume parsing and job matching.

This service runs on port 8000, independently of the Express backend
on port 3001. It exposes four endpoints:

  POST /upload-resume   Accept a PDF, extract skills/role/experience, match jobs.
  POST /match-jobs      Accept a pre-parsed resume profile + jobs list, match jobs.
  GET  /jobs            Return local jobs_data.json for standalone testing.
  GET  /health          Service health check.

spaCy model and local jobs are loaded ONCE at startup via the FastAPI
lifespan event and stored in module-level variables.

This file is completely self-contained and has no dependency on any
other existing project file in the repository.
"""

from __future__ import annotations

import logging
import os
import re
import sys
import tempfile
import time
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import urlparse

import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from supabase import Client, create_client

import cleaner
import extractor
import matcher
import nlp_pipeline
import semantic_ranker

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger(__name__)

_PIPELINE_PORT = int(os.getenv("PIPELINE_PORT", "8000"))
_TMP_UPLOAD_PATH = os.path.join(tempfile.gettempdir(), "resume_pipeline_upload.pdf")
_SUPABASE_URL = os.getenv("SUPABASE_URL")
_SUPABASE_SERVICE_ROLE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY")
_SUPABASE_SERVICE_KEY = os.getenv("SUPABASE_SERVICE_KEY")
_SUPABASE_SECRET_KEY = os.getenv("SUPABASE_SECRET_KEY")
_SUPABASE_KEY = os.getenv("SUPABASE_KEY")
_SUPABASE_JOBS_TABLE = os.getenv("SUPABASE_JOBS_TABLE", "jobs")
_MIN_MATCHED_SKILLS = 2
_ENABLE_SEMANTIC_RERANK = os.getenv("ENABLE_SEMANTIC_RERANK", "false")
_SEMANTIC_MODEL_NAME = os.getenv(
    "SEMANTIC_MODEL_NAME",
    "sentence-transformers/all-MiniLM-L6-v2",
)
_SEMANTIC_WEIGHT = float(os.getenv("SEMANTIC_WEIGHT", "0.35"))

# ---------------------------------------------------------------------------
# Module-level state (populated during startup lifespan)
# ---------------------------------------------------------------------------

_nlp = None          # spacy.language.Language
_phrase_matcher = None  # spacy.matcher.PhraseMatcher
_local_jobs: list[dict] = []
_jobs_source = "supabase"
_supabase_key_name = "SUPABASE_KEY"
_semantic_model = None


def _is_truthy(value: str | None) -> bool:
    if value is None:
        return False
    return value.strip().lower() in {"1", "true", "yes", "on"}


_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE_RE = re.compile(r"(?:\+?\d{1,3}[\s-]?)?(?:\d[\s-]?){10,13}")
_YEAR_RE = re.compile(r"\b(19\d{2}|20\d{2}|21\d{2})\b")

_EDUCATION_KEYWORDS = [
    "b.tech",
    "b.e",
    "bachelor",
    "bsc",
    "m.tech",
    "m.e",
    "master",
    "msc",
    "mba",
    "phd",
    "doctorate",
    "diploma",
]


def _extract_resume_profile_fields(raw_text: str) -> dict[str, str]:
    lines = [line.strip() for line in raw_text.splitlines() if line.strip()]

    candidate_name = ""
    for line in lines[:8]:
        if any(char.isdigit() for char in line):
            continue
        words = [w for w in line.split() if w]
        if 2 <= len(words) <= 4 and all(word.replace('.', '').isalpha() for word in words):
            candidate_name = line
            break

    email_match = _EMAIL_RE.search(raw_text)
    email = email_match.group(0) if email_match else ""

    phone_match = _PHONE_RE.search(raw_text)
    phone = ""
    if phone_match:
        phone_digits = re.sub(r"\D", "", phone_match.group(0))
        if 10 <= len(phone_digits) <= 13:
            phone = phone_digits

    lower_text = raw_text.lower()
    education = ""
    for keyword in _EDUCATION_KEYWORDS:
        if keyword in lower_text:
            education = keyword
            break

    passed_out_year = ""
    years = [int(match.group(0)) for match in _YEAR_RE.finditer(raw_text)]
    if years:
        valid_years = [year for year in years if 1990 <= year <= 2100]
        if valid_years:
            passed_out_year = str(max(valid_years))

    return {
        "name": candidate_name,
        "email": email,
        "phone": phone,
        "education": education,
        "passedOutYear": passed_out_year,
    }


def _resolve_supabase_key() -> tuple[str | None, str]:
    if _SUPABASE_SERVICE_ROLE_KEY:
        return _SUPABASE_SERVICE_ROLE_KEY, "SUPABASE_SERVICE_ROLE_KEY"
    if _SUPABASE_SERVICE_KEY:
        return _SUPABASE_SERVICE_KEY, "SUPABASE_SERVICE_KEY"
    if _SUPABASE_SECRET_KEY:
        return _SUPABASE_SECRET_KEY, "SUPABASE_SECRET_KEY"
    if _SUPABASE_KEY:
        return _SUPABASE_KEY, "SUPABASE_KEY"
    return None, "SUPABASE_KEY"


def _build_supabase_client() -> Client:
    global _supabase_key_name  # noqa: PLW0603

    effective_key, _supabase_key_name = _resolve_supabase_key()

    if not _SUPABASE_URL or not effective_key:
        raise RuntimeError(
            "SUPABASE_URL and one of SUPABASE_SERVICE_ROLE_KEY/SUPABASE_KEY "
            "must be set to load jobs."
        )

    supabase_url = _SUPABASE_URL.strip().strip('"').strip("'")
    supabase_key = effective_key.strip().strip('"').strip("'")

    if "your-project-ref" in supabase_url or "your-supabase" in supabase_key:
        raise RuntimeError(
            "SUPABASE_URL/SUPABASE_KEY still contain placeholder values. "
            "Use real values from Supabase Dashboard -> Project Settings -> API."
        )

    parsed = urlparse(supabase_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise RuntimeError(
            "SUPABASE_URL must be a valid URL like "
            "https://<project-ref>.supabase.co"
        )

    return create_client(supabase_url, supabase_key)


def _load_jobs_from_supabase(client: Client) -> list[dict[str, Any]]:
    response = (
        client.table(_SUPABASE_JOBS_TABLE)
        .select(
            "id,company,job_title,job_function,vacancies,qualification,experience"
        )
        .execute()
    )
    jobs = response.data or []

    if not jobs:
        logger.warning(
            "Supabase returned 0 jobs from table '%s'. "
            "Check that the table has rows and your key (%s) has SELECT access (RLS policy).",
            _SUPABASE_JOBS_TABLE,
            _supabase_key_name,
        )

    return jobs


def get_nlp_state():
    """
    Return the cached (nlp, matcher) tuple.

    This function is imported by nlp_pipeline.process_resume() to avoid
    passing nlp/matcher as arguments through every call chain.

    Returns:
        Tuple of (nlp, PhraseMatcher).

    Raises:
        RuntimeError: If the pipeline has not been initialised yet.
    """
    if _nlp is None or _phrase_matcher is None:
        raise RuntimeError(
            "NLP model has not been loaded. "
            "Ensure the FastAPI lifespan has completed startup."
        )
    return _nlp, _phrase_matcher


# Make get_nlp_state importable as pipeline_state.get_nlp_state
# nlp_pipeline imports it with: from pipeline_state import get_nlp_state
# We satisfy this by inserting the current module into sys.modules.
sys.modules["pipeline_state"] = sys.modules[__name__]  # type: ignore[assignment]

# ---------------------------------------------------------------------------
# Lifespan
# ---------------------------------------------------------------------------


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    FastAPI lifespan context manager.

    Runs startup logic before the first request is served and teardown
    logic (if any) after the server shuts down.

    Startup:
      1. Load spaCy ``en_core_web_sm`` model.
      2. Build ``PhraseMatcher`` from ``skills_list.txt``.
    3. Load jobs from the configured Supabase table into ``_local_jobs``.

    Args:
        app: The FastAPI application instance.
    """
    global _nlp, _phrase_matcher, _local_jobs, _jobs_source, _semantic_model  # noqa: PLW0603

    logger.info("=== Pipeline startup ===")

    # Step 1 & 2 — NLP model + PhraseMatcher
    _nlp, _phrase_matcher = nlp_pipeline.load_nlp_model()
    logger.info("spaCy model and PhraseMatcher loaded successfully.")

    if _is_truthy(_ENABLE_SEMANTIC_RERANK):
        try:
            _semantic_model = semantic_ranker.load_semantic_model(_SEMANTIC_MODEL_NAME)
            logger.info("Semantic reranker loaded: %s", _SEMANTIC_MODEL_NAME)
        except Exception as exc:
            _semantic_model = None
            logger.warning(
                "Semantic reranker disabled (model load failed): %s",
                exc,
            )

    # Step 3 — jobs from Supabase (required)
    try:
        supabase_client = _build_supabase_client()
        _local_jobs = _load_jobs_from_supabase(supabase_client)
        _jobs_source = "supabase"
        logger.info(
            "Loaded %d jobs from Supabase table '%s'",
            len(_local_jobs),
            _SUPABASE_JOBS_TABLE,
        )
    except Exception as exc:
        logger.exception("Pipeline startup failed while loading Supabase jobs: %s", exc)
        raise RuntimeError("Unable to load jobs from Supabase during startup") from exc

    yield  # server runs here

    logger.info("=== Pipeline shutdown ===")


# ---------------------------------------------------------------------------
# Application
# ---------------------------------------------------------------------------

app = FastAPI(
    title="KLUH Resume Matching Pipeline",
    description=(
        "Standalone resume parsing and job-matching microservice. "
        "Extracts skills, role, and experience from a PDF resume and "
        "scores the candidate against every job using a 3-factor formula."
    ),
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------------------
# Pydantic models
# ---------------------------------------------------------------------------


class ResumeProfile(BaseModel):
    """Represents the parsed resume fields as returned by nlp_pipeline."""

    extracted_skills: list[str]
    parsed_role: str | None = None
    experience_years: int | None = None


class MatchJobsRequest(BaseModel):
    """
    Request body for POST /match-jobs.

    The caller (e.g. Express backend) provides:
      - A pre-parsed resume profile (as returned by /upload-resume or by
        fetching ``resumes.*`` columns from Supabase).
      - A list of job dicts fetched directly from the ``jobs`` Supabase table.
    """

    resume_profile: ResumeProfile
    jobs: list[dict[str, Any]]


# ---------------------------------------------------------------------------
# Helper — build standardised response
# ---------------------------------------------------------------------------


def _ok(message: str, data: dict) -> dict:
    return {"success": True, "message": message, "data": data}


def _err(message: str, status: int) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"success": False, "message": message},
    )


def _safe_supabase_host() -> str | None:
    if not _SUPABASE_URL:
        return None
    parsed = urlparse(_SUPABASE_URL.strip().strip('"').strip("'"))
    return parsed.netloc or None


def _resume_text_from_profile(resume_profile: dict[str, Any]) -> str:
    skills = resume_profile.get("extracted_skills", []) or []
    parsed_role = resume_profile.get("parsed_role") or ""
    experience_years = resume_profile.get("experience_years")

    skills_text = ", ".join(str(skill) for skill in skills)
    experience_text = (
        f"{experience_years} years" if experience_years is not None else "unknown"
    )

    return (
        f"Role: {parsed_role}. "
        f"Skills: {skills_text}. "
        f"Experience: {experience_text}."
    )


def _maybe_semantic_rerank(
    resume_text: str,
    job_matches: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    if _semantic_model is None or len(job_matches) < 2:
        return job_matches

    try:
        return semantic_ranker.rerank_job_matches(
            _semantic_model,
            resume_text,
            job_matches,
            semantic_weight=max(0.0, min(1.0, _SEMANTIC_WEIGHT)),
        )
    except Exception as exc:
        logger.warning("Semantic rerank failed; keeping rule-based ranking: %s", exc)
        return job_matches


def _filter_skill_matched_jobs(
    job_matches: list[dict[str, Any]],
    extracted_skills: list[str],
) -> list[dict[str, Any]]:
    """Keep jobs with skill overlap, with adaptive threshold fallback."""
    _ = extracted_skills

    def _has_skill_overlap(match: dict[str, Any], min_matches: int) -> bool:
        matched_skills = match.get("matched_skills")
        if isinstance(matched_skills, list) and len(matched_skills) >= min_matches:
            return True

        skill_score = match.get("skill_score")
        if (
            isinstance(skill_score, (int, float))
            and skill_score > 0
            and isinstance(matched_skills, list)
        ):
            return len(matched_skills) >= min_matches

        if min_matches <= 1 and isinstance(skill_score, (int, float)) and skill_score > 0:
            return True

        return False

    filtered = [match for match in job_matches if _has_skill_overlap(match, _MIN_MATCHED_SKILLS)]

    if not filtered and _MIN_MATCHED_SKILLS > 1:
        logger.info(
            "No jobs met %d matched skills; relaxing filter to at least 1 matched skill.",
            _MIN_MATCHED_SKILLS,
        )
        filtered = [match for match in job_matches if _has_skill_overlap(match, 1)]

    if not filtered:
        logger.info(
            "No skill-overlap jobs found. Falling back to top role-relevant jobs."
        )
        role_relevant = [
            match for match in job_matches
            if isinstance(match.get("role_score"), (int, float)) and match["role_score"] > 0
        ]
        filtered = (role_relevant or job_matches)[:5]

    for index, match in enumerate(filtered, start=1):
        match["rank"] = index

    return filtered


def _current_key_type() -> str:
    effective_key, key_name = _resolve_supabase_key()
    if not effective_key:
        return "missing"

    if key_name in {
        "SUPABASE_SERVICE_ROLE_KEY",
        "SUPABASE_SERVICE_KEY",
        "SUPABASE_SECRET_KEY",
    }:
        return "service_role"

    if key_name == "SUPABASE_KEY":
        if effective_key.startswith("sb_publishable_"):
            return "publishable"
        return "anon_or_other"

    return "unknown"


@app.get(
    "/debug/supabase-status",
    summary="Debug Supabase jobs visibility (safe, no secrets)",
)
async def debug_supabase_status() -> JSONResponse:
    """
    Return safe Supabase diagnostics without exposing credentials.

    Reports:
      - configured host and table
      - key type being used
      - whether query succeeds
      - visible row count and hints when count is zero
    """
    hints: list[str] = []
    key_type = _current_key_type()
    host = _safe_supabase_host()

    if key_type == "publishable":
        hints.append(
            "Using publishable key. If RLS is enabled, add SELECT policy on jobs "
            "or use SUPABASE_SERVICE_ROLE_KEY for backend jobs loading."
        )

    try:
        client = _build_supabase_client()
    except Exception as exc:
        hints.append(
            "Check SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY/SUPABASE_KEY in .env."
        )
        return _err(
            f"Supabase client configuration invalid: {exc}",
            500,
        )

    try:
        query = client.table(_SUPABASE_JOBS_TABLE).select("id").limit(1)
        response = query.execute()
        visible_rows = len(response.data or [])
        total_count = response.count if hasattr(response, "count") else None

        if total_count == 0:
            hints.append(
                "Table is reachable but no rows are visible. Either table is empty "
                "or RLS blocks reads for this key."
            )

        return JSONResponse(
            content=_ok(
                "Supabase diagnostics collected",
                {
                    "supabase_host": host,
                    "jobs_table": _SUPABASE_JOBS_TABLE,
                    "key_type": key_type,
                    "query_ok": True,
                    "visible_rows_sampled": visible_rows,
                    "total_count": total_count,
                    "hints": hints,
                },
            )
        )
    except Exception as exc:
        hints.append(
            "If table exists, verify schema/table name and key permissions (RLS policy)."
        )
        return _err(
            f"Supabase query failed: {exc}",
            500,
        )


# ---------------------------------------------------------------------------
# POST /upload-resume
# ---------------------------------------------------------------------------


@app.post("/upload-resume", summary="Upload a PDF resume and match against jobs")
async def upload_resume(file: UploadFile = File(...)) -> JSONResponse:
    """
    Accept a PDF resume, extract profile fields, match against Supabase jobs.

    Processing steps:

    1. Validate that the uploaded file is a PDF (``content_type`` check).
    2. Save the file to ``/tmp/resume_pipeline_upload.pdf``.
    3. Extract raw text using :func:`extractor.extract_text_from_pdf`.
    4. Clean and normalise the text using :func:`cleaner.clean_text`.
    5. Run NLP extraction via :func:`nlp_pipeline.process_resume` to
       obtain ``extracted_skills``, ``parsed_role``, and
       ``experience_years``.
    6. Match the parsed profile against the startup-loaded Supabase jobs using
       :func:`matcher.match_resume_to_jobs`.
    7. Delete the temporary file in a ``finally`` block.

    The ``job_matches`` array in the response maps directly to the
    ``recommendations`` table: for each item the caller should insert
    ``(user_id, job_id, final_score)`` into ``recommendations``.

    Args:
        file: Uploaded file from multipart/form-data field ``"file"``.

    Returns:
        JSON response with ``resume_profile`` and ``job_matches``.

    Raises:
        HTTPException 400: If the file is not a PDF, cannot be read,
                           or yields no extractable text.
        HTTPException 500: If an unexpected internal error occurs.
    """
    # Validate content type.
    if file.content_type != "application/pdf":
        return _err(
            "Only PDF files are accepted",
            400,
        )

    start_ms = time.monotonic()
    tmp_path = _TMP_UPLOAD_PATH

    try:
        # Save upload to disk.
        file_bytes = await file.read()
        with open(tmp_path, "wb") as fh:
            fh.write(file_bytes)
        logger.info(
            "Saved upload '%s' (%d bytes) to %s",
            file.filename,
            len(file_bytes),
            tmp_path,
        )

        # Extract text.
        try:
            raw_text = extractor.extract_text_from_pdf(tmp_path)
        except (FileNotFoundError, ValueError) as exc:
            logger.warning("Extraction failed: %s", exc)
            return _err(str(exc), 400)

        # Clean text.
        try:
            cleaned = cleaner.clean_text(raw_text)
        except ValueError as exc:
            logger.warning("Cleaning failed: %s", exc)
            return _err(str(exc), 400)

        # NLP extraction.
        resume_data = nlp_pipeline.process_resume(cleaned)
        extracted_fields = _extract_resume_profile_fields(raw_text)

        # Job matching.
        all_job_matches = matcher.match_resume_to_jobs(resume_data, _local_jobs)
        job_matches = _filter_skill_matched_jobs(
            all_job_matches,
            resume_data.get("extracted_skills", []),
        )
        job_matches = _maybe_semantic_rerank(cleaned, job_matches)

        elapsed_ms = round((time.monotonic() - start_ms) * 1000)

        return JSONResponse(
            content=_ok(
                "Resume processed successfully",
                {
                    "resume_profile": {
                        "extracted_skills": resume_data["extracted_skills"],
                        "parsed_role": resume_data["parsed_role"],
                        "experience_years": resume_data["experience_years"],
                        "total_skills_found": len(
                            resume_data["extracted_skills"]
                        ),
                    },
                    "extracted_profile": extracted_fields,
                    "job_matches": job_matches,
                    "total_jobs_analysed": len(_local_jobs),
                    "total_jobs_matched": len(job_matches),
                    "processing_time_ms": elapsed_ms,
                },
            )
        )

    except Exception as exc:
        logger.exception("Unexpected error in /upload-resume: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    finally:
        # Always delete the temporary file, even if an exception occurred.
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
                logger.debug("Deleted temporary file: %s", tmp_path)
            except OSError as rm_err:
                logger.warning(
                    "Could not delete temporary file %s: %s", tmp_path, rm_err
                )


# ---------------------------------------------------------------------------
# POST /match-jobs
# ---------------------------------------------------------------------------


@app.post(
    "/match-jobs",
    summary="Match a pre-parsed resume profile against caller-supplied jobs",
)
async def match_jobs(request: MatchJobsRequest) -> JSONResponse:
    """
    Accept a pre-parsed resume profile and a list of jobs; return ranked matches.

    This endpoint is designed for integration with the Express backend.
    The caller fetches jobs from Supabase (``SELECT * FROM jobs``) and
    the resume profile from the ``resumes`` table, then posts both here.
    No PDF upload or NLP extraction is performed.

    The caller should save results to ``recommendations``:

    .. code-block:: sql

        INSERT INTO recommendations (user_id, job_id, match_score)
        VALUES (:user_id, :job_id, :final_score);

    Args:
        request: JSON body containing ``resume_profile`` and ``jobs``.

    Returns:
        JSON response with ``job_matches`` sorted by ``final_score``.

    Raises:
        HTTPException 400: If the request body is malformed.
        HTTPException 500: If an unexpected internal error occurs.
    """
    start_ms = time.monotonic()

    try:
        # Convert Pydantic model to plain dict for matcher.
        resume_dict = {
            "extracted_skills": request.resume_profile.extracted_skills,
            "parsed_role": request.resume_profile.parsed_role,
            "experience_years": request.resume_profile.experience_years,
        }

        all_job_matches = matcher.match_resume_to_jobs(resume_dict, request.jobs)
        job_matches = _filter_skill_matched_jobs(
            all_job_matches,
            resume_dict.get("extracted_skills", []),
        )
        job_matches = _maybe_semantic_rerank(
            _resume_text_from_profile(resume_dict),
            job_matches,
        )
        elapsed_ms = round((time.monotonic() - start_ms) * 1000)

        return JSONResponse(
            content=_ok(
                "Matching completed successfully",
                {
                    "job_matches": job_matches,
                    "total_jobs_analysed": len(request.jobs),
                    "total_jobs_matched": len(job_matches),
                    "processing_time_ms": elapsed_ms,
                },
            )
        )

    except Exception as exc:
        logger.exception("Unexpected error in /match-jobs: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# GET /jobs
# ---------------------------------------------------------------------------


@app.get("/jobs", summary="Return jobs loaded from Supabase")
async def get_jobs() -> JSONResponse:
    """
    Return jobs from Supabase.

    This endpoint refreshes jobs from Supabase on every call so newly
    inserted rows are visible without restarting the service.

    Returns:
        JSON response with the list of jobs and the total count.
    """
    global _local_jobs  # noqa: PLW0603

    warning: str | None = None
    try:
        client = _build_supabase_client()
        _local_jobs = _load_jobs_from_supabase(client)
    except Exception as exc:
        return _err(f"Failed to fetch jobs from Supabase: {exc}", 500)

    if len(_local_jobs) == 0:
        warning = (
            "0 rows visible from Supabase. If you are using a publishable key, "
            "check RLS SELECT policy on jobs or set SUPABASE_SERVICE_ROLE_KEY."
        )

    return JSONResponse(
        content=_ok(
            "Jobs loaded successfully",
            {
                "jobs": _local_jobs,
                "total": len(_local_jobs),
                "source": _jobs_source,
                "warning": warning,
            },
        )
    )


# ---------------------------------------------------------------------------
# GET /health
# ---------------------------------------------------------------------------


@app.get("/health", summary="Service health check")
async def health() -> JSONResponse:
    """
    Return the health status of the pipeline service.

    Includes the name of the loaded spaCy model, the number of jobs
    in memory, and a summary of the three matching factors and their weights.

    Returns:
        JSON response with status ``"healthy"`` and metadata.
    """
    return JSONResponse(
        content=_ok(
            "Pipeline is running",
            {
                "status": "healthy",
                "spacy_model": "en_core_web_sm",
                "jobs_loaded": len(_local_jobs),
                "jobs_source": _jobs_source,
                "matching_factors": {
                    "skill_match": (
                        "50% weight — resumes.extracted_skills vs jobs.job_function"
                    ),
                    "role_match": (
                        "30% weight — resumes.parsed_role vs jobs.job_title"
                    ),
                    "experience_match": (
                        "20% weight — resumes.experience_years vs jobs.experience"
                    ),
                },
            },
        )
    )


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=_PIPELINE_PORT,
        reload=False,
        log_level="info",
    )
