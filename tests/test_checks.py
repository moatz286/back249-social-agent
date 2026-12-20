import json
import os
import pathlib
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from back249_agent import checks, cli, config  # noqa: E402


class Resp:
    def __init__(self, status, body):
        self.status_code, self._body = status, body
        self.text = json.dumps(body)

    def json(self):
        return self._body


class FakeHTTP:
    """Answers GETs by the first matching URL fragment; records what was asked."""

    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append((url, params or {}, headers or {}))
        for frag, resp in self.routes.items():
            if frag in url:
                return resp
        raise AssertionError(f"unexpected request {url}")


ENV = {
    "GEMINI_API_KEY": "g-secret",
    "FB_PAGE_ID": "111",
    "FB_PAGE_ACCESS_TOKEN": "fb-secret",
    "X_CLIENT_ID": "cid",
    "X_CLIENT_SECRET": "csecret",
    "X_REFRESH_TOKEN": "refresh",
    "GH_SECRETS_TOKEN": "gh-secret",
    "GITHUB_REPOSITORY": "me/back249-social-agent",
}

GOOD = {
    "generativelanguage": Resp(200, {"name": "models/x"}),
    "/debug_token": Resp(200, {"data": {"scopes": ["pages_manage_posts", "pages_show_list"],
                                        "expires_at": 0}}),
    "graph.facebook.com": Resp(200, {"id": "111", "name": "Back in 249"}),
    "api.github.com": Resp(200, {"key": "k", "key_id": "1"}),
    "api.x.com/2/users/me": Resp(200, {"data": {"username": "backin249", "name": "Back in 249"}}),
}


class CheckKeysTests(unittest.TestCase):
    def setUp(self):
        p = mock.patch.dict(os.environ, ENV, clear=True)
        p.start()
        self.addCleanup(p.stop)
        for attr, val in (("PROVIDER", "gemini"), ("MODEL", "gemini-3.5-flash-lite")):
            p2 = mock.patch.object(config, attr, val)
            p2.start()
            self.addCleanup(p2.stop)

    def run_checks(self, routes, token_fn=lambda: "x-access"):
        lines = []
        code = checks.run(FakeHTTP(routes), token_fn, out=lines.append)
        return code, "\n".join(lines)

    def test_all_good_and_no_secret_printed(self):
        code, out = self.run_checks(dict(GOOD))
        self.assertEqual(code, 0, out)
        self.assertIn("All keys work.", out)
        self.assertIn("Page 'Back in 249' (111); can post; token never expires", out)
        self.assertIn("posts as @backin249", out)
        for secret in ("g-secret", "fb-secret", "csecret", "refresh", "gh-secret", "x-access"):
            self.assertNotIn(secret, out)

    def test_user_token_instead_of_page_token(self):
        routes = dict(GOOD)
        routes["graph.facebook.com"] = Resp(200, {"id": "999", "name": "Mutaz"})
        code, out = self.run_checks(routes)
        self.assertEqual(code, 1)
        self.assertIn("the token is for 'Mutaz' (id 999), not Page 111", out)

    def test_page_token_without_publish_permission(self):
        routes = dict(GOOD)
        routes["/debug_token"] = Resp(200, {"data": {"scopes": ["pages_show_list"], "expires_at": 0}})
        code, out = self.run_checks(routes)
        self.assertEqual(code, 1)
        self.assertIn("lacks pages_manage_posts", out)

    def test_expiring_page_token_is_a_warning(self):
        routes = dict(GOOD)
        routes["/debug_token"] = Resp(200, {"data": {"scopes": ["pages_manage_posts"],
                                                     "expires_at": 1798761600}})
        code, out = self.run_checks(routes)
        self.assertEqual(code, 0)
        self.assertIn("expires on 2027-01-01", out)

    def test_rejected_facebook_token(self):
        routes = dict(GOOD)
        routes["graph.facebook.com"] = Resp(400, {"error": {"message": "Error validating access token"}})
        code, out = self.run_checks(routes)
        self.assertEqual(code, 1)
        self.assertIn("Error validating access token", out)

    def test_missing_secrets_are_named(self):
        del os.environ["FB_PAGE_ACCESS_TOKEN"]
        del os.environ["GEMINI_API_KEY"]
        code, out = self.run_checks(dict(GOOD))
        self.assertEqual(code, 1)
        self.assertIn("secret FB_PAGE_ACCESS_TOKEN not set", out)
        self.assertIn("secret GEMINI_API_KEY is not set", out)

    def test_bad_writer_key_and_unknown_model(self):
        routes = dict(GOOD)
        routes["generativelanguage"] = Resp(403, {"error": {"message": "API key not valid"}})
        self.assertIn("API key was rejected", self.run_checks(routes)[1])
        routes["generativelanguage"] = Resp(404, {"error": {"message": "not found"}})
        self.assertIn("check the BACK249_MODEL variable", self.run_checks(routes)[1])

    def test_claude_writer_uses_anthropic_models_endpoint(self):
        os.environ["ANTHROPIC_API_KEY"] = "a-secret"
        http = FakeHTTP({**GOOD, "api.anthropic.com": Resp(200, {"id": "claude-sonnet-5-5"})})
        with mock.patch.object(config, "PROVIDER", "anthropic"), \
                mock.patch.object(config, "MODEL", "claude-sonnet-5-5"):
            r = checks.check_writer(http)
        self.assertEqual(r.status, checks.OK)
        url, _, headers = http.calls[0]
        self.assertTrue(url.endswith("/v1/models/claude-sonnet-5-5"))
        self.assertEqual(headers["x-api-key"], "a-secret")

    def test_x_not_refreshed_when_github_token_is_broken(self):
        routes = dict(GOOD)
        routes["api.github.com"] = Resp(403, {"message": "Resource not accessible"})
        refreshed = []
        code, out = self.run_checks(routes, token_fn=lambda: refreshed.append(1) or "t")
        self.assertEqual(code, 1)
        self.assertEqual(refreshed, [], "X must not be refreshed if the new token can't be saved")
        self.assertIn("skipped: fix GH_SECRETS_TOKEN first", out)

    def test_x_sign_in_failure_explains_the_fix(self):
        def boom():
            raise RuntimeError('X token error 400: {"error":"invalid_request"}')
        code, out = self.run_checks(dict(GOOD), token_fn=boom)
        self.assertEqual(code, 1)
        self.assertIn("x-login", out)

    def test_cli_has_check_keys(self):
        with mock.patch.object(checks, "run", return_value=0) as run:
            self.assertEqual(cli.main(["check-keys"]), 0)
        run.assert_called_once()


if __name__ == "__main__":
    unittest.main()
