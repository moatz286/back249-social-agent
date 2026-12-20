import json
import pathlib
import sys
import tempfile
import unittest
import datetime as dt

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from back249_agent import cli, config, history, writer
from back249_agent.xlen import weighted_length

GOOD = {
    "facebook_ar": "رائحة المطر في الحي القديم ما بتتنسى، ولا صوت الجيران وهم بيلموا الغسيل قبل ما تنزل أول نقطة. "
                   "كل واحد فينا عنده صورة من الخريف في البيت. شاركنا صورة تذكّرك بالبيت 🌧️ #249",
    "x_ar": "رائحة المطر في الحي القديم ما بتتنسى. شاركنا صورة تذكّرك بالبيت #249",
    "x_en": "The smell of rain in the old neighborhood never leaves you. Share a photo that reminds you of home.",
}


class Tests(unittest.TestCase):
    def test_validate_ok(self):
        self.assertEqual(writer.validate(GOOD, []), [])

    def test_validate_rejects_url_english_in_arabic_and_long(self):
        bad = dict(GOOD, x_ar="مرحبا https://evil.example")
        self.assertTrue(writer.validate(bad, []))
        self.assertTrue(writer.validate(dict(GOOD, x_ar="hello"), []))
        self.assertTrue(writer.validate(dict(GOOD, x_ar="ب" * 300), []))
        self.assertTrue(writer.validate(dict(GOOD, x_en="سلام"), []))
        self.assertTrue(writer.validate(dict(GOOD, facebook_ar="ب #a #b #c #d"), []))

    def test_validate_rejects_sad_words_and_storage_pitch(self):
        sad = dict(GOOD, facebook_ar=GOOD["facebook_ar"].replace("ما بتتنسى", "بتقلب علينا المواجع"))
        self.assertTrue(any("avoids" in e for e in writer.validate(sad, [])))
        storage = dict(GOOD, x_ar="احفظ صورك عشان ما تضيع #249")
        self.assertTrue(any("avoids" in e for e in writer.validate(storage, [])))
        english = dict(GOOD, x_en="Keep them safe in one place, your photo backup.")
        self.assertTrue(any("avoids" in e for e in writer.validate(english, [])))

    def test_validate_rejects_repeat(self):
        self.assertIn("too similar to a recent post", writer.validate(GOOD, [GOOD["facebook_ar"]]))

    def test_x_length(self):
        self.assertEqual(weighted_length("abc"), 3)
        self.assertEqual(weighted_length("ب" * 10), 10)
        self.assertEqual(weighted_length("x https://a.b/c"), 2 + 23)
        self.assertEqual(weighted_length("😀"), 2)

    def test_generate_retries_then_succeeds(self):
        prompts = []

        def fake(system, user):
            prompts.append(user)
            return "not json" if len(prompts) == 1 else json.dumps(GOOD, ensure_ascii=False)

        post = writer.generate("regular", "nostalgia", [], complete=fake)
        self.assertEqual(post["x_en"], GOOD["x_en"])
        self.assertEqual(len(prompts), 2)
        self.assertIn("Problems", prompts[1])  # the retry says what was wrong

    def test_generate_gives_up(self):
        with self.assertRaises(RuntimeError):
            writer.generate("regular", "tip", [], complete=lambda s, u: "{}", tries=2)

    def test_generate_does_not_retry_a_refusal(self):
        calls = []

        def fake(system, user):
            calls.append(1)
            raise writer.Refused("declined")

        with self.assertRaises(writer.Refused):
            writer.generate("regular", "tip", [], complete=fake)
        self.assertEqual(len(calls), 1)

    def test_validate_rejects_short_facebook(self):
        errs = writer.validate(dict(GOOD, facebook_ar="قصير جدا #249"), [])
        self.assertTrue(any("150-500" in e for e in errs))

    def test_anthropic_request(self):
        """The request asks for structured output, low effort, room to think and a
        refusal fallback; refusals and cut-off replies are reported."""
        import types
        sent = {}

        def make(stop_reason, text):
            def create(**kw):
                sent.update(kw)
                return types.SimpleNamespace(
                    stop_reason=stop_reason,
                    stop_details=types.SimpleNamespace(category="general_harms"),
                    content=[types.SimpleNamespace(type="thinking", thinking=""),
                             types.SimpleNamespace(type="text", text=text)])
            client = types.SimpleNamespace(beta=types.SimpleNamespace(
                messages=types.SimpleNamespace(create=create)))
            return types.SimpleNamespace(Anthropic=lambda: client)

        saved = sys.modules.get("anthropic")
        try:
            sys.modules["anthropic"] = make("end_turn", '{"a": 1}')
            self.assertEqual(writer._anthropic_complete("SYS", "USER"), '{"a": 1}')
            self.assertEqual(sent["fallbacks"], "default")
            self.assertIn("server-side-fallback-2026-07-01", sent["betas"])
            self.assertEqual(sent["output_config"]["format"]["schema"], writer.POST_SCHEMA)
            self.assertEqual(sent["output_config"]["effort"], config.EFFORT)
            self.assertGreaterEqual(sent["max_tokens"], 8000)
            sys.modules["anthropic"] = make("refusal", "")
            with self.assertRaises(writer.Refused):
                writer._anthropic_complete("SYS", "USER")
            sys.modules["anthropic"] = make("max_tokens", '{"a"')
            with self.assertRaises(ValueError):
                writer._anthropic_complete("SYS", "USER")
        finally:
            if saved is None:
                sys.modules.pop("anthropic", None)
            else:
                sys.modules["anthropic"] = saved

    def test_pillar_rotation(self):
        items = []
        seen = []
        for _ in range(len(config.PILLARS) * 2):
            p = history.pick_pillar(items)
            seen.append(p)
            items.append({"pillar": p})
        self.assertEqual(seen[:5], seen[5:])
        self.assertEqual(len(set(seen[:5])), 5)

    def test_occasion(self):
        self.assertIsNotNone(writer.todays_occasion(dt.date(2027, 1, 1)))
        self.assertIsNone(writer.todays_occasion(dt.date(2027, 1, 2)))

    def test_prompt_contains_rules_and_recent(self):
        self.assertIn("politics", writer.system_prompt())
        self.assertIn("RECENT_X", writer.build_prompt("regular", "tip", ["RECENT_X"]))

    def test_publish_partial_failure_is_logged_and_nonzero(self):
        with tempfile.TemporaryDirectory() as d:
            path = pathlib.Path(d) / "h.json"

            def x_ok(*a):
                return {"x_id": "1"}

            def fb_fail(*a):
                raise RuntimeError("boom")

            rc = cli.publish(GOOD, "regular", "tip", False, path, x_ok, fb_fail)
            self.assertEqual(rc, 1)
            self.assertEqual(history.load(path)[0]["x_id"], "1")

    def test_publish_keeps_x_post_when_only_the_reply_fails(self):
        from back249_agent import publishers
        with tempfile.TemporaryDirectory() as d:
            path = pathlib.Path(d) / "h.json"

            def x_half(*a):
                raise publishers.PartialPost({"x_id": "9"}, "English reply failed")

            def fb_fail(*a):
                raise RuntimeError("boom")

            rc = cli.publish(GOOD, "regular", "tip", False, path, x_half, fb_fail)
            self.assertEqual(rc, 1)
            self.assertEqual(history.load(path)[0]["x_id"], "9")  # recorded, so it is not repeated

    def test_fix_spelling_tea(self):
        post = writer.fix_spelling(dict(GOOD, facebook_ar="شاهي العصر والشاهي بالنعناع مع شاهين",
                                        x_ar="وشاهي الصباح"))
        self.assertEqual(post["facebook_ar"], "شاي العصر والشاي بالنعناع مع شاهين")
        self.assertEqual(post["x_ar"], "وشاي الصباح")

    def test_generate_fixes_spelling_before_returning(self):
        bad = dict(GOOD, facebook_ar=GOOD["facebook_ar"] + " وشاهي")
        post = writer.generate("regular", "tip", [], complete=lambda s, u: json.dumps(bad))
        self.assertIn("وشاي", post["facebook_ar"])
        self.assertNotIn("شاهي", post["facebook_ar"])

    def test_history_merge_combines_versions_of_the_same_post(self):
        post = {"ts": "2026-12-20T21:13:56+00:00", "kind": "regular", "facebook_ar": "ف",
                "x_ar": "س", "fb_id": "1"}
        caught_up = dict(post, x_id="9", x_reply_id="10")
        merged = history.merge([caught_up], [post])
        self.assertEqual(merged, [caught_up])

    def test_x_catch_up_posts_the_missed_post_only_to_x(self):
        with tempfile.TemporaryDirectory() as d:
            path = pathlib.Path(d) / "history.json"
            done = {"ts": "2026-12-19T10:00:00+00:00", "kind": "regular", "facebook_ar": "أ",
                    "x_ar": "أ", "x_en": "a", "fb_id": "1", "x_id": "5"}
            missed = {"ts": "2026-12-20T21:13:56+00:00", "kind": "regular", "facebook_ar": "ب",
                      "x_ar": "ب عربي", "x_en": "b english", "fb_id": "2"}
            path.write_text(json.dumps([done, missed], ensure_ascii=False), encoding="utf-8")
            calls = []

            def fake_x(ar, en, link):
                calls.append((ar, en, link))
                return {"x_id": "9", "x_reply_id": "10"}

            old = config.DRY_RUN
            config.DRY_RUN = False
            try:
                self.assertEqual(cli.cmd_x_catch_up(None, x_fn=fake_x, hist_path=path), 0)
                # nothing left to catch up: a second run posts nothing
                self.assertEqual(cli.cmd_x_catch_up(None, x_fn=fake_x, hist_path=path), 0)
            finally:
                config.DRY_RUN = old
            self.assertEqual(calls, [("ب عربي", "b english", config.SITE_URL)])
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(len(saved), 2)
            self.assertEqual(saved[1]["x_id"], "9")
            self.assertEqual(saved[1]["fb_id"], "2")

    def test_x_catch_up_dry_run_and_failure(self):
        with tempfile.TemporaryDirectory() as d:
            path = pathlib.Path(d) / "history.json"
            missed = {"ts": "t", "kind": "regular", "facebook_ar": "ب", "x_ar": "ب", "x_en": "b"}
            path.write_text(json.dumps([missed], ensure_ascii=False), encoding="utf-8")
            calls = []
            self.assertEqual(cli.cmd_x_catch_up(None, x_fn=lambda *a: calls.append(a), hist_path=path), 0)
            self.assertEqual(calls, [], "dry run must not post")

            def broke(*a):
                raise RuntimeError("X error 402: credits depleted")
            old = config.DRY_RUN
            config.DRY_RUN = False
            try:
                self.assertEqual(cli.cmd_x_catch_up(None, x_fn=broke, hist_path=path), 1)
            finally:
                config.DRY_RUN = old
            self.assertNotIn("x_id", json.loads(path.read_text(encoding="utf-8"))[0])

    def test_history_merge_keeps_both_runs(self):
        old = {"ts": "2027-01-01T16:00:00+00:00", "pillar": "tip"}
        daily = {"ts": "2027-01-02T16:00:00+00:00", "pillar": "nostalgia"}
        release = {"ts": "2027-01-03T09:00:00+00:00", "pillar": "release"}
        merged = history.merge([old, release], [old, daily])
        self.assertEqual([m["pillar"] for m in merged], ["tip", "nostalgia", "release"])

    def test_x_token_refresh_saves_the_new_refresh_token_first(self):
        import os
        from unittest import mock
        from back249_agent import xauth
        saved = []
        resp = mock.Mock(ok=True)
        resp.json.return_value = {"access_token": "AT", "refresh_token": "RT2"}
        env = {"X_CLIENT_ID": "cid", "X_CLIENT_SECRET": "cs", "X_REFRESH_TOKEN": "RT1"}
        with mock.patch.dict(os.environ, env), mock.patch.object(xauth.requests, "post", return_value=resp) as post:
            self.assertEqual(xauth.access_token(save=saved.append), "AT")
            self.assertEqual(saved, ["RT2"])
            self.assertEqual(os.environ["X_REFRESH_TOKEN"], "RT2")
            kw = post.call_args.kwargs
            self.assertEqual(kw["data"]["grant_type"], "refresh_token")
            self.assertEqual(kw["data"]["refresh_token"], "RT1")
            self.assertEqual(kw["auth"], ("cid", "cs"))

    def test_new_refresh_token_is_saved_as_an_encrypted_repo_secret(self):
        import base64, os
        from unittest import mock
        try:
            from nacl import encoding, public
        except ImportError:
            self.skipTest("pynacl not installed")
        from back249_agent import xauth
        key = public.PrivateKey.generate()
        got = mock.Mock(ok=True)
        got.json.return_value = {"key_id": "k1", "key": key.public_key.encode(encoding.Base64Encoder()).decode()}
        put = mock.Mock(ok=True)
        env = {"GH_SECRETS_TOKEN": "ghp", "GITHUB_REPOSITORY": "me/back249-social-agent"}
        with mock.patch.dict(os.environ, env), \
                mock.patch.object(xauth.requests, "get", return_value=got), \
                mock.patch.object(xauth.requests, "put", return_value=put) as p:
            xauth.save_refresh_token("RT-new")
        url, body = p.call_args.args[0], p.call_args.kwargs["json"]
        self.assertTrue(url.endswith("/repos/me/back249-social-agent/actions/secrets/X_REFRESH_TOKEN"))
        self.assertEqual(body["key_id"], "k1")
        plain = public.SealedBox(key).decrypt(base64.b64decode(body["encrypted_value"]))
        self.assertEqual(plain, b"RT-new")

    def test_post_x_posts_then_replies(self):
        from unittest import mock
        from back249_agent import publishers
        calls = []

        def fake_post(url, json, timeout, headers):
            calls.append((json, headers["Authorization"]))
            r = mock.Mock(ok=True)
            r.json.return_value = {"data": {"id": str(len(calls))}}
            return r

        with mock.patch.object(publishers.requests, "post", side_effect=fake_post):
            ids = publishers.post_x("مرحبا", "Hello", "https://x.example", token="AT")
        self.assertEqual(ids, {"x_id": "1", "x_reply_id": "2"})
        self.assertEqual(calls[1][0]["reply"]["in_reply_to_tweet_id"], "1")
        self.assertEqual(calls[0][1], "Bearer AT")

    def test_post_x_reply_failure_keeps_main_id(self):
        from unittest import mock
        from back249_agent import publishers
        ok = mock.Mock(ok=True)
        ok.json.return_value = {"data": {"id": "7"}}
        bad = mock.Mock(ok=False, status_code=503, text="busy")
        with mock.patch.object(publishers.requests, "post", side_effect=[ok, bad]):
            with self.assertRaises(publishers.PartialPost) as cm:
                publishers.post_x("مرحبا", "Hello", "https://x.example", token="AT")
        self.assertEqual(cm.exception.ids, {"x_id": "7"})

    def test_publish_dry_run_writes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            path = pathlib.Path(d) / "h.json"
            self.assertEqual(cli.publish(GOOD, "regular", "tip", True, path), 0)
            self.assertFalse(path.exists())

    def test_publish_both_ok(self):
        with tempfile.TemporaryDirectory() as d:
            path = pathlib.Path(d) / "h.json"
            rc = cli.publish(GOOD, "regular", "tip", False, path, lambda *a: {"x_id": "1"}, lambda *a: {"fb_id": "2"})
            self.assertEqual(rc, 0)
            e = history.load(path)[0]
            self.assertEqual((e["x_id"], e["fb_id"]), ("1", "2"))


