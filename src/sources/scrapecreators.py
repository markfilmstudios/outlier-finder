"""ScrapeCreators adapter: fetch recent Instagram reels for one creator.

Usage:  python -m src.sources.scrapecreators <handle> [--limit 30]
"""
import argparse
import json
import os
import sys
from pathlib import Path

import requests
from dotenv import load_dotenv

from src.normalize import FIELDS, first, make_row, now_iso, to_iso

BASE_URL = "https://api.scrapecreators.com"
REELS_ENDPOINT = "/v1/instagram/user/reels"
ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures"


def _api_key() -> str:
    load_dotenv(ROOT / ".env")
    key = os.getenv("SCRAPECREATORS_API_KEY")
    if not key:
        sys.exit("SCRAPECREATORS_API_KEY missing: add it to .env (see .env.example)")
    return key


def fetch_reels_raw(handle: str | None = None, user_id: str | None = None,
                    limit: int = 30) -> list[dict]:
    """Page through the reels endpoint until `limit` reels. Returns raw pages."""
    if not (handle or user_id):
        raise ValueError("handle or user_id required")
    headers = {"x-api-key": _api_key()}
    params = {"trim": "true"}
    params["user_id" if user_id else "handle"] = user_id or handle.lstrip("@")

    pages, count = [], 0
    while count < limit:
        r = requests.get(BASE_URL + REELS_ENDPOINT, headers=headers, params=params, timeout=60)
        if r.status_code != 200:
            raise RuntimeError(f"ScrapeCreators {r.status_code}: {r.text[:300]}")
        page = r.json()
        pages.append(page)
        items = _items(page)
        count += len(items)
        paging = page.get("paging_info") or {}
        max_id = paging.get("max_id") or page.get("max_id")
        more = paging.get("more_available", bool(max_id))
        if not items or not max_id or not more:
            break
        params["max_id"] = max_id
    return pages


def _items(page: dict) -> list[dict]:
    items = first(page, "items", "reels", "data.items", "data", default=[])
    return items if isinstance(items, list) else []


def normalize(pages: list[dict], handle: str | None = None, limit: int = 30) -> list[dict]:
    scraped_at = now_iso()
    rows, seen = [], set()
    for page in pages:
        for item in _items(page):
            m = item.get("media", item)  # API wraps each reel in {"media": {...}}
            code = first(m, "code", "shortcode")
            if not code or code in seen:
                continue
            seen.add(code)
            owner = first(m, "user.username", "owner.username", default=handle)
            rows.append(make_row(
                shortcode=code,
                handle=owner,
                url=f"https://www.instagram.com/reel/{code}/",
                posted_at=to_iso(first(m, "taken_at", "created_at", "taken_at_timestamp")),
                views=first(m, "play_count", "ig_play_count", "video_play_count",
                            "view_count", "video_view_count"),
                likes=first(m, "like_count", "edge_liked_by.count"),
                comments=first(m, "comment_count", "edge_media_to_comment.count"),
                caption=first(m, "caption.text") if isinstance(m.get("caption"), dict) else m.get("caption"),
                source="scrapecreators",
                user_id=str(first(m, "user.pk", "user.id", "owner.id", default="")) or None,
                scraped_at=scraped_at,
            ))
    return rows[:limit]


def get_reels(handle: str | None = None, user_id: str | None = None, limit: int = 30) -> list[dict]:
    return normalize(fetch_reels_raw(handle, user_id, limit), handle, limit)


def print_table(rows: list[dict]) -> None:
    cols = [c for c in FIELDS if c not in ("caption", "url", "user_id")]
    cells = [[("" if r[c] is None else f"{r[c]:,}" if isinstance(r[c], int) else str(r[c])) for c in cols] for r in rows]
    widths = [max(len(c), *(len(x[i]) for x in cells)) if cells else len(c) for i, c in enumerate(cols)]
    line = lambda vals: " | ".join(v.ljust(w) for v, w in zip(vals, widths))
    print(line(cols))
    print("-+-".join("-" * w for w in widths))
    for c in cells:
        print(line(c))
    print(f"\n{len(rows)} reels")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("handle")
    ap.add_argument("--limit", type=int, default=30)
    args = ap.parse_args()
    handle = args.handle.lstrip("@")

    pages = fetch_reels_raw(handle=handle, limit=args.limit)
    FIXTURES.mkdir(parents=True, exist_ok=True)
    out = FIXTURES / f"scrapecreators_reels_{handle}.json"
    out.write_text(json.dumps(pages, indent=2, ensure_ascii=False), encoding="utf-8")

    rows = normalize(pages, handle, args.limit)
    print_table(rows)
    print(f"Raw response ({len(pages)} page(s)) saved to {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
