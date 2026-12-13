"""Pick the reel source from config.yaml (`source: scrapecreators | apify`)."""
from src.config import load_config


def get_reels(creators: list[dict], limit: int | None = None, source: str | None = None):
    """creators: [{"handle": ..., "user_id": ... (optional)}].

    Returns (rows, stats) where stats = {"api_calls": int, "errors": [str]}.
    One creator failing doesn't stop the others.
    """
    cfg = load_config()
    source = source or cfg["source"]
    limit = limit or cfg["reels_per_creator"]
    rows, stats = [], {"api_calls": 0, "errors": []}

    if source == "apify":
        from src.sources import apify
        handles = [c["handle"] for c in creators]
        try:
            items = apify.fetch_reels_raw(handles, limit)  # one run for all handles
            stats["api_calls"] += 1
            rows = apify.normalize(items, limit)
            found = {r["handle"] for r in rows}
            stats["errors"] += [f"{h}: no reels returned" for h in handles if h not in found]
        except Exception as e:
            stats["errors"].append(f"apify run: {e}")
        return rows, stats

    if source == "scrapecreators":
        from src.sources import scrapecreators
        for c in creators:
            try:
                pages = scrapecreators.fetch_reels_raw(c["handle"], c.get("user_id") or None, limit)
                stats["api_calls"] += len(pages)
                rows += scrapecreators.normalize(pages, c["handle"], limit)
            except Exception as e:
                stats["errors"].append(f"{c['handle']}: {e}")
        return rows, stats

    raise ValueError(f"unknown source: {source}")
