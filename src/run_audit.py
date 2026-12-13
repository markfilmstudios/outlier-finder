"""Monthly audit (spec section 6).

1. Candidates marked "approve" in the Candidates tab join the Watchlist (status -> added).
2. Active creators: refresh follower counts; mark "graduated" if over max_followers,
   "paused" if no reel in audit.inactive_days.
3. Discovery: search niche keywords for creators under max_followers, check how often their
   reels break out, and write the best to the Candidates tab for you to approve or reject.

Usage:  python -m src.run_audit [--dry-run] [--skip-discovery]
"""
import argparse
import sys
from datetime import datetime, timezone

from src.audit import eligible, last_post_by_handle, rank_candidates, score_candidate, status_changes
from src.config import load_config
from src.normalize import now_iso
from src.sheets import Sheet
from src.sources import scrapecreators as sc


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="make API calls but don't change the Sheet")
    ap.add_argument("--skip-discovery", action="store_true", help="only approvals + status checks")
    ap.add_argument("--keyword", action="append", help="search this keyword instead of the configured ones")
    ap.add_argument("--max-lookups", type=int, help="override audit.max_profile_lookups")
    ap.add_argument("--max-scored", type=int, help="override audit.max_candidates_scored")
    args = ap.parse_args()
    cfg = load_config()
    acfg = cfg["audit"]
    if args.keyword:
        acfg["niche_keywords"] = args.keyword
    if args.max_lookups is not None:
        acfg["max_profile_lookups"] = args.max_lookups
    if args.max_scored is not None:
        acfg["max_candidates_scored"] = args.max_scored
    now = datetime.now(timezone.utc)
    errors, warnings, calls = [], [], 0
    write = not args.dry_run

    sheet = Sheet()
    sheet.ensure_tabs()

    # 1. Approved candidates -> Watchlist
    candidates = sheet.read_candidates()
    for c in candidates:
        if str(c["status"]).strip().lower() in ("approve", "approved", "yes"):
            print(f"Approved: @{c['handle']} -> Watchlist")
            if write:
                sheet.add_creator(str(c["handle"]), followers=c.get("followers"),
                                  niche=str(c.get("found_via", "")).split(": ", 1)[-1],
                                  notes="added from audit candidates")
                sheet.set_candidate_status(c["_row"], "added")

    # 2. Status checks on active creators
    watchlist = sheet.read_watchlist(only_active=True)
    followers, field_updates = {}, {}
    for c in watchlist:
        try:
            p = sc.get_profile(c["handle"])
            calls += 1
        except Exception as e:
            errors.append(f"profile @{c['handle']}: {e}")
            continue
        followers[c["handle"].lower()] = p["followers"]
        field_updates[c["handle"]] = {"followers": p["followers"]}
        if p["user_id"] and not c.get("user_id"):
            field_updates[c["handle"]]["user_id"] = p["user_id"]
    last_post = last_post_by_handle(sheet.read_reels())
    changes = status_changes(watchlist, followers, last_post, cfg, now)
    notes_by = {c["handle"].lower(): c.get("notes", "") for c in watchlist}
    for ch in changes:
        print(f"@{ch['handle']}: active -> {ch['status']} ({ch['reason']})")
        note = f"{now_iso()[:10]} audit: {ch['status']}, {ch['reason']}"
        old = notes_by.get(ch["handle"].lower(), "")
        field_updates.setdefault(ch["handle"], {}).update(
            status=ch["status"], notes=f"{old}; {note}" if old else note)
    if write:
        sheet.update_watchlist_fields(field_updates)
    print(f"Checked {len(followers)} active creator(s): {len(changes)} status change(s)")

    # 3. Discovery
    added = []
    if not args.skip_discovery:
        keywords = acfg.get("niche_keywords") or sorted(
            {str(c.get("niche", "")).strip() for c in sheet.read_watchlist(only_active=False)} - {""})
        if not keywords:
            warnings.append("no niche keywords: set audit.niche_keywords in config.yaml "
                            "or fill the Watchlist niche column")
        exclude = sheet.all_watchlist_handles() | {str(c["handle"]).lower() for c in candidates}
        pool, owners = {}, []
        for kw in keywords:
            try:
                for p in sc.search_profiles(kw):
                    if eligible(p, cfg, exclude) and p["handle"].lower() not in pool:
                        pool[p["handle"].lower()] = {**p, "found_via": f"profile search: {kw}"}
                calls += 1
                owners += [(o, kw) for o in sc.search_reel_owners(kw)]
                calls += 1
            except Exception as e:
                errors.append(f"search '{kw}': {e}")
        lookups = 0
        for handle, kw in owners:
            h = handle.lower()
            if h in exclude or h in pool or lookups >= acfg["max_profile_lookups"]:
                continue
            try:
                p = sc.get_profile(handle)
            except Exception as e:
                errors.append(f"profile @{handle}: {e}")
                continue
            finally:
                lookups += 1
                calls += 1
            exclude.add(h)  # don't look up the same owner twice
            if eligible(p, cfg, set()):
                pool[h] = {**p, "found_via": f"reel search: {kw}"}

        scored = []
        for p in list(pool.values())[: acfg["max_candidates_scored"]]:
            try:
                pages = sc.fetch_reels_raw(p["handle"], p.get("user_id"), limit=12)
                calls += len(pages)
            except Exception as e:
                errors.append(f"reels @{p['handle']}: {e}")
                continue
            s = score_candidate(sc.normalize(pages, p["handle"], 12), cfg, now)
            if s["scored"]:
                scored.append({**p, **s})
            else:
                print(f"  skipped @{p['handle']}: {s['note']}")
        added = [{**c, "outlier_rate": f"{c['outlier_rate']:.0%}"}
                 for c in rank_candidates(scored)[: acfg["max_candidates_added"]]]
        if write:
            sheet.append_candidates(added)
        print(f"\nDiscovery: {len(keywords)} keyword(s), {len(pool)} eligible creator(s), "
              f"{len(scored)} scored, {len(added)} {'would be ' if args.dry_run else ''}written to Candidates")
        for c in added:
            print(f"  @{c['handle']:<24} {c['followers']:>7,} followers  breakouts {c['outlier_rate']:>4} "
                  f"best {c['top_multiple']}x  median {c['median_views']:,}  ({c['found_via']})")

    if write:
        sheet.log_run(creators_scraped=len(followers), reels_pulled="", outliers_found="",
                      api_calls=calls, est_cost="",
                      errors=["monthly audit"] + errors + [f"warning: {w}" for w in warnings])
    print(f"\n{calls} ScrapeCreators call(s)" + (" (dry run: Sheet not changed)" if args.dry_run else ""))
    for w in warnings:
        print("  warning:", w)
    for e in errors:
        print("  error:", e)
    if errors:
        sys.exit(f"FAILED: {len(errors)} error(s)")


if __name__ == "__main__":
    main()
