#!/usr/bin/env python3
"""Generate the A2A v1.0 Agent Card, agents.json catalog and Actor snapshot for the Kleinanzeigen Jobs Scraper.

Reads the public Apify Store API (no key required):
    GET https://api.apify.com/v2/acts/benthepythondev~kleinanzeigen-jobs-scraper

Usage:
    python3 scripts/generate_card.py --write
    python3 scripts/generate_card.py --check

--write regenerates data/kleinanzeigen-jobs-scraper-actor.json, agent-card.json and agents.json.
--check compares live Store metadata with the committed files and exits non-zero on drift.
Use --base-url (or A2A_PUBLIC_URL) to change the deployment origin baked into the files.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import pathlib
import urllib.error
import urllib.request
from datetime import datetime, timezone

ROOT = pathlib.Path(__file__).resolve().parents[1]
SNAPSHOT_PATH = ROOT / "data" / "kleinanzeigen-jobs-scraper-actor.json"
CARD_PATH = ROOT / "agent-card.json"
AGENTS_PATH = ROOT / "agents.json"

ACTOR_OWNER = "benthepythondev"
ACTOR_NAME = "kleinanzeigen-jobs-scraper"
ACTOR_API_URL = f"https://api.apify.com/v2/acts/{ACTOR_OWNER}~{ACTOR_NAME}"
ACTOR_PRODUCT_URL = f"https://apify.com/{ACTOR_OWNER}/{ACTOR_NAME}"
PROVIDER_ORG = "benthepythondev"
PROVIDER_URL = f"https://apify.com/{ACTOR_OWNER}"
REPO_URL = "https://github.com/benthepythondev00/apify-kleinanzeigen-jobs-scraper-a2a"
DEFAULT_BASE_URL = "https://apify-kleinanzeigen-jobs-scraper-a2a.example.com"
A2A_PATH = "/a2a"
CARD_VERSION = "1.0.0"

SKILL_SEARCH_ID = "kleinanzeigen.search_jobs"
SKILL_SUMMARY_ID = "kleinanzeigen.job_summary"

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
DEFAULT_PROXY_CONFIGURATION = {
    "useApifyProxy": True,
    "apifyProxyGroups": ["RESIDENTIAL"],
    "apifyProxyCountry": "DE",
}


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _fetch_json(url: str) -> dict:
    request = urllib.request.Request(
        url,
        method="GET",
        headers={
            "Accept": "application/json",
            "User-Agent": "kleinanzeigen-jobs-a2a-generator/1.0",
            "X-IE-Probe": "1",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def fetch_actor() -> dict:
    payload = _fetch_json(ACTOR_API_URL)
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict) or data.get("name") != ACTOR_NAME:
        raise RuntimeError(f"unexpected Apify Store response for {ACTOR_API_URL}")
    return data


def _current_pricing(actor: dict) -> dict:
    infos = actor.get("pricingInfos") or []
    if not infos:
        return {"model": "UNKNOWN", "events": []}
    current = infos[-1]
    events = []
    for key, event in (current.get("pricingPerEvent") or {}).get("actorChargeEvents", {}).items():
        tiered = event.get("eventTieredPricingUsd") or {}
        free_tier = tiered.get("FREE") or {}
        price = free_tier.get("tieredEventPriceUsd")
        if price is None:
            price = event.get("eventPriceUsd")
        events.append(
            {
                "key": key,
                "title": event.get("eventTitle") or key,
                "description": event.get("eventDescription") or "",
                "price_usd_free": price,
                "primary": bool(event.get("isPrimaryEvent")),
                "one_time": bool(event.get("isOneTimeEvent")),
            }
        )
    events.sort(key=lambda e: (not e["one_time"], e["key"]))
    return {"model": current.get("pricingModel") or "UNKNOWN", "events": events}


def _latest_version(actor: dict) -> str:
    latest = (actor.get("taggedBuilds") or {}).get("latest") or {}
    build = str(latest.get("buildNumber") or "").strip()
    if build and build.count(".") == 2:
        return build
    return CARD_VERSION


def _example_input(actor: dict) -> dict:
    raw = (actor.get("exampleRunInput") or {}).get("body") or "{}"
    try:
        parsed = json.loads(raw)
    except ValueError:
        parsed = {}
    return parsed if isinstance(parsed, dict) else {}


def snapshot_from_actor(actor: dict) -> dict:
    stats = actor.get("stats") or {}
    return {
        "actor": f"{ACTOR_OWNER}/{ACTOR_NAME}",
        "actor_id": actor.get("id"),
        "name": actor.get("name"),
        "title": actor.get("title"),
        "username": actor.get("username"),
        "description": actor.get("description"),
        "categories": actor.get("categories") or [],
        "picture_url": actor.get("pictureUrl") or "",
        "store_url": ACTOR_PRODUCT_URL,
        "version": _latest_version(actor),
        "pricing": _current_pricing(actor),
        "example_input": _example_input(actor),
        "stats": {
            "total_runs": stats.get("totalRuns"),
            "total_users": stats.get("totalUsers"),
            "users_30d": stats.get("totalUsers30Days"),
        },
        "generated_at": _now(),
    }


def _input_schema() -> dict:
    return {
        "type": "object",
        "properties": {
            "keyword": {
                "type": "string",
                "maxLength": MAX_KEYWORD_LENGTH,
                "default": "",
                "description": (
                    "Optional German job role or title keyword matched against each listing title, for example "
                    "fahrer, pflegekraft, erzieher or aushilfe. Up to 200 characters. Omitted or blank returns every "
                    "local job in the location, matching the Actor default."
                ),
            },
            "locationCode": {
                "type": "string",
                "maxLength": MAX_LOCATION_LENGTH,
                "default": DEFAULT_LOCATION,
                "description": (
                    "German postal code (PLZ, for example 10115) or city name (for example berlin, muenchen or "
                    "hamburg). City names are resolved to the Kleinanzeigen location id by the Actor. Omitted with no "
                    "startUrls uses berlin, the Actor input schema default; pass an empty string to scan all of "
                    "Germany."
                ),
            },
            "radiusKm": {
                "type": "integer",
                "minimum": 0,
                "maximum": MAX_RADIUS_KM,
                "default": DEFAULT_RADIUS_KM,
                "description": (
                    "Search radius around locationCode in kilometers, 0 to 200. Default 0. Ignored when startUrls "
                    "supplies exact search URLs."
                ),
            },
            "startUrls": {
                "type": "array",
                "items": {"type": "string", "maxLength": MAX_START_URL_LENGTH},
                "maxItems": MAX_START_URLS,
                "description": (
                    "Optional list of up to 20 exact kleinanzeigen.de jobs-search URLs, for example "
                    "https://www.kleinanzeigen.de/s-jobs/berlin/c102l3331. Only http or https URLs on "
                    "kleinanzeigen.de or www.kleinanzeigen.de are accepted. When supplied, the Actor uses these "
                    "search URLs instead of building one from locationCode and radiusKm; keyword and employmentType "
                    "still filter the returned listings."
                ),
            },
            "employmentType": {
                "type": "string",
                "maxLength": MAX_EMPLOYMENT_TYPE_LENGTH,
                "default": "",
                "description": (
                    "Optional case-insensitive filter on the listing's employment type (Art der Anstellung), for "
                    "example Vollzeit, Teilzeit or Minijob. Omitted or blank returns all employment types."
                ),
            },
            "fetchDetails": {
                "type": "boolean",
                "default": DEFAULT_FETCH_DETAILS,
                "description": (
                    "Open each listing detail page to extract the full description, employment type, salary, "
                    "experience, company and attributes. Default true. Turning it off is faster and cheaper but "
                    "returns only card fields such as title, city, posted date and url."
                ),
            },
            "maxResults": {
                "type": "integer",
                "minimum": 1,
                "maximum": MAX_RESULTS,
                "default": DEFAULT_MAX_RESULTS,
                "description": (
                    "Maximum job listings returned, 1 to 5000. Default 10, matching the Actor input schema default "
                    "and Store example input."
                ),
            },
        },
        "additionalProperties": False,
        "required": [],
    }


def _search_output_schema() -> dict:
    return {
        "type": "object",
        "properties": {
            "skill": {"type": "string"},
            "input": {"type": "object"},
            "count": {"type": "integer"},
            "items": {
                "type": "array",
                "items": {
                    "type": "object",
                    "description": (
                        "One Kleinanzeigen job row with fields ad_id, url, title, description, price, price_type, "
                        "plz, city, location, posted_date, image_url, scraped_at, full_description, company, "
                        "attributes, employment_type, job_category, experience, salary_eur and salary_period. "
                        "full_description, company and attributes appear only when fetchDetails opens the detail "
                        "page; missing values are null. salary_eur is a number when the ad states a positive hourly, "
                        "monthly or yearly pay, and salary_period is hour, month, year or null."
                    ),
                },
            },
            "runId": {"type": "string"},
            "datasetId": {"type": "string"},
            "source": {"type": "string"},
            "note": {"type": "string"},
        },
    }


def _summary_output_schema() -> dict:
    return {
        "type": "object",
        "properties": {
            "skill": {"type": "string"},
            "input": {"type": "object"},
            "count": {"type": "integer"},
            "items": {"type": "array", "items": {"type": "object"}},
            "summary": {
                "type": "object",
                "properties": {
                    "job_count": {"type": "integer"},
                    "unique_job_count": {"type": "integer"},
                    "company_count": {"type": "integer"},
                    "by_company": {"type": "object"},
                    "city_count": {"type": "integer"},
                    "by_city": {"type": "object"},
                    "plz_count": {"type": "integer"},
                    "by_plz": {"type": "object"},
                    "employment_type_count": {"type": "integer"},
                    "by_employment_type": {"type": "object"},
                    "job_category_count": {"type": "integer"},
                    "by_job_category": {"type": "object"},
                    "experience_count": {"type": "integer"},
                    "by_experience": {"type": "object"},
                    "posted_date_count": {"type": "integer"},
                    "by_posted_date": {"type": "object"},
                    "salary_period_count": {"type": "integer"},
                    "by_salary_period": {"type": "object"},
                    "salary_disclosed_count": {"type": "integer"},
                    "salary_disclosure_rate": {"type": ["number", "null"]},
                    "average_salary_eur_by_period": {"type": "object"},
                    "with_company_count": {"type": "integer"},
                    "with_city_count": {"type": "integer"},
                    "with_plz_count": {"type": "integer"},
                    "with_employment_type_count": {"type": "integer"},
                    "with_job_category_count": {"type": "integer"},
                    "with_experience_count": {"type": "integer"},
                    "with_salary_count": {"type": "integer"},
                    "with_salary_period_count": {"type": "integer"},
                    "with_posted_date_count": {"type": "integer"},
                    "with_url_count": {"type": "integer"},
                    "with_full_description_count": {"type": "integer"},
                    "with_image_url_count": {"type": "integer"},
                    "with_attributes_count": {"type": "integer"},
                    "note": {"type": "string"},
                },
            },
            "runId": {"type": "string"},
            "datasetId": {"type": "string"},
            "source": {"type": "string"},
            "note": {"type": "string"},
        },
    }


def _skills() -> list[dict]:
    return [
        {
            "id": SKILL_SEARCH_ID,
            "name": "Search German local job ads on Kleinanzeigen by role, city or PLZ, radius and employment type",
            "description": (
                "Scrape public Kleinanzeigen.de Stellenangebote (Jobs) through the Apify Actor and return one "
                "structured row per local job ad, including SME, trade, care, hospitality, logistics and mini-job "
                "inventory missing from corporate ATS boards. Maps directly to the Apify Actor input schema: keyword "
                "(optional role, up to 200 characters), locationCode (German PLZ or city name, default berlin; empty "
                "string scans all of Germany), radiusKm (0 to 200, default 0), startUrls (up to 20 kleinanzeigen.de "
                "jobs-search URLs, which override locationCode and radiusKm), employmentType (optional Vollzeit, "
                "Teilzeit, Minijob filter), fetchDetails (boolean, default true, opens detail pages for description, "
                "employment type, salary, experience and company) and maxResults (1 to 5000, default 10). Rows carry "
                "ad_id, title, url, description, full_description, company, job_category, employment_type, "
                "experience, salary_eur, salary_period, price, price_type, city, plz, location, posted_date, "
                "image_url, attributes and scraped_at. An empty run completes with count 0 and a no_results note; a "
                "failed run returns a failed task with the run message."
            ),
            "tags": [
                "kleinanzeigen",
                "kleinanzeigen-de",
                "germany-jobs",
                "german-jobs",
                "local-jobs",
                "stellenangebote",
                "stellenanzeigen",
                "minijob",
                "teilzeit",
                "vollzeit",
                "job-search",
                "recruiting",
                "lead-generation",
                "apify",
                "web-scraping",
            ],
            "examples": [
                "Search Kleinanzeigen for Fahrer jobs in Berlin, maxResults 25",
                "Find 10 Teilzeit jobs in München",
                "{\"keyword\": \"pflegekraft\", \"locationCode\": \"10115\", \"radiusKm\": 20, \"maxResults\": 10}",
            ],
            "inputModes": ["application/json", "text/plain"],
            "outputModes": ["application/json", "text/plain"],
        },
        {
            "id": SKILL_SUMMARY_ID,
            "name": "Summarize Kleinanzeigen local job ads by company, city, PLZ, employment type, category and salary",
            "description": (
                "Run the same Kleinanzeigen jobs search and return deterministic aggregates computed only from the "
                "returned rows: job_count, unique_job_count, company/city/plz/employment_type/job_category/"
                "experience/posted_date/salary_period counts (top 15 each), salary_disclosed_count, "
                "salary_disclosure_rate, average_salary_eur_by_period (hourly, monthly and yearly averages are kept "
                "separate), coverage counts for company, city, plz, employment type, job category, experience, "
                "salary, salary period, posted date, url, full description, image and attributes, plus a note. No "
                "figure is estimated or invented; counts are job ads returned at run time, not total Kleinanzeigen "
                "openings."
            ),
            "tags": [
                "kleinanzeigen",
                "kleinanzeigen-de",
                "germany-jobs",
                "german-jobs",
                "local-jobs",
                "job-statistics",
                "hiring-data",
                "company-analysis",
                "location-analysis",
                "salary-data",
                "employment-type-analysis",
                "apify",
            ],
            "examples": [
                "Summarize Kleinanzeigen jobs for Fahrer in Berlin",
                "Job stats for Pflegekraft in München, maxResults 25",
                "{\"skill\": \"kleinanzeigen.job_summary\", \"keyword\": \"fahrer\", \"locationCode\": \"berlin\", \"maxResults\": 25}",
            ],
            "inputModes": ["application/json", "text/plain"],
            "outputModes": ["application/json", "text/plain"],
        },
    ]


def build_card(snapshot: dict, base_url: str) -> dict:
    clean = (base_url or DEFAULT_BASE_URL).rstrip("/")
    card = {
        "name": snapshot["title"],
        "description": snapshot["description"],
        "supportedInterfaces": [
            {"url": clean + A2A_PATH, "protocolBinding": "JSONRPC", "protocolVersion": "1.0"}
        ],
        "provider": {"organization": PROVIDER_ORG, "url": PROVIDER_URL},
        "version": snapshot["version"],
        "documentationUrl": snapshot["store_url"],
        "capabilities": {"streaming": False, "pushNotifications": False, "extendedAgentCard": False},
        "defaultInputModes": ["application/json", "text/plain"],
        "defaultOutputModes": ["application/json", "text/plain"],
        "skills": _skills(),
    }
    if snapshot.get("picture_url"):
        card["iconUrl"] = snapshot["picture_url"]
    return card


def build_agents(snapshot: dict, base_url: str) -> list[dict]:
    clean = (base_url or DEFAULT_BASE_URL).rstrip("/")
    input_schema = _input_schema()
    return [
        {
            "name": snapshot["title"],
            "description": snapshot["description"],
            "url": clean + A2A_PATH,
            "version": snapshot["version"],
            "capabilities": [
                {
                    "name": "search_jobs",
                    "description": (
                        "Query Kleinanzeigen.de local job ads and return job rows with ad_id, title, url, "
                        "description, full_description, company, job_category, employment_type, experience, "
                        "salary_eur, salary_period, price, price_type, city, plz, location, posted_date, image_url "
                        "and attributes."
                    ),
                    "input_schema": input_schema,
                    "output_schema": _search_output_schema(),
                },
                {
                    "name": "job_summary",
                    "description": (
                        "Aggregate returned Kleinanzeigen job rows into company, city, PLZ, employment type, "
                        "job category, experience, posted date and salary period counts, salary disclosure rate, "
                        "per-period average salary and coverage counts."
                    ),
                    "input_schema": input_schema,
                    "output_schema": _summary_output_schema(),
                },
            ],
            "authentication": {"type": "none"},
            "logo_url": snapshot.get("picture_url", ""),
            "agent_card_url": clean + "/.well-known/agent-card.json",
            "documentation_url": snapshot["store_url"],
        }
    ]


def _dump(path: pathlib.Path, payload) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _stable_snapshot(snapshot: dict) -> dict:
    data = copy.deepcopy(snapshot)
    data.pop("generated_at", None)
    data.pop("stats", None)
    return data


def _committed_base_url() -> str:
    if CARD_PATH.is_file():
        try:
            card = json.loads(CARD_PATH.read_text(encoding="utf-8"))
            url = (card.get("supportedInterfaces") or [{}])[0].get("url") or ""
            if url.endswith(A2A_PATH):
                return url[: -len(A2A_PATH)]
        except ValueError:
            pass
    return os.environ.get("A2A_PUBLIC_URL") or DEFAULT_BASE_URL


def write_all(base_url: str | None = None) -> dict:
    base = (base_url or os.environ.get("A2A_PUBLIC_URL") or _committed_base_url()).rstrip("/")
    snapshot = snapshot_from_actor(fetch_actor())
    _dump(SNAPSHOT_PATH, snapshot)
    _dump(CARD_PATH, build_card(snapshot, base))
    _dump(AGENTS_PATH, build_agents(snapshot, base))
    return snapshot


def check(base_url: str | None = None) -> tuple[bool, str]:
    base = (base_url or _committed_base_url()).rstrip("/")
    live = snapshot_from_actor(fetch_actor())
    committed = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    card = json.loads(CARD_PATH.read_text(encoding="utf-8"))
    agents = json.loads(AGENTS_PATH.read_text(encoding="utf-8"))

    problems = []
    if _stable_snapshot(live) != _stable_snapshot(committed):
        for key in sorted(set(_stable_snapshot(live)) | set(_stable_snapshot(committed))):
            if _stable_snapshot(live).get(key) != _stable_snapshot(committed).get(key):
                problems.append(f"snapshot field drift: {key}")
    if card != build_card(live, base):
        problems.append("agent-card.json does not match live Store metadata")
    if agents != build_agents(live, base):
        problems.append("agents.json does not match live Store metadata")
    if problems:
        return False, "FAILED: " + "; ".join(problems)
    return True, (
        f"ok: {live['title']} v{live['version']} matches the committed snapshot, "
        f"agent-card.json and agents.json (base {base})"
    )


def validate_card(card: dict) -> list[str]:
    errors = []
    for field in ("name", "description", "version"):
        if not isinstance(card.get(field), str) or not card[field].strip():
            errors.append(f"missing required field: {field}")
    interfaces = card.get("supportedInterfaces")
    if not isinstance(interfaces, list) or not interfaces:
        errors.append("supportedInterfaces must be a non-empty array")
    else:
        first = interfaces[0]
        if not isinstance(first, dict):
            errors.append("supportedInterfaces[0] must be an object")
        else:
            if not str(first.get("url", "")).startswith("https://"):
                errors.append("supportedInterfaces[0].url must be an https URL")
            if first.get("protocolBinding") != "JSONRPC":
                errors.append("supportedInterfaces[0].protocolBinding must be JSONRPC")
            if first.get("protocolVersion") != "1.0":
                errors.append("supportedInterfaces[0].protocolVersion must be 1.0")
    provider = card.get("provider")
    if not isinstance(provider, dict) or not provider.get("organization") or not provider.get("url"):
        errors.append("provider.organization and provider.url are required")
    caps = card.get("capabilities")
    if not isinstance(caps, dict) or not all(
        isinstance(caps.get(k), bool) for k in ("streaming", "pushNotifications", "extendedAgentCard")
    ):
        errors.append("capabilities must declare streaming, pushNotifications and extendedAgentCard booleans")
    for mode_field in ("defaultInputModes", "defaultOutputModes"):
        modes = card.get(mode_field)
        if not isinstance(modes, list) or not modes:
            errors.append(f"{mode_field} must be a non-empty array")
    skills = card.get("skills")
    if not isinstance(skills, list) or not skills:
        errors.append("skills must be a non-empty array")
    else:
        for idx, skill in enumerate(skills):
            if not isinstance(skill, dict):
                errors.append(f"skills[{idx}] must be an object")
                continue
            for key in ("id", "name", "description", "tags"):
                if not skill.get(key):
                    errors.append(f"skills[{idx}].{key} is required")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate A2A discovery files for the Kleinanzeigen Jobs Scraper"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true", help="regenerate the committed files from the live Store API")
    mode.add_argument("--check", action="store_true", help="verify the committed files match the live Store API")
    parser.add_argument(
        "--base-url", default=None, help="public deployment origin (default from agent-card.json or A2A_PUBLIC_URL)"
    )
    args = parser.parse_args(argv)

    if args.check:
        ok, message = check(args.base_url)
        print(message)
        return 0 if ok else 1

    snapshot = write_all(args.base_url)
    card = json.loads(CARD_PATH.read_text(encoding="utf-8"))
    errors = validate_card(card)
    if errors:
        print("generated card failed validation: " + "; ".join(errors))
        return 1
    print(
        f"wrote agent-card.json, agents.json and data/kleinanzeigen-jobs-scraper-actor.json for "
        f"{snapshot['title']} (v{snapshot['version']}, {len(card['skills'])} skills)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
