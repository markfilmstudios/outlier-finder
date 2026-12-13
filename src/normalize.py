"""Normalized reel row shared by every source adapter (spec section 2)."""
from datetime import datetime, timezone

FIELDS = ["shortcode", "handle", "url", "posted_at", "views", "likes",
          "comments", "caption", "source", "scraped_at", "user_id"]


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def to_iso(ts) -> str | None:
    """Accept unix seconds/ms or an ISO string; return ISO-8601 UTC."""
    if ts is None or ts == "":
        return None
    if isinstance(ts, (int, float)) or (isinstance(ts, str) and ts.isdigit()):
        ts = float(ts)
        if ts > 1e12:  # milliseconds
            ts /= 1000
        return datetime.fromtimestamp(ts, timezone.utc).replace(microsecond=0).isoformat()
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00")).astimezone(timezone.utc).isoformat()
    except ValueError:
        return str(ts)


def first(d: dict, *keys, default=None):
    """First non-None value among keys (supports dotted paths)."""
    for key in keys:
        cur = d
        for part in key.split("."):
            cur = cur.get(part) if isinstance(cur, dict) else None
            if cur is None:
                break
        if cur is not None:
            return cur
    return default


def make_row(**kw) -> dict:
    return {f: kw.get(f) for f in FIELDS}
