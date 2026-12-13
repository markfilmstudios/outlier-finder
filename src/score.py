"""Outlier scoring (spec section 4). Pure functions: no API or Sheet calls.

Tune thresholds in config.yaml, then check the effect offline:
    python -m src.score tests/fixtures/scrapecreators_reels_80eighty.json
"""
import json
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from statistics import median


def _dt(s) -> datetime | None:
    if not s:
        return None
    if isinstance(s, datetime):
        return s
    return datetime.fromisoformat(str(s).replace("Z", "+00:00"))


def _num(v) -> int | None:
    if v in (None, ""):
        return None
    try:
        return int(float(str(v).replace(",", "")))
    except ValueError:
        return None


def score_creator(reels: list[dict], cfg: dict, now: datetime, flagged: set[str] = frozenset()) -> dict:
    """Score one creator's reels. Returns {"handle", "median", "baseline_n", "skipped", "outliers"}."""
    reels = [r for r in reels if _dt(r.get("posted_at")) and _num(r.get("views")) is not None]
    reels.sort(key=lambda r: _dt(r["posted_at"]), reverse=True)
    reels = reels[: cfg["reels_per_creator"]]
    handle = reels[0]["handle"] if reels else None

    baseline_cutoff = now - timedelta(days=cfg["baseline_min_age_days"])
    baseline = [_num(r["views"]) for r in reels if _dt(r["posted_at"]) <= baseline_cutoff]
    result = {"handle": handle, "median": None, "baseline_n": len(baseline), "skipped": None, "outliers": []}
    if len(baseline) < cfg["min_reels_for_baseline"]:
        result["skipped"] = f"only {len(baseline)} reels older than {cfg['baseline_min_age_days']} days " \
                            f"(need {cfg['min_reels_for_baseline']})"
        return result
    med = median(baseline)
    result["median"] = med
    if med <= 0:
        result["skipped"] = "median views is 0"
        return result

    lookback_cutoff = now - timedelta(days=cfg["lookback_days"])
    for r in reels:
        if _dt(r["posted_at"]) < lookback_cutoff or r["shortcode"] in flagged:
            continue
        views = _num(r["views"])
        score = views / med
        if score < cfg["outlier_threshold"] or views < cfg["min_views"]:
            continue
        likes, comments = _num(r.get("likes")) or 0, _num(r.get("comments")) or 0
        result["outliers"].append({
            **r,
            "views": views,
            "creator_median": round(med),
            "outlier_score": round(score, 2),
            "strong": score >= cfg["strong_threshold"],
            "engagement_rate": round((likes + comments) / views, 4) if views else None,
        })
    return result


def find_outliers(rows: list[dict], cfg: dict, now: datetime | None = None,
                  flagged: set[str] = frozenset()) -> tuple[list[dict], list[dict]]:
    """Score every creator in `rows`. Returns (top outliers capped at max_outliers_per_run,
    per-creator summaries)."""
    now = now or datetime.now(timezone.utc)
    by_handle = defaultdict(list)
    for r in rows:
        by_handle[(r.get("handle") or "").lower()].append(r)
    summaries = [score_creator(reels, cfg, now, flagged) for reels in by_handle.values()]
    allout = [o for s in summaries for o in s["outliers"]]
    allout.sort(key=lambda o: o["outlier_score"], reverse=True)
    return allout[: cfg["max_outliers_per_run"]], summaries


def print_report(outliers: list[dict], summaries: list[dict]) -> None:
    for s in summaries:
        status = f"SKIPPED: {s['skipped']}" if s["skipped"] else \
            f"median {s['median']:,.0f} views from {s['baseline_n']} reels, {len(s['outliers'])} outlier(s)"
        print(f"@{s['handle']}: {status}")
    if not outliers:
        print("\nNo outliers.")
        return
    print(f"\n{'score':>7}  {'views':>9}  {'median':>8}  {'eng':>6}  posted      shortcode    handle")
    for o in outliers:
        tag = " STRONG" if o["strong"] else ""
        print(f"{o['outlier_score']:>6.2f}x  {o['views']:>9,}  {o['creator_median']:>8,}  "
              f"{o['engagement_rate']:>6.1%}  {str(o['posted_at'])[:10]}  {o['shortcode']}  @{o['handle']}{tag}")


def load_fixture(path: str) -> list[dict]:
    """Normalize a saved raw response from either source."""
    from src.sources import apify, scrapecreators
    data = json.load(open(path, encoding="utf-8"))
    if data and isinstance(data[0], dict) and "items" in data[0]:
        return scrapecreators.normalize(data, limit=10**6)
    return apify.normalize(data, limit=10**6)


if __name__ == "__main__":
    from src.config import load_config
    cfg = load_config()
    paths = [a for a in sys.argv[1:] if not a.startswith("--")]
    rows = [r for p in paths for r in load_fixture(p)]
    # Default: score as of 1 day after the newest reel, so old fixtures still give results.
    # Pass --today to score as of right now.
    as_of = None if "--today" in sys.argv else max(_dt(r["posted_at"]) for r in rows) + timedelta(days=1)
    print(f"Scoring as of {as_of or 'now'}\n")
    out, summ = find_outliers(rows, cfg, as_of)
    print_report(out, summ)
