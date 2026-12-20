"""`check-keys`: confirms every key works without posting anything.

Each check makes one harmless read request (or, for X, the same token refresh a
real run does) and reports what it found. Secret values are never printed; only
the names of the secrets and what the services say about them.

    python -m back249_agent check-keys
"""
import os

import requests

from . import config

OK, FAIL, WARN = "OK", "FAIL", "WARN"


class Result:
    def __init__(self, name, status, detail):
        self.name, self.status, self.detail = name, status, detail

    def __repr__(self):
        return f"Result({self.name!r}, {self.status!r}, {self.detail!r})"


def _missing(*names):
    return [n for n in names if not os.getenv(n)]


def _err(resp):
    """A short, safe description of an error reply (APIs don't echo our keys)."""
    try:
        body = resp.json()
        msg = (body.get("error") or {}) if isinstance(body.get("error"), dict) else body
        text = msg.get("message") or msg.get("detail") or msg.get("title") or str(body)
    except ValueError:
        text = resp.text
    return f"{resp.status_code}: {str(text)[:200]}"


def check_writer(http=requests):
    """The AI that writes the posts: the key works and the model exists."""
    if config.PROVIDER == "gemini":
        if _missing("GEMINI_API_KEY"):
            return Result("Writer (Gemini)", FAIL, "secret GEMINI_API_KEY is not set")
        r = http.get(f"https://generativelanguage.googleapis.com/v1beta/models/{config.MODEL}",
                     headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"]}, timeout=30)
        name = "Writer (Gemini)"
    else:
        if _missing("ANTHROPIC_API_KEY"):
            return Result("Writer (Claude)", FAIL, "secret ANTHROPIC_API_KEY is not set")
        r = http.get(f"https://api.anthropic.com/v1/models/{config.MODEL}",
                     headers={"x-api-key": os.environ["ANTHROPIC_API_KEY"],
                              "anthropic-version": "2023-06-01"}, timeout=30)
        name = "Writer (Claude)"
    if r.status_code == 200:
        return Result(name, OK, f"key works, model {config.MODEL} is available")
    if r.status_code in (401, 403):
        return Result(name, FAIL, f"the API key was rejected ({_err(r)})")
    if r.status_code == 404:
        return Result(name, FAIL, f"model {config.MODEL} not found; check the BACK249_MODEL variable")
    return Result(name, FAIL, _err(r))


def check_facebook(http=requests):
    """The Page token belongs to FB_PAGE_ID, can publish, and when it expires."""
    name = "Facebook Page"
    missing = _missing("FB_PAGE_ID", "FB_PAGE_ACCESS_TOKEN")
    if missing:
        return Result(name, FAIL, "secret " + " and ".join(missing) + " not set")
    page_id, token = os.environ["FB_PAGE_ID"].strip(), os.environ["FB_PAGE_ACCESS_TOKEN"].strip()
    graph = f"https://graph.facebook.com/{config.GRAPH_VERSION}"
    r = http.get(f"{graph}/me", params={"fields": "id,name", "access_token": token}, timeout=30)
    if r.status_code != 200:
        return Result(name, FAIL, f"the token was rejected ({_err(r)}); make a new Page token")
    me = r.json()
    if me.get("id") != page_id:
        return Result(name, FAIL,
                      f"the token is for '{me.get('name')}' (id {me.get('id')}), not Page {page_id}. "
                      "Use the Page's access_token from GET me/accounts, not your user token, "
                      "and that Page's id as FB_PAGE_ID")
    detail = f"Page '{me.get('name')}' ({page_id})"

    # Which permissions and how long: a token may inspect itself. Best effort.
    d = http.get(f"{graph}/debug_token", params={"input_token": token, "access_token": token}, timeout=30)
    if d.status_code != 200:
        return Result(name, WARN, detail + "; could not read its permissions, checked at the first post")
    info = d.json().get("data", {})
    scopes = set(info.get("scopes") or [])
    if "pages_manage_posts" not in scopes:
        return Result(name, FAIL, detail + "; the token lacks pages_manage_posts, so it cannot post. "
                      "Generate it again with that permission ticked")
    expires = info.get("expires_at")
    if expires:
        import datetime as dt
        when = dt.datetime.fromtimestamp(expires, dt.timezone.utc).strftime("%Y-%m-%d")
        return Result(name, WARN, detail + f"; can post, but the token expires on {when}. "
                      "Make it from a long-lived (extended) user token so it never expires")
    return Result(name, OK, detail + "; can post; token never expires")


def check_github(http=requests):
    """GH_SECRETS_TOKEN can reach this repo's secrets (needed to save X's new refresh token)."""
    name = "GitHub (GH_SECRETS_TOKEN)"
    repo = os.getenv("GITHUB_REPOSITORY")
    if not repo:
        return Result(name, OK, "not running in GitHub Actions; X tokens are saved to .x_refresh_token")
    if _missing("GH_SECRETS_TOKEN"):
        return Result(name, FAIL, "secret GH_SECRETS_TOKEN is not set; X would break after its first token change")
    r = http.get(f"https://api.github.com/repos/{repo}/actions/secrets/public-key",
                 headers={"Authorization": f"Bearer {os.environ['GH_SECRETS_TOKEN']}",
                          "Accept": "application/vnd.github+json"}, timeout=30)
    if r.status_code == 200:
        return Result(name, OK, f"can reach the secrets of {repo} "
                      "(make sure it has Secrets: Read and write, not read-only)")
    return Result(name, FAIL, f"cannot reach the secrets of {repo} ({_err(r)}); "
                  "it needs Secrets: Read and write on this repository")


def check_x(http=requests, token_fn=None):
    """X sign-in works and which account it posts as."""
    name = "X"
    missing = _missing("X_CLIENT_ID", "X_CLIENT_SECRET", "X_REFRESH_TOKEN")
    if missing:
        return Result(name, FAIL, "secret " + " and ".join(missing) + " not set")
    if token_fn is None:
        from . import xauth
        token_fn = xauth.access_token
    try:
        # The same refresh a real run does; a new refresh token is saved first.
        token = token_fn()
    except Exception as e:  # noqa: BLE001
        return Result(name, FAIL, f"sign-in failed ({str(e)[:200]}). If the refresh token was "
                      "used up, run `python -m back249_agent x-login` again and update X_REFRESH_TOKEN")
    r = http.get("https://api.x.com/2/users/me", headers={"Authorization": f"Bearer {token}"}, timeout=30)
    if r.status_code != 200:
        return Result(name, FAIL, f"signed in, but X refused to say who ({_err(r)})")
    user = r.json().get("data", {})
    return Result(name, OK, f"posts as @{user.get('username')} ({user.get('name')})")


def run(http=requests, x_token_fn=None, out=print):
    results = [check_writer(http), check_facebook(http)]
    gh = check_github(http)
    results.append(gh)
    if gh.status == FAIL:
        # Refreshing X can retire the old refresh token; without a way to save
        # the new one, the next run would be locked out. So don't try.
        results.append(Result("X", FAIL, "skipped: fix GH_SECRETS_TOKEN first, or the new X token "
                              "could not be saved and X would stop working"))
    else:
        results.append(check_x(http, x_token_fn))
    mark = {OK: "✅", WARN: "⚠️ ", FAIL: "❌"}
    for r in results:
        out(f"{mark[r.status]} {r.name}: {r.detail}")
    failed = [r for r in results if r.status == FAIL]
    out("\nAll keys work." if not failed else f"\n{len(failed)} check(s) failed.")
    return 1 if failed else 0
