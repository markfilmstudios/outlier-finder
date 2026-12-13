"""Google Sheets I/O via a service account (spec section 3)."""
import json
import os

import gspread
from dotenv import load_dotenv

from src.config import ROOT
from src.normalize import now_iso

TABS = {
    "Watchlist": ["handle", "platform", "user_id", "followers", "niche", "notes",
                  "status", "added_date", "last_scraped"],
    "Reels": ["shortcode", "handle", "url", "posted_at", "views", "likes", "comments",
              "first_seen", "last_updated"],
    "Outliers": ["run_date", "handle", "url", "posted_at", "views", "creator_median",
                 "outlier_score", "engagement_rate", "hook", "format", "why_it_works",
                 "fit_score", "verdict", "adaptation_idea", "status"],
    "Context": ["item", "value"],
    "Runs": ["date", "creators_scraped", "reels_pulled", "outliers_found", "api_calls",
             "est_cost", "errors"],
    "Candidates": ["found_date", "handle", "followers", "found_via", "reels_checked", "median_views",
                   "outlier_rate", "top_multiple", "top_reel_url", "last_posted", "status", "notes"],
}
CONTEXT_ITEMS = ["What the product / client does", "Target audience", "Angles we want",
                 "Formats that already worked", "Things to avoid"]


def _col(n: int) -> str:
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def _cell(v):
    return "" if v is None else v