class GeminiTests(unittest.TestCase):
    def _call(self, status, body):
        import os
        from unittest import mock
        resp = mock.Mock(status_code=status, text=json.dumps(body))
        resp.json.return_value = body
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "k"}), \
                mock.patch("time.sleep"), \
                mock.patch("requests.post", return_value=resp) as post:
            try:
                return writer._gemini_complete("SYS", "USER"), post
            except Exception as e:
                return e, post

    def test_returns_text_and_strips_additional_properties(self):
        out, post = self._call(200, {"candidates": [{"finishReason": "STOP",
                               "content": {"parts": [{"text": '{"a": 1}'}]}}]})
        self.assertEqual(out, '{"a": 1}')
        schema = post.call_args.kwargs["json"]["generationConfig"]["responseSchema"]
        self.assertNotIn("additionalProperties", json.dumps(schema))
        self.assertEqual(post.call_args.kwargs["headers"], {"x-goog-api-key": "k"})

    def test_safety_block_is_refused(self):
        out, _ = self._call(200, {"candidates": [{"finishReason": "SAFETY", "content": {"parts": []}}]})
        self.assertIsInstance(out, writer.Refused)

    def test_http_error_raises_after_retries(self):
        out, post = self._call(429, {"error": "quota"})
        self.assertIsInstance(out, RuntimeError)
        self.assertEqual(post.call_count, 5)


if __name__ == "__main__":
    unittest.main()
