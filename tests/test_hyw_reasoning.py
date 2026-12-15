import asyncio

import pytest

from hyw_frontier import answer
from hyw_frontier.reasoning import resolve_reasoning


class RecordingBackend:
    def __init__(self, home, switches):
        self.home = home
        self.switches = iter(switches)
        self.efforts = []
        self.choices = []

    def call(self, request):
        self.efforts.append(request["reasoning"])
        switch = next((tool for tool in request["context"]["tools"] if tool["name"] == "set_reasoning"), None)
        self.choices.append(switch["parameters"]["properties"]["level"]["enum"] if switch else [])
        level = next(self.switches, None)
        if level is None:
            return {"role": "assistant", "content": [{"type": "text", "text": "Done."}], "stopReason": "stop"}
        return {
            "role": "assistant",
            "content": [{
                "type": "toolCall",
                "id": f"switch-{len(self.efforts)}",
                "name": "set_reasoning",
                "arguments": {"level": level},
            }],
            "stopReason": "toolUse",
        }


def run(backend, *, provider="deepseek", model="deepseek-flash", mode="auto"):
    return asyncio.run(answer(
        "Test reasoning settings.",
        provider=provider,
        model=model,
        backend=backend,
        reasoning_mode=mode,
        search_provider="ddgs",
        max_rounds=6,
    ))


def test_deepseek_flash_switches_following_rounds(tmp_path):
    backend = RecordingBackend(tmp_path, ["off", "low", "high"])
    run(backend)
    assert backend.efforts == ["high", "off", "low", "max"]
    assert backend.choices == [["off", "low", "medium", "high"]] * 4


def test_fixed_off_mode_does_not_expose_switch(tmp_path):
    backend = RecordingBackend(tmp_path, [])
    run(backend, mode="off")
    assert backend.efforts == ["off"]
    assert backend.choices == [[]]


def test_gemini_rejects_off_and_keeps_three_tiers(tmp_path):
    backend = RecordingBackend(tmp_path, ["off"])
    result = run(backend, provider="google", model="gemini-3.8-flash")
    assert backend.efforts == ["medium", "medium"]
    assert all(set(choices) == {"low", "medium", "high"} for choices in backend.choices)
    assert result.messages[-2]["isError"]


def test_custom_three_tier_deepseek_mapping_remains_valid():
    existing = {"low": "off", "medium": "low", "high": "max"}
    assert resolve_reasoning("deepseek", "deepseek-flash", existing) == existing
    with pytest.raises(ValueError, match="off"):
        resolve_reasoning("google", "gemini-3.8-flash", {**existing, "off": "off"})
