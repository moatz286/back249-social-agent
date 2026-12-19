"""X (Twitter) sign-in with OAuth 2.0.

X apps created on or after 1 December 2026 cannot use OAuth 1.0a user tokens, so
the agent posts with an OAuth 2.0 user access token. Those last about two hours,
so each run swaps the long-lived refresh token for a fresh access token. X may
hand back a new refresh token at the same time (and retire the old one): the new
one is saved at once, before anything is posted, so it is never lost.

    python -m back249_agent x-login     # one time, on your computer: sign in and get the refresh token
"""
import base64
import hashlib
import http.server
import os
import secrets
import sys
import urllib.parse
import webbrowser

import requests

AUTHORIZE_URL = "https://x.com/i/oauth2/authorize"
TOKEN_URL = "https://api.x.com/2/oauth2/token"
SCOPES = "tweet.read tweet.write users.read offline.access"
REDIRECT_URI = os.getenv("X_REDIRECT_URI", "http://127.0.0.1:8976/callback")
SECRET_NAME = "X_REFRESH_TOKEN"


def _client_auth():
    """Confidential client (Web App / Automated App or Bot): HTTP Basic with id and secret."""
    return (os.environ["X_CLIENT_ID"], os.environ["X_CLIENT_SECRET"])


def _token_request(data):
    data = {**data, "client_id": os.environ["X_CLIENT_ID"]}
    r = requests.post(TOKEN_URL, data=data, auth=_client_auth(), timeout=30)
    if not r.ok:
        # the error body never contains our secrets; the request does, so it is not echoed
        raise RuntimeError(f"X token error {r.status_code}: {r.text[:300]}")
    return r.json()


def access_token(save=None):
    """A fresh user access token. Saves a rotated refresh token with save(token)."""
    save = save or save_refresh_token
    old = os.environ[SECRET_NAME]
    tok = _token_request({"grant_type": "refresh_token", "refresh_token": old})
    new = tok.get("refresh_token")
    if new and new != old:
        save(new)
        os.environ[SECRET_NAME] = new
    return tok["access_token"]


def save_refresh_token(token):
    """Store the new refresh token as the repo secret, so the next run can use it.

    In GitHub Actions this needs GH_SECRETS_TOKEN: a fine-grained token with
    "Secrets: Read and write" on this repository (the built-in GITHUB_TOKEN cannot
    write secrets). Run locally, it is written to .x_refresh_token instead."""
    gh_token, repo = os.getenv("GH_SECRETS_TOKEN"), os.getenv("GITHUB_REPOSITORY")
    if not (gh_token and repo):
        path = ".x_refresh_token"
        with open(path, "w", encoding="utf-8") as f:
            f.write(token)
        print(f"New X refresh token saved to {path}: use it as {SECRET_NAME} next time.", file=sys.stderr)
        return
    from nacl import encoding, public  # PyNaCl, as GitHub's docs use
    api = f"https://api.github.com/repos/{repo}/actions/secrets"
    headers = {"Authorization": f"Bearer {gh_token}", "Accept": "application/vnd.github+json"}
    key = requests.get(f"{api}/public-key", headers=headers, timeout=30)
    key.raise_for_status()
    k = key.json()
    sealed = public.SealedBox(public.PublicKey(k["key"].encode(), encoding.Base64Encoder())).encrypt(token.encode())
    r = requests.put(f"{api}/{SECRET_NAME}", headers=headers, timeout=30,
                     json={"encrypted_value": base64.b64encode(sealed).decode(), "key_id": k["key_id"]})
    if not r.ok:
        raise RuntimeError(f"could not save the new X refresh token as a secret: GitHub {r.status_code}")


def login():
    """One-time sign-in: opens X in the browser, catches the redirect on this
    computer and prints the refresh token to put in the repo secret."""
    verifier = secrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(16)
    url = AUTHORIZE_URL + "?" + urllib.parse.urlencode({
        "response_type": "code", "client_id": os.environ["X_CLIENT_ID"], "redirect_uri": REDIRECT_URI,
        "scope": SCOPES, "state": state, "code_challenge": challenge, "code_challenge_method": "S256"})
    result = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if q.get("state", [""])[0] != state:
                result["error"] = "state mismatch (try again)"
            elif "code" in q:
                try:
                    # the code is only valid for a few seconds: swap it straight away
                    result["token"] = _token_request({
                        "grant_type": "authorization_code", "code": q["code"][0],
                        "redirect_uri": REDIRECT_URI, "code_verifier": verifier})
                except Exception as e:  # noqa: BLE001
                    result["error"] = str(e)
            else:
                result["error"] = q.get("error", ["no code in the redirect"])[0]
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(("Done, go back to the terminal." if "token" in result
                              else "Failed: " + result.get("error", "")).encode())

        def log_message(self, *a):
            pass

    parsed = urllib.parse.urlparse(REDIRECT_URI)
    server = http.server.HTTPServer((parsed.hostname, parsed.port), Handler)
    print("Sign in with the X account that will post, and allow access:\n" + url + "\n")
    webbrowser.open(url)
    while not result:
        server.handle_request()
    if "error" in result:
        print("ERROR: " + result["error"], file=sys.stderr)
        return 1
    tok = result["token"]
    if "refresh_token" not in tok:
        print("ERROR: X sent no refresh token (is offline.access allowed?)", file=sys.stderr)
        return 1
    print(f"Success. Put this in the GitHub secret {SECRET_NAME}:\n\n{tok['refresh_token']}\n")
    print("(Or run:  gh secret set X_REFRESH_TOKEN --repo YOUR_USER/back249-social-agent  and paste it.)")
    return 0
