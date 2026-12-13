from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from src.config import load_config
from src.score import find_outliers, load_fixture, score_creator

FIX = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
CFG = {  # fixed copy so tests don't break when you tune config.yaml
    "reels_per_creator": 30, "baseline_min_age_days": 3, "min_reels_for_baseline": 8,
    "lookback_days": 14, "outlier_threshold": 3.0, "strong_threshold": 5.0,
    "min_views": 10000, "max_outliers_per_run": 15,
}


def reel(code, days_ago, views, handle="alice", likes=0, comments=0):
    return {"shortcode": code, "handle": handle, "views": views, "likes": likes, "comments": comments,
            "posted_at": (NOW - timedelta(days=days_ago)).isoformat()}


def creator(handle="alice", base_views=10_000, n=12, start_day=4):
    """n ordinary reels, all old enough for the baseline, all at base_views."""
    return [reel(f"{handle}{i}", start_day + i, base_views, handle) for i in range(n)]


# ---- synthetic cases -------------------------------------------------------

def test_flags_reel_at_threshold():
    rows = creator() + [reel("hit", 5, 30_000)]
    s = score_creator(rows, CFG, NOW)
    assert s["median"] == 10_000
    assert [o["shortcode"] for o in s["outliers"]] == ["hit"]
    assert s["outliers"][0]["outlier_score"] == 3.0
    assert not s["outliers"][0]["strong"]


def test_below_threshold_not_flagged():
    s = score_creator(creator() + [reel("meh", 5, 29_999)], CFG, NOW)
    assert s["outliers"] == []


def test_strong_flag():
    s = score_creator(creator() + [reel("big", 5, 50_000)], CFG, NOW)
    assert s["outliers"][0]["strong"]


def test_min_views_floor_applies_to_tiny_accounts():
    # 10x median, but only 5,000 views total -> not flagged
    s = score_creator(creator(base_views=500) + [reel("small", 5, 5_000)], CFG, NOW)
    assert s["outliers"] == []


def test_fresh_reels_excluded_from_baseline_but_can_be_flagged():
    # A 1-day-old reel is still climbing: it must not drag the median, but can be an outlier.
    rows = creator() + [reel("new", 1, 40_000)]
    s = score_creator(rows, CFG, NOW)
    assert s["baseline_n"] == 12 and s["median"] == 10_000
    assert [o["shortcode"] for o in s["outliers"]] == ["new"]


def test_old_reels_outside_lookback_not_flagged():
    s = score_creator(creator() + [reel("old", 20, 90_000)], CFG, NOW)
    assert s["outliers"] == []


def test_already_flagged_skipped():
    s = score_creator(creator() + [reel("hit", 5, 90_000)], CFG, NOW, flagged={"hit"})
    assert s["outliers"] == []


def test_skip_creator_with_too_few_baseline_reels():
    rows = creator(n=7) + [reel("hit", 5, 90_000)]
    # 7 ordinary + the hit itself = 8 baseline reels: just enough
    assert score_creator(rows, CFG, NOW)["skipped"] is None
    rows = creator(n=6) + [reel("hit", 5, 90_000)]
    s = score_creator(rows, CFG, NOW)
    assert s["skipped"] and s["outliers"] == []


def test_only_last_n_reels_used():
    # 30 recent reels at 10k, then 20 older ones at 1k: old ones must not lower the median
    rows = creator(n=30) + [reel(f"ancient{i}", 100 + i, 1_000) for i in range(20)]
    assert score_creator(rows, CFG, NOW)["median"] == 10_000


def test_engagement_rate():
    s = score_creator(creator() + [reel("hit", 5, 40_000, likes=3_600, comments=400)], CFG, NOW)
    assert s["outliers"][0]["engagement_rate"] == 0.1


def test_handles_sheet_strings():
    # Values read back from the Reels tab come in as strings
    rows = [{**r, "views": str(r["views"])} for r in creator() + [reel("hit", 5, 40_000)]]
    assert score_creator(rows, CFG, NOW)["outliers"][0]["views"] == 40_000


def test_cap_and_sort_across_creators():
    rows = []
    for c in range(10):
        h = f"c{c}"
        rows += creator(h) + [reel(f"{h}a", 5, 30_000 + c * 1000, h), reel(f"{h}b", 6, 60_000 + c * 1000, h)]
    cfg = {**CFG, "max_outliers_per_run": 15}
    out, summ = find_outliers(rows, cfg, NOW)
    assert len(out) == 15
    scores = [o["outlier_score"] for o in out]
    assert scores == sorted(scores, reverse=True)
    assert out[0]["shortcode"] == "c9b"


# ---- real fixtures ---------------------------------------------------------

AS_OF = datetime(2026, 12, 13, 3, 28, 5, tzinfo=timezone.utc)  # ~1 day after newest reel


@pytest.mark.parametrize("fixture", ["scrapecreators_reels_80eighty.json", "apify_reels_80eighty.json"])
def test_80eighty_fixture(fixture):
    out, summ = find_outliers(load_fixture(FIX / fixture), CFG, AS_OF)
    assert [o["shortcode"] for o in out] == ["Dg1VcZkAWRU", "Dgd0vrWKA_q"]
    assert all(o["strong"] for o in out)
    assert 40_000 < summ[0]["median"] < 45_000
    # Nov 19 reel (330K) is a big hit but outside the 14-day lookback
    assert "Df73a3_SJX0" not in {o["shortcode"] for o in out}


def test_both_sources_agree():
    a, _ = find_outliers(load_fixture(FIX / "apify_reels_80eighty.json"), CFG, AS_OF)
    s, _ = find_outliers(load_fixture(FIX / "scrapecreators_reels_80eighty.json"), CFG, AS_OF)
    assert [o["shortcode"] for o in a] == [o["shortcode"] for o in s]
    for x, y in zip(a, s):
        assert x["outlier_score"] == pytest.approx(y["outlier_score"], rel=0.01)


def test_config_has_all_scoring_keys():
    assert set(CFG) <= set(load_config())
