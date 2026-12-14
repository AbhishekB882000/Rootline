"""The EVAC web API answers only its own pages, and never sends a traceback [A2-003/B5-004, B5-005]."""
from __future__ import annotations

import unittest

import helpers  # noqa: F401  (puts the app folder on sys.path)
from evac.core.errors import MissingConfig
from evac.web.app import create_app

LOCAL = "127.0.0.1:5300"


class GuardTest(unittest.TestCase):
    def setUp(self) -> None:
        self.app = create_app()
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()

    def post(self, path: str, **kw):
        kw.setdefault("headers", {})
        kw["headers"].setdefault("Host", LOCAL)
        return self.client.post(path, **kw)

    def test_evil_origin_is_403(self) -> None:
        r = self.post("/api/run/stop", json={}, headers={"Origin": "http://evil.test"})
        self.assertEqual(r.status_code, 403)

    def test_evil_host_is_403(self) -> None:
        r = self.client.get("/api/health", headers={"Host": "evil.test"})
        self.assertEqual(r.status_code, 403)

    def test_form_post_is_415(self) -> None:
        r = self.post("/api/run/stop", data={"a": "b"})
        self.assertEqual(r.status_code, 415)
        r = self.post("/api/profiles/default", data="x", content_type="text/plain")
        self.assertEqual(r.status_code, 415)

    def test_same_origin_json_post_passes_the_guard(self) -> None:
        r = self.post("/api/run/stop", json={}, headers={"Origin": f"http://{LOCAL}"})
        self.assertEqual(r.status_code, 404)  # reaches the route: "no run"
        self.assertEqual(r.get_json()["error"], "no run")
        r = self.client.get("/api/health", headers={"Host": LOCAL})
        self.assertEqual(r.status_code, 200)

    def test_localhost_name_is_allowed(self) -> None:
        r = self.client.get("/api/health", headers={"Host": "localhost:5300"})
        self.assertEqual(r.status_code, 200)


class ErrorResponseTest(unittest.TestCase):
    def test_unexpected_error_has_incident_and_no_trace(self) -> None:
        import evac.web.app as webapp
        app = webapp.create_app()
        st = app.config["STATE"]

        def explode() -> None:
            raise RuntimeError("secret internal detail C:\\Users\\x")
        st.reload_catalogue = explode
        r = app.test_client().post("/api/catalogue/reload", json={}, headers={"Host": LOCAL})
        self.assertEqual(r.status_code, 500)
        data = r.get_json()
        self.assertEqual(data["error"], "Unexpected error")
        self.assertRegex(data["incident"], r"^[0-9a-f]{8}$")
        self.assertIn(data["incident"], data["fix"])
        self.assertNotIn("trace", data)
        self.assertNotIn("secret internal detail", r.get_data(as_text=True))

    def test_evac_error_keeps_cause_and_fix(self) -> None:
        import evac.web.app as webapp
        app = webapp.create_app()

        def explode() -> None:
            raise MissingConfig("cfg.x is missing", cause="not set in the profile", fix="Set cfg.x")
        app.config["STATE"].reload_catalogue = explode
        r = app.test_client().post("/api/catalogue/reload", json={}, headers={"Host": LOCAL})
        data = r.get_json()
        self.assertEqual(r.status_code, 500)
        self.assertIn("cfg.x is missing", data["error"])
        self.assertEqual(data["fix"], "Set cfg.x")
        self.assertNotIn("trace", data)


if __name__ == "__main__":
    unittest.main()
