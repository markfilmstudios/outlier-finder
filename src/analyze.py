"""Claude analysis of outlier reels (spec section 5)."""
import json
import os

import anthropic
import requests
from dotenv import load_dotenv

from src.config import ROOT

PROMPT = """You are a short-form content strategist. Below is a reel that performed far above its creator's normal views, plus context about the product I make content for.

PRODUCT CONTEXT:
{context}

REEL:
Creator: @{handle} ({followers} followers)
Views: {views:,} ({outlier_score}x their median of {creator_median:,})
Engagement rate: {engagement_rate}
Posted: {posted_at}
Caption: {caption}
URL: {url}

Return JSON with:
- hook: the opening line or visual hook, in a few words
- format: short reusable name for the format, e.g. 'X just killed Y'
- why_it_works: 2-3 sentences: curiosity, timing, emotion, novelty
- fit_score: 1-10 for how well this format fits our product and audience
- verdict: "Make", "Maybe" or "Skip"
- adaptation_idea: one concrete hook + angle for our product

Be strict with fit_score. Don't force a fit; a viral format that doesn't suit the product is a Skip.
You only have the caption and numbers, not the video: say so in why_it_works if the hook is a guess.
A very low engagement rate for the views can mean the reach was paid or giveaway-driven; factor that in."""

SCHEMA = {
    "type": "object",
    "properties": {
        "hook": {"type": "string"},
        "format": {"type": "string"},
        "why_it_works": {"type": "string"},
        "fit_score": {"type": "integer"},
        "verdict": {"type": "string", "enum": ["Make", "Maybe", "Skip"]},
        "adaptation_idea": {"type": "string"},
    },
    "required": ["hook", "format", "why_it_works", "fit_score", "verdict", "adaptation_idea"],
    "additionalProperties": False,
}


class AnalysisError(Exception):
    pass


def format_context(items: dict[str, str]) -> str:
    filled = {k: v for k, v in items.items() if v.strip()}
    if not filled:
        return "(No product context provided. Rate fit_score 1 and verdict Skip; still describe the hook and format.)"
    return "\n".join(f"- {k}: {v}" for k, v in filled.items())


def build_prompt(outlier: dict, context: str, followers=None) -> str:
    er = outlier.get("engagement_rate")
    return PROMPT.format(
        context=context,
        handle=outlier["handle"],
        followers=f"{int(followers):,}" if str(followers or "").isdigit() else "unknown",
        views=outlier["views"],
        outlier_score=outlier["outlier_score"],
        creator_median=outlier["creator_median"],
        engagement_rate=f"{er:.1%}" if er is not None else "unknown",
        posted_at=str(outlier.get("posted_at", ""))[:10],
        caption=(outlier.get("caption") or "(no caption)").strip(),
        url=outlier["url"],
    )


def parse_result(text: str) -> dict:
    """Parse and validate Claude's JSON. Raises AnalysisError if it doesn't fit the schema."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise AnalysisError(f"not valid JSON: {e}") from e
    missing = [k for k in SCHEMA["required"] if k not in data]
    if missing:
        raise AnalysisError(f"missing fields: {missing}")
    try:
        data["fit_score"] = int(data["fit_score"])
    except (TypeError, ValueError) as e:
        raise AnalysisError("fit_score is not a number") from e
    if not 1 <= data["fit_score"] <= 10:
        raise AnalysisError(f"fit_score {data['fit_score']} outside 1-10")
    if data["verdict"] not in ("Make", "Maybe", "Skip"):
        raise AnalysisError(f"bad verdict {data['verdict']!r}")
    return {k: data[k] for k in SCHEMA["required"]}


class Analyzer:
    def __init__(self, model: str, max_attempts: int = 2):
        load_dotenv(ROOT / ".env")
        self.client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY
        self.model = model
        self.max_attempts = max_attempts
        self.calls = 0
        self.usage = {"input_tokens": 0, "output_tokens": 0}

    def analyze(self, outlier: dict, context: str, followers=None) -> dict:
        messages = [{"role": "user", "content": build_prompt(outlier, context, followers)}]
        last_err = None
        for _ in range(self.max_attempts):
            response = self.client.beta.messages.create(
                model=self.model,
                max_tokens=4000,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",  # if the model declines, the API retries on a fallback model
                output_config={"format": {"type": "json_schema", "schema": SCHEMA}},
                messages=messages,
            )
            self.calls += 1
            self.usage["input_tokens"] += response.usage.input_tokens
            self.usage["output_tokens"] += response.usage.output_tokens
            if response.stop_reason == "refusal":
                raise AnalysisError("Claude declined to analyze this reel")
            text = next((b.text for b in response.content if b.type == "text"), "")
            if response.stop_reason == "max_tokens":
                last_err = AnalysisError("response cut off (max_tokens)")
            else:
                try:
                    return parse_result(text)
                except AnalysisError as e:
                    last_err = e
            # Retry once, telling Claude what was wrong
            messages += [{"role": "assistant", "content": text or "(empty)"},
                         {"role": "user", "content": f"That response was invalid ({last_err}). "
                                                     "Reply again with only the corrected JSON."}]
        raise last_err


def fetch_caption(url: str) -> str | None:
    """Fallback caption lookup (1 ScrapeCreators credit). Only for outliers missing a caption."""
    load_dotenv(ROOT / ".env")
    r = requests.get("https://api.scrapecreators.com/v1/instagram/post",
                     headers={"x-api-key": os.environ["SCRAPECREATORS_API_KEY"]},
                     params={"url": url, "trim": "true"}, timeout=60)
    if r.status_code != 200:
        return None
    d = r.json()
    for path in (("data", "xdt_shortcode_media", "edge_media_to_caption", "edges", 0, "node", "text"),
                 ("data", "caption", "text"), ("caption", "text"), ("caption",)):
        cur = d
        for p in path:
            try:
                cur = cur[p]
            except (KeyError, IndexError, TypeError):
                cur = None
                break
        if isinstance(cur, str) and cur:
            return cur
    return None
