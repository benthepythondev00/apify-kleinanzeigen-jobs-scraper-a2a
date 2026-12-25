# Kleinanzeigen Jobs Scraper A2A Agent

A self-hostable [Agent-to-Agent (A2A) protocol v1.0](https://a2a-protocol.org/latest/) Agent Card and JSON-RPC 2.0 server for the public [Kleinanzeigen Jobs Scraper Apify Actor](https://apify.com/benthepythondev/kleinanzeigen-jobs-scraper). AI agents discover the card at `/.well-known/agent-card.json`, read its two skills, and send tasks to `POST /a2a`. The server runs the Apify Actor, maps the response to A2A task artifacts, and returns normalized Kleinanzeigen.de local job ads or a deterministic search summary.

The Actor scrapes public Stellenangebote (Jobs) on kleinanzeigen.de, Germany's largest classifieds marketplace, and captures local, SME, trade, care, hospitality, logistics and mini-job inventory that never appears on corporate ATS boards. Each row carries the ad id, title, listing URL, full description, company, job category, employment type (Vollzeit, Teilzeit, Minijob), experience level, salary in EUR with its pay period when stated, price, postal code (PLZ), city, posting date, image URL, detail attributes and scrape timestamp. The Actor runs through an Apify Residential DE proxy by default because Kleinanzeigen blocks datacenter IPs. When no ads match, the Actor pushes a `status: "no_results"` marker row and ends SUCCEEDED, which the server turns into a completed task with `count: 0` and a `note`.

Everything uses the Python standard library (Python 3.9 or newer). There are no third-party dependencies.

## What is in this repository?

| File | Purpose |
| --- | --- |
| `server.py` | A2A v1.0 HTTP server: `GET /.well-known/agent-card.json`, `GET /.well-known/agents.json`, `POST /a2a` (JSON-RPC 2.0), `GET /health`. |
| `agent-card.json` | Committed A2A v1.0 Agent Card for the Kleinanzeigen Jobs Scraper agent. |
| `agents.json` | `agents.json` catalog entry (array format) with the agent's two capabilities and JSON Schemas. |
| `data/kleinanzeigen-jobs-scraper-actor.json` | Snapshot of the live Apify Store metadata used to build the card. |
| `scripts/generate_card.py` | Regenerates the card, catalog and snapshot from the public Apify Store API (`--write`, `--check`). |
| `tests/test_server.py` | Offline test suite: card schema, JSON-RPC methods, task lifecycle, cancellation, auth, text intent parsing, input validation, summary math and a local mock of the Apify API. |
| `Dockerfile` | Container entry point for the server. |

## How do I run the server locally?

```bash
git clone https://github.com/benthepythondev00/apify-kleinanzeigen-jobs-scraper-a2a.git
cd apify-kleinanzeigen-jobs-scraper-a2a
python3 -m unittest discover -s tests -v

export APIFY_TOKEN=<your Apify API token>
export A2A_PUBLIC_URL=https://your-agent-host.example
python3 server.py --host 127.0.0.1 --port 8787
```

`GET /health` returns `{"status": "healthy"}`. The Agent Card is served at
`http://127.0.0.1:8787/.well-known/agent-card.json`.

## Which environment variables are required?

| Variable | Required | Purpose |
| --- | --- | --- |
| `APIFY_TOKEN` | yes for searches | Apify API token used to run `benthepythondev/kleinanzeigen-jobs-scraper`. |
| `A2A_PUBLIC_URL` | recommended | Public HTTPS origin baked into the served card and catalog URLs. |
| `A2A_BEARER_TOKEN` | when exposed publicly | When set, `POST /a2a` requires `Authorization: Bearer <token>` and the served card declares the bearer scheme. |
| `APIFY_BASE_URL` | no | Override the Apify API base (default `https://api.apify.com`). |
| `A2A_ACTOR_ID` | no | Override the Actor id (default `benthepythondev~kleinanzeigen-jobs-scraper`). |
| `A2A_RUN_TIMEOUT` | no | Seconds to wait for one Actor run (default `240`). |

The committed `agent-card.json` and `agents.json` use the RFC 2606 reserved host `https://apify-kleinanzeigen-jobs-scraper-a2a.example.com` as the deployment placeholder. The server replaces that origin at request time with `A2A_PUBLIC_URL` (or the request `Host` header), so the card served at `/.well-known/agent-card.json` always advertises the real endpoint. If you deploy at `https://agent.example.org`, set `A2A_PUBLIC_URL=https://agent.example.org` and the served interface URL becomes `https://agent.example.org/a2a`.

## What is in the Agent Card?

The card at `GET /.well-known/agent-card.json` follows the A2A v1.0 AgentCard shape:

- `supportedInterfaces`: one JSON-RPC interface (`protocolBinding: "JSONRPC"`, `protocolVersion: "1.0"`) at `/a2a`.
- `provider`: `benthepythondev`, `https://apify.com/benthepythondev`.
- `documentationUrl` and skill links: the live product page on apify.com.
- `capabilities`: `streaming`, `pushNotifications` and `extendedAgentCard` are `false`.
- `skills`: `kleinanzeigen.search_jobs` and `kleinanzeigen.job_summary`.
- Caching headers: `Cache-Control: public, max-age=3600` and an `ETag` (conditional `If-None-Match` returns 304).
- `iconUrl`: the live Actor icon from the Store snapshot.

The same server serves `GET /.well-known/agents.json`, an array-based multi-agent catalog entry with each capability's `input_schema` and `output_schema` (see [agents.json spec](https://www.a2a-registry.org/resources/agents-json-spec)).

## Which skills does the agent expose?

### `kleinanzeigen.search_jobs`

Queries Kleinanzeigen.de job ads through the Apify Actor and returns one structured row per listing. The input maps to the Apify Actor input schema:

| Field | Type | Default | Notes |
| --- | --- | --- | --- |
| `keyword` | string | `""` | Optional German job role or title keyword matched against listing titles, such as `fahrer`, `pflegekraft`, `erzieher` or `aushilfe`. Up to 200 characters. Blank returns every local job in the location. |
| `locationCode` | string | `berlin` | German postal code (PLZ, such as `10115`) or city name such as `berlin`, `münchen` or `hamburg`. City names are resolved to the Kleinanzeigen location id by the Actor. Omitted with no `startUrls` uses `berlin`, the Actor input schema default; pass an empty string to scan all of Germany. Up to 120 characters. |
| `radiusKm` | integer | `0` | Search radius around `locationCode`, 0 to 200 km. Ignored when `startUrls` supplies exact search URLs. |
| `startUrls` | array of strings | none | Up to 20 exact kleinanzeigen.de jobs-search URLs, such as `https://www.kleinanzeigen.de/s-jobs/berlin/c102l3331`. Only http or https URLs on `kleinanzeigen.de` or `www.kleinanzeigen.de` are accepted. Blank entries are ignored and duplicates are removed. |
| `employmentType` | string | `""` | Optional case-insensitive filter on the listing employment type (Art der Anstellung), such as `Vollzeit`, `Teilzeit` or `Minijob`. Up to 80 characters. Requires `fetchDetails: true` because the field comes from the detail page. |
| `fetchDetails` | boolean | `true` | Open each listing detail page to extract `full_description`, `company`, `attributes`, `employment_type`, `experience`, `salary_eur` and `salary_period`. Turn off for faster, cheaper card-only rows. |
| `maxResults` | integer | `10` | 1 to 5000 job listings returned. Default 10 matches the Actor input schema default and Store example input. |

Output artifact: JSON with `skill`, `input`, `count`, `items`, `runId`, `datasetId` and `source` (the apify.com product URL), plus a plain-text summary part. Row fields:

| Field | Type | Description |
| --- | --- | --- |
| `ad_id` | string | Kleinanzeigen ad id from the listing card, for example `1815601174`. |
| `url` | string | Direct kleinanzeigen.de listing URL. |
| `title` | string | Listing title shown on the search card. |
| `description` | string | Short card description when present. |
| `full_description` | string or null | Full ad text from the detail page when `fetchDetails` is true. |
| `company` | string or null | Employer or contact name from the detail contact section when `fetchDetails` is true. |
| `attributes` | object | Detail attributes such as `Art`, `Arbeitszeit`, `Stundenlohn`, `Gehalt` and `Berufserfahrung` when `fetchDetails` is true. |
| `employment_type` | string or null | Employment type mapped from Arbeitszeit or Anstellung, for example `Vollzeit`, `Teilzeit` or `Minijob`. |
| `job_category` | string or null | Job category mapped from the detail Art attribute, for example `Fahrer/-in` or `Erzieher/-in`. |
| `experience` | string or null | Experience level from Berufserfahrung, for example `Mit Berufserfahrung` or `Ohne Berufserfahrung`. |
| `salary_eur` | number or null | Positive hourly, monthly or yearly pay in EUR parsed from Stundenlohn, Gehalt or the ad text; null when no figure is stated. |
| `salary_period` | string or null | `hour`, `month`, `year` or null. |
| `price` | number or null | Card price parsed by the listing parser when the ad shows a EUR figure. |
| `price_type` | string | `FIXED`, `NEGOTIABLE`, `FREE` or `ON_REQUEST`. |
| `plz` | string or null | German 5-digit postal code from the card location. |
| `city` | string | City or district shown on the card, for example `Tempelhof` or `Mitte`. |
| `location` | string | Raw location line from the card, for example `10115 Mitte`. |
| `posted_date` | string or null | Posting label or date shown on the card, for example `Heute, 22:00`, `Gestern` or `23.06.2026`, when present. |
| `image_url` | string or null | Listing image URL when the card carries one. |
| `scraped_at` | string | ISO 8601 UTC timestamp from the Actor run. |

Notes from the Actor's documented behavior:

- `locationCode` accepts a 5-digit PLZ or a city name. The Actor builds `https://www.kleinanzeigen.de/s-jobs/<location>/c102l<id>r<radius>` and resolves city names through `https://www.kleinanzeigen.de/s-ort-empfehlungen.json`. When `startUrls` is supplied, the Actor walks those URLs instead of building one from `locationCode` and `radiusKm`; `keyword` and `employmentType` still filter the returned listings.
- `keyword` is matched case-insensitively against every token of the listing title, so all keyword tokens must appear in the title.
- The Actor opens each detail page when `fetchDetails` is true and sleeps `delaySeconds` (0.6 seconds by default) between requests. `employment_type`, `experience`, `salary_eur`, `salary_period`, `company`, `full_description` and `attributes` come from the detail page, so they are null when `fetchDetails` is false.
- The Actor runs with the default Apify Residential DE proxy configuration (`useApifyProxy: true`, group `RESIDENTIAL`, country `DE`). Residential proxy traffic has its own Apify proxy cost beyond per-event Actor charges.
- When no ads match, the Actor pushes one `{"status": "no_results", "message": "The run finished and found no results for this input."}` row and ends SUCCEEDED. The server drops the marker and completes the task with `count: 0`, `items: []` and the marker message in `note`. A run that ends FAILED, ABORTED or TIMED-OUT produces a failed task carrying the Apify run message; no rows are invented.
- The server collects at most 10,000 rows from the run dataset. Rows reflect public kleinanzeigen.de ads at run time. Verify consequential hiring, salary or contact decisions against the linked Kleinanzeigen listing.

### `kleinanzeigen.job_summary`

Runs the same search and computes aggregates from the returned rows only:

- `job_count`, `unique_job_count` (deduplicated on `ad_id`, falling back to `url`)
- `company_count` and `by_company` (top 15, sorted by count then name)
- `city_count` and `by_city` (top 15)
- `plz_count` and `by_plz` (top 15)
- `employment_type_count` and `by_employment_type` (top 15)
- `job_category_count` and `by_job_category` (top 15)
- `experience_count` and `by_experience` (top 15)
- `posted_date_count` and `by_posted_date` (top 15)
- `salary_period_count` and `by_salary_period` (top 15)
- `salary_disclosed_count`, `salary_disclosure_rate` and `average_salary_eur_by_period` (hourly, monthly and yearly averages kept separate)
- `with_company_count`, `with_city_count`, `with_plz_count`, `with_employment_type_count`, `with_job_category_count`, `with_experience_count`, `with_salary_count`, `with_salary_period_count`, `with_posted_date_count`, `with_url_count`, `with_full_description_count`, `with_image_url_count`, `with_attributes_count`
- `note` reminding that counts are returned rows at run time, that missing values stay null and are excluded from counts, and that `unique_job_count` deduplicates on `ad_id` with `url` as fallback

No trend, salary estimate or hiring conclusion is estimated or invented. Rows without a value for a field are left out of that field's count, and pay periods are never mixed in one average.

## How do I call the JSON-RPC endpoint?

Send JSON-RPC 2.0 requests to `POST /a2a` with the A2A `A2A-Version: 1.0` header. Methods implemented:
`SendMessage`, `GetTask`, `ListTasks`, `CancelTask`. Unsupported capabilities return the A2A error codes:
`-32004` for streaming and extended card requests, `-32003` for push notification configuration, `-32001` for unknown tasks, `-32002` for canceling a finished task, `-32009` for an unsupported `A2A-Version`.

Search example:

```bash
curl -s -X POST http://127.0.0.1:8787/a2a \
  -H 'Content-Type: application/json' \
  -H 'A2A-Version: 1.0' \
  -d '{
    "jsonrpc": "2.0",
    "id": 1,
    "method": "SendMessage",
    "params": {
      "message": {
        "messageId": "msg-1",
        "role": "ROLE_USER",
        "parts": [
          {"data": {"keyword": "Fahrer", "locationCode": "berlin", "radiusKm": 20, "maxResults": 10}}
        ]
      }
    }
  }'
```

The response is `{"result": {"task": {...}}}` with `status.state` set to `TASK_STATE_COMPLETED` and the rows in `artifacts[0].parts[0].data`. A plain-text part also works: `Search Kleinanzeigen for Fahrer jobs in Berlin, maxResults 5` maps to `keyword="Fahrer"`, `locationCode="Berlin"` and `maxResults=5`, `Find 10 Teilzeit jobs in München` maps to `employmentType="Teilzeit"`, `locationCode="München"` and `maxResults=10`, and `List jobs` uses the default input. Add `configuration.returnImmediately: true` to return the task before the Actor finishes, then poll `GetTask` or call `CancelTask`.

Summary example: include `"skill": "kleinanzeigen.job_summary"` in the data part, or write a request such as `Summarize Kleinanzeigen jobs for Fahrer in Berlin` or `Job stats for Pflegekraft in München, maxResults 15`.

A task is kept in process memory (last 500 tasks) and is not persisted across restarts. Use `historyLength` and `includeArtifacts` on `GetTask` and `ListTasks` to control response size.

## How do I deploy the server?

Run behind an HTTPS reverse proxy and set `A2A_PUBLIC_URL` to the public origin. Set `A2A_BEARER_TOKEN` whenever the endpoint is reachable from the public internet, because every request runs the paid Apify Actor on the server's Apify account.

```bash
docker build -t kleinanzeigen-jobs-a2a .
docker run --rm -p 8787:8787 \
  -e APIFY_TOKEN=<your Apify token> \
  -e A2A_PUBLIC_URL=https://your-agent-host.example \
  -e A2A_BEARER_TOKEN=<random token> \
  kleinanzeigen-jobs-a2a
```

## How do agents discover the card?

- Agent Card: `https://<your-host>/.well-known/agent-card.json`
- Multi-agent catalog: `https://<your-host>/.well-known/agents.json`
- Public A2A registries can index the card URL once the server is reachable; the A2A protocol discovery guide lists well-known URI and registry mechanisms: https://a2a-protocol.org/latest/topics/agent-discovery/

## How do I keep the card current?

```bash
python3 scripts/generate_card.py --check   # compares live Apify Store metadata with the committed files
python3 scripts/generate_card.py --write   # refreshes data/kleinanzeigen-jobs-scraper-actor.json, agent-card.json and agents.json
```

The generator reads the public Apify Store API and needs no key. `--check` exits non-zero if the Actor title, description, version, icon, categories, pricing model or example input drifts from the committed snapshot.

## What does the Actor cost?

The Kleinanzeigen Jobs Scraper Actor is pay-per-event on Apify. In the committed snapshot of the live Store metadata (Actor version 0.1.23, 288 total runs, 10 users all time, 1 user in the last 30 days, 1 succeeded run and 0 failed runs in the last 30 days), the Actor Start event is $0.00005 per event on the Free plan (one event per GB of memory, minimum one event), and each dataset item is $0.005 per job on the Free plan; paid Apify plans receive tiered discounts ($0.000045 and $0.0045 on Bronze, $0.0000425 and $0.00425 on Silver, $0.00004 and $0.004 on Gold). Each returned job row is pushed as one dataset item, so a run start plus one event per job is the usual charge, plus Apify Residential DE proxy traffic. Live prices, plan discounts, limits and terms are on the product page:
https://apify.com/benthepythondev/kleinanzeigen-jobs-scraper

## Who maintains this project?

This project is an independent A2A wrapper around the public Apify Actor. It is not endorsed by Apify or by Kleinanzeigen.de. The Actor page on apify.com is the authoritative source for pricing and terms. Job listings come from public kleinanzeigen.de search pages; verify hiring, salary, contact and company details against the linked Kleinanzeigen listing.

## License

MIT. See `LICENSE`.
