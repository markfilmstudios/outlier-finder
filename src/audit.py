"""Monthly audit logic (spec section 6). Pure functions: no API or Sheet calls."""
from datetime import datetime, timedelta, timezone
from statistics import median

from src.score import _dt, _num


def status_changes(watchlist: list[dict], followers: dict[str, int | None],
                   last_post: dict[str, datetime | None], cfg: dict, now: datetime) -> list[dict]:
    """Which active creators should become graduated (too big) or paused (inactive).

    followers / last_post are keyed by lowercase handle. A creator with unknown data is left alone.
    Returns [{"handle", "status", "reason"}].
    """
    changes = []
    cutoff = now - timedelta(days=cfg["audit"]["inactive_days"])
    for c in watchlist:
        if c.get("status", "").lower() not in ("", "active"):
            continue
        h = c["handle"].lower()
        f = followers.get(h)
        lp = last_post.get(h)
        if f is not None and f > cfg["max_followers"]:
            changes.append({"handle": c["handle"], "status": "graduated",
                            "reason": f"{f:,} followers (limit {cfg['max_followers']:,})"})
        elif lp is not None and lp < cutoff:
            changes.append({"handle": c["handle"], "status": "paused",
                            "reason": f"last reel {lp.date()} (over {cfg['audit']['inactive_days']} days ago)"})
    return changes


def last_post_by_handle(reel_rows: list[dict]) -> dict[str, datetime]:
    out = {}
    for r in reel_rows:
        d = _dt(r.get("posted_at"))
        h = (r.get("handle") or "").lower()
        if d and h and (h not in out or d > out[h]):
            out[h] = d
    return out


def score_candidate(reels: list[dict], cfg: dict, now: datetime) -> dict:
    """How often this creator's reels break out: share of settled reels at >= outlier_threshold x median
    and >= min_views. Returns a summary dict; "scored" is False if there's too little history."""
    reels = [r for r in reels if _dt(r.get("posted_at")) and _num(r.get("views")) is not None]
    reels.sort(key=lambda r: _dt(r["posted_at"]), reverse=True)
    last = _dt(reels[0]["posted_at"]) if reels else None
    settled = [r for r in reels if _dt(r["posted_at"]) <= now - timedelta(days=cfg["baseline_min_age_days"])]
    out = {"reels_checked": len(reels), "last_posted": last.date().isoformat() if last else None,
           "median_views": None, "outlier_rate": None, "top_multiple": None, "top_reel_url": None,
           "scored": False, "note": ""}
    if last and last < now - timedelta(days=cfg["audit"]["inactive_days"]):
        out["note"] = "inactive"
        return out
    if len(settled) < cfg["min_reels_for_baseline"]:
        out["note"] = f"only {len(settled)} settled reels"
        return out
    med = median(_num(r["views"]) for r in settled)
    if med <= 0:
        out["note"] = "median 0"
        return out
    hits = [r for r in settled
            if _num(r["views"]) >= cfg["outlier_threshold"] * med and _num(r["views"]) >= cfg["min_views"]]
    top = max(settled, key=lambda r: _num(r["views"]))
    out.update(median_views=round(med), outlier_rate=round(len(hits) / len(settled), 3),
               top_multiple=round(_num(top["views"]) / med, 2), top_reel_url=top.get("url"), scored=True)
    return out


def rank_candidates(cands: list[dict]) -> list[dict]:
    """Scored candidates first, by outlier rate then best multiple."""
    return sorted(cands, key=lambda c: (c.get("scored", False), c.get("outlier_rate") or 0,
                                        c.get("top_multiple") or 0), reverse=True)


def eligible(profile: dict, cfg: dict, exclude: set[str]) -> bool:
    f = profile.get("followers")
    return (profile["handle"].lower() not in exclude and not profile.get("is_private")
            and f is not None and cfg["audit"]["min_followers"] <= f <= cfg["max_followers"])
