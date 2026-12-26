"""MockTransport resilience tests for OpenAI-compatible LLM summarizer (AD-008)."""
from __future__ import annotations

import json

import httpx
import pytest

from fuelnet.adapters.llm.summarizer import summarize_article
from fuelnet.config.settings import Settings
from fuelnet.services.land_watch.validator import ValidationRejectedError, validate_candidate_signal

CANON_URL = "https://demo.fuelnetworkplanner.local/announcements/salman-town-mock"
TITLE = "Salman Town Residential Housing Phase 4"
RAW_TEXT = (
    "Salman Town Residential Housing Phase 4. "
    "Officials announced 1,250 housing units in Salman Town scheduled between 2027 and 2028."
)
EXCERPT = "Officials announced 1,250 housing units in Salman Town scheduled between 2027 and 2028."


def _mock_settings() -> Settings:
    return Settings(
        llm_base_url="https://mock-llm.local/v1",
        llm_api_key="test-key",
        llm_model="deepseek-chat",
        llm_timeout_seconds=2.0,
    )


def _chat_response(content: str, status_code: int = 200) -> httpx.Response:
    return httpx.Response(
        status_code=status_code,
        json={"choices": [{"message": {"content": content}}]},
    )


def test_llm_valid_grounded_json_passes_validator():
    payload = {
        "source_url": CANON_URL,
        "headline": TITLE,
        "area": "Salman Town",
        "signal_type": "NEW_HOUSING",
        "impact_horizon": "MEDIUM_TERM",
        "evidence_excerpt": EXCERPT,
        "summary": "Phase 4 in Salman Town delivers 1250 units between 2027 and 2028.",
    }
    transport = httpx.MockTransport(lambda _req: _chat_response(json.dumps(payload)))
    res = summarize_article(CANON_URL, TITLE, RAW_TEXT, _mock_settings(), transport=transport)
    assert res["summarizer_mode"] == "LLM:deepseek-chat"
    validated = validate_candidate_signal(res, CANON_URL, RAW_TEXT)
    assert validated.source_url == CANON_URL
    assert validated.signal_type == "NEW_HOUSING"


def test_llm_malformed_json_falls_back_safely():
    transport = httpx.MockTransport(lambda _req: _chat_response("{not valid json"))
    res = summarize_article(CANON_URL, TITLE, RAW_TEXT, _mock_settings(), transport=transport)
    assert res["summarizer_mode"] == "DETERMINISTIC_EXTRACTIVE"
    validated = validate_candidate_signal(res, CANON_URL, RAW_TEXT)
    assert validated.source_url == CANON_URL


def test_llm_http_500_and_timeout_fall_back_safely():
    t500 = httpx.MockTransport(lambda _req: httpx.Response(500, text="internal server error"))
    res_500 = summarize_article(CANON_URL, TITLE, RAW_TEXT, _mock_settings(), transport=t500)
    assert res_500["summarizer_mode"] == "DETERMINISTIC_EXTRACTIVE"
    validate_candidate_signal(res_500, CANON_URL, RAW_TEXT)

    def _raise_timeout(_req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("simulated timeout")

    t_timeout = httpx.MockTransport(_raise_timeout)
    res_to = summarize_article(CANON_URL, TITLE, RAW_TEXT, _mock_settings(), transport=t_timeout)
    assert res_to["summarizer_mode"] == "DETERMINISTIC_EXTRACTIVE"
    validate_candidate_signal(res_to, CANON_URL, RAW_TEXT)


def test_llm_adversarial_outputs_rejected_by_ad008_validator():
    # Spoofed URL
    spoof_url = {
        "source_url": "https://evil.example/fake",
        "headline": TITLE,
        "area": "Salman Town",
        "signal_type": "NEW_HOUSING",
        "impact_horizon": "MEDIUM_TERM",
        "evidence_excerpt": EXCERPT,
        "summary": "Salman Town housing phase scheduled between 2027 and 2028.",
    }
    res_url = summarize_article(
        CANON_URL, TITLE, RAW_TEXT, _mock_settings(),
        transport=httpx.MockTransport(lambda _req: _chat_response(json.dumps(spoof_url))),
    )
    assert res_url["summarizer_mode"] == "LLM:deepseek-chat"
    with pytest.raises(ValidationRejectedError, match="does not exactly match"):
        validate_candidate_signal(res_url, CANON_URL, RAW_TEXT)

    # Invented percentage / numeric claim
    invented_num = dict(spoof_url, source_url=CANON_URL, summary="Demand jumps by 42% across 9999 vehicles in 2027.")
    res_num = summarize_article(
        CANON_URL, TITLE, RAW_TEXT, _mock_settings(),
        transport=httpx.MockTransport(lambda _req: _chat_response(json.dumps(invented_num))),
    )
    with pytest.raises(ValidationRejectedError, match="not grounded"):
        validate_candidate_signal(res_num, CANON_URL, RAW_TEXT)

    # Forbidden zoning_status key injected by compromised model
    injected_key = dict(
        spoof_url,
        source_url=CANON_URL,
        summary="Salman Town housing phase scheduled between 2027 and 2028.",
        zoning_status="Zoning Compatible",
    )
    res_key = summarize_article(
        CANON_URL, TITLE, RAW_TEXT, _mock_settings(),
        transport=httpx.MockTransport(lambda _req: _chat_response(json.dumps(injected_key))),
    )
    with pytest.raises(ValidationRejectedError, match="restricted field"):
        validate_candidate_signal(res_key, CANON_URL, RAW_TEXT)
