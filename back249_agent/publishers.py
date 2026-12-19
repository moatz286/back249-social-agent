"""Publishing to X and a Facebook Page. Credentials come only from environment variables."""
import os
import requests

from . import config


class PartialPost(RuntimeError):
    """Part of a post went out; .ids holds what was published."""

    def __init__(self, ids, message):
        super().__init__(message)
        self.ids = ids


X_POST_URL = "https://api.x.com/2/tweets"


def _create_post(token, body):
    r = requests.post(X_POST_URL, json=body, timeout=30,
                      headers={"Authorization": f"Bearer {token}"})
    if not r.ok:
        raise RuntimeError(f"X error {r.status_code}: {r.text[:300]}")
    return r.json()["data"]["id"]


def post_x(x_ar, x_en, link, token=None):
    """Posts the Arabic post (with link) and the English version as a reply. Returns the post ids."""
    from . import xauth
    token = token or xauth.access_token()
    main_id = _create_post(token, {"text": f"{x_ar}\n{link}"})
    try:
        reply_id = _create_post(token, {"text": x_en, "reply": {"in_reply_to_tweet_id": main_id}})
    except Exception as e:  # noqa: BLE001
        # the Arabic post is already live: keep its id so history still records it
        raise PartialPost({"x_id": main_id}, f"English reply failed: {e}") from e
    return {"x_id": main_id, "x_reply_id": reply_id}


def post_facebook(message, link):
    page_id = os.environ["FB_PAGE_ID"]
    token = os.environ["FB_PAGE_ACCESS_TOKEN"]
    r = requests.post(
        f"https://graph.facebook.com/{config.GRAPH_VERSION}/{page_id}/feed",
        data={"message": message, "link": link, "access_token": token},
        timeout=30,
    )
    if not r.ok:
        # Do not echo the request (it contains the token); the Graph error body is safe.
        raise RuntimeError(f"Facebook error {r.status_code}: {r.text[:300]}")
    return {"fb_id": r.json().get("id")}
