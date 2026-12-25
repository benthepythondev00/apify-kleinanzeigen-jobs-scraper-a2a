import http.server
import json
import pathlib
import sys
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import generate_card  # noqa: E402
import server  # noqa: E402

PRODUCT_URL = "https://apify.com/benthepythondev/kleinanzeigen-jobs-scraper"
FAILURE_KEYWORD = "force-failure"
EMPTY_KEYWORD = "no-such-jobs-xyz"
MARKER_KEYWORD = "marker-no-jobs"
SLOW_KEYWORD = "slow-jobs"

FIXTURE_ROWS = [
    {
        "ad_id": "1815601174",
        "url": "https://www.kleinanzeigen.de/s-anzeige/erzieher-innen-fuer-multiprofessionelle-tempelhofer-kita-gesucht-/1815601174-123-3409",
        "title": "Erzieher*innen für multiprofessionelle Tempelhofer Kita gesucht!",
        "description": "Für unsere 2019 eröffnete Kita Wunderkids Tempelhof mit 80 Kindern suchen wir Erzieher*innen (Teil-...",
        "price": None,
        "price_type": "ON_REQUEST",
        "plz": "12099",
        "city": "Tempelhof",
        "location": "12099 Tempelhof",
        "posted_date": None,
        "image_url": "https://img.kleinanzeigen.de/api/v1/prod-ads/images/d8/d8ff77cc-0d40-4eef-9ef9-35cd60690004?rule=$_2.AUTO",
        "scraped_at": "2026-12-22T21:04:53.172672+00:00",
        "full_description": "Für unsere 2019 eröffnete Kita Wunderkids Tempelhof mit 80 Kindern suchen wir Erzieher*innen.",
        "company": "Elvira Wabnik",
        "attributes": {
            "Stundenlohn": "0 €",
            "Art": "Erzieher/-in",
            "Berufserfahrung": "Ohne Berufserfahrung",
            "Arbeitszeit": "Teilzeit",
        },
        "employment_type": "Teilzeit",
        "job_category": "Erzieher/-in",
        "experience": "Ohne Berufserfahrung",
        "salary_eur": None,
        "salary_period": None,
    },
    {
        "ad_id": "3606067719",
        "url": "https://www.kleinanzeigen.de/s-anzeige/fahrscheinkontrolleur-m-w-d-bis-2-900-qu-berlin-mariendorf/3606067719-109-3408",
        "title": "Fahrscheinkontrolleur (m|w|d) | Bis 2.900 | Qu|Berlin Mariendorf",
        "description": "Fahrscheinkontrolleure (m/w/d) in Berlin gesucht.",
        "price": 2900,
        "price_type": "FIXED",
        "plz": "12105",
        "city": "Tempelhof",
        "location": "12105 Tempelhof",
        "posted_date": "Heute, 22:00",
        "image_url": None,
        "scraped_at": "2026-12-22T21:04:53.172672+00:00",
        "full_description": None,
        "company": "Theo Hage",
        "attributes": {"Art": "Weitere Berufe"},
        "employment_type": None,
        "job_category": "Weitere Berufe",
        "experience": None,
        "salary_eur": 2900,
        "salary_period": "month",
    },
    {
        "ad_id": "3601739721",
        "url": "https://www.kleinanzeigen.de/s-anzeige/-pizzabringer-sucht-pizzafahrer-mit-eigenem-fahrzeug/3601739721-110-26765",
        "title": "\"Pizzabringer\" sucht Pizzafahrer mit eigenem Fahrzeug",
        "description": "Lieferfahrer / Pizzafahrer (m/w/d) gesucht! Wir suchen zuverlässige Verstärkung für...",
        "price": None,
        "price_type": "ON_REQUEST",
        "plz": "13129",
        "city": "Blankenburg",
        "location": "13129 Blankenburg",
        "posted_date": None,
        "image_url": "https://img.kleinanzeigen.de/api/v1/prod-ads/images/d8/d8845122-49cc-4f25-b3a8-31555f151c11?rule=$_2.AUTO",
        "scraped_at": "2026-12-22T21:04:53.173126+00:00",
        "full_description": "Lieferfahrer / Pizzafahrer (m/w/d) gesucht! Wir suchen zuverlässige Verstärkung für unser Lieferteam in Berlin-Blankenburg.",
        "company": "Herr Boga",
        "attributes": {"Art": "Weitere Berufe"},
        "employment_type": None,
        "job_category": "Weitere Berufe",
        "experience": None,
        "salary_eur": None,
        "salary_period": None,
    },
    {
        "ad_id": "3533097685",
        "url": "https://www.kleinanzeigen.de/s-anzeige/fahrer-berlin/3533097685-102-3331",
        "title": "Fahrer (m/w/d) Vollzeit",
        "description": "Zuverlässiger Fahrer in Berlin gesucht.",
        "price": 16.5,
        "price_type": "FIXED",
        "plz": "10115",
        "city": "Mitte",
        "location": "10115 Mitte",
        "posted_date": "Gestern",
        "image_url": "https://img.kleinanzeigen.de/api/v1/prod-ads/images/aa/aa.jpg?rule=$_2.AUTO",
        "scraped_at": "2026-12-22T21:04:53.173126+00:00",
        "full_description": "Zuverlässiger Fahrer in Berlin gesucht. Vollzeit, 16,50 € Stundenlohn.",
        "company": "Spedition Müller GmbH",
        "attributes": {
            "Stundenlohn": "16,50 €",
            "Arbeitzeit": "Vollzeit",
            "Arbeitszeit": "Vollzeit",
            "Art": "Fahrer/-in",
            "Berufserfahrung": "Mit Berufserfahrung",
        },
        "employment_type": "Vollzeit",
        "job_category": "Fahrer/-in",
        "experience": "Mit Berufserfahrung",
        "salary_eur": 16.5,
        "salary_period": "hour",
    },
]

NO_RESULTS_FIXTURE = [{"status": "no_results", "message": "The run finished and found no results for this input."}]

DEFAULT_INPUT = {
    "keyword": "",
    "locationCode": "berlin",
    "radiusKm": 0,
    "fetchDetails": True,
    "maxResults": 10,
}


def expected_input(**fields):
    data = dict(DEFAULT_INPUT)
    data.update(fields)
    return data


class MockApify(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address):
        super().__init__(address, MockApifyHandler)
        self.lock = threading.Lock()
        self.actor_inputs = []
        self.runs = {}
        self.aborts = []
        self.counter = 0
        self.token = "test-token"


class MockApifyHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        return

    def _send(self, status, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self):
        query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        return query.get("token", [""])[0] == self.server.token

    def do_POST(self):
        if not self._authorized():
            return self._send(401, {"error": {"type": "unauthorized"}})
        path = urllib.parse.urlparse(self.path).path
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
        keyword = str(body.get("keyword") or "")
        if path == "/v2/acts/benthepythondev~kleinanzeigen-jobs-scraper/runs":
            with self.server.lock:
                self.server.counter += 1
                run_id = f"run-{self.server.counter}"
                dataset_id = f"ds-{self.server.counter}"
                status = "RUNNING"
                message = "Finished."
                marker = False
                empty = False
                if keyword == FAILURE_KEYWORD:
                    status = "FAILED"
                    message = "Simulated actor failure"
                elif keyword == EMPTY_KEYWORD:
                    status = "SUCCEEDED"
                    message = "No job ads returned for this input (pages=1, fetch errors=0)."
                    empty = True
                elif keyword == MARKER_KEYWORD:
                    status = "SUCCEEDED"
                    message = "No job ads returned for this input (pages=1, fetch errors=0)."
                    marker = True
                run = {
                    "id": run_id,
                    "status": status,
                    "defaultDatasetId": dataset_id,
                    "statusMessage": message,
                    "slow": keyword == SLOW_KEYWORD,
                    "marker": marker,
                    "empty": empty,
                }
                self.server.runs[run_id] = run
                self.server.actor_inputs.append(body)
            return self._send(200, {"data": run})
        if path.startswith("/v2/actor-runs/") and path.endswith("/abort"):
            run_id = path.split("/")[3]
            with self.server.lock:
                run = self.server.runs.get(run_id)
                if run:
                    run["status"] = "ABORTED"
                self.server.aborts.append(run_id)
            return self._send(200, {"data": run or {}})
        return self._send(404, {"error": {"type": "record-not-found"}})

    def do_GET(self):
        if not self._authorized():
            return self._send(401, {"error": {"type": "unauthorized"}})
        path = urllib.parse.urlparse(self.path).path
        if path.startswith("/v2/actor-runs/"):
            run_id = path.split("/")[3]
            with self.server.lock:
                run = self.server.runs.get(run_id)
                if not run:
                    return self._send(404, {"error": {"type": "record-not-found"}})
                if run["status"] == "RUNNING" and not run.get("slow"):
                    run["status"] = "SUCCEEDED"
                payload = {
                    "id": run["id"],
                    "status": run["status"],
                    "defaultDatasetId": run["defaultDatasetId"],
                    "statusMessage": run["statusMessage"],
                }
            return self._send(200, {"data": payload})
        if path.startswith("/v2/datasets/") and path.endswith("/items"):
            dataset_id = path.split("/")[3]
            with self.server.lock:
                run = next(
                    (r for r in self.server.runs.values() if r.get("defaultDatasetId") == dataset_id),
                    None,
                )
            if run and run.get("marker"):
                return self._send(200, NO_RESULTS_FIXTURE)
            if run and run.get("empty"):
                return self._send(200, [])
            return self._send(200, FIXTURE_ROWS)
        return self._send(404, {"error": {"type": "record-not-found"}})


def request(url, method="GET", payload=None, headers=None, raw=None):
    data = None
    request_headers = {"X-IE-Probe": "1"}
    if raw is not None:
        data = raw.encode("utf-8") if isinstance(raw, str) else raw
        request_headers["Content-Type"] = "application/json"
    elif payload is not None:
        data = json.dumps(payload).encode("utf-8")
        request_headers["Content-Type"] = "application/json"
    if headers:
        request_headers.update(headers)
    req = urllib.request.Request(url, data=data, method=method, headers=request_headers)
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers, exc.read()


