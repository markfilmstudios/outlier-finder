from pathlib import Path

from src.normalize import FIELDS
from src.score import load_fixture

FIX = Path(__file__).parent / "fixtures"


def test_fixtures_normalize_to_full_rows():
    for name in ["scrapecreators_reels_80eighty.json", "apify_reels_80eighty.json"]:
        rows = load_fixture(FIX / name)
        assert rows, name
        for r in rows:
            assert list(r) == FIELDS
            assert r["shortcode"] and r["handle"] == "80eighty"
            assert isinstance(r["views"], int) and r["posted_at"].endswith("+00:00")
            assert r["url"] == f"https://www.instagram.com/reel/{r['shortcode']}/"
            assert r["caption"]
            assert r["user_id"] == "1619598360"