class Sheet:
    def __init__(self):
        load_dotenv(ROOT / ".env")
        key_json = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON")  # CI: whole key file in a secret
        if key_json:
            gc = gspread.service_account_from_dict(json.loads(key_json))
        else:
            key_file = ROOT / os.getenv("GOOGLE_SERVICE_ACCOUNT_FILE", "service_account.json")
            if not key_file.exists():
                raise SystemExit(
                    f"No Google service account key: {key_file.name} not found and "
                    "GOOGLE_SERVICE_ACCOUNT_JSON is not set. On GitHub Actions, add the whole "
                    "contents of service_account.json as the GOOGLE_SERVICE_ACCOUNT_JSON secret.")
            gc = gspread.service_account(filename=str(key_file))
        self.sh = gc.open_by_key(os.environ["GOOGLE_SHEET_ID"])

    # ---- setup -----------------------------------------------------------
    def ensure_tabs(self) -> list[str]:
        """Create missing tabs with headers. Never touches tabs that already have data."""
        existing = {ws.title: ws for ws in self.sh.worksheets()}
        created = []
        # Reuse the default empty "Sheet1" as Watchlist instead of leaving it lying around.
        if "Watchlist" not in existing and "Sheet1" in existing and not any(
                any(r) for r in existing["Sheet1"].get_all_values()):
            existing["Sheet1"].update_title("Watchlist")
            existing["Watchlist"] = existing.pop("Sheet1")
            existing["Watchlist"].update([TABS["Watchlist"]], "A1")
            created.append("Watchlist")
        for title, headers in TABS.items():
            if title in existing:
                ws = existing[title]
                if not any(ws.row_values(1)):
                    ws.update([headers], "A1")
                continue
            ws = self.sh.add_worksheet(title, rows=1000, cols=len(headers))
            ws.update([headers], "A1")
            ws.freeze(rows=1)
            created.append(title)
            if title == "Context":
                ws.update([[i, ""] for i in CONTEXT_ITEMS], "A2")
        return created

    def ws(self, title: str):
        return self.sh.worksheet(title)

    # ---- watchlist -------------------------------------------------------
    def read_watchlist(self, only_active: bool = True) -> list[dict]:
        recs = self.ws("Watchlist").get_all_records(expected_headers=TABS["Watchlist"])
        recs = [{k: (str(v).strip() if v is not None else "") for k, v in r.items()} for r in recs]
        recs = [r for r in recs if r["handle"]]
        for r in recs:
            r["handle"] = r["handle"].lstrip("@")
        if only_active:
            recs = [r for r in recs if r["status"].lower() in ("", "active")]
        return recs

    def add_creator(self, handle: str, **fields) -> bool:
        """Append a creator if not already listed. Returns True if added."""
        ws = self.ws("Watchlist")
        handles = {h.lstrip("@").lower() for h in ws.col_values(1)[1:]}
        if handle.lstrip("@").lower() in handles:
            return False
        row = {"handle": handle.lstrip("@"), "platform": "instagram", "status": "active",
               "added_date": now_iso()[:10], **fields}
        ws.append_row([_cell(row.get(c)) for c in TABS["Watchlist"]], value_input_option="RAW")
        return True

    def update_watchlist_after_scrape(self, rows: list[dict]) -> None:
        """Cache user_id (faster ScrapeCreators lookups) and stamp last_scraped."""
        ws = self.ws("Watchlist")
        values = ws.get_all_values()
        hdr = values[0]
        h_i, uid_i, ls_i = hdr.index("handle"), hdr.index("user_id"), hdr.index("last_scraped")
        ids = {}
        for r in rows:
            if r.get("user_id"):
                ids.setdefault(r["handle"].lower(), r["user_id"])
        scraped = {r["handle"].lower() for r in rows}
        stamp = now_iso()
        updates = []
        for i, row in enumerate(values[1:], start=2):
            h = row[h_i].lstrip("@").lower() if len(row) > h_i else ""
            if h not in scraped:
                continue
            if h in ids and not (row[uid_i] if len(row) > uid_i else ""):
                updates.append({"range": f"{_col(uid_i + 1)}{i}", "values": [[ids[h]]]})
            updates.append({"range": f"{_col(ls_i + 1)}{i}", "values": [[stamp]]})
        if updates:
            ws.batch_update(updates, value_input_option="RAW")

    def update_watchlist_fields(self, updates: dict[str, dict]) -> None:
        """updates: {handle (any case): {column: value}}. Only touches the given cells."""
        if not updates:
            return
        ws = self.ws("Watchlist")
        values = ws.get_all_values()
        hdr = values[0]
        want = {h.lstrip("@").lower(): f for h, f in updates.items()}
        batch = []
        for i, row in enumerate(values[1:], start=2):
            h = row[0].lstrip("@").lower() if row else ""
            for col, val in want.get(h, {}).items():
                batch.append({"range": f"{_col(hdr.index(col) + 1)}{i}", "values": [[_cell(val)]]})
        if batch:
            ws.batch_update(batch, value_input_option="RAW")

    def all_watchlist_handles(self) -> set[str]:
        return {h.lstrip("@").lower() for h in self.ws("Watchlist").col_values(1)[1:] if h}

    # ---- candidates ------------------------------------------------------
    def read_candidates(self) -> list[dict]:
        recs = self.ws("Candidates").get_all_records(expected_headers=TABS["Candidates"])
        for i, r in enumerate(recs, start=2):
            r["_row"] = i
        return [r for r in recs if str(r["handle"]).strip()]

    def set_candidate_status(self, row: int, status: str) -> None:
        col = _col(TABS["Candidates"].index("status") + 1)
        self.ws("Candidates").update([[status]], f"{col}{row}", value_input_option="RAW")

    def append_candidates(self, cands: list[dict]) -> None:
        today = now_iso()[:10]
        rows = [[_cell({**c, "found_date": today, "status": c.get("status", "new")}.get(k))
                 for k in TABS["Candidates"]] for c in cands]
        if rows:
            self.ws("Candidates").append_rows(rows, value_input_option="RAW")

    # ---- reels -----------------------------------------------------------
    def upsert_reels(self, rows: list[dict]) -> dict:
        """Insert new reels, refresh views/likes/comments on known ones (keyed on shortcode)."""
        ws = self.ws("Reels")
        cols = TABS["Reels"]
        existing = {code: i for i, code in enumerate(ws.col_values(1)[1:], start=2) if code}
        stamp = now_iso()
        updates, new = [], []
        v0, v1 = _col(cols.index("views") + 1), _col(cols.index("comments") + 1)
        lu = _col(cols.index("last_updated") + 1)
        for r in rows:
            if r["shortcode"] in existing:
                i = existing[r["shortcode"]]
                updates.append({"range": f"{v0}{i}:{v1}{i}",
                                "values": [[_cell(r["views"]), _cell(r["likes"]), _cell(r["comments"])]]})
                updates.append({"range": f"{lu}{i}", "values": [[stamp]]})
            else:
                full = {**r, "first_seen": stamp, "last_updated": stamp}
                new.append([_cell(full.get(c)) for c in cols])
                existing[r["shortcode"]] = -1  # guard against dupes within one batch
        if updates:
            ws.batch_update(updates, value_input_option="RAW")
        if new:
            ws.append_rows(new, value_input_option="RAW")
        return {"inserted": len(new), "updated": len(updates) // 2}

    def read_reels(self) -> list[dict]:
        return self.ws("Reels").get_all_records(expected_headers=TABS["Reels"])

    # ---- outliers --------------------------------------------------------
    def flagged_shortcodes(self) -> set[str]:
        """Shortcodes already in the Outliers tab, so a reel is only flagged once."""
        ws = self.ws("Outliers")
        url_i = TABS["Outliers"].index("url") + 1
        codes = set()
        for url in ws.col_values(url_i)[1:]:
            parts = [p for p in url.split("/") if p]
            if parts:
                codes.add(parts[-1])
        return codes

    def append_outliers(self, outliers: list[dict]) -> None:
        run_date = now_iso()[:10]
        rows = [[_cell({**o, "run_date": run_date, "status": o.get("status", "new")}.get(c))
                 for c in TABS["Outliers"]] for o in outliers]
        if rows:
            self.ws("Outliers").append_rows(rows, value_input_option="RAW")

    # ---- context ---------------------------------------------------------
    def read_context(self) -> dict[str, str]:
        rows = self.ws("Context").get_all_values()[1:]
        return {r[0].strip(): (r[1] if len(r) > 1 else "") for r in rows if r and r[0].strip()}

    # ---- runs ------------------------------------------------------------
    def log_run(self, **fields) -> None:
        fields.setdefault("date", now_iso())
        if isinstance(fields.get("errors"), list):
            fields["errors"] = "; ".join(fields["errors"])[:45000]
        self.ws("Runs").append_row([_cell(fields.get(c)) for c in TABS["Runs"]],
                                   value_input_option="RAW")