class A2AServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mock = MockApify(("127.0.0.1", 0))
        cls.mock_url = f"http://127.0.0.1:{cls.mock.server_address[1]}"
        cls.mock_thread = threading.Thread(target=cls.mock.serve_forever, daemon=True)
        cls.mock_thread.start()
        client = server.ApifyClient(
            token="test-token",
            base_url=cls.mock_url,
            actor="benthepythondev~kleinanzeigen-jobs-scraper",
            timeout=5,
            poll_interval=0.01,
        )
        cls.httpd = server.create_server("127.0.0.1", 0, client=client, public_url="", bearer_token="")
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.mock.shutdown()
        cls.mock.server_close()

    def rpc(self, method, params=None, headers=None, request_id=1):
        payload = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            payload["params"] = params
        status, resp_headers, body = request(self.base + "/a2a", "POST", payload, headers)
        self.assertEqual(status, 200)
        return json.loads(body.decode("utf-8"))

    def message(self, data=None, text=None, context_id=None, task_id=None):
        parts = []
        if data is not None:
            parts.append({"data": data, "mediaType": "application/json"})
        if text is not None:
            parts.append({"text": text, "mediaType": "text/plain"})
        message = {"messageId": "msg-" + str(time.time_ns()), "role": "ROLE_USER", "parts": parts}
        if context_id:
            message["contextId"] = context_id
        if task_id:
            message["taskId"] = task_id
        return message

    def last_actor_input(self):
        with self.mock.lock:
            return self.mock.actor_inputs[-1]

    # ---- discovery files -------------------------------------------------------------------------------------------

    def test_card_is_valid_a2a_v1(self):
        status, headers, body = request(self.base + "/.well-known/agent-card.json")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Access-Control-Allow-Origin"), "*")
        self.assertIn("max-age=3600", headers.get("Cache-Control", ""))
        self.assertTrue(headers.get("ETag"))
        card = json.loads(body)
        committed = json.loads((ROOT / "agent-card.json").read_text(encoding="utf-8"))
        self.assertEqual(generate_card.validate_card(committed), [])
        self.assertEqual(card["supportedInterfaces"][0]["url"], self.base + "/a2a")
        self.assertEqual(card["skills"], committed["skills"])
        self.assertEqual(card["provider"], committed["provider"])
        self.assertEqual(card["capabilities"], committed["capabilities"])
        self.assertEqual(card["documentationUrl"], PRODUCT_URL)
        self.assertEqual(
            card["provider"], {"organization": "benthepythondev", "url": "https://apify.com/benthepythondev"}
        )
        self.assertEqual(len(card["skills"]), 2)
        self.assertEqual(
            {s["id"] for s in card["skills"]},
            {"kleinanzeigen.search_jobs", "kleinanzeigen.job_summary"},
        )
        etag = headers["ETag"]
        status2, headers2, body2 = request(
            self.base + "/.well-known/agent-card.json", headers={"If-None-Match": etag}
        )
        self.assertEqual(status2, 304)
        self.assertEqual(body2, b"")

    def test_card_uses_configured_public_url(self):
        card = self.httpd.a2a.card_for("https://agent.example.org")
        self.assertEqual(card["supportedInterfaces"][0]["url"], "https://agent.example.org/a2a")
        catalog = self.httpd.a2a.agents_for("https://agent.example.org")
        self.assertEqual(catalog[0]["url"], "https://agent.example.org/a2a")
        self.assertEqual(catalog[0]["agent_card_url"], "https://agent.example.org/.well-known/agent-card.json")

    def test_agents_catalog_is_valid_array(self):
        status, _, body = request(self.base + "/.well-known/agents.json")
        self.assertEqual(status, 200)
        catalog = json.loads(body)
        self.assertIsInstance(catalog, list)
        self.assertEqual(len(catalog), 1)
        agent = catalog[0]
        for key in ("name", "description", "url", "version", "capabilities", "authentication"):
            self.assertIn(key, agent)
        self.assertEqual(agent["url"], self.base + "/a2a")
        self.assertEqual([c["name"] for c in agent["capabilities"]], ["search_jobs", "job_summary"])
        for cap in agent["capabilities"]:
            self.assertEqual(cap["input_schema"]["type"], "object")
            props = cap["input_schema"]["properties"]
            self.assertEqual(props["keyword"]["type"], "string")
            self.assertEqual(props["keyword"]["maxLength"], generate_card.MAX_KEYWORD_LENGTH)
            self.assertEqual(props["locationCode"]["type"], "string")
            self.assertEqual(props["locationCode"]["maxLength"], generate_card.MAX_LOCATION_LENGTH)
            self.assertEqual(props["locationCode"]["default"], generate_card.DEFAULT_LOCATION)
            self.assertEqual(props["radiusKm"]["type"], "integer")
            self.assertEqual(props["radiusKm"]["minimum"], 0)
            self.assertEqual(props["radiusKm"]["maximum"], generate_card.MAX_RADIUS_KM)
            self.assertEqual(props["radiusKm"]["default"], generate_card.DEFAULT_RADIUS_KM)
            self.assertEqual(props["startUrls"]["type"], "array")
            self.assertEqual(props["startUrls"]["maxItems"], generate_card.MAX_START_URLS)
            self.assertEqual(
                props["startUrls"]["items"]["maxLength"], generate_card.MAX_START_URL_LENGTH
            )
            self.assertEqual(props["employmentType"]["type"], "string")
            self.assertEqual(props["employmentType"]["maxLength"], generate_card.MAX_EMPLOYMENT_TYPE_LENGTH)
            self.assertEqual(props["fetchDetails"]["type"], "boolean")
            self.assertEqual(props["fetchDetails"]["default"], generate_card.DEFAULT_FETCH_DETAILS)
            self.assertEqual(props["maxResults"]["type"], "integer")
            self.assertEqual(props["maxResults"]["minimum"], 1)
            self.assertEqual(props["maxResults"]["maximum"], generate_card.MAX_RESULTS)
            self.assertEqual(props["maxResults"]["default"], generate_card.DEFAULT_MAX_RESULTS)
            self.assertEqual(cap["input_schema"]["required"], [])
            self.assertFalse(cap["input_schema"]["additionalProperties"])

    def test_health_index_aliases_and_404(self):
        status, _, body = request(self.base + "/health")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["status"], "healthy")
        status, _, body = request(self.base + "/")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["product_url"], PRODUCT_URL)
        status, _, _ = request(self.base + "/agent-card.json")
        self.assertEqual(status, 200)
        status, _, _ = request(self.base + "/agents.json")
        self.assertEqual(status, 200)
        status, _, _ = request(self.base + "/does-not-exist")
        self.assertEqual(status, 404)
        status, _, _ = request(self.base + "/a2a")
        self.assertEqual(status, 405)
        status, _, _ = request(self.base + "/", "OPTIONS")
        self.assertEqual(status, 204)

    def test_committed_files_match_snapshot(self):
        snapshot = json.loads(
            (ROOT / "data" / "kleinanzeigen-jobs-scraper-actor.json").read_text(encoding="utf-8")
        )
        card = json.loads((ROOT / "agent-card.json").read_text(encoding="utf-8"))
        agents = json.loads((ROOT / "agents.json").read_text(encoding="utf-8"))
        base = card["supportedInterfaces"][0]["url"][: -len("/a2a")]
        self.assertEqual(card, generate_card.build_card(snapshot, base))
        self.assertEqual(agents, generate_card.build_agents(snapshot, base))
        self.assertEqual(card["name"], snapshot["title"])
        self.assertEqual(card["description"], snapshot["description"])
        self.assertEqual(card["version"], snapshot["version"])
        self.assertEqual(card["iconUrl"], snapshot["picture_url"])
        self.assertEqual(snapshot["actor"], "benthepythondev/kleinanzeigen-jobs-scraper")
        self.assertEqual(snapshot["store_url"], PRODUCT_URL)
        self.assertEqual(snapshot["actor_id"], "171kI4RBHtaDNb4xI")
        self.assertEqual(
            snapshot["example_input"],
            {
                "startUrls": ["https://www.kleinanzeigen.de/s-jobs/berlin/c102l3331"],
                "keyword": "",
                "locationCode": "berlin",
                "radiusKm": 0,
                "fetchDetails": True,
                "maxResults": 10,
                "proxyConfiguration": {
                    "useApifyProxy": True,
                    "apifyProxyGroups": ["RESIDENTIAL"],
                    "apifyProxyCountry": "DE",
                },
            },
        )
        self.assertEqual(snapshot["pricing"]["model"], "PAY_PER_EVENT")
        self.assertEqual(
            [e["key"] for e in snapshot["pricing"]["events"]],
            ["apify-actor-start", "apify-default-dataset-item"],
        )
        self.assertEqual(snapshot["pricing"]["events"][0]["price_usd_free"], 0.00005)
        self.assertEqual(snapshot["pricing"]["events"][1]["price_usd_free"], 0.005)

    def test_prose_and_catalog_policy(self):
        snapshot = json.loads(
            (ROOT / "data" / "kleinanzeigen-jobs-scraper-actor.json").read_text(encoding="utf-8")
        )
        for name in ("README.md", "llms.txt"):
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertNotIn("\u2014", text, name)
            self.assertNotIn("\u2013", text, name)
            self.assertNotIn("github.io", text, name)
        for name in ("agent-card.json", "agents.json"):
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertNotIn("github.io", text, name)
            self.assertNotIn("\u2013", text, name)
            self.assertNotIn("\u2014", text.replace(snapshot["title"], ""), name)
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn(PRODUCT_URL, readme)
        policy_files = ("README.md", "llms.txt", "agent-card.json", "agents.json")
        for name in policy_files:
            lowered = (ROOT / name).read_text(encoding="utf-8").lower()
            for forbidden in (
                "gumroad.com",
                "rapidapi.com",
                "api.market",
                "mcpize",
                "zyla",
                "apilayer",
                "apihub",
                "listingrail",
                "whop.com",
                "stripe.com",
                "paddle.com",
                "lemonsqueezy",
                "paypal",
            ):
                self.assertNotIn(forbidden, lowered, f"{forbidden} in {name}")

    # ---- JSON-RPC core ---------------------------------------------------------------------------------------------

    def test_send_message_search_completed(self):
        data = {
            "keyword": "  Fahrer  ",
            "locationCode": " Berlin ",
            "radiusKm": "20",
            "maxResults": "10",
        }
        response = self.rpc("SendMessage", {"message": self.message(data=data)})
        self.assertNotIn("error", response)
        task = response["result"]["task"]
        self.assertEqual(task["status"]["state"], "TASK_STATE_COMPLETED")
        self.assertEqual(len(task["artifacts"]), 1)
        artifact = task["artifacts"][0]
        payload = artifact["parts"][0]["data"]
        self.assertEqual(payload["skill"], "kleinanzeigen.search_jobs")
        self.assertEqual(payload["count"], len(FIXTURE_ROWS))
        self.assertEqual(payload["items"], FIXTURE_ROWS)
        self.assertEqual(payload["source"], PRODUCT_URL)
        expected = expected_input(keyword="Fahrer", locationCode="Berlin", radiusKm=20, maxResults=10)
        self.assertEqual(payload["input"], expected)
        self.assertIn(PRODUCT_URL, artifact["parts"][1]["text"])
        self.assertEqual([m["role"] for m in task["history"]], ["ROLE_USER", "ROLE_AGENT"])
        self.assertEqual(task["status"]["message"]["role"], "ROLE_AGENT")
        self.assertEqual(self.last_actor_input(), expected)

    def test_send_message_text_intent(self):
        response = self.rpc(
            "SendMessage",
            {"message": self.message(text="Search Kleinanzeigen for Fahrer jobs in Berlin, maxResults 5")},
        )
        self.assertNotIn("error", response)
        task = response["result"]["task"]
        self.assertEqual(task["status"]["state"], "TASK_STATE_COMPLETED")
        payload = task["artifacts"][0]["parts"][0]["data"]
        self.assertEqual(payload["skill"], "kleinanzeigen.search_jobs")
        self.assertEqual(
            self.last_actor_input(),
            expected_input(keyword="Fahrer", locationCode="Berlin", maxResults=5),
        )

        response = self.rpc(
            "SendMessage",
            {"message": self.message(text="Find 25 Pflegekraft jobs")},
        )
        self.assertNotIn("error", response)
        self.assertEqual(
            self.last_actor_input(),
            expected_input(keyword="Pflegekraft", maxResults=25),
        )

        response = self.rpc(
            "SendMessage",
            {"message": self.message(text="List Pflegekraft jobs")},
        )
        self.assertNotIn("error", response)
        self.assertEqual(
            self.last_actor_input(),
            expected_input(keyword="Pflegekraft"),
        )

        response = self.rpc(
            "SendMessage",
            {"message": self.message(text="List jobs in Berlin")},
        )
        self.assertNotIn("error", response)
        self.assertEqual(
            self.last_actor_input(),
            expected_input(locationCode="Berlin"),
        )

        response = self.rpc(
            "SendMessage",
            {
                "message": self.message(
                    text="keyword: fahrer, locationCode: 10115, employmentType: Vollzeit, radiusKm: 25, maxResults: 15"
                )
            },
        )
        self.assertNotIn("error", response)
        self.assertEqual(
            self.last_actor_input(),
            expected_input(
                keyword="fahrer",
                locationCode="10115",
                employmentType="Vollzeit",
                radiusKm=25,
                maxResults=15,
            ),
        )

        response = self.rpc(
            "SendMessage",
            {"message": self.message(text="Find 10 Teilzeit jobs in München")},
        )
        self.assertNotIn("error", response)
        self.assertEqual(
            self.last_actor_input(),
            expected_input(employmentType="Teilzeit", locationCode="München", maxResults=10),
        )

        response = self.rpc(
            "SendMessage",
            {"message": self.message(text="Search Kleinanzeigen jobs in 10115 within 20 km")},
        )
        self.assertNotIn("error", response)
        self.assertEqual(
            self.last_actor_input(),
            expected_input(locationCode="10115", radiusKm=20),
        )

        response = self.rpc(
            "SendMessage",
            {"message": self.message(text="Search Kleinanzeigen for Fahrer within 20 km, without details")},
        )
        self.assertNotIn("error", response)
        self.assertEqual(
            self.last_actor_input(),
            expected_input(keyword="Fahrer", radiusKm=20, fetchDetails=False),
        )

    def test_send_message_default_input(self):
        response = self.rpc("SendMessage", {"message": self.message(data={})})
        self.assertNotIn("error", response)
        task = response["result"]["task"]
        self.assertEqual(task["status"]["state"], "TASK_STATE_COMPLETED")
        payload = task["artifacts"][0]["parts"][0]["data"]
        self.assertEqual(payload["skill"], "kleinanzeigen.search_jobs")
        self.assertEqual(self.last_actor_input(), DEFAULT_INPUT)

        response = self.rpc("SendMessage", {"message": self.message(text="List jobs")})
        self.assertNotIn("error", response)
        self.assertEqual(self.last_actor_input(), DEFAULT_INPUT)

    def test_start_urls_and_employment_type_input(self):
        response = self.rpc(
            "SendMessage",
            {
                "message": self.message(
                    data={
                        "startUrls": ["https://www.kleinanzeigen.de/s-jobs/berlin/c102l3331"],
                        "employmentType": "Teilzeit",
                        "maxResults": 5,
                    }
                )
            },
        )
        self.assertNotIn("error", response)
        self.assertEqual(
            self.last_actor_input(),
            {
                "keyword": "",
                "startUrls": ["https://www.kleinanzeigen.de/s-jobs/berlin/c102l3331"],
                "fetchDetails": True,
                "maxResults": 5,
                "employmentType": "Teilzeit",
            },
        )

        response = self.rpc(
            "SendMessage",
            {"message": self.message(data={"locationCode": ""})},
        )
        self.assertNotIn("error", response)
        self.assertEqual(
            self.last_actor_input(),
            {"keyword": "", "radiusKm": 0, "fetchDetails": True, "maxResults": 10},
        )

    def test_send_message_summary_skill(self):
        response = self.rpc(
            "SendMessage",
            {
                "message": self.message(
                    data={
                        "skill": "kleinanzeigen.job_summary",
                        "keyword": "Fahrer",
                        "locationCode": "berlin",
                        "maxResults": 25,
                    }
                )
            },
        )
        self.assertNotIn("error", response)
        task = response["result"]["task"]
        self.assertEqual(task["status"]["state"], "TASK_STATE_COMPLETED")
        payload = task["artifacts"][0]["parts"][0]["data"]
        summary = payload["summary"]
        self.assertEqual(summary["job_count"], 4)
        self.assertEqual(summary["unique_job_count"], 4)
        self.assertEqual(summary["company_count"], 4)
        self.assertEqual(
            summary["by_company"],
            {
                "Elvira Wabnik": 1,
                "Herr Boga": 1,
                "Spedition Müller GmbH": 1,
                "Theo Hage": 1,
            },
        )
        self.assertEqual(summary["city_count"], 3)
        self.assertEqual(summary["by_city"], {"Tempelhof": 2, "Blankenburg": 1, "Mitte": 1})
        self.assertEqual(summary["plz_count"], 4)
        self.assertEqual(
            summary["by_plz"],
            {"10115": 1, "12099": 1, "12105": 1, "13129": 1},
        )
        self.assertEqual(summary["employment_type_count"], 2)
        self.assertEqual(summary["by_employment_type"], {"Teilzeit": 1, "Vollzeit": 1})
        self.assertEqual(summary["job_category_count"], 3)
        self.assertEqual(
            summary["by_job_category"],
            {"Weitere Berufe": 2, "Erzieher/-in": 1, "Fahrer/-in": 1},
        )
        self.assertEqual(summary["experience_count"], 2)
        self.assertEqual(
            summary["by_experience"],
            {"Mit Berufserfahrung": 1, "Ohne Berufserfahrung": 1},
        )
        self.assertEqual(summary["posted_date_count"], 2)
        self.assertEqual(summary["by_posted_date"], {"Gestern": 1, "Heute, 22:00": 1})
        self.assertEqual(summary["salary_period_count"], 2)
        self.assertEqual(summary["by_salary_period"], {"hour": 1, "month": 1})
        self.assertEqual(summary["salary_disclosed_count"], 2)
        self.assertEqual(summary["salary_disclosure_rate"], 0.5)
        self.assertEqual(
            summary["average_salary_eur_by_period"],
            {"hour": 16.5, "month": 2900.0},
        )
        self.assertEqual(summary["with_company_count"], 4)
        self.assertEqual(summary["with_city_count"], 4)
        self.assertEqual(summary["with_plz_count"], 4)
        self.assertEqual(summary["with_employment_type_count"], 2)
        self.assertEqual(summary["with_job_category_count"], 4)
        self.assertEqual(summary["with_experience_count"], 2)
        self.assertEqual(summary["with_salary_count"], 2)
        self.assertEqual(summary["with_salary_period_count"], 2)
        self.assertEqual(summary["with_posted_date_count"], 2)
        self.assertEqual(summary["with_url_count"], 4)
        self.assertEqual(summary["with_full_description_count"], 3)
        self.assertEqual(summary["with_image_url_count"], 3)
        self.assertEqual(summary["with_attributes_count"], 4)
        self.assertIn("returned rows", summary["note"])
        self.assertIn("no figure is estimated", summary["note"])
        text = task["artifacts"][0]["parts"][1]["text"]
        self.assertIn(
            "Summary of 4 job row(s) (4 unique ad(s), 4 company(ies), 3 city(ies), 3 category(ies))",
            text,
        )
        self.assertIn("Top companies: Elvira Wabnik (1), Herr Boga (1)", text)
        self.assertIn("Top cities: Tempelhof (2)", text)
        self.assertIn("Employment types: Teilzeit (1), Vollzeit (1).", text)
        self.assertIn("Top categories: Weitere Berufe (2)", text)
        self.assertIn("Average disclosed salary by period: hour: 16.5 EUR, month: 2900.0 EUR.", text)
        self.assertIn("Salary is disclosed on 2 of 4 returned row(s).", text)
        self.assertIn(PRODUCT_URL, text)

    def test_send_message_summary_from_text(self):
        response = self.rpc(
            "SendMessage",
            {"message": self.message(text="Summarize Kleinanzeigen jobs for Fahrer in Berlin")},
        )
        self.assertNotIn("error", response)
        task = response["result"]["task"]
        self.assertEqual(task["status"]["state"], "TASK_STATE_COMPLETED")
        payload = task["artifacts"][0]["parts"][0]["data"]
        self.assertEqual(payload["skill"], "kleinanzeigen.job_summary")
        self.assertEqual(
            self.last_actor_input(),
            expected_input(keyword="Fahrer", locationCode="Berlin"),
        )

        response = self.rpc(
            "SendMessage",
            {"message": self.message(text="Job stats for Pflegekraft in München, maxResults 15")},
        )
        self.assertNotIn("error", response)
        payload = response["result"]["task"]["artifacts"][0]["parts"][0]["data"]
        self.assertEqual(payload["skill"], "kleinanzeigen.job_summary")
        self.assertEqual(
            self.last_actor_input(),
            expected_input(keyword="Pflegekraft", locationCode="München", maxResults=15),
        )

    def test_accepts_wrapped_input_and_arguments(self):
        response = self.rpc(
            "SendMessage",
            {
                "message": self.message(
                    data={
                        "skill": "kleinanzeigen.search_jobs",
                        "input": {"keyword": "Fahrer", "maxResults": 7},
                    }
                )
            },
        )
        self.assertNotIn("error", response)
        self.assertEqual(
            self.last_actor_input(),
            expected_input(keyword="Fahrer", maxResults=7),
        )

        response = self.rpc(
            "SendMessage",
            {
                "message": self.message(
                    data={"arguments": {"keyword": "pflegekraft", "maxResults": "10"}}
                )
            },
        )
        self.assertNotIn("error", response)
        self.assertEqual(
            self.last_actor_input(),
            expected_input(keyword="pflegekraft", maxResults=10),
        )

    def test_invalid_params_errors(self):
        cases = [
            {"maxResults": -1},
            {"maxResults": 5001},
            {"maxResults": True},
            {"maxResults": 3.5},
            {"maxResults": "abc"},
            {"keyword": 123},
            {"keyword": "x" * 201},
            {"keyword": "bad\x00keyword"},
            {"locationCode": 123},
            {"locationCode": "x" * 121},
            {"locationCode": "bad\x00city"},
            {"radiusKm": -1},
            {"radiusKm": 201},
            {"radiusKm": True},
            {"radiusKm": "abc"},
            {"employmentType": 123},
            {"employmentType": "x" * 81},
            {"startUrls": 123},
            {"startUrls": [123]},
            {"startUrls": ["ftp://www.kleinanzeigen.de/s-jobs/berlin/c102"]},
            {"startUrls": ["https://example.com/s-jobs/berlin"]},
            {"startUrls": ["x" * 501]},
            {"startUrls": ["https://www.kleinanzeigen.de/s-jobs/berlin/c102"] * 21},
            {"fetchDetails": "maybe"},
            {"unknown": 1},
            {"skill": "kleinanzeigen.nope"},
        ]
        for data in cases:
            response = self.rpc("SendMessage", {"message": self.message(data=data)})
            self.assertEqual(response["error"]["code"], -32602, data)
            self.assertEqual(response["error"]["data"][0]["reason"], "INVALID_PARAMS")

    def test_invalid_message_shapes(self):
        response = self.rpc("SendMessage", {})
        self.assertEqual(response["error"]["code"], -32602)
        response = self.rpc(
            "SendMessage", {"message": {"messageId": "m1", "role": "ROLE_AGENT", "parts": [{"text": "hi"}]}}
        )
        self.assertEqual(response["error"]["code"], -32602)
        response = self.rpc("SendMessage", {"message": {"messageId": "m2", "role": "ROLE_USER", "parts": []}})
        self.assertEqual(response["error"]["code"], -32602)

    def test_task_lifecycle_and_listing(self):
        context_id = "ctx-lifecycle-1"
        sent = self.rpc(
            "SendMessage",
            {"message": self.message(data={"maxResults": 3}, context_id=context_id)},
        )
        task = sent["result"]["task"]
        task_id = task["id"]
        got = self.rpc("GetTask", {"id": task_id})
        self.assertEqual(got["result"]["id"], task_id)
        self.assertEqual(got["result"]["contextId"], context_id)
        self.assertEqual(got["result"]["status"]["state"], "TASK_STATE_COMPLETED")
        listed = self.rpc("ListTasks", {"contextId": context_id, "pageSize": 10, "includeArtifacts": False})
        result = listed["result"]
        self.assertEqual(result["totalSize"], 1)
        self.assertEqual(result["tasks"][0]["id"], task_id)
        self.assertNotIn("artifacts", result["tasks"][0])
        filtered = self.rpc("ListTasks", {"contextId": context_id, "status": "TASK_STATE_COMPLETED"})
        self.assertEqual(filtered["result"]["totalSize"], 1)
        filtered = self.rpc("ListTasks", {"contextId": context_id, "status": "TASK_STATE_FAILED"})
        self.assertEqual(filtered["result"]["totalSize"], 0)

    def test_get_and_cancel_unknown_and_terminal(self):
        missing = self.rpc("GetTask", {"id": "nope"})
        self.assertEqual(missing["error"]["code"], -32001)
        self.assertEqual(missing["error"]["data"][0]["reason"], "TASK_NOT_FOUND")
        cancel_missing = self.rpc("CancelTask", {"id": "nope"})
        self.assertEqual(cancel_missing["error"]["code"], -32001)
        sent = self.rpc("SendMessage", {"message": self.message(data={"maxResults": 3})})
        task_id = sent["result"]["task"]["id"]
        cancel_done = self.rpc("CancelTask", {"id": task_id})
        self.assertEqual(cancel_done["error"]["code"], -32002)
        self.assertEqual(cancel_done["error"]["data"][0]["reason"], "TASK_NOT_CANCELABLE")

    def test_unknown_method_and_unsupported_capabilities(self):
        response = self.rpc("NopeMethod", {})
        self.assertEqual(response["error"]["code"], -32601)
        for method in ("SendStreamingMessage", "SubscribeToTask", "GetExtendedAgentCard"):
            response = self.rpc(method, {})
            self.assertEqual(response["error"]["code"], -32004, method)
            self.assertEqual(response["error"]["data"][0]["reason"], "UNSUPPORTED_OPERATION")
        response = self.rpc("CreateTaskPushNotificationConfig", {})
        self.assertEqual(response["error"]["code"], -32003)

    def test_version_header(self):
        response = self.rpc("ListTasks", {}, headers={"A2A-Version": "0.3"})
        self.assertEqual(response["error"]["code"], -32009)
        response = self.rpc("ListTasks", {}, headers={"A2A-Version": "1.0"})
        self.assertNotIn("error", response)

    def test_return_immediately_and_cancel(self):
        response = self.rpc(
            "SendMessage",
            {
                "message": self.message(data={"keyword": SLOW_KEYWORD, "maxResults": 3}),
                "configuration": {"returnImmediately": True},
            },
        )
        task = response["result"]["task"]
        task_id = task["id"]
        self.assertIn(task["status"]["state"], ("TASK_STATE_SUBMITTED", "TASK_STATE_WORKING"))
        deadline = time.time() + 3
        while time.time() < deadline:
            with self.mock.lock:
                if self.mock.actor_inputs and self.mock.actor_inputs[-1].get("keyword") == SLOW_KEYWORD:
                    break
            time.sleep(0.01)
        canceled = self.rpc("CancelTask", {"id": task_id})
        self.assertEqual(canceled["result"]["status"]["state"], "TASK_STATE_CANCELED")
        deadline = time.time() + 3
        while time.time() < deadline and not self.mock.aborts:
            time.sleep(0.01)
        self.assertTrue(self.mock.aborts)
        got = self.rpc("GetTask", {"id": task_id})
        self.assertEqual(got["result"]["status"]["state"], "TASK_STATE_CANCELED")

    def test_return_immediately_completes(self):
        response = self.rpc(
            "SendMessage",
            {
                "message": self.message(data={"maxResults": 4}),
                "configuration": {"returnImmediately": True},
            },
        )
        task_id = response["result"]["task"]["id"]
        deadline = time.time() + 3
        state = None
        got = None
        while time.time() < deadline:
            got = self.rpc("GetTask", {"id": task_id})
            state = got["result"]["status"]["state"]
            if state in ("TASK_STATE_COMPLETED", "TASK_STATE_FAILED"):
                break
            time.sleep(0.02)
        self.assertEqual(state, "TASK_STATE_COMPLETED")
        self.assertEqual(got["result"]["artifacts"][0]["parts"][0]["data"]["count"], len(FIXTURE_ROWS))

    def test_actor_failure_becomes_failed_task(self):
        response = self.rpc("SendMessage", {"message": self.message(data={"keyword": FAILURE_KEYWORD})})
        task = response["result"]["task"]
        self.assertEqual(task["status"]["state"], "TASK_STATE_FAILED")
        self.assertIn("FAILED", task["status"]["message"]["parts"][0]["text"])
        self.assertEqual(task["artifacts"], [])

    def test_empty_actor_run_completes_with_zero_rows(self):
        response = self.rpc("SendMessage", {"message": self.message(data={"keyword": EMPTY_KEYWORD})})
        self.assertNotIn("error", response)
        task = response["result"]["task"]
        self.assertEqual(task["status"]["state"], "TASK_STATE_COMPLETED")
        payload = task["artifacts"][0]["parts"][0]["data"]
        self.assertEqual(payload["count"], 0)
        self.assertEqual(payload["items"], [])
        self.assertTrue(payload["runId"])
        self.assertIn("No job ads returned", payload["note"])
        text = task["artifacts"][0]["parts"][1]["text"]
        self.assertIn("no job rows", text)
        self.assertIn(PRODUCT_URL, text)

        response = self.rpc(
            "SendMessage",
            {"message": self.message(data={"skill": "kleinanzeigen.job_summary", "keyword": EMPTY_KEYWORD})},
        )
        task = response["result"]["task"]
        self.assertEqual(task["status"]["state"], "TASK_STATE_COMPLETED")
        payload = task["artifacts"][0]["parts"][0]["data"]
        self.assertEqual(payload["summary"]["job_count"], 0)
        self.assertEqual(payload["items"], [])

    def test_marker_row_run_completes_with_zero_rows(self):
        response = self.rpc("SendMessage", {"message": self.message(data={"keyword": MARKER_KEYWORD})})
        self.assertNotIn("error", response)
        task = response["result"]["task"]
        self.assertEqual(task["status"]["state"], "TASK_STATE_COMPLETED")
        payload = task["artifacts"][0]["parts"][0]["data"]
        self.assertEqual(payload["count"], 0)
        self.assertEqual(payload["items"], [])
        self.assertIn("found no results", payload["note"])

    def test_json_rpc_protocol_errors(self):
        status, _, body = request(self.base + "/a2a", "POST", raw="{not json")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["error"]["code"], -32700)
        status, _, body = request(self.base + "/a2a", "POST", {"jsonrpc": "1.0", "id": 1, "method": "ListTasks"})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["error"]["code"], -32600)
        status, _, body = request(self.base + "/a2a", "POST", [])
        self.assertEqual(json.loads(body)["error"]["code"], -32600)

    def test_batch_requests(self):
        batch = [
            {"jsonrpc": "2.0", "id": 1, "method": "ListTasks", "params": {"pageSize": 5}},
            {"jsonrpc": "2.0", "id": 2, "method": "GetTask", "params": {"id": "missing"}},
        ]
        status, _, body = request(self.base + "/a2a", "POST", batch)
        self.assertEqual(status, 200)
        results = json.loads(body)
        self.assertEqual(len(results), 2)
        self.assertIn("result", results[0])
        self.assertEqual(results[1]["error"]["code"], -32001)

    def test_notification_returns_no_content(self):
        status, _, body = request(
            self.base + "/a2a",
            "POST",
            {"jsonrpc": "2.0", "method": "ListTasks", "params": {}},
        )
        self.assertEqual(status, 204)
        self.assertEqual(body, b"")

    def test_task_history_length_and_pagination(self):
        context_id = "ctx-page-1"
        ids = []
        for idx in range(3):
            sent = self.rpc(
                "SendMessage",
                {
                    "message": self.message(
                        data={"maxResults": idx + 1}, context_id=context_id
                    )
                },
            )
            ids.append(sent["result"]["task"]["id"])
        page1 = self.rpc("ListTasks", {"contextId": context_id, "pageSize": 2})
        self.assertEqual(len(page1["result"]["tasks"]), 2)
        self.assertEqual(page1["result"]["totalSize"], 3)
        self.assertTrue(page1["result"]["nextPageToken"])
        page2 = self.rpc(
            "ListTasks", {"contextId": context_id, "pageSize": 2, "pageToken": page1["result"]["nextPageToken"]}
        )
        self.assertEqual(len(page2["result"]["tasks"]), 1)
        self.assertEqual(page2["result"]["nextPageToken"], "")
        got = self.rpc("GetTask", {"id": ids[0], "historyLength": 1})
        self.assertEqual(len(got["result"]["history"]), 1)
        got = self.rpc("GetTask", {"id": ids[0], "historyLength": 0})
        self.assertNotIn("history", got["result"])


