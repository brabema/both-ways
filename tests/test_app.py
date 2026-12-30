import json, sys, unittest
from unittest.mock import patch
from pathlib import Path
import httpx
from fastapi.testclient import TestClient
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import create_app

HOME = {"origin": "http://testserver"}

class Server(unittest.TestCase):
    def client(self, answer, key="test-key"):
        self.seen = []
        def handler(request):
            self.seen.append(request); return answer(request)
        return TestClient(create_app(key, httpx.MockTransport(handler)))

    def secret(self, request):
        return httpx.Response(200, json={"client_secret": {"value": "one-time"}, "ice_servers": [{"urls": ["stun:x"]}]})

    def test_optional_lips(self):
        import runpy
        from unittest.mock import Mock
        import lips
        with patch("lips.download") as download:
            runpy.run_module("lips.__main__", run_name="__main__")
            download.assert_called_once_with()
        hearing = Mock(state="loading")
        c = TestClient(create_app("", hearing=hearing))
        body = bytes(50 * lips.FRAME_BYTES)
        def post(data):
            return c.post("/api/lips", content=data, headers=HOME)
        self.assertEqual(c.get("/api/status").json()["lips"], "loading")
        self.assertEqual(post(body).status_code, 503)
        hearing.state = "ready"
        self.assertEqual(c.get("/api/status").json()["lips"], "ready")
        self.assertEqual(post(body[:-1]).status_code, 422)
        self.assertEqual(post(body * 2).status_code, 413)
        self.assertEqual(c.post("/api/lips", content=body).status_code, 403)
        hearing.clean.return_value = None
        self.assertEqual(post(body).status_code, 429)
        hearing.clean.return_value = body[:64000]
        self.assertEqual(post(body).content, body[:64000])
        hearing.clean.assert_called_with(body)

    def test_session_returns_only_the_one_time_secret(self):
        r = self.client(self.secret).post("/api/session", json={}, headers=HOME)
        self.assertEqual(r.json(), {"secret": "one-time", "ice_servers": [{"urls": ["stun:x"]}]})
        self.assertNotIn("test-key", r.text)
        slr = json.loads(self.seen[0].content)["session"]["slr"]
        self.assertTrue(slr["sign_activity_detection"]["autotrigger"])
        self.assertEqual(self.seen[0].headers["sign-speak-beta"], "sign-activity-detection")

    def test_button_mode_needs_no_preview_feature(self):
        self.client(self.secret).post("/api/session", json={"hands_free": False}, headers=HOME)
        self.assertNotIn("sign_activity_detection", json.loads(self.seen[0].content)["session"]["slr"])
        self.assertNotIn("sign-speak-beta", self.seen[0].headers)

    def test_other_sites_cannot_spend_credit(self):
        c = self.client(self.secret)
        for headers in ({}, {"origin": "https://evil.example"}):
            self.assertEqual(c.post("/api/session", json={}, headers=headers).status_code, 403)
            self.assertEqual(c.post("/api/speak", json={"text": "hi"}, headers=headers).status_code, 403)
        self.assertEqual(self.seen, [])

    def test_refusals_are_explained_without_account_details(self):
        r = self.client(lambda q: httpx.Response(402, json={"error": "acct_123"})).post("/api/session", json={}, headers=HOME)
        self.assertEqual((r.status_code, r.json()["detail"]), (502, "The Sign-Speak account is out of credit."))
        def down(q): raise httpx.ConnectError("no")
        self.assertIn("could not be reached", self.client(down).post("/api/session", json={}, headers=HOME).json()["detail"])

    def test_without_a_key_nothing_is_called(self):
        c = self.client(self.secret, key="")
        with patch.object(Path, "is_file", return_value=False):
            self.assertEqual(c.get("/api/status").json(), {"live": False, "sample_signer": False, "lips": "off"})
        self.assertEqual(c.post("/api/session", json={}, headers=HOME).status_code, 503)
        self.assertEqual(self.seen, [])

    def test_optional_signer(self):
        c = self.client(self.secret)
        for present in (False, True):
            with patch.object(Path, "is_file", autospec=True, return_value=present) as exists:
                self.assertEqual(c.get("/api/status").json(), {"live": True, "sample_signer": present, "lips": "off"})
                exists.assert_called_once_with(Path(__file__).resolve().parents[1] / "static" / "sample-signer.mp4")

    def test_pose_assets(self):
        client = self.client(self.secret)
        for name, mime in [("vision_bundle.mjs", "text/javascript"),
                           ("vision_wasm_internal.wasm", "application/wasm"),
                           ("pose_landmarker_lite.task", "application/octet-stream")]:
            response = client.get("/vision/" + name)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["content-type"], mime)
            self.assertIn("max-age=", response.headers["cache-control"])
        csp = client.get("/").headers["content-security-policy"]
        self.assertIn("script-src 'self' 'wasm-unsafe-eval';", csp)
        self.assertNotIn("'unsafe-eval'", csp)
        self.assertNotIn("'unsafe-inline'", csp)

    def test_speech(self):
        c = self.client(lambda q: httpx.Response(200, content=b"mp3"))
        r = c.post("/api/speak", json={"text": "Hello", "voice": "nobody"}, headers=HOME)
        self.assertEqual((r.content, r.headers["content-type"]), (b"mp3", "audio/mpeg"))
        self.assertEqual(json.loads(self.seen[0].content), {"model": "tts.1", "voice": "default-female", "input": "Hello"})
        self.assertEqual(c.post("/api/speak", json={"text": "x" * 601}, headers=HOME).status_code, 422)

class Phone(unittest.TestCase):
    def client(self, **options):
        return TestClient(create_app("test-key", httpx.MockTransport(lambda q: httpx.Response(500)), **options),
                          base_url=options.pop("base", "https://192.168.1.20"), follow_redirects=False)

    def test_the_phone_gets_in_only_with_the_code(self):
        c = self.client(code="right")
        for path in ("/", "/api/status", "/live.js", "/?code=wrong", "/?code="):
            self.assertEqual(c.get(path).status_code, 403, path)
        self.assertEqual(c.post("/api/speak", json={"text": "hi"}, headers={"origin": "https://192.168.1.20"}).status_code, 403)
        r = c.get("/?code=right")
        self.assertEqual((r.status_code, r.headers["location"]), (303, "/"))
        for word in ("HttpOnly", "Secure", "SameSite=strict"): self.assertIn(word, r.headers["set-cookie"])
        self.assertEqual(c.get("/").status_code, 200)

    def test_only_this_computer_sees_the_code(self):
        app = create_app("k", phone_url="https://192.168.1.20:8921/?code=abc")
        self.assertIn("<svg", TestClient(app, base_url="http://127.0.0.1:8920").get("/api/phone").json()["qr"])
        self.assertEqual(TestClient(app, base_url="http://evil.example").get("/api/phone").json()["url"], "")
        self.assertEqual(TestClient(create_app("k"), base_url="http://127.0.0.1").get("/api/phone").json()["url"], "")

if __name__ == "__main__":
    unittest.main()
