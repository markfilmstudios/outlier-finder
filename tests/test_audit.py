import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.audit import eligible, last_post_by_handle, rank_candidates, score_candidate, status_changes
from src.score import load_fixture

FIX = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
CFG = {"max_followers": 50_000, "baseline_min_age_days": 3, "min_reels_for_baseline": 8,
       "outlier_threshold": 3.0, "min_views": 10_000,
       "audit": {"inactive_days": 30, "min_followers": 1_000}}


def reel(code, days_ago, views, handle="a"):
    return {"shortcode": code, "handle": handle, "views": views, "url": f"u/{code}",
            "posted_at": (NOW - timedelta(days=days_ago)).isoformat()}


# ---- status ------------------------------------------------------------------

def test_graduates_big_creator():
    ch = status_changes([{"handle": "Big", "status": "active"}], {"big": 60_000}, {}, CFG, NOW)
    assert ch == [{"handle": "Big", "status": "graduated", "reason": "60,000 followers (limit 50,000)"}]


def test_pauses_inactive_creator():
    ch = status_changes([{"handle": "q", "status": ""}], {"q": 5_000}, {"q": NOW - timedelta(days=31)}, CFG, NOW)
    assert ch[0]["status"] == "paused"


def test_leaves_healthy_unknown_and_non_active_alone():
    wl = [{"handle": "ok", "status": "active"}, {"handle": "unknown", "status": "active"},
          {"handle": "old", "status": "paused"}]
    ch = status_changes(wl, {"ok": 49_999, "old": 99_999}, {"ok": NOW - timedelta(days=29)}, CFG, NOW)
    assert ch == []


def test_graduation_wins_over_pause():
    ch = status_changes([{"handle": "x", "status": "active"}], {"x": 90_000},
                        {"x": NOW - timedelta(days=90)}, CFG, NOW)
    assert ch[0]["status"] == "graduated"


def test_last_post_by_handle():
    lp = last_post_by_handle([reel("1", 5, 1, "A"), reel("2", 2, 1, "a"), reel("3", 1, 1, "b")])
    assert lp["a"] == NOW - timedelta(days=2) and set(lp) == {"a", "b"}


# ---- candidates --------------------------------------------------------------

def test_score_candidate_breakout_rate():
    reels = [reel(str(i), 4 + i, 5_000) for i in range(8)] + [reel("hit", 5, 30_000), reel("hit2", 6, 40_000)]
    s = score_candidate(reels, CFG, NOW)
    assert s["scored"] and s["median_views"] == 5_000
    assert s["outlier_rate"] == 0.2 and s["top_multiple"] == 8.0 and s["top_reel_url"] == "u/hit2"


def test_breakouts_need_min_views():
    reels = [reel(str(i), 4 + i, 500) for i in range(8)] + [reel("hit", 5, 5_000)]
    assert score_candidate(reels, CFG, NOW)["outlier_rate"] == 0


def test_inactive_or_thin_candidates_unscored():
    assert score_candidate([reel(str(i), 40 + i, 9_000) for i in range(10)], CFG, NOW)["note"] == "inactive"
    assert not score_candidate([reel(str(i), 1, 9_000) for i in range(10)], CFG, NOW)["scored"]


def test_rank_candidates():
    c = [{"handle": "a", "scored": True, "outlier_rate": 0.1, "top_multiple": 9},
         {"handle": "b", "scored": True, "outlier_rate": 0.3, "top_multiple": 4},
         {"handle": "c", "scored": True, "outlier_rate": 0.1, "top_multiple": 12}]
    assert [x["handle"] for x in rank_candidates(c)] == ["b", "c", "a"]


def test_eligible():
    p = {"handle": "x", "followers": 20_000, "is_private": False}
    assert eligible(p, CFG, set())
    assert not eligible({**p, "followers": 60_000}, CFG, set())
    assert not eligible({**p, "followers": 500}, CFG, set())
    assert not eligible({**p, "is_private": True}, CFG, set())
    assert not eligible({**p, "followers": None}, CFG, set())
    assert not eligible(p, CFG, {"x"})


# ---- fixtures ----------------------------------------------------------------

def test_80eighty_real_profile_graduates():
    from unittest.mock import patch
    from src.sources import scrapecreators as sc
    raw = json.load(open(FIX / "scrapecreators_profile.json", encoding="utf-8"))
    with patch.object(sc, "_get", return_value=raw):
        p = sc.get_profile("80eighty")
    assert p["followers"] > 1_000_000 and p["user_id"] == "1619598360"
    assert status_changes([{"handle": "80eighty", "status": "active"}], {"80eighty": p["followers"]},
                          {}, CFG, NOW)[0]["status"] == "graduated"


def test_search_fixtures_parse():
    from unittest.mock import patch
    from src.sources import scrapecreators as sc
    prof = json.load(open(FIX / "scrapecreators_search_profiles.json", encoding="utf-8"))
    with patch.object(sc, "_get", return_value=prof):
        ps = sc.search_profiles("q")
    assert {"handle": "lanecult", "user_id": ps[3]["user_id"], "followers": 15779, "is_private": False} in ps
    reels = json.load(open(FIX / "scrapecreators_reels_search.json", encoding="utf-8"))
    with patch.object(sc, "_get", return_value=reels):
        owners = sc.search_reel_owners("q")
    assert owners[0] == "mrbeast" and len(owners) == len(set(owners))


def test_80eighty_reels_as_candidate():
    s = score_candidate(load_fixture(FIX / "scrapecreators_reels_80eighty.json"), CFG,
                        datetime(2026, 12, 13, 3, 28, tzinfo=timezone.utc))
    assert s["scored"] and 0 < s["outlier_rate"] < 0.3