class AuthAndConfigTests(unittest.TestCase):
    def setUp(self):
        self.mock = MockApify(("127.0.0.1", 0))
        self.mock_thread = threading.Thread(target=self.mock.serve_forever, daemon=True)
        self.mock_thread.start()
        self.mock_url = f"http://127.0.0.1:{self.mock.server_address[1]}"
        self.httpds = []

    def tearDown(self):
        for httpd in self.httpds:
            httpd.shutdown()
            httpd.server_close()
        self.mock.shutdown()
        self.mock.server_close()

    def make_server(self, token="test-token", bearer_token=""):
        client = server.ApifyClient(
            token=token,
            base_url=self.mock_url,
            actor="benthepythondev~kleinanzeigen-jobs-scraper",
            timeout=5,
            poll_interval=0.01,
        )
        httpd = server.create_server("127.0.0.1", 0, client=client, public_url="", bearer_token=bearer_token)
        self.httpds.append(httpd)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        return httpd, f"http://127.0.0.1:{httpd.server_address[1]}"

    def test_bearer_token_protects_rpc_and_card_declares_scheme(self):
        httpd, base = self.make_server(bearer_token="s3cret")
        message = {"messageId": "m1", "role": "ROLE_USER", "parts": [{"data": {"maxResults": 3}}]}
        payload = {"jsonrpc": "2.0", "id": 1, "method": "SendMessage", "params": {"message": message}}
        status, _, _ = request(base + "/a2a", "POST", payload)
        self.assertEqual(status, 401)
        status, _, _ = request(base + "/a2a", "POST", payload, {"Authorization": "Bearer wrong"})
        self.assertEqual(status, 401)
        status, _, body = request(base + "/a2a", "POST", payload, {"Authorization": "Bearer s3cret"})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["result"]["task"]["status"]["state"], "TASK_STATE_COMPLETED")
        status, _, card_body = request(base + "/.well-known/agent-card.json")
        self.assertEqual(status, 200)
        card = json.loads(card_body)
        self.assertIn("bearerAuth", card["securitySchemes"])
        self.assertEqual(card["securitySchemes"]["bearerAuth"]["httpAuthSecurityScheme"]["scheme"], "Bearer")
        self.assertEqual(card["securityRequirements"], [{"schemes": {"bearerAuth": {"list": []}}}])

    def test_missing_apify_token_fails_task_with_actionable_message(self):
        _, base = self.make_server(token="")
        message = {"messageId": "m1", "role": "ROLE_USER", "parts": [{"data": {"maxResults": 3}}]}
        status, _, body = request(
            base + "/a2a", "POST", {"jsonrpc": "2.0", "id": 1, "method": "SendMessage", "params": {"message": message}}
        )
        self.assertEqual(status, 200)
        task = json.loads(body)["result"]["task"]
        self.assertEqual(task["status"]["state"], "TASK_STATE_FAILED")
        self.assertIn("APIFY_TOKEN", task["status"]["message"]["parts"][0]["text"])

    def test_bad_apify_token_is_failed_not_crash(self):
        _, base = self.make_server(token="wrong-token")
        message = {"messageId": "m1", "role": "ROLE_USER", "parts": [{"data": {"maxResults": 3}}]}
        status, _, body = request(
            base + "/a2a", "POST", {"jsonrpc": "2.0", "id": 1, "method": "SendMessage", "params": {"message": message}}
        )
        self.assertEqual(status, 200)
        task = json.loads(body)["result"]["task"]
        self.assertEqual(task["status"]["state"], "TASK_STATE_FAILED")
        self.assertIn("401", task["status"]["message"]["parts"][0]["text"])


