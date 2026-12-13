# Outlier finder build spec

Dec 13, 2026 · @Mark

A weekly tool that scrapes reels from a watchlist of small creators, finds the ones that massively beat that creator's normal views, and has Claude explain why they worked and how to adapt them. Built with Claude Code. Based on Victor Gao's workflow (Composio), rebuilt on ScrapeCreators and Apify instead of Composio.

## 1. What it does

1. Reads a watchlist of about 30 creators (under 50K followers, in your niche) from a Google Sheet.
2. Pulls each creator's recent reels and their view counts.
3. Scores every reel against that creator's median views. A reel at 5x their median is an outlier, no matter how small the account.
4. Sends only the outliers to Claude, with the caption and your product context. Claude breaks down the hook and format, explains why it worked, rates the fit 1–10, and suggests an adaptation.
5. Writes everything back to the Sheet. You review, pick formats, and script.
6. Once a month, a separate audit job flags creators that are inactive or too big and suggests new ones.

## 2. Data sources

Build a small adapter for each source that returns the same normalized reel row, so the rest of the code never cares where data came from.

### ScrapeCreators (primary)

- Endpoint: `GET https://api.scrapecreators.com/v1/instagram/user/reels`
- Auth: header `x-api-key: $SCRAPECREATORS_API_KEY`
- Params: `handle` or `user_id` (user\_id is faster, so cache it in the watchlist after the first run), `trim=true`, and `max_id` for the next page.
- Returns: shortcode, play count, likes, comments, thumbnail, owner info, and `created_at`.
- Does not return captions or pinned reels. For captions, call `GET /v1/instagram/post?url=<reel url>&trim=true`, but only for outliers.
- Play counts may be slightly off and exclude Facebook views. Fine for relative scoring, since every reel is measured the same way.
- Discovery (for the monthly audit): `GET /v1/instagram/search/profiles` and `GET /v2/instagram/reels/search?query=...`
- New accounts get 100 free requests, enough to build and test.

Why primary: one simple REST call per creator, synchronous, predictable cost.

### Apify (fallback, or for bulk runs)

- Use an Instagram reel scraper actor. Start with the official `apify/instagram-reel-scraper`; many community actors exist at roughly $1–5 per 1,000 reels.
- Call: `POST https://api.apify.com/v2/acts/<actor-id>/run-sync-get-dataset-items` with header `Authorization: Bearer $APIFY_TOKEN` and a JSON input listing usernames and a results limit. It waits for the run and returns the rows.
- Advantage: one run can take all 30 usernames, and most actors include captions.
- Watch out: each actor uses different input and output field names, so pin one actor ID in config and map its fields in the normalizer. Some actors cap free-plan runs to a small preview, so check on the first run.

### Normalized reel row

`shortcode, handle, url, posted_at, views, likes, comments, caption (optional), source, scraped_at`

## 3. Google Sheet layout

One spreadsheet, five tabs.

**Watchlist**: handle, platform, user\_id, followers, niche, notes, status (active / paused / graduated), added\_date, last\_scraped

**Reels** (raw history): shortcode (unique key), handle, url, posted\_at, views, likes, comments, first\_seen, last\_updated. Upsert on shortcode so views update on each run.

**Outliers** (what you review): run\_date, handle, url, posted\_at, views, creator\_median, outlier\_score, engagement\_rate, hook, format, why\_it\_works, fit\_score, verdict (Make / Maybe / Skip), adaptation\_idea, status (new / scripted / tested / dropped)

**Context** (fed to Claude): what the product or client does, target audience, angles you want, formats that already worked, things to avoid. One editable cell per item.

**Runs**: date, creators\_scraped, reels\_pulled, outliers\_found, api\_calls, est\_cost, errors

Access: a Google Cloud service account with the Sheets API, shared on the spreadsheet as an editor. Use `gspread` in Python.

## 4. Scoring logic

Per creator:

1. Take their last 30 reels (one or two pages).
2. Baseline: median views of reels older than 3 days, since fresh reels are still climbing. Skip the creator if fewer than 8 reels qualify.
3. For each reel posted in the last 14 days and never flagged before: `outlier_score = views / median`.
4. Flag it if `outlier_score >= 3` and `views >= 10,000`. Mark `>= 5` as strong.
5. Secondary signal: `engagement_rate = (likes + comments) / views`.
6. Across all creators, send at most the top 15 by score to Claude per run, to cap cost.

All thresholds live in `config.yaml` so you can tune them without touching code:

```yaml
source: scrapecreators   # or apify
apify_actor: apify/instagram-reel-scraper
reels_per_creator: 30
baseline_min_age_days: 3
min_reels_for_baseline: 8
lookback_days: 14
outlier_threshold: 3.0
strong_threshold: 5.0
min_views: 10000
max_outliers_per_run: 15
max_followers: 50000
claude_model: claude-sonnet-5-5
```

## 5. Claude analysis step

For each flagged reel, fetch the caption, then call the Claude API once with the reel data plus the Context tab. Ask for JSON only so it writes straight into the sheet.

```text
You are a short-form content strategist. Below is a reel that performed far above its creator's normal views, plus context about the product I make content for.

PRODUCT CONTEXT:
{context_tab}

REEL:
Creator: @{handle} ({followers} followers)
Views: {views} ({outlier_score}x their median of {creator_median})
Posted: {posted_at}
Caption: {caption}
URL: {url}

Return JSON only:
{
  "hook": "the opening line or visual hook, in a few words",
  "format": "short reusable name for the format, e.g. 'X just killed Y'",
  "why_it_works": "2-3 sentences: curiosity, timing, emotion, novelty",
  "fit_score": 1-10 for how well this format fits our product and audience,
  "verdict": "Make" | "Maybe" | "Skip",
  "adaptation_idea": "one concrete hook + angle for our product"
}
Be strict with fit_score. Don't force a fit; a viral format that doesn't suit the product is a Skip.
```

Optional upgrade: add a transcript of the reel (some Apify actors return one) for much better hook analysis than the caption alone.

## 6. Monthly audit job

1. Mark creators `graduated` if followers > 50K, and `paused` if no reel in 30 days.
2. Run reels and profile searches with your niche keywords to find candidate creators under 50K.
3. Score candidates by their own recent outlier rate.
4. Write suggestions to a `Candidates` tab. You approve before anything joins the watchlist.

## 7. Scheduling and cost

- Run weekly with a GitHub Actions cron job (free for this size), a cron job on any always-on machine, or a scheduled task. Keep API keys in secrets or `.env`, never in the sheet.
- Weekly volume: about 30–60 reel requests plus up to 15 caption requests and 15 Claude calls. Expect a few dollars a month at most. Check current ScrapeCreators credit pricing before scaling to client watchlists.

## 8. Project structure

```text
outlier-finder/
  CLAUDE.md            # project rules for Claude Code
  config.yaml
  .env.example         # SCRAPECREATORS_API_KEY, APIFY_TOKEN, ANTHROPIC_API_KEY, GOOGLE_SHEET_ID
  src/
    sources/scrapecreators.py
    sources/apify.py
    normalize.py
    sheets.py
    score.py
    analyze.py
    run_weekly.py
    run_audit.py
  tests/fixtures/      # saved API responses for offline tests
```

## 9. Build milestones

1. **Scrape one creator.** ScrapeCreators adapter, print normalized rows. Save the raw JSON as a test fixture.
2. **Apify adapter.** Same output from the pinned actor. Switch between them with `source` in config.
3. **Sheets.** Read the watchlist, upsert the Reels tab, log to Runs.
4. **Scoring.** Unit-test against the fixtures so thresholds are easy to tune.
5. **Claude analysis.** Caption fetch, prompt, JSON parse with a retry on bad JSON, write to Outliers.
6. **Schedule.** GitHub Actions weekly, plus error notification.
7. **Audit job.** Candidates tab and status updates.

## 10. Kickoff prompt for Claude Code

```text
Read docs/spec.md (this spec). Build milestone 1 only: a Python ScrapeCreators adapter in src/sources/scrapecreators.py that fetches the last 30 reels for one Instagram handle, normalizes them to the row format in section 2, and prints them as a table. Load the API key from .env. Save the raw response to tests/fixtures/. Stop and show me the output before moving on.
```

Then move through the milestones one at a time.

## 11. Risks and notes

- **Terms of service.** Scraping goes against Meta's terms. The APIs carry the scraping risk, but never run a scraper logged into your own Instagram account.
- **Breakage.** Scrapers break when Instagram changes. That's why the fallback adapter and saved fixtures matter.
- **View accuracy.** Counts are approximate. The score compares a creator to themselves, so small errors don't change which reels stand out.
- **TikTok later.** ScrapeCreators also has TikTok endpoints. Add a third adapter with the same normalized row and nothing else changes.
