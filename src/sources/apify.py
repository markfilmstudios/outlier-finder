"""Apify adapter: one actor run fetches reels for many creators.

Usage:  python -m src.sources.apify <handle> [<handle> ...] [--limit 30]
"""
import argparse
import json
import os
import sys

import requests
from dotenv import load_dotenv

from src.config import ROOT, load_config
from src.normalize import first, make_row, now_iso, to_iso
from src.sources.scrapecreators import print_table

API = "https://api.apify.com/v2/acts/{actor}/run-sync-get-dataset-items"
FIXTURES = ROOT / "tests" / "fixtures"


def _token() -> str:
    load_dotenv(ROOT / ".env")
    t = os.getenv("APIFY_TOKEN")
    if not t:
        sys.exit("APIFY_TOKEN missing: add it to .env (see .env.example)")
    return t


def fetch_reels_raw(handles: list[str], limit: int = 30) -> list[dict]:
    cfg = load_config()
    actor = cfg["apify_actor"].replace("/", "~")
    body = {
        "username": [h.lstrip("@") for h in handles],
        "resultsLimit": limit,
        "skipPinnedPosts": True,  # pinned reels distort the baseline; matches ScrapeCreators
        "skipTrialReels": True,  # trial reels (shown to non-followers) get tiny views and wreck the median
    }
    r = requests.post(
        API.format(actor=actor),
        headers={"Authorization": f"Bearer {_token()}"},
        params={"timeout": cfg.get("apify_timeout_secs", 300)},
        json=body,
        timeout=cfg.get("apify_timeout_secs", 300) + 30,
    )
    if r.status_code not in (200, 201):
        raise RuntimeError(f"Apify {r.status_code}: {r.text[:300]}")
    items = r.json()
    errors = [i for i in items if i.get("error")]
    for e in errors:
        print(f"warning: {e.get('error')}: {e.get('errorDescription', '')}", file=sys.stderr)
    return items


def normalize(items: list[dict], limit: int = 30) -> list[dict]:
    scraped_at = now_iso()
    rows, seen, per_handle = [], set(), {}
    for m in items:
        code = first(m, "shortCode", "shortcode", "code")
        if not code or code in seen or m.get("error"):
            continue
        seen.add(code)
        handle = first(m, "ownerUsername", "owner.username", "username")
        if per_handle.get(handle, 0) >= limit:
            continue
        per_handle[handle] = per_handle.get(handle, 0) + 1
        rows.append(make_row(
            shortcode=code,
            handle=handle,
            url=f"https://www.instagram.com/reel/{code}/",
            posted_at=to_iso(first(m, "timestamp", "takenAt")),
            # play count matches ScrapeCreators' play_count, so scores are comparable
            views=first(m, "videoPlayCount", "playCount", "videoViewCount"),
            likes=first(m, "likesCount"),
            comments=first(m, "commentsCount"),
            caption=m.get("caption"),
            source="apify",
            user_id=str(m.get("ownerId") or "") or None,
            scraped_at=scraped_at,
        ))
    rows.sort(key=lambda r: (r["handle"] or "", r["posted_at"] or ""), reverse=True)
    return rows


def get_reels(handles: list[str], limit: int = 30) -> list[dict]:
    return normalize(fetch_reels_raw(handles, limit), limit)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("handles", nargs="+")
    ap.add_argument("--limit", type=int, default=30)
    args = ap.parse_args()
    handles = [h.lstrip("@") for h in args.handles]

    items = fetch_reels_raw(handles, args.limit)
    FIXTURES.mkdir(parents=True, exist_ok=True)
    out = FIXTURES / f"apify_reels_{'_'.join(handles)}.json"
    out.write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8")

    print_table(normalize(items, args.limit))
    print(f"Raw response ({len(items)} items) saved to {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