class HelperTests(unittest.TestCase):
    def test_build_actor_input_defaults_and_validation(self):
        self.assertEqual(server.build_actor_input({}), DEFAULT_INPUT)
        self.assertEqual(
            server.build_actor_input(
                {"keyword": "  Fahrer   Berlin ", "locationCode": "  Berlin  ", "radiusKm": "20", "maxResults": "15"}
            ),
            expected_input(keyword="Fahrer Berlin", locationCode="Berlin", radiusKm=20, maxResults=15),
        )
        self.assertEqual(
            server.build_actor_input({"keyword": None, "locationCode": None, "maxResults": None}),
            DEFAULT_INPUT,
        )
        self.assertEqual(server.build_actor_input({"keyword": ""}), DEFAULT_INPUT)
        self.assertEqual(server.build_actor_input({"keyword": "   "}), DEFAULT_INPUT)
        self.assertEqual(
            server.build_actor_input({"locationCode": ""}),
            {"keyword": "", "radiusKm": 0, "fetchDetails": True, "maxResults": 10},
        )
        self.assertEqual(
            server.build_actor_input(
                {
                    "startUrls": ["https://www.kleinanzeigen.de/s-jobs/berlin/c102l3331"],
                    "maxResults": 5,
                }
            ),
            {
                "keyword": "",
                "startUrls": ["https://www.kleinanzeigen.de/s-jobs/berlin/c102l3331"],
                "fetchDetails": True,
                "maxResults": 5,
            },
        )
        self.assertEqual(
            server.build_actor_input({"startUrls": "https://www.kleinanzeigen.de/s-jobs/berlin/c102l3331"}),
            {
                "keyword": "",
                "startUrls": ["https://www.kleinanzeigen.de/s-jobs/berlin/c102l3331"],
                "fetchDetails": True,
                "maxResults": 10,
            },
        )
        self.assertEqual(
            server.build_actor_input({"startUrls": []}),
            DEFAULT_INPUT,
        )
        self.assertEqual(
            server.build_actor_input(
                {"keyword": "Fahrer", "employmentType": "Vollzeit", "fetchDetails": "false"}
            ),
            expected_input(keyword="Fahrer", employmentType="Vollzeit", fetchDetails=False),
        )
        self.assertEqual(server.build_actor_input({"keyword": "x" * 200})["keyword"], "x" * 200)
        for bad in (
            {"maxResults": -1},
            {"maxResults": 5001},
            {"maxResults": True},
            {"maxResults": 3.5},
            {"maxResults": "abc"},
            {"keyword": 123},
            {"keyword": ["fahrer"]},
            {"keyword": "x" * 201},
            {"keyword": "bad\x00keyword"},
            {"locationCode": 123},
            {"locationCode": "x" * 121},
            {"locationCode": "bad\x00place"},
            {"radiusKm": -1},
            {"radiusKm": 201},
            {"radiusKm": True},
            {"radiusKm": "abc"},
            {"employmentType": 123},
            {"employmentType": "x" * 81},
            {"startUrls": 123},
            {"startUrls": [123]},
            {"startUrls": ["ftp://www.kleinanzeigen.de/s-jobs/berlin"]},
            {"startUrls": ["https://example.com/s-jobs/berlin"]},
            {"startUrls": ["x" * 501]},
            {"startUrls": ["https://www.kleinanzeigen.de/s-jobs/berlin/c102"] * 21},
            {"fetchDetails": "maybe"},
            {"unknown": 1},
        ):
            with self.assertRaises(server.InvalidParams):
                server.build_actor_input(bad)

    def test_parse_text_extracts_terms_and_limits(self):
        self.assertEqual(
            server._parse_text("Search Kleinanzeigen for Fahrer jobs in Berlin, maxResults 5"),
            {"keyword": "Fahrer", "locationCode": "Berlin", "maxResults": 5},
        )
        self.assertEqual(
            server._parse_text("Find 25 Pflegekraft jobs"),
            {"keyword": "Pflegekraft", "maxResults": 25},
        )
        self.assertEqual(
            server._parse_text("Find 10 Pflegekraft jobs in München"),
            {"keyword": "Pflegekraft", "locationCode": "München", "maxResults": 10},
        )
        self.assertEqual(
            server._parse_text("Top 5 Fahrer jobs"),
            {"keyword": "Fahrer", "maxResults": 5},
        )
        self.assertEqual(
            server._parse_text("keyword: fahrer, locationCode: 10115, employmentType: Vollzeit, radiusKm: 25, maxResults: 15"),
            {
                "keyword": "fahrer",
                "locationCode": "10115",
                "employmentType": "Vollzeit",
                "radiusKm": 25,
                "maxResults": 15,
            },
        )
        self.assertEqual(
            server._parse_text("List Pflegekraft jobs"),
            {"keyword": "Pflegekraft"},
        )
        self.assertEqual(
            server._parse_text("List jobs in Berlin"),
            {"locationCode": "Berlin"},
        )
        self.assertEqual(
            server._parse_text("Find 10 Teilzeit jobs in München"),
            {"employmentType": "Teilzeit", "locationCode": "München", "maxResults": 10},
        )
        self.assertEqual(
            server._parse_text("Search Kleinanzeigen jobs in 10115 within 20 km"),
            {"locationCode": "10115", "radiusKm": 20},
        )
        self.assertEqual(
            server._parse_text("Search Kleinanzeigen for Fahrer within 20 km, without details"),
            {"keyword": "Fahrer", "radiusKm": 20, "fetchDetails": False},
        )
        self.assertEqual(
            server._parse_text("Find 5 Aushilfe jobs in Frankfurt am Main, Teilzeit"),
            {"keyword": "Aushilfe", "locationCode": "Frankfurt am Main", "employmentType": "Teilzeit", "maxResults": 5},
        )
        self.assertEqual(
            server._parse_text("Suche Kleinanzeigen für Fahrer Jobs in Berlin, maxResults 5"),
            {"keyword": "Fahrer", "locationCode": "Berlin", "maxResults": 5},
        )
        self.assertEqual(
            server._parse_text("Finde 10 Teilzeit Stellen in München"),
            {"employmentType": "Teilzeit", "locationCode": "München", "maxResults": 10},
        )
        self.assertEqual(server._parse_text("List jobs"), {})
        self.assertEqual(server._parse_text("Search Kleinanzeigen"), {})
        self.assertEqual(
            server._parse_text("Summarize Kleinanzeigen jobs for Fahrer in Berlin"),
            {"keyword": "Fahrer", "locationCode": "Berlin"},
        )

    def test_wants_summary(self):
        self.assertTrue(server._wants_summary("Summarize Kleinanzeigen jobs for Fahrer in Berlin"))
        self.assertTrue(server._wants_summary("Job stats for Pflegekraft in München"))
        self.assertTrue(server._wants_summary("What is the company breakdown?"))
        self.assertTrue(server._wants_summary("How many jobs came back?"))
        self.assertTrue(server._wants_summary("Show salary disclosure"))
        self.assertFalse(server._wants_summary("Find Fahrer jobs in Berlin"))
        self.assertFalse(server._wants_summary("Search Kleinanzeigen for Pflegekraft jobs"))

    def test_summarize_jobs_handles_empty_and_malformed_rows(self):
        summary = server.summarize_jobs([{"status": "no_results", "message": "no rows"}])
        self.assertEqual(summary["job_count"], 0)
        self.assertEqual(summary["unique_job_count"], 0)
        self.assertEqual(summary["company_count"], 0)
        self.assertEqual(summary["by_company"], {})
        self.assertEqual(summary["city_count"], 0)
        self.assertEqual(summary["by_city"], {})
        self.assertEqual(summary["plz_count"], 0)
        self.assertEqual(summary["by_plz"], {})
        self.assertEqual(summary["employment_type_count"], 0)
        self.assertEqual(summary["by_employment_type"], {})
        self.assertEqual(summary["job_category_count"], 0)
        self.assertEqual(summary["by_job_category"], {})
        self.assertEqual(summary["experience_count"], 0)
        self.assertEqual(summary["by_experience"], {})
        self.assertEqual(summary["posted_date_count"], 0)
        self.assertEqual(summary["by_posted_date"], {})
        self.assertEqual(summary["salary_period_count"], 0)
        self.assertEqual(summary["by_salary_period"], {})
        self.assertEqual(summary["salary_disclosed_count"], 0)
        self.assertIsNone(summary["salary_disclosure_rate"])
        self.assertEqual(summary["average_salary_eur_by_period"], {})
        self.assertEqual(summary["with_company_count"], 0)
        self.assertEqual(summary["with_city_count"], 0)
        self.assertEqual(summary["with_plz_count"], 0)
        self.assertEqual(summary["with_employment_type_count"], 0)
        self.assertEqual(summary["with_job_category_count"], 0)
        self.assertEqual(summary["with_experience_count"], 0)
        self.assertEqual(summary["with_salary_count"], 0)
        self.assertEqual(summary["with_salary_period_count"], 0)
        self.assertEqual(summary["with_posted_date_count"], 0)
        self.assertEqual(summary["with_url_count"], 0)
        self.assertEqual(summary["with_full_description_count"], 0)
        self.assertEqual(summary["with_image_url_count"], 0)
        self.assertEqual(summary["with_attributes_count"], 0)

        summary = server.summarize_jobs(
            [
                "not a row",
                {"status": "no_results", "message": "x"},
                {
                    "ad_id": "A1",
                    "title": "Fahrer",
                    "company": "Acme",
                    "city": "Berlin",
                    "plz": "10115",
                    "employment_type": "Vollzeit",
                    "job_category": "Fahrer/-in",
                    "experience": "Mit Berufserfahrung",
                    "posted_date": "Heute",
                    "salary_eur": 16.5,
                    "salary_period": "hour",
                    "url": "https://www.kleinanzeigen.de/s-anzeige/a1",
                    "full_description": "Full text",
                    "image_url": "https://img.kleinanzeigen.de/a1.jpg",
                    "attributes": {"Art": "Fahrer/-in"},
                },
                {
                    "ad_id": "B2",
                    "company": "",
                    "city": None,
                    "plz": "",
                    "employment_type": None,
                    "salary_eur": "not-a-number",
                    "salary_period": "month",
                    "url": "https://www.kleinanzeigen.de/s-anzeige/b2",
                },
                {
                    "ad_id": "a1",
                    "company": "Acme",
                    "city": "Berlin",
                    "salary_eur": 2900,
                    "salary_period": "month",
                },
                {"title": "No id or url"},
            ]
        )
        self.assertEqual(summary["job_count"], 3)
        self.assertEqual(summary["unique_job_count"], 2)
        self.assertEqual(summary["company_count"], 1)
        self.assertEqual(summary["by_company"], {"Acme": 2})
        self.assertEqual(summary["city_count"], 1)
        self.assertEqual(summary["by_city"], {"Berlin": 2})
        self.assertEqual(summary["plz_count"], 1)
        self.assertEqual(summary["by_plz"], {"10115": 1})
        self.assertEqual(summary["employment_type_count"], 1)
        self.assertEqual(summary["by_employment_type"], {"Vollzeit": 1})
        self.assertEqual(summary["job_category_count"], 1)
        self.assertEqual(summary["by_job_category"], {"Fahrer/-in": 1})
        self.assertEqual(summary["experience_count"], 1)
        self.assertEqual(summary["by_experience"], {"Mit Berufserfahrung": 1})
        self.assertEqual(summary["posted_date_count"], 1)
        self.assertEqual(summary["by_posted_date"], {"Heute": 1})
        self.assertEqual(summary["salary_period_count"], 2)
        self.assertEqual(summary["by_salary_period"], {"hour": 1, "month": 2})
        self.assertEqual(summary["salary_disclosed_count"], 2)
        self.assertEqual(summary["salary_disclosure_rate"], 0.6667)
        self.assertEqual(
            summary["average_salary_eur_by_period"],
            {"hour": 16.5, "month": 2900.0},
        )
        self.assertEqual(summary["with_company_count"], 2)
        self.assertEqual(summary["with_city_count"], 2)
        self.assertEqual(summary["with_plz_count"], 1)
        self.assertEqual(summary["with_employment_type_count"], 1)
        self.assertEqual(summary["with_job_category_count"], 1)
        self.assertEqual(summary["with_experience_count"], 1)
        self.assertEqual(summary["with_salary_count"], 2)
        self.assertEqual(summary["with_salary_period_count"], 3)
        self.assertEqual(summary["with_posted_date_count"], 1)
        self.assertEqual(summary["with_url_count"], 2)
        self.assertEqual(summary["with_full_description_count"], 1)
        self.assertEqual(summary["with_image_url_count"], 1)
        self.assertEqual(summary["with_attributes_count"], 1)

    def test_job_rows_drops_markers_and_empty_rows(self):
        rows = server._job_rows(
            [
                {"status": "no_results", "message": "x"},
                "bad",
                {"ad_id": "a1"},
                {"ad_id": "  ", "title": "  ", "url": "  "},
                {"title": "Only a title"},
                {"url": " https://www.kleinanzeigen.de/s-anzeige/x/123 "},
            ]
        )
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["ad_id"], "a1")
        self.assertEqual(rows[1]["url"], " https://www.kleinanzeigen.de/s-anzeige/x/123 ")

    def test_validate_card(self):
        card = json.loads((ROOT / "agent-card.json").read_text(encoding="utf-8"))
        self.assertEqual(generate_card.validate_card(card), [])
        broken = json.loads(json.dumps(card))
        broken["supportedInterfaces"][0]["protocolBinding"] = "REST"
        broken["skills"] = []
        errors = generate_card.validate_card(broken)
        self.assertTrue(any("protocolBinding" in e for e in errors))
        self.assertTrue(any("skills" in e for e in errors))


if __name__ == "__main__":
    unittest.main()
