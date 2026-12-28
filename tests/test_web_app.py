"""What only the web page relies on. The routes the panel shares are in
test_api_contract.py.
"""
import os
import tempfile
import unittest
from unittest import mock

from tests import fresh_database, load_app, pc_only


class TestLocalOnly(unittest.TestCase):
    """Browsers do not apply CORS to WebSockets, so /api/ws must refuse other sites,
    which could otherwise read every turn and send messages."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.client = load_app()

    def test_cross_site_websocket_is_refused(self) -> None:
        from starlette.websockets import WebSocketDisconnect

        with self.assertRaises(WebSocketDisconnect):
            with self.client.websocket_connect(
                "ws://127.0.0.1:8123/api/ws", headers={"Origin": "https://evil.example"}
            ) as ws:
                ws.receive_text()

    def test_same_origin_websocket_is_accepted(self) -> None:
        with self.client.websocket_connect(
            "ws://127.0.0.1:8123/api/ws", headers={"Origin": "http://127.0.0.1:8123"}
        ) as ws:
            ws.send_text("{}")

    def test_cross_site_post_is_refused(self) -> None:
        resp = self.client.post(
            "/api/chat/clear", headers={"Origin": "https://evil.example"}
        )
        self.assertEqual(resp.status_code, 403)

    def test_same_site_fetch_metadata_is_refused(self) -> None:
        resp = self.client.get("/api/jobs", headers={"Sec-Fetch-Site": "same-site"})
        self.assertEqual(resp.status_code, 403)

    def test_no_docs_or_openapi_schema_is_served(self) -> None:
        # Not a status check: with a built web/dist the SPA catch-all serves
        # index.html here, without one the 404 is JSON. Neither may be the
        # OpenAPI schema or the Swagger/ReDoc UI.
        for path in ("/docs", "/redoc", "/openapi.json"):
            with self.subTest(path=path):
                resp = self.client.get(path)
                self.assertNotIn('"openapi"', resp.text)
                self.assertNotIn("swagger-ui", resp.text.lower())
                self.assertNotIn("redoc", resp.text.lower())


class TestShellIsNeverStale(unittest.TestCase):
    """After a rebuild the browser must ask again for index.html: a copy served
    from disk keeps naming the old hashed bundle, so nothing visible changes."""

    def test_the_html_shell_revalidates_every_time(self) -> None:
        with tempfile.TemporaryDirectory() as dist:
            with open(os.path.join(dist, "index.html"), "w", encoding="utf-8") as fh:
                fh.write("<!doctype html><title>Wony</title>")
            with mock.patch("helpers.web.web_app._DIST_DIR", dist):
                client = load_app()
            resp = client.get("/some/page")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("cache-control"), "no-cache")


@pc_only
class TestRestartEndpoint(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = load_app()

    def test_a_server_without_a_tray_says_it_cannot_restart(self) -> None:
        with mock.patch("helpers.web.restart._handler", None):
            self.assertFalse(self.client.get("/api/config").json()["can_restart"])
            self.assertEqual(self.client.post("/api/restart").status_code, 409)

    def test_a_registered_handler_is_offered_and_run(self) -> None:
        import threading

        ran = threading.Event()
        with mock.patch("helpers.web.restart._handler", ran.set), \
                mock.patch("helpers.web.restart.time.sleep"):
            self.assertTrue(self.client.get("/api/config").json()["can_restart"])
            self.assertEqual(self.client.post("/api/restart").status_code, 200)
            self.assertTrue(ran.wait(2))


@pc_only
class TestCapabilitiesEndpoint(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = load_app()

    def test_every_capability_has_an_example_and_working_available_are_disjoint(self) -> None:
        caps = self.client.get("/api/capabilities").json()
        self.assertTrue(caps["working"] or caps["available"])
        working_keys = {c["key"] for c in caps["working"]}
        available_keys = {c["key"] for c in caps["available"]}
        self.assertEqual(working_keys & available_keys, set())
        for cap in caps["working"] + caps["available"]:
            with self.subTest(key=cap["key"]):
                self.assertTrue(cap["example"], f"{cap['key']} has no example")


@pc_only
class TestPinsEndpoint(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        import helpers.memory.memory_db as db

        cls.db = db
        fresh_database(cls.addClassCleanup)
        cls.client = load_app()

    def test_unknown_job_is_refused(self) -> None:
        resp = self.client.post(
            "/api/pins",
            json={"pins": [{
                "id": "1", "kind": "run", "job": "definitely_not_a_job",
                "title": "x", "args": {},
            }]},
        )
        self.assertEqual(resp.status_code, 422)

    def test_valid_pins_round_trip(self) -> None:
        # system_status lives in the always-on `status` module, so it is
        # guaranteed registered regardless of which config another test in
        # this process loaded before `import modules` first ran.
        pins = [{
            "id": "1", "kind": "run", "job": "system_status", "module": "status", "title": "Status", "args": {},
        }]
        saved = self.client.post("/api/pins", json={"pins": pins})
        self.assertEqual(saved.status_code, 200)
        fetched = self.client.get("/api/pins").json()["pins"]
        self.assertEqual(fetched, pins)

    def test_pins_saved_before_the_new_layout_read_as_nothing_saved(self) -> None:
        """The dashboard is re-seeded once: the old bare list must not come back."""
        import json

        self.db.set_kv("web.pins", json.dumps([{"id": "1", "kind": "slider", "job": "set_volume", "title": "x"}]))
        self.assertIsNone(self.client.get("/api/pins").json()["pins"])
        self.db.set_kv("web.pins", json.dumps({"layout": 1, "pins": []}))
        self.assertIsNone(self.client.get("/api/pins").json()["pins"])

    def test_a_kind_that_no_longer_exists_is_refused(self) -> None:
        resp = self.client.post(
            "/api/pins",
            json={"pins": [{"id": "1", "kind": "slider", "job": "system_status", "title": "x", "args": {}}]},
        )
        self.assertEqual(resp.status_code, 422)

    def test_a_pin_that_leaves_out_what_its_job_needs_is_refused(self) -> None:
        """A search with no query is a button that can only fail."""
        def search(query: str, limit: int = 5) -> str:
            """Search.

            Args:
                query (str): What to look for. (required)
                limit (int): How many.
            """
            return ""

        pin = {"id": "1", "kind": "run", "job": "search", "module": "web", "title": "Search", "args": {}}
        with mock.patch("helpers.web.web_app.ServiceRegistry.get_all_jobs", return_value={"search": search}):
            resp = self.client.post("/api/pins", json={"pins": [pin]})
            self.assertEqual(resp.status_code, 422)
            self.assertIn("query", resp.text)
            pin["args"] = {"query": "weather"}
            self.assertEqual(self.client.post("/api/pins", json={"pins": [pin]}).status_code, 200)


class TestInvokeChecksArguments(unittest.TestCase):
    def test_an_action_that_does_not_exist_is_refused(self) -> None:
        client = load_app()
        answer = client.post(
            "/api/invoke", json={"name": "background_jobs", "args": {"action": "explode"}}
        ).json()
        self.assertFalse(answer["ok"])
        self.assertIn("must be one of", answer["error"])
