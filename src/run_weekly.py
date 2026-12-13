"""Weekly job: watchlist -> scrape -> upsert Reels -> score -> Claude -> Outliers -> log Runs.

Usage:  python -m src.run_weekly [--source apify|scrapecreators] [--add-handle HANDLE]
                                 [--dry-run] [--max-analyze N]

Exit code is 1 if any creator failed to scrape or any outlier failed analysis, so a
scheduled run (GitHub Actions) shows as failed and sends an email. Warnings (a creator
with too little history, an empty Context tab) are logged but don't fail the run.
"""
import argparse
import sys

from src.config import load_config
from src.analyze import AnalysisError, Analyzer, fetch_caption, format_context
from src.score import find_outliers, print_report
from src.sheets import Sheet
from src.sources import get_reels


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", choices=["scrapecreators", "apify"])
    ap.add_argument("--add-handle", action="append", default=[],
                    help="add a creator to the Watchlist before running")
    ap.add_argument("--dry-run", action="store_true",
                    help="analyze but don't write to the Outliers tab (so reels stay unflagged)")
    ap.add_argument("--max-analyze", type=int, help="analyze at most N outliers (testing)")
    args = ap.parse_args()
    cfg = load_config()
    source = args.source or cfg["source"]

    sheet = Sheet()
    created = sheet.ensure_tabs()
    if created:
        print("Created tabs:", ", ".join(created))
    for h in args.add_handle:
        if sheet.add_creator(h):
            print(f"Added @{h.lstrip('@')} to Watchlist")

    creators = sheet.read_watchlist()
    if not creators:
        sys.exit("Watchlist has no active creators. Add rows to the Watchlist tab (or use --add-handle).")
    print(f"Scraping {len(creators)} creator(s) via {source}...")

    rows, stats = get_reels(creators, cfg["reels_per_creator"], source)
    stats["warnings"] = []
    result = sheet.upsert_reels(rows) if rows else {"inserted": 0, "updated": 0}
    sheet.update_watchlist_after_scrape(rows)

    outliers, summaries = find_outliers(rows, cfg, flagged=sheet.flagged_shortcodes())
    for s in summaries:
        if s["skipped"]:
            stats["warnings"].append(f"{s['handle']}: skipped scoring, {s['skipped']}")

    print_report(outliers, summaries)
    analyzed = analyze_outliers(outliers[: args.max_analyze] if args.max_analyze else outliers,
                                sheet, creators, cfg, stats)
    if analyzed and not args.dry_run:
        sheet.append_outliers(analyzed)

    scraped = len({r["handle"].lower() for r in rows})
    sheet.log_run(creators_scraped=scraped, reels_pulled=len(rows), outliers_found=len(outliers),
                  api_calls=stats["api_calls"], est_cost="",
                  errors=stats["errors"] + [f"warning: {w}" for w in stats["warnings"]])

    print(f"Reels: {result['inserted']} new, {result['updated']} updated "
          f"from {scraped}/{len(creators)} creators, {stats['api_calls']} API call(s)")
    for e in stats["errors"]:
        print("  error:", e)
    for w in stats["warnings"]:
        print("  warning:", w)
    if analyzed:
        where = "not written (dry run)" if args.dry_run else "written to Outliers tab"
        print(f"\n{len(analyzed)} outlier(s) analyzed, {where}:")
        for o in analyzed:
            print(f"\n  {o['outlier_score']}x  {o['url']}\n  [{o['verdict']} | fit {o['fit_score']}/10] "
                  f"{o['format']}\n  hook: {o['hook']}\n  why: {o['why_it_works']}\n  idea: {o['adaptation_idea']}")
    if stats["errors"]:
        sys.exit(f"\nFAILED: {len(stats['errors'])} error(s), see above and the Runs tab")


def analyze_outliers(outliers, sheet, creators, cfg, stats) -> list[dict]:
    """Send each outlier to Claude. A failed reel is logged and skipped, not written,
    so it gets another try next run while it's still inside the lookback window."""
    if not outliers:
        return []
    context_items = sheet.read_context()
    if not any(v.strip() for v in context_items.values()):
        msg = "Context tab is empty: fit scores will be meaningless until it's filled in"
        stats["warnings"].append(msg)
    context = format_context(context_items)
    followers = {c["handle"].lower(): c.get("followers") for c in creators}
    analyzer = Analyzer(cfg["claude_model"])
    done = []
    for o in outliers:
        if not o.get("caption"):
            o["caption"] = fetch_caption(o["url"])
            stats["api_calls"] += 1
        try:
            result = analyzer.analyze(o, context, followers.get(o["handle"].lower()))
        except (AnalysisError, Exception) as e:  # one bad reel shouldn't sink the run
            stats["errors"].append(f"analyze {o['shortcode']}: {e}")
            continue
        done.append({**o, **result})
    stats["api_calls"] += analyzer.calls
    print(f"Claude: {analyzer.calls} call(s), {analyzer.usage['input_tokens']:,} in / "
          f"{analyzer.usage['output_tokens']:,} out tokens")
    return done


if __name__ == "__main__":
    main()
