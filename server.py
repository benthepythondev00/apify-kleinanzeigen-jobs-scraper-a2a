#!/usr/bin/env python3
"""A2A v1.0 Agent Card and JSON-RPC server for the Kleinanzeigen Jobs Scraper Apify Actor.

Serves the Agent-to-Agent discovery files and a working JSON-RPC 2.0 binding that
executes the public Apify Actor benthepythondev/kleinanzeigen-jobs-scraper and
returns normalized Kleinanzeigen.de job ads or deterministic search summaries as
A2A task artifacts.

Routes:
    GET  /.well-known/agent-card.json   A2A v1.0 AgentCard
    GET  /.well-known/agents.json       agents.json catalog (array of agents)
    POST /a2a                           A2A JSON-RPC 2.0 binding
    GET  /health                        health check
    GET  /                              endpoint index

Environment:
    APIFY_TOKEN          Apify API token used to run the Actor (required for searches)
    A2A_PUBLIC_URL       public origin for advertised URLs, e.g. https://agent.example.com
    APIFY_BASE_URL       override the Apify API base (default https://api.apify.com)
    A2A_ACTOR_ID         override the Actor id (default benthepythondev~kleinanzeigen-jobs-scraper)
    A2A_BEARER_TOKEN     when set, POST /a2a requires Authorization: Bearer <token>
    A2A_RUN_TIMEOUT      seconds to wait for an Actor run (default 240)
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import hmac
import json
import os
import pathlib
import re
import sys
import threading
import time
import uuid
from collections import Counter
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlparse
from urllib.request import Request, urlopen

ROOT = pathlib.Path(__file__).resolve().parent
CARD_PATH = ROOT / "agent-card.json"
AGENTS_PATH = ROOT / "agents.json"

PRODUCT_URL = "https://apify.com/benthepythondev/kleinanzeigen-jobs-scraper"
SOURCE_URL = "https://www.kleinanzeigen.de/s-jobs/c102"
DEFAULT_ACTOR = "benthepythondev~kleinanzeigen-jobs-scraper"
DEFAULT_APIFY_BASE = "https://api.apify.com"
A2A_VERSION = "1.0"
MAX_BODY_BYTES = 1_000_000
MAX_TASKS = 500
MAX_DATASET_ITEMS = 10_000
MAX_KEYWORD_LENGTH = 200
MAX_LOCATION_LENGTH = 120
MAX_EMPLOYMENT_TYPE_LENGTH = 80
MAX_START_URLS = 20
MAX_START_URL_LENGTH = 500
MAX_RADIUS_KM = 200
MAX_RESULTS = 5000
DEFAULT_MAX_RESULTS = 10
DEFAULT_LOCATION = "berlin"
DEFAULT_RADIUS_KM = 0
DEFAULT_FETCH_DETAILS = True

SKILL_SEARCH = "kleinanzeigen.search_jobs"
SKILL_SUMMARY = "kleinanzeigen.job_summary"
SKILL_IDS = (SKILL_SEARCH, SKILL_SUMMARY)

ALLOWED_INPUT_KEYS = (
    "keyword",
    "locationCode",
    "radiusKm",
    "startUrls",
    "employmentType",
    "fetchDetails",
    "maxResults",
)

START_URL_HOSTS = ("kleinanzeigen.de", "www.kleinanzeigen.de")

TERMINAL_STATES = {
    "TASK_STATE_COMPLETED",
    "TASK_STATE_FAILED",
    "TASK_STATE_CANCELED",
    "TASK_STATE_REJECTED",
}
TASK_STATES = {
    "TASK_STATE_SUBMITTED",
    "TASK_STATE_WORKING",
    "TASK_STATE_COMPLETED",
    "TASK_STATE_FAILED",
    "TASK_STATE_CANCELED",
    "TASK_STATE_REJECTED",
    "TASK_STATE_INPUT_REQUIRED",
    "TASK_STATE_AUTH_REQUIRED",
}


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class A2AError(Exception):
    def __init__(self, code: int, message: str, reason: str = "", metadata: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.reason = reason
        self.metadata = metadata or {}


class InvalidParams(A2AError):
    def __init__(self, message: str, metadata: dict | None = None):
        super().__init__(-32602, message, "INVALID_PARAMS", metadata)


class ConfigError(Exception):
    pass


class ApifyRunError(Exception):
    pass


class TaskCanceled(Exception):
    def __init__(self, run_id: str = ""):
        super().__init__("task canceled")
        self.run_id = run_id


def _rpc_error(rpc_id, code: int, message: str, reason: str = "", metadata: dict | None = None) -> dict:
    err: dict = {"code": code, "message": message}
    if reason:
        err["data"] = [
            {
                "@type": "type.googleapis.com/google.rpc.ErrorInfo",
                "reason": reason,
                "domain": "a2a-protocol.org",
                "metadata": metadata or {},
            }
        ]
    return {"jsonrpc": "2.0", "id": rpc_id, "error": err}


def _agent_message(text: str, task_id: str, context_id: str) -> dict:
    return {
        "messageId": uuid.uuid4().hex,
        "role": "ROLE_AGENT",
        "taskId": task_id,
        "contextId": context_id,
        "parts": [{"text": text, "mediaType": "text/plain"}],
    }


# ---- Input parsing ------------------------------------------------------------------------------------------------


def _maybe_json(text: str):
    text = (text or "").strip()
    if not text or text[0] not in "[{":
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


_EMPLOYMENT_RE = re.compile(r"\b(vollzeit|teilzeit|minijobs?|geringfügig\w*)\b", flags=re.I)
_EMPLOYMENT_CANON = {
    "vollzeit": "Vollzeit",
    "teilzeit": "Teilzeit",
    "minijob": "Minijob",
    "minijobs": "Minijob",
    "geringfügig": "Minijob",
    "geringfügige": "Minijob",
    "geringfügiger": "Minijob",
    "geringfügig": "Minijob",
}


def _employment_from_word(word: str) -> str:
    low = (word or "").strip().lower()
    if low.startswith("geringf"):
        return "Minijob"
    return _EMPLOYMENT_CANON.get(low, word.strip())


def _split_employment(value: str) -> tuple[str, str | None]:
    """Remove a German employment-type word from a keyword candidate and return (rest, employmentType)."""
    match = _EMPLOYMENT_RE.search(value or "")
    if not match:
        return value, None
    rest = (value[: match.start()] + " " + value[match.end() :]).strip()
    rest = re.sub(r"\s+", " ", rest)
    return rest, _employment_from_word(match.group(1))


def _clean_keyword(value: str) -> str:
    text = (value or "").strip().strip("\"'`").strip()
    text = " ".join(text.split())
    text = re.sub(r"^(?:the\s+)?", "", text, flags=re.I)
    text = re.sub(r"^(?:jobs?|roles?|vacancies|openings?|stellenangebote)\s+(?:for|in)\s+", "", text, flags=re.I).strip()
    text = re.sub(
        r"\s+(?:jobs?|vacanc(?:y|ies)|openings?|positions?|roles?|results?|rows?|listings?|anzeigen|stellen|stellenangebote)\s*$",
        "",
        text,
        flags=re.I,
    ).strip()
    return text[:MAX_KEYWORD_LENGTH].strip()


def _clean_location(value: str) -> str:
    text = (value or "").strip().strip("\"'`").strip()
    text = " ".join(text.split())
    text = text.strip(" .,;:!?")
    return text[:MAX_LOCATION_LENGTH].strip()


def _usable_keyword(candidate: str) -> bool:
    low = candidate.lower()
    return bool(candidate) and low not in {
        "kleinanzeigen",
        "kleinanzeigen.de",
        "kleinanzeigen jobs",
        "kleinanzeigen.de jobs",
        "jobs",
        "job",
        "stellenangebote",
        "stellenanzeigen",
    }


_STOP = (
    r"(?=\s*(?:"
    r"[,;\n]"
    r"|\b(?:max(?:imum)?\s*(?:results?|jobs?|rows?|listings?)|limit|top\s+\d+)\b"
    r"|\b(?:locationCode|location|city|region|plz|keyword|query|search\s+term|role|employmentType|employment\s+type|radiusKm|radius)\s*[:=]"
    r"|\b(?:within|in)\s+\d{1,3}\s*(?:km|kilometers?)\b"
    r"|\b\d{1,3}\s*(?:km|kilometers?)\b"
    r"|\bin\b"
    r"|\b(?:fetchDetails|fetch\s+details|with\s+details|without\s+details|no\s+details|detail\s+pages?)\b"
    r")|$)"
)


def _parse_bool_flag(raw: str):
    if re.search(r"\bfetchDetails\s*[:=]?\s*(?:true|yes|on|1)\b", raw, flags=re.I):
        return True
    if re.search(r"\bfetchDetails\s*[:=]?\s*(?:false|no|off|0)\b", raw, flags=re.I):
        return False
    if re.search(r"\b(?:without|no|skip)\s+(?:the\s+)?(?:job\s+)?(?:detail\s+pages?|details?)\b", raw, flags=re.I):
        return False
    if re.search(r"\b(?:with|fetch|include|enable)\s+(?:the\s+)?(?:job\s+)?(?:detail\s+pages?|details?)\b", raw, flags=re.I):
        return True
    return None


def _strip_control_phrases(raw: str) -> str:
    text = re.sub(
        r"\b(?:without|no|skip|with|fetch|include|enable)\s+(?:the\s+)?(?:job\s+)?(?:detail\s+pages?|details?)\b",
        " ",
        raw,
        flags=re.I,
    )
    text = re.sub(
        r"\b(?:fetchDetails|fetch\s+details)\s*[:=]?\s*[A-Za-z0-9]+\b", " ", text, flags=re.I
    )
    text = re.sub(r"\b(?:within|in)\s+\d{1,3}\s*(?:km|kilometers?)\b", " ", text, flags=re.I)
    text = re.sub(r"\bradiusKm\s*[:=]?\s*\d{1,3}\b", " ", text, flags=re.I)
    return " ".join(text.split())


def _parse_text(text: str) -> dict:
    """Deterministically extract a Kleinanzeigen job search from plain text."""
    raw = text or ""
    out: dict = {}

    limit = re.search(
        r"\bmax(?:imum)?\s*(?:results?|jobs?|rows?|listings?|anzeigen)\s*[:=]?\s*(\d{1,4})\b", raw, flags=re.I
    )
    if not limit:
        limit = re.search(r"\blimit\s*[:=]?\s*(\d{1,4})\b", raw, flags=re.I)
    if not limit:
        limit = re.search(r"\btop\s+(\d{1,4})\b", raw, flags=re.I)
    if not limit:
        limit = re.search(
            r"\b(\d{1,4})\s+(?:[\w.+#-]+\s+){0,4}(?:jobs?|results?|rows?|listings?|anzeigen|stellen)\b",
            raw,
            flags=re.I,
        )
    if not limit:
        limit = re.search(
            r"\b(?:find|get|list|scrape|fetch|show|search|suche|finde|zeige|hole|liste)\s+(?:me\s+)?(?:top\s+)?(\d{1,4})\s+",
            raw,
            flags=re.I,
        )
    if limit:
        out["maxResults"] = int(limit.group(1))

    details = _parse_bool_flag(raw)
    if details is not None:
        out["fetchDetails"] = details

    radius = re.search(r"\bradiusKm\s*[:=]?\s*(\d{1,3})\b", raw, flags=re.I)
    if not radius:
        radius = re.search(r"\b(?:radius|within|umkreis)\s*[:=]?\s*(\d{1,3})\s*(?:km|kilometers?)?\b", raw, flags=re.I)
    if not radius:
        radius = re.search(r"\b(\d{1,3})\s*(?:km|kilometers?)\b", raw, flags=re.I)
    if radius:
        out["radiusKm"] = int(radius.group(1))

    parse_raw = _strip_control_phrases(raw)
    keyword = ""
    location = ""
    employment = ""

    q_match = re.search(
        r"\b(?:keyword|query|search\s+term|role|q)\s*[:=]\s*([^,;\n]+?)" + _STOP, parse_raw, flags=re.I
    )
    if q_match:
        keyword = _clean_keyword(q_match.group(1))
    l_match = re.search(
        r"\b(?:locationCode|location|city|region|plz)\s*[:=]\s*([^,;\n]+?)" + _STOP, parse_raw, flags=re.I
    )
    if l_match:
        location = _clean_location(l_match.group(1))
    e_match = re.search(
        r"\b(?:employmentType|employment\s+type)\s*[:=]\s*([^,;\n]+?)" + _STOP, parse_raw, flags=re.I
    )
    if e_match:
        employment = _clean_location(e_match.group(1))

    pair_patterns = (
        r"\b(?:search|suche)\s+(?:kleinanzeigen(?:\.de)?\s+)?(?:jobs?|stellen(?:angebote)?\s+)?"
        r"(?:for|für)\s+([^,;\n]+?)\s+in\s+([^,;\n]+?)" + _STOP,
        r"\b(?:for|für)\s+([^,;\n]+?)\s+in\s+([^,;\n]+?)" + _STOP,
        r"\b(?:find|finde|get|list|liste|scrape|fetch|show|zeige|suche|search)\s+(?:me\s+)?(?:top\s+)?"
        r"(?:\d{1,4}\s+)?([^,;\n]+?)\s+in\s+([^,;\n]+?)" + _STOP,
        r"(?:^|\.\s+)(?!(?:find|finde|get|list|liste|scrape|fetch|show|zeige|suche|search|summarize|summarise|use|with|for|für|without)\b)"
        r"(?:(?:top|best)\s+\d{1,4}\s+|the\s+)?([^,;\n]+?)\s+in\s+([^,;\n]+?)" + _STOP,
    )
    for pattern in pair_patterns:
        if keyword and location:
            break
        match = re.search(pattern, parse_raw, flags=re.I)
        if not match:
            continue
        if not keyword:
            candidate, word_employment = _split_employment(_clean_keyword(match.group(1)))
            candidate = _clean_keyword(candidate)
            if word_employment and not employment:
                employment = word_employment
            if _usable_keyword(candidate):
                keyword = candidate
        if not location and match.lastindex and match.lastindex >= 2:
            candidate = _clean_location(match.group(2))
            if candidate:
                location = candidate

    single_patterns = (
        r"\b(?:search|suche)\s+(?:kleinanzeigen(?:\.de)?\s+)?(?:jobs?|stellen(?:angebote)?\s+)?"
        r"(?:for|für)\s+([^,;\n]+?)" + _STOP,
        r"\b(?:find|finde|get|list|liste|scrape|fetch|show|zeige|suche|search)\s+(?:me\s+)?(?:top\s+)?"
        r"(?:\d{1,4}\s+)?(.+?)" + _STOP,
        r"^\s*(?!(?:find|finde|get|list|liste|scrape|fetch|show|zeige|suche|search|summarize|summarise|use|with|for|für|without)\b)"
        r"(?:(?:top|best)\s+\d{1,4}\s+|the\s+)?([^,;\n]+?)\s+(?:jobs?|roles?|openings?|positions?|vacancies|stellen|stellenangebote)\b"
        + _STOP,
        r"\b(?:jobs?|stellen(?:angebote)?)\s+(?:for|für)\s+([^,;\n]+?)" + _STOP,
    )
    if not keyword:
        for pattern in single_patterns:
            match = re.search(pattern, parse_raw, flags=re.I)
            if not match:
                continue
            candidate, word_employment = _split_employment(_clean_keyword(match.group(1)))
            candidate = _clean_keyword(candidate)
            if word_employment and not employment:
                employment = word_employment
            if _usable_keyword(candidate):
                keyword = candidate
                break

    if not location:
        plz = re.search(r"\b(\d{5})\b", _strip_control_phrases(re.sub(r"\bmaxResults\s*[:=]?\s*\d+\b", " ", raw, flags=re.I)))
        if plz:
            location = plz.group(1)

    if not employment:
        word = _EMPLOYMENT_RE.search(parse_raw)
        if word:
            employment = _employment_from_word(word.group(1))

    if keyword:
        out["keyword"] = keyword
    if location:
        out["locationCode"] = location
    if employment:
        out["employmentType"] = employment
    return out


def _wants_summary(text: str) -> bool:
    low = (text or "").lower()
    keywords = (
        "summary",
        "summarize",
        "summarise",
        "statistics",
        "stats",
        "breakdown",
        "distribution",
        "by company",
        "by city",
        "by location",
        "by plz",
        "by employment",
        "by category",
        "by experience",
        "company breakdown",
        "location breakdown",
        "employment type breakdown",
        "salary coverage",
        "salary disclosure",
        "how many jobs",
        "average salary",
        "top employers",
        "top companies",
        "top cities",
        "top categories",
        "zusammenfassung",
        "zusammenfassen",
        "statistik",
        "auswertung",
        "durchschnitt",
        "wie viele jobs",
    )
    return any(k in low for k in keywords)


def parse_intent(message: dict) -> tuple[str, dict]:
    """Return (skill_id, raw_input) from an A2A Message."""
    data: dict = {}
    texts: list[str] = []
    for part in message.get("parts") or []:
        if not isinstance(part, dict):
            continue
        if isinstance(part.get("data"), dict):
            data.update(part["data"])
        elif isinstance(part.get("text"), str):
            texts.append(part["text"])
    text = " ".join(texts).strip()

    skill = data.pop("skill", None) or data.pop("skillId", None)
    if isinstance(data.get("arguments"), dict):
        args = dict(data.pop("arguments"))
        args.pop("skill", None)
        args.update({k: v for k, v in data.items() if k != "arguments"})
        data = args
    elif isinstance(data.get("input"), dict):
        args = dict(data.pop("input"))
        args.pop("skill", None)
        args.update({k: v for k, v in data.items() if k != "input"})
        data = args

    if text:
        parsed = _maybe_json(text)
        if isinstance(parsed, dict):
            if isinstance(parsed.get("skill"), str) and not skill:
                skill = parsed.pop("skill")
            merged = dict(parsed)
            merged.update(data)
            data = merged
        else:
            for key, value in _parse_text(text).items():
                data.setdefault(key, value)

    if skill is None:
        skill = SKILL_SUMMARY if (text and _wants_summary(text)) else SKILL_SEARCH
    if not isinstance(skill, str) or skill not in SKILL_IDS:
        raise InvalidParams(
            f"unknown skill: {skill!r}; supported skills: {', '.join(SKILL_IDS)}",
            {"skill": str(skill)},
        )
    return skill, data


def _int_field(raw: dict, field: str, default: int, minimum: int, maximum: int) -> int:
    value = raw.get(field, default)
    if value is None:
        return default
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value.strip())
    if isinstance(value, bool) or not isinstance(value, int):
        raise InvalidParams(f"{field} must be an integer from {minimum} to {maximum}", {"field": field})
    if value < minimum or value > maximum:
        raise InvalidParams(f"{field} must be between {minimum} and {maximum}", {"field": field})
    return value


def _bool_field(raw: dict, field: str, default: bool) -> bool:
    value = raw.get(field, default)
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ("true", "1", "yes", "on"):
            return True
        if low in ("false", "0", "no", "off"):
            return False
    raise InvalidParams(f"{field} must be a boolean", {"field": field})


def _string_field(raw: dict, field: str, max_len: int) -> str:
    value = raw.get(field)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise InvalidParams(f"{field} must be a string", {"field": field})
    text = " ".join(value.split())
    if any(ord(ch) < 32 for ch in text):
        raise InvalidParams(f"{field} must not contain control characters", {"field": field})
    if len(text) > max_len:
        raise InvalidParams(f"{field} must be at most {max_len} characters", {"field": field})
    return text


def _start_urls_field(raw: dict) -> list[str]:
    value = raw.get("startUrls")
    if value is None:
        return []
    if isinstance(value, str):
        values = [value]
    elif isinstance(value, list):
        values = value
    else:
        raise InvalidParams("startUrls must be an array of strings or a string", {"field": "startUrls"})
    if len(values) > MAX_START_URLS:
        raise InvalidParams(f"startUrls supports at most {MAX_START_URLS} URLs", {"field": "startUrls"})
    urls: list[str] = []
    for idx, item in enumerate(values):
        if not isinstance(item, str):
            raise InvalidParams(f"startUrls[{idx}] must be a string", {"field": "startUrls"})
        text = item.strip()
        if not text:
            continue
        if len(text) > MAX_START_URL_LENGTH or any(ord(ch) < 32 for ch in text):
            raise InvalidParams(
                f"startUrls[{idx}] must be 1 to {MAX_START_URL_LENGTH} printable characters",
                {"field": "startUrls"},
            )
        parsed = urlparse(text)
        host = (parsed.hostname or "").lower()
        if parsed.scheme not in ("http", "https") or host not in START_URL_HOSTS:
            raise InvalidParams(
                f"startUrls[{idx}] must be an http or https URL on kleinanzeigen.de or www.kleinanzeigen.de",
                {"field": "startUrls"},
            )
        if text not in urls:
            urls.append(text)
    return urls


def _location_field(raw: dict) -> str:
    if "locationCode" in raw:
        value = raw.get("locationCode")
        if value is None:
            return DEFAULT_LOCATION
        if not isinstance(value, str):
            raise InvalidParams("locationCode must be a string (German city name or 5-digit PLZ)", {"field": "locationCode"})
        text = " ".join(value.split())
        if any(ord(ch) < 32 for ch in text):
            raise InvalidParams("locationCode must not contain control characters", {"field": "locationCode"})
        if len(text) > MAX_LOCATION_LENGTH:
            raise InvalidParams(f"locationCode must be at most {MAX_LOCATION_LENGTH} characters", {"field": "locationCode"})
        return text if text else ""
    return DEFAULT_LOCATION


def build_actor_input(raw: dict) -> dict:
    if not isinstance(raw, dict):
        raise InvalidParams("input must be a JSON object")
    unknown = [k for k in raw if k not in ALLOWED_INPUT_KEYS]
    if unknown:
        raise InvalidParams(
            f"unknown input field(s): {', '.join(sorted(map(str, unknown)))}",
            {"allowed": list(ALLOWED_INPUT_KEYS)},
        )
    urls = _start_urls_field(raw)
    keyword = _string_field(raw, "keyword", MAX_KEYWORD_LENGTH)
    employment = _string_field(raw, "employmentType", MAX_EMPLOYMENT_TYPE_LENGTH)
    radius = _int_field(raw, "radiusKm", DEFAULT_RADIUS_KM, 0, MAX_RADIUS_KM)
    max_results = _int_field(raw, "maxResults", DEFAULT_MAX_RESULTS, 1, MAX_RESULTS)
    fetch_details = _bool_field(raw, "fetchDetails", DEFAULT_FETCH_DETAILS)
    location = _location_field(raw) if not urls else ""

    actor_input: dict = {
        "keyword": keyword,
        "radiusKm": radius,
        "fetchDetails": fetch_details,
        "maxResults": max_results,
    }
    if urls:
        actor_input["startUrls"] = urls
        actor_input.pop("radiusKm", None)
    elif location:
        actor_input["locationCode"] = location
    if employment:
        actor_input["employmentType"] = employment
    return actor_input


# ---- Deterministic aggregation over returned rows ------------------------------------------------------------------


def _job_rows(items: list) -> list[dict]:
    """Keep only real job rows; drop non-dict entries, the no_results marker and rows with no ad_id or url."""
    rows = []
    for row in items:
        if not isinstance(row, dict):
            continue
        if row.get("status") == "no_results":
            continue
        if not (str(row.get("ad_id") or "").strip() or str(row.get("url") or "").strip()):
            continue
        rows.append(row)
    return rows


def _has_value(row: dict, key: str) -> bool:
    value = row.get(key)
    if value is None or isinstance(value, bool):
        return False
    if isinstance(value, (list, dict)):
        return bool(value)
    return bool(str(value).strip())


def _label_value(row: dict, key: str) -> str | None:
    value = row.get(key)
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    return text or None


def _job_key(row: dict) -> str:
    ad_id = str(row.get("ad_id") or "").strip().lower()
    if ad_id:
        return "id:" + ad_id
    return "url:" + str(row.get("url") or "").strip().lower()


def _salary_value(row: dict) -> float | None:
    value = row.get("salary_eur")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if value > 0 else None


def _counts(counter: Counter, limit: int | None = None) -> dict:
    ordered = sorted(counter.items(), key=lambda kv: (-kv[1], kv[0]))
    if limit is not None:
        ordered = ordered[:limit]
    return dict(ordered)


def summarize_jobs(items: list) -> dict:
    rows = _job_rows(items)
    unique_jobs: set[str] = set()
    companies: Counter = Counter()
    cities: Counter = Counter()
    plz_values: Counter = Counter()
    employment_types: Counter = Counter()
    job_categories: Counter = Counter()
    experiences: Counter = Counter()
    posted_dates: Counter = Counter()
    salary_periods: Counter = Counter()
    salary_by_period: dict[str, list[float]] = {}
    with_company = with_city = with_plz = 0
    with_employment_type = with_job_category = with_experience = 0
    with_salary = with_salary_period = with_posted_date = 0
    with_url = with_full_description = with_image_url = with_attributes = 0

    for row in rows:
        unique_jobs.add(_job_key(row))
        company = _label_value(row, "company")
        if company:
            companies[company] += 1
            with_company += 1
        city = _label_value(row, "city")
        if city:
            cities[city] += 1
            with_city += 1
        plz = _label_value(row, "plz")
        if plz:
            plz_values[plz] += 1
            with_plz += 1
        employment = _label_value(row, "employment_type")
        if employment:
            employment_types[employment] += 1
            with_employment_type += 1
        category = _label_value(row, "job_category")
        if category:
            job_categories[category] += 1
            with_job_category += 1
        experience = _label_value(row, "experience")
        if experience:
            experiences[experience] += 1
            with_experience += 1
        posted = _label_value(row, "posted_date")
        if posted:
            posted_dates[posted] += 1
            with_posted_date += 1
        period = _label_value(row, "salary_period")
        if period:
            salary_periods[period] += 1
            with_salary_period += 1
        salary = _salary_value(row)
        if salary is not None:
            with_salary += 1
            if period:
                salary_by_period.setdefault(period, []).append(salary)
        if _has_value(row, "url"):
            with_url += 1
        if _has_value(row, "full_description"):
            with_full_description += 1
        if _has_value(row, "image_url"):
            with_image_url += 1
        if _has_value(row, "attributes"):
            with_attributes += 1

    average_salary = {
        period: round(sum(values) / len(values), 2)
        for period, values in sorted(salary_by_period.items())
        if values
    }
    return {
        "job_count": len(rows),
        "unique_job_count": len(unique_jobs),
        "company_count": len(companies),
        "by_company": _counts(companies, 15),
        "city_count": len(cities),
        "by_city": _counts(cities, 15),
        "plz_count": len(plz_values),
        "by_plz": _counts(plz_values, 15),
        "employment_type_count": len(employment_types),
        "by_employment_type": _counts(employment_types, 15),
        "job_category_count": len(job_categories),
        "by_job_category": _counts(job_categories, 15),
        "experience_count": len(experiences),
        "by_experience": _counts(experiences, 15),
        "posted_date_count": len(posted_dates),
        "by_posted_date": _counts(posted_dates, 15),
        "salary_period_count": len(salary_periods),
        "by_salary_period": _counts(salary_periods, 15),
        "salary_disclosed_count": with_salary,
        "salary_disclosure_rate": round(with_salary / len(rows), 4) if rows else None,
        "average_salary_eur_by_period": average_salary,
        "with_company_count": with_company,
        "with_city_count": with_city,
        "with_plz_count": with_plz,
        "with_employment_type_count": with_employment_type,
        "with_job_category_count": with_job_category,
        "with_experience_count": with_experience,
        "with_salary_count": with_salary,
        "with_salary_period_count": with_salary_period,
        "with_posted_date_count": with_posted_date,
        "with_url_count": with_url,
        "with_full_description_count": with_full_description,
        "with_image_url_count": with_image_url,
        "with_attributes_count": with_attributes,
        "note": (
            "Computed only from the returned rows of the Kleinanzeigen Jobs Scraper run for the supplied input; "
            "no figure is estimated or invented. Counts are job ads returned at run time, not total Kleinanzeigen "
            "openings. Missing values stay null and are excluded from their counts. unique_job_count deduplicates "
            "rows on the returned ad_id, falling back to url. salary_disclosed_count counts rows with a positive "
            "numeric salary_eur; average_salary_eur_by_period keeps hourly, monthly and yearly averages separate "
            "and never combines different pay periods."
        ),
    }


# ---- Apify API client ----------------------------------------------------------------------------------------------


class ApifyClient:
    def __init__(
        self,
        token: str | None = None,
        base_url: str | None = None,
        actor: str | None = None,
        timeout: float | None = None,
        poll_interval: float = 1.0,
    ):
        self.token = (token if token is not None else os.environ.get("APIFY_TOKEN", "")).strip()
        self.base_url = (base_url or os.environ.get("APIFY_BASE_URL") or DEFAULT_APIFY_BASE).rstrip("/")
        self.actor = actor or os.environ.get("A2A_ACTOR_ID") or DEFAULT_ACTOR
        if timeout is None:
            try:
                timeout = float(os.environ.get("A2A_RUN_TIMEOUT", "240"))
            except ValueError:
                timeout = 240.0
        self.timeout = timeout
        self.poll_interval = poll_interval

    def _request(self, method: str, path: str, payload: dict | None = None) -> dict:
        if not self.token:
            raise ConfigError(
                "APIFY_TOKEN is not set on the server; add it to the environment and restart so the agent can run the Actor."
            )
        query = urlencode({"token": self.token})
        url = f"{self.base_url}{path}?{query}"
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        headers = {"Accept": "application/json", "User-Agent": "kleinanzeigen-jobs-a2a/1.0"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        request = Request(url, data=data, method=method, headers=headers)
        try:
            with urlopen(request, timeout=30) as response:
                body = response.read()
        except HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", "replace")[:300]
            except Exception:
                pass
            raise ApifyRunError(f"Apify API returned HTTP {exc.code}: {detail or exc.reason}") from None
        except (URLError, TimeoutError, OSError) as exc:
            raise ApifyRunError(f"Apify API request failed: {exc}") from None
        try:
            return json.loads(body.decode("utf-8"))
        except ValueError:
            raise ApifyRunError("Apify API returned a non-JSON response") from None

    def start_run(self, actor_input: dict) -> dict:
        result = self._request("POST", f"/v2/acts/{quote(self.actor, safe='~')}/runs", actor_input)
        data = result.get("data") if isinstance(result, dict) else None
        if not isinstance(data, dict) or not data.get("id"):
            raise ApifyRunError("Apify API did not return a run object")
        return data

    def get_run(self, run_id: str) -> dict:
        result = self._request("GET", f"/v2/actor-runs/{quote(run_id)}")
        return result.get("data") or {}

    def abort_run(self, run_id: str) -> dict:
        result = self._request("POST", f"/v2/actor-runs/{quote(run_id)}/abort")
        return result.get("data") or {}

    def dataset_items(self, dataset_id: str, limit: int = MAX_DATASET_ITEMS) -> list:
        items: list = []
        offset = 0
        page_size = 1000
        while len(items) < limit:
            want = min(page_size, limit - len(items))
            query = urlencode({"token": self.token, "clean": "true", "limit": str(want), "offset": str(offset)})
            url = f"{self.base_url}/v2/datasets/{quote(dataset_id)}/items?{query}"
            request = Request(
                url,
                method="GET",
                headers={"Accept": "application/json", "User-Agent": "kleinanzeigen-jobs-a2a/1.0"},
            )
            try:
                with urlopen(request, timeout=60) as response:
                    payload = json.loads(response.read().decode("utf-8"))
            except HTTPError as exc:
                raise ApifyRunError(f"Apify dataset request returned HTTP {exc.code}") from None
            except (URLError, TimeoutError, OSError, ValueError) as exc:
                raise ApifyRunError(f"Apify dataset request failed: {exc}") from None
            if not isinstance(payload, list) or not payload:
                break
            items.extend(payload)
            if len(payload) < want:
                break
            offset += len(payload)
        return items[:limit]

    def run_and_collect(
        self, actor_input: dict, cancel_event: threading.Event | None = None, on_run=None
    ) -> tuple[dict, list]:
        run = self.start_run(actor_input)
        run_id = run["id"]
        if on_run:
            on_run(run)
        deadline = time.time() + self.timeout
        while True:
            if cancel_event is not None and cancel_event.is_set():
                try:
                    self.abort_run(run_id)
                except Exception:
                    pass
                raise TaskCanceled(run_id)
            status = run.get("status")
            if status == "SUCCEEDED":
                break
            if status in {"FAILED", "ABORTED", "TIMED-OUT"}:
                detail = str(run.get("statusMessage") or status)
                raise ApifyRunError(f"Actor run {run_id} ended with {status}: {detail}")
            if time.time() > deadline:
                try:
                    self.abort_run(run_id)
                except Exception:
                    pass
                raise ApifyRunError(f"Actor run {run_id} did not finish within {int(self.timeout)} seconds")
            time.sleep(self.poll_interval)
            run = self.get_run(run_id)
        dataset_id = run.get("defaultDatasetId")
        if not dataset_id:
            raise ApifyRunError(f"Actor run {run_id} succeeded without a default dataset")
        items = self.dataset_items(dataset_id, limit=MAX_DATASET_ITEMS)
        return run, items


# ---- In-memory task store ------------------------------------------------------------------------------------------


class TaskStore:
    def __init__(self, max_tasks: int = MAX_TASKS):
        self._lock = threading.Lock()
        self._tasks: dict[str, dict] = {}
        self._order: list[str] = []
        self._events: dict[str, threading.Event] = {}
        self._runs: dict[str, str] = {}
        self.max_tasks = max_tasks

    def create(self, context_id: str, message: dict) -> tuple[dict, threading.Event]:
        now = _now()
        task_id = uuid.uuid4().hex
        task = {
            "id": task_id,
            "contextId": context_id,
            "status": {"state": "TASK_STATE_SUBMITTED", "timestamp": now},
            "history": [message],
            "artifacts": [],
        }
        event = threading.Event()
        with self._lock:
            self._tasks[task_id] = task
            self._order.append(task_id)
            self._events[task_id] = event
            while len(self._order) > self.max_tasks:
                old = self._order.pop(0)
                self._tasks.pop(old, None)
                self._events.pop(old, None)
                self._runs.pop(old, None)
        return self._copy(task), event

    def _copy(self, task: dict) -> dict:
        return copy.deepcopy(task)

    def get(self, task_id: str) -> dict | None:
        with self._lock:
            task = self._tasks.get(task_id)
            return self._copy(task) if task else None

    def event(self, task_id: str) -> threading.Event | None:
        with self._lock:
            return self._events.get(task_id)

    def set_run(self, task_id: str, run_id: str) -> None:
        with self._lock:
            self._runs[task_id] = run_id

    def set_state(
        self,
        task_id: str,
        state: str,
        message: dict | None = None,
        artifacts: list | None = None,
        record_history: bool = False,
    ) -> None:
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                return
            if task["status"]["state"] in TERMINAL_STATES:
                return
            task["status"]["state"] = state
            task["status"]["timestamp"] = _now()
            if message is not None:
                task["status"]["message"] = message
                if record_history:
                    task["history"].append(message)
            if artifacts is not None:
                task["artifacts"] = artifacts

    def fail(self, task_id: str, text: str) -> None:
        with self._lock:
            task = self._tasks.get(task_id)
            if not task or task["status"]["state"] in TERMINAL_STATES:
                return
            message = _agent_message(text, task_id, task["contextId"])
            task["status"]["state"] = "TASK_STATE_FAILED"
            task["status"]["timestamp"] = _now()
            task["status"]["message"] = message
            task["history"].append(message)

    def cancel(self, task_id: str) -> tuple[dict | None, bool]:
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                return None, False
            if task["status"]["state"] in TERMINAL_STATES:
                return self._copy(task), False
            event = self._events.get(task_id)
            if event is not None:
                event.set()
            message = _agent_message("Task canceled by the client.", task_id, task["contextId"])
            task["status"]["state"] = "TASK_STATE_CANCELED"
            task["status"]["timestamp"] = _now()
            task["status"]["message"] = message
            task["history"].append(message)
            return self._copy(task), True

    def list_tasks(
        self,
        context_id: str | None,
        status: str | None,
        page_size: int,
        offset: int,
        history_length: int | None,
        include_artifacts: bool,
    ) -> dict:
        with self._lock:
            tasks = [copy.deepcopy(t) for t in self._tasks.values()]
        tasks.sort(key=lambda t: t["status"].get("timestamp") or "", reverse=True)
        if context_id:
            tasks = [t for t in tasks if t.get("contextId") == context_id]
        if status:
            tasks = [t for t in tasks if t["status"].get("state") == status]
        total = len(tasks)
        page = tasks[offset : offset + page_size]
        rendered = []
        for task in page:
            if history_length is not None:
                if history_length <= 0:
                    task.pop("history", None)
                else:
                    task["history"] = (task.get("history") or [])[-history_length:]
            if not include_artifacts:
                task.pop("artifacts", None)
            rendered.append(task)
        next_offset = offset + page_size
        token = ""
        if next_offset < total:
            import base64

            token = base64.urlsafe_b64encode(str(next_offset).encode()).decode().rstrip("=")
        return {"tasks": rendered, "nextPageToken": token, "pageSize": page_size, "totalSize": total}


# ---- A2A service ---------------------------------------------------------------------------------------------------


class A2AService:
    def __init__(self, card_template: dict, agents_template: list, client: ApifyClient, store: TaskStore):
        self.card_template = card_template
        self.agents_template = agents_template
        self.client = client
        self.store = store
        self.public_url = ""
        self.bearer_token = ""

    def card_for(self, origin: str) -> dict:
        card = copy.deepcopy(self.card_template)
        interfaces = card.get("supportedInterfaces") or []
        if interfaces:
            interfaces[0]["url"] = origin.rstrip("/") + "/a2a"
        if self.bearer_token:
            card["securitySchemes"] = {
                "bearerAuth": {"httpAuthSecurityScheme": {"scheme": "Bearer"}}
            }
            card["securityRequirements"] = [{"schemes": {"bearerAuth": {"list": []}}}]
        return card

    def agents_for(self, origin: str) -> list:
        clean = origin.rstrip("/")
        catalog = copy.deepcopy(self.agents_template)
        for agent in catalog:
            agent["url"] = clean + "/a2a"
            if "agent_card_url" in agent:
                agent["agent_card_url"] = clean + "/.well-known/agent-card.json"
            if self.bearer_token:
                agent["authentication"] = {"type": "bearer", "header": "Authorization", "scheme": "Bearer"}
        return catalog

    def execute(self, task_id: str, context_id: str, skill: str, actor_input: dict, event: threading.Event) -> None:
        self.store.set_state(
            task_id,
            "TASK_STATE_WORKING",
            _agent_message(
                "Running Kleinanzeigen Jobs Scraper on Apify for the requested search.",
                task_id,
                context_id,
            ),
        )
        try:
            run, items = self.client.run_and_collect(
                actor_input, cancel_event=event, on_run=lambda r: self.store.set_run(task_id, r.get("id", ""))
            )
        except TaskCanceled:
            return
        except ConfigError as exc:
            self.store.fail(task_id, str(exc))
            return
        except ApifyRunError as exc:
            self.store.fail(task_id, f"The Kleinanzeigen Jobs Scraper run failed: {exc}")
            return
        except Exception as exc:  # keep the task machine-readable on unexpected errors
            self.store.fail(task_id, f"Unexpected server error: {exc}")
            return

        if event.is_set():
            return

        marker_note = ""
        for item in items:
            if isinstance(item, dict) and item.get("status") == "no_results":
                marker_note = str(item.get("message") or "").strip()
                break
        rows = _job_rows(items)
        payload = {
            "skill": skill,
            "input": actor_input,
            "count": len(rows),
            "items": rows,
            "runId": run.get("id"),
            "datasetId": run.get("defaultDatasetId"),
            "source": PRODUCT_URL,
        }
        if not rows:
            note = marker_note or str(run.get("statusMessage") or "").strip()
            if note:
                payload["note"] = note
        if skill == SKILL_SUMMARY:
            summary = summarize_jobs(rows)
            payload["summary"] = summary
            text = _summary_text(summary, actor_input)
        else:
            text = _jobs_text(len(rows), actor_input)
        artifact = {
            "artifactId": uuid.uuid4().hex,
            "name": "kleinanzeigen-jobs" if skill == SKILL_SEARCH else "kleinanzeigen-jobs-summary",
            "description": (
                "Kleinanzeigen.de job rows returned by the Kleinanzeigen Jobs Scraper Apify Actor."
                if skill == SKILL_SEARCH
                else "Deterministic search aggregates computed from the returned Kleinanzeigen job rows."
            ),
            "parts": [
                {"data": payload, "mediaType": "application/json"},
                {"text": text, "mediaType": "text/plain"},
            ],
            "metadata": {
                "provider": "benthepythondev",
                "actor": self.client.actor.replace("~", "/"),
                "product_url": PRODUCT_URL,
                "run_id": run.get("id"),
                "dataset_id": run.get("defaultDatasetId"),
                "source_url": SOURCE_URL,
            },
        }
        message = _agent_message(text, task_id, context_id)
        self.store.set_state(task_id, "TASK_STATE_COMPLETED", message, artifacts=[artifact], record_history=True)

    def handle_rpc(self, request: dict, headers: dict) -> dict | None:
        if not isinstance(request, dict):
            raise A2AError(-32600, "Request payload validation error", "INVALID_REQUEST")
        rpc_id = request.get("id")
        if request.get("jsonrpc") != "2.0":
            return _rpc_error(rpc_id, -32600, "Request payload validation error", "INVALID_REQUEST")
        method = request.get("method")
        if not isinstance(method, str) or not method:
            return _rpc_error(rpc_id, -32600, "Request payload validation error", "INVALID_REQUEST")
        params = request.get("params")
        if params is None:
            params = {}
        if not isinstance(params, dict):
            return _rpc_error(rpc_id, -32602, "Invalid parameters", "INVALID_PARAMS")

        version = (headers.get("A2A-Version") or headers.get("a2a-version") or "").strip()
        if version and version not in (A2A_VERSION, A2A_VERSION + ".0", "1"):
            return _rpc_error(
                rpc_id,
                -32009,
                f"Unsupported A2A protocol version: {version}",
                "VERSION_NOT_SUPPORTED",
                {"version": version},
            )

        try:
            result = self.dispatch(method, params)
        except A2AError as exc:
            return _rpc_error(rpc_id, exc.code, exc.message, exc.reason, exc.metadata)
        except Exception as exc:
            return _rpc_error(rpc_id, -32603, "Internal error", "INTERNAL_ERROR", {"detail": str(exc)})

        if "id" not in request:
            return None
        return {"jsonrpc": "2.0", "id": rpc_id, "result": result}

    def dispatch(self, method: str, params: dict):
        if method == "SendMessage":
            return self.send_message(params)
        if method == "GetTask":
            return self.get_task(params)
        if method == "ListTasks":
            return self.list_tasks(params)
        if method == "CancelTask":
            return self.cancel_task(params)
        if method in ("SendStreamingMessage", "SubscribeToTask", "GetExtendedAgentCard"):
            raise A2AError(
                -32004,
                f"{method} is not supported by this agent (streaming and extended cards are disabled)",
                "UNSUPPORTED_OPERATION",
            )
        if method in (
            "CreateTaskPushNotificationConfig",
            "GetTaskPushNotificationConfig",
            "ListTaskPushNotificationConfigs",
            "DeleteTaskPushNotificationConfig",
        ):
            raise A2AError(-32003, "Push notifications are not supported by this agent", "PUSH_NOTIFICATION_NOT_SUPPORTED")
        raise A2AError(-32601, f"Method not found: {method}", "METHOD_NOT_FOUND")

    def send_message(self, params: dict) -> dict:
        message = params.get("message")
        if not isinstance(message, dict):
            raise InvalidParams("message is required", {"field": "message"})
        message_id = message.get("messageId")
        if not isinstance(message_id, str) or not message_id.strip():
            raise InvalidParams("message.messageId is required", {"field": "message.messageId"})
        role = message.get("role")
        if not isinstance(role, str) or role.lower() not in ("role_user", "user"):
            raise InvalidParams("message.role must be ROLE_USER", {"field": "message.role"})
        parts = message.get("parts")
        if not isinstance(parts, list) or not parts:
            raise InvalidParams("message.parts must be a non-empty array", {"field": "message.parts"})
        for idx, part in enumerate(parts):
            if not isinstance(part, dict) or not any(k in part for k in ("text", "raw", "url", "data")):
                raise InvalidParams(
                    f"message.parts[{idx}] must contain text, raw, url or data",
                    {"field": f"message.parts[{idx}]"},
                )

        skill, raw_input = parse_intent(message)
        actor_input = build_actor_input(raw_input)

        context_id = message.get("contextId") or uuid.uuid4().hex
        user_message = {
            "messageId": message_id,
            "role": "ROLE_USER",
            "contextId": context_id,
            "parts": parts,
        }
        if message.get("taskId"):
            user_message["taskId"] = message["taskId"]
        task, event = self.store.create(context_id, user_message)
        configuration = params.get("configuration") or {}
        if not isinstance(configuration, dict):
            raise InvalidParams("configuration must be an object", {"field": "configuration"})
        return_immediately = bool(configuration.get("returnImmediately"))

        if return_immediately:
            thread = threading.Thread(
                target=self.execute, args=(task["id"], context_id, skill, actor_input, event), daemon=True
            )
            thread.start()
            return {"task": task}

        self.execute(task["id"], context_id, skill, actor_input, event)
        return {"task": self.store.get(task["id"]) or task}

    def get_task(self, params: dict) -> dict:
        task_id = params.get("id")
        if not isinstance(task_id, str) or not task_id:
            raise InvalidParams("id is required", {"field": "id"})
        task = self.store.get(task_id)
        if not task:
            raise A2AError(-32001, "Task not found", "TASK_NOT_FOUND", {"taskId": task_id})
        history_length = params.get("historyLength")
        if history_length is not None:
            if isinstance(history_length, bool) or not isinstance(history_length, int) or history_length < 0:
                raise InvalidParams("historyLength must be a non-negative integer", {"field": "historyLength"})
            if history_length == 0:
                task.pop("history", None)
            else:
                task["history"] = (task.get("history") or [])[-history_length:]
        return task

    def list_tasks(self, params: dict) -> dict:
        context_id = params.get("contextId")
        if context_id is not None and not isinstance(context_id, str):
            raise InvalidParams("contextId must be a string", {"field": "contextId"})
        status = params.get("status")
        if status is not None and (not isinstance(status, str) or status not in TASK_STATES):
            raise InvalidParams("status must be a valid TaskState name", {"field": "status"})
        page_size = params.get("pageSize", 20)
        if isinstance(page_size, bool) or not isinstance(page_size, int) or page_size < 1 or page_size > 100:
            raise InvalidParams("pageSize must be an integer from 1 to 100", {"field": "pageSize"})
        page_token = params.get("pageToken") or ""
        offset = 0
        if page_token:
            try:
                import base64

                padded = page_token + "=" * (-len(page_token) % 4)
                offset = int(base64.urlsafe_b64decode(padded.encode()).decode())
            except Exception:
                raise InvalidParams("pageToken is invalid", {"field": "pageToken"}) from None
            if offset < 0:
                raise InvalidParams("pageToken is invalid", {"field": "pageToken"})
        history_length = params.get("historyLength")
        if history_length is not None and (
            isinstance(history_length, bool) or not isinstance(history_length, int) or history_length < 0
        ):
            raise InvalidParams("historyLength must be a non-negative integer", {"field": "historyLength"})
        include_artifacts = bool(params.get("includeArtifacts", False))
        return self.store.list_tasks(context_id, status, page_size, offset, history_length, include_artifacts)

    def cancel_task(self, params: dict) -> dict:
        task_id = params.get("id")
        if not isinstance(task_id, str) or not task_id:
            raise InvalidParams("id is required", {"field": "id"})
        task, ok = self.store.cancel(task_id)
        if task is None:
            raise A2AError(-32001, "Task not found", "TASK_NOT_FOUND", {"taskId": task_id})
        if not ok:
            raise A2AError(-32002, "Task is not cancelable", "TASK_NOT_CANCELABLE", {"taskId": task_id})
        return task


def _params_text(actor_input: dict) -> str:
    parts = []
    if actor_input.get("startUrls"):
        parts.append(f"startUrls: {len(actor_input['startUrls'])} URL(s)")
    if actor_input.get("keyword"):
        parts.append(f"keyword: {actor_input.get('keyword')}")
    if actor_input.get("locationCode"):
        parts.append(f"locationCode: {actor_input.get('locationCode')}")
    if actor_input.get("radiusKm"):
        parts.append(f"radiusKm: {actor_input.get('radiusKm')}")
    if actor_input.get("employmentType"):
        parts.append(f"employmentType: {actor_input.get('employmentType')}")
    if actor_input.get("fetchDetails") is False:
        parts.append("fetchDetails: false")
    parts.append(f"maxResults: {actor_input.get('maxResults')}")
    return "; ".join(parts)


def _jobs_text(count: int, actor_input: dict) -> str:
    if count == 0:
        return (
            f"Kleinanzeigen Jobs Scraper returned no job rows for {_params_text(actor_input)}. "
            "The Kleinanzeigen search may have no matching ads, the employmentType filter may exclude every row, "
            "or the source blocked the request and returned no usable rows. Try a wider radius, another location "
            f"or no keyword. Actor page: {PRODUCT_URL}"
        )
    return (
        f"Kleinanzeigen Jobs Scraper returned {count} job row(s) for {_params_text(actor_input)}. "
        f"Rows are in the task artifact as JSON. Actor page: {PRODUCT_URL}"
    )


def _summary_text(summary: dict, actor_input: dict) -> str:
    if not summary.get("job_count"):
        return (
            f"No job rows were returned for {_params_text(actor_input)}, so there is nothing to "
            "summarize. The Kleinanzeigen search may have no matching ads, the employmentType filter may exclude "
            f"every row, or the source blocked the request. Actor page: {PRODUCT_URL}"
        )
    parts = [
        f"Summary of {summary['job_count']} job row(s) ({summary['unique_job_count']} unique ad(s), "
        f"{summary['company_count']} company(ies), {summary['city_count']} city(ies), "
        f"{summary['job_category_count']} category(ies)) for {_params_text(actor_input)}."
    ]
    if summary["by_company"]:
        parts.append(
            "Top companies: "
            + ", ".join(f"{name} ({count})" for name, count in list(summary["by_company"].items())[:5])
            + "."
        )
    if summary["by_city"]:
        parts.append(
            "Top cities: "
            + ", ".join(f"{name} ({count})" for name, count in list(summary["by_city"].items())[:5])
            + "."
        )
    if summary["by_employment_type"]:
        parts.append(
            "Employment types: "
            + ", ".join(f"{name} ({count})" for name, count in list(summary["by_employment_type"].items())[:5])
            + "."
        )
    if summary["by_job_category"]:
        parts.append(
            "Top categories: "
            + ", ".join(f"{name} ({count})" for name, count in list(summary["by_job_category"].items())[:5])
            + "."
        )
    averages = summary.get("average_salary_eur_by_period") or {}
    if averages:
        parts.append(
            "Average disclosed salary by period: "
            + ", ".join(f"{period}: {value} EUR" for period, value in averages.items())
            + "."
        )
    parts.append(
        f"Salary is disclosed on {summary['salary_disclosed_count']} of {summary['job_count']} returned row(s). "
        "Counts are job ads returned at run time, not total Kleinanzeigen openings."
    )
    parts.append(f"Actor page: {PRODUCT_URL}")
    return " ".join(parts)


# ---- HTTP layer ----------------------------------------------------------------------------------------------------


class A2AHandler(BaseHTTPRequestHandler):
    server_version = "KleinanzeigenJobsA2AServer/1.0"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # never log request paths that could carry tokens
        status = args[1] if len(args) > 1 else ""
        sys.stderr.write(f"[kleinanzeigen-jobs-a2a] {self.command} {status}\n")

    def _cors(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization, A2A-Version, A2A-Extensions")

    def _send_json(self, status: int, payload, extra_headers: dict | None = None) -> None:
        body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._cors()
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _origin(self) -> str:
        public = (self.server.a2a.public_url or "").strip() if hasattr(self.server, "a2a") else ""
        if public:
            return public.rstrip("/")
        host = self.headers.get("Host") or "127.0.0.1"
        proto = self.headers.get("X-Forwarded-Proto") or (
            "http" if host.startswith(("127.0.0.1", "localhost", "[::1]")) else "https"
        )
        return f"{proto}://{host}"

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Content-Length", "0")
        self._cors()
        self.end_headers()

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path = urlparse(self.path).path
        service: A2AService = self.server.a2a
        if path in ("/.well-known/agent-card.json", "/agent-card.json"):
            card = service.card_for(self._origin())
            body = json.dumps(card, ensure_ascii=False, sort_keys=True).encode("utf-8")
            etag = '"' + hashlib.sha256(body).hexdigest()[:32] + '"'
            if self.headers.get("If-None-Match") == etag:
                self.send_response(304)
                self.send_header("ETag", etag)
                self.send_header("Cache-Control", "public, max-age=3600")
                self._cors()
                self.end_headers()
                return
            self._send_json(200, card, {"Cache-Control": "public, max-age=3600", "ETag": etag})
            return
        if path in ("/.well-known/agents.json", "/agents.json"):
            catalog = service.agents_for(self._origin())
            self._send_json(200, catalog, {"Cache-Control": "public, max-age=3600"})
            return
        if path == "/health":
            self._send_json(
                200, {"status": "healthy", "service": "kleinanzeigen-jobs-a2a", "a2a_version": A2A_VERSION}
            )
            return
        if path in ("/", ""):
            origin = self._origin()
            self._send_json(
                200,
                {
                    "name": "Kleinanzeigen Jobs Scraper A2A agent",
                    "protocol": "A2A 1.0 (JSON-RPC 2.0 binding)",
                    "agent_card": origin + "/.well-known/agent-card.json",
                    "agents_catalog": origin + "/.well-known/agents.json",
                    "rpc_endpoint": origin + "/a2a",
                    "product_url": PRODUCT_URL,
                },
            )
            return
        if path == "/a2a":
            self._send_json(405, {"error": "method_not_allowed", "detail": "POST JSON-RPC 2.0 to /a2a"})
            return
        self._send_json(404, {"error": "not_found"})

    def do_POST(self):
        path = urlparse(self.path).path
        if path not in ("/a2a", "/"):
            self._send_json(404, {"error": "not_found"})
            return
        service: A2AService = self.server.a2a
        token = service.bearer_token
        if token:
            header = self.headers.get("Authorization") or ""
            expected = "Bearer " + token
            if not hmac.compare_digest(header.encode(), expected.encode()):
                self._send_json(
                    401, {"error": "unauthorized", "detail": "Bearer token required"}, {"WWW-Authenticate": "Bearer"}
                )
                return
        length_header = self.headers.get("Content-Length") or "0"
        try:
            length = int(length_header)
        except ValueError:
            length = -1
        if length < 0 or length > MAX_BODY_BYTES:
            self._send_json(413 if length > MAX_BODY_BYTES else 400, {"error": "invalid_body"})
            return
        raw = self.rfile.read(length) if length else b""
        try:
            payload = json.loads(raw.decode("utf-8")) if raw else None
        except (ValueError, UnicodeDecodeError):
            self._send_json(200, _rpc_error(None, -32700, "Invalid JSON payload", "JSON_PARSE_ERROR"))
            return
        headers = {k: v for k, v in self.headers.items()}
        if isinstance(payload, list):
            if not payload:
                self._send_json(200, _rpc_error(None, -32600, "Request payload validation error", "INVALID_REQUEST"))
                return
            responses = []
            for item in payload:
                try:
                    response = service.handle_rpc(item, headers)
                except A2AError as exc:
                    response = _rpc_error(
                        item.get("id") if isinstance(item, dict) else None, exc.code, exc.message, exc.reason, exc.metadata
                    )
                if response is not None:
                    responses.append(response)
            if not responses:
                self.send_response(204)
                self.send_header("Content-Length", "0")
                self._cors()
                self.end_headers()
                return
            self._send_json(200, responses)
            return
        if not isinstance(payload, dict):
            self._send_json(200, _rpc_error(None, -32600, "Request payload validation error", "INVALID_REQUEST"))
            return
        response = service.handle_rpc(payload, headers)
        if response is None:
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self._cors()
            self.end_headers()
            return
        self._send_json(200, response)


class A2AServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, service: A2AService, public_url: str = ""):
        self.a2a = service
        self.a2a.public_url = public_url
        super().__init__(address, A2AHandler)


def load_json(path: pathlib.Path):
    return json.loads(path.read_text(encoding="utf-8"))


def create_server(
    host: str = "127.0.0.1",
    port: int = 8787,
    *,
    client: ApifyClient | None = None,
    store: TaskStore | None = None,
    card: dict | None = None,
    agents: list | None = None,
    public_url: str | None = None,
    bearer_token: str | None = None,
) -> A2AServer:
    card_template = card if card is not None else load_json(CARD_PATH)
    agents_template = agents if agents is not None else load_json(AGENTS_PATH)
    service = A2AService(
        card_template,
        agents_template,
        client or ApifyClient(),
        store or TaskStore(),
    )
    service.bearer_token = (bearer_token if bearer_token is not None else os.environ.get("A2A_BEARER_TOKEN", "")).strip()
    resolved_public = public_url if public_url is not None else os.environ.get("A2A_PUBLIC_URL", "")
    return A2AServer((host, port), service, public_url=resolved_public)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="A2A v1.0 server for the Kleinanzeigen Jobs Scraper Apify Actor"
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument(
        "--actor", default=None, help="Apify Actor id (default benthepythondev~kleinanzeigen-jobs-scraper)"
    )
    parser.add_argument("--apify-base", default=None, help="Apify API base URL (default https://api.apify.com)")
    parser.add_argument("--max-run-timeout", type=float, default=None, help="seconds to wait for one Actor run")
    args = parser.parse_args(argv)

    client = ApifyClient(actor=args.actor, base_url=args.apify_base, timeout=args.max_run_timeout)
    httpd = create_server(args.host, args.port, client=client)
    print(f"Kleinanzeigen Jobs Scraper A2A server on http://{args.host}:{args.port}")
    print(f"Agent Card: http://{args.host}:{args.port}/.well-known/agent-card.json")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
