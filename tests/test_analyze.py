import json
from types import SimpleNamespace

import pytest

from src.analyze import AnalysisError, Analyzer, build_prompt, format_context, parse_result

OUTLIER = {"shortcode": "abc", "handle": "80eighty", "url": "https://www.instagram.com/reel/abc/",
           "posted_at": "2026-12-12T03:28:05+00:00", "views": 444745, "creator_median": 42201,
           "outlier_score": 10.54, "engagement_rate": 0.0835, "caption": "Never a dull moment"}
GOOD = {"hook": "h", "format": "f", "why_it_works": "w", "fit_score": 7, "verdict": "Make",
        "adaptation_idea": "a"}


def test_prompt_contains_reel_and_context():
    p = build_prompt(OUTLIER, "- Product: espresso machines", followers="42000")
    for s in ["@80eighty (42,000 followers)", "444,745 (10.54x their median of 42,201)",
              "8.3%", "2026-12-12", "Never a dull moment", "espresso machines"]:
        assert s in p


def test_prompt_unknown_followers_and_caption():
    p = build_prompt({**OUTLIER, "caption": None}, "ctx", followers="")
    assert "(unknown followers)" in p and "(no caption)" in p


def test_empty_context_tells_claude():
    assert "No product context" in format_context({"Target audience": "  "})
    assert format_context({"Target audience": "devs"}) == "- Target audience: devs"


def test_parse_good():
    assert parse_result(json.dumps({**GOOD, "fit_score": "7"}))["fit_score"] == 7


@pytest.mark.parametrize("bad", [
    "not json", json.dumps({**GOOD, "fit_score": 11}), json.dumps({**GOOD, "verdict": "Yes"}),
    json.dumps({k: v for k, v in GOOD.items() if k != "hook"}),
])
def test_parse_bad(bad):
    with pytest.raises(AnalysisError):
        parse_result(bad)


class FakeClient:
    def __init__(self, replies):
        self.replies, self.sent = list(replies), []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))

    def create(self, **kw):
        self.sent.append(kw)
        text, stop = self.replies.pop(0)
        return SimpleNamespace(stop_reason=stop, content=[SimpleNamespace(type="text", text=text)],
                               usage=SimpleNamespace(input_tokens=100, output_tokens=50))


def make(replies):
    a = Analyzer.__new__(Analyzer)
    a.client, a.model, a.max_attempts, a.calls = FakeClient(replies), "m", 2, 0
    a.usage = {"input_tokens": 0, "output_tokens": 0}
    return a


def test_retries_once_on_bad_json_then_succeeds():
    a = make([("{oops", "end_turn"), (json.dumps(GOOD), "end_turn")])
    assert a.analyze(OUTLIER, "ctx") == GOOD
    assert a.calls == 2
    retry_msgs = a.client.sent[1]["messages"]
    assert retry_msgs[-1]["role"] == "user" and "invalid" in retry_msgs[-1]["content"]


def test_gives_up_after_two_bad_replies():
    a = make([("{oops", "end_turn"), ("still bad", "end_turn")])
    with pytest.raises(AnalysisError):
        a.analyze(OUTLIER, "ctx")


def test_refusal_not_retried():
    a = make([("", "refusal")])
    with pytest.raises(AnalysisError, match="declined"):
        a.analyze(OUTLIER, "ctx")
    assert a.calls == 1


def test_request_uses_schema_and_model():
    a = make([(json.dumps(GOOD), "end_turn")])
    a.analyze(OUTLIER, "ctx")
    kw = a.client.sent[0]
    assert kw["model"] == "m" and kw["output_config"]["format"]["type"] == "json_schema"
