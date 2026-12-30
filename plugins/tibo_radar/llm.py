"""Optional OpenAI-compatible LLM enricher for Tibo posts.

Provides Chinese translation, concise context interpretation, key phrases, and
semantic reset-relevance classification for raw posts (such as self-hosted X
RSSHub entries or fresh codex-reset posts lacking analysis).
"""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx
from loguru import logger

from otae_bot.config.settings import system_proxy

from .models import RELEVANCE_NONE, RELEVANCES, TiboPost

_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.S | re.I)

_SYSTEM_PROMPT = """你是 OpenAI Codex 额度重置监控助手，负责分析 Codex 负责人 Tibo（@thsottiaux）的英文 X 推文。
请结合 Tibo 过往发言习惯（常使用幽默或隐晦暗号预告/确认额度重置，例如按下按钮 "something was pressed"、"ship a reset"、"Lands by 4pm PST"、"done now" 等），判断推文是否与 Codex 使用额度/限额重置有关，并严格输出单个 JSON 对象（不要输出多余文字）：
{
  "relevance": "direct" | "indirect" | "none",
  "translation": "自然准确的简体中文翻译",
  "analysis": "一句话客观语境解读，仅基于原帖事实，不编造未提及的套餐或具体时间；若完全无关可简短说明属于日常/产品动态",
  "phrases": "最多 3 个英文关键词句，用 · 分隔；无关帖留空字符串"
}

分类标准：
- "direct"：明确预告、正在执行或确认完成了 Codex 额度/使用限额重置，或用明显指向重置操作的措辞（如明确时间点触发重置/按下重置开关）。
- "indirect"：疑似暗示重置、提及限额/配额/算力压力或半开玩笑式提及可能重置，尚不构成明确重置通知。
- "none"：与 Codex 额度重置无关的日常、玩笑、其他产品特性或生活作息类“reset”（如 reset my sleep）。"""


@dataclass(frozen=True, slots=True)
class LlmEnrichment:
    relevance: str
    translation: str
    analysis: str
    phrases: str = ""


def _clean_text(value: Any, limit: int) -> str:
    cleaned = " ".join(str(value or "").split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: max(1, limit - 1)].rstrip() + "…"


def parse_llm_response(raw_content: str, *, fallback_relevance: str = RELEVANCE_NONE) -> LlmEnrichment:
    """Parse strict or fenced JSON from an LLM completion."""

    text = str(raw_content or "").strip()
    if not text:
        raise ValueError("empty llm response")
    match = _FENCE_RE.search(text)
    candidate = match.group(1) if match else text
    if not candidate.startswith("{"):
        start = candidate.find("{")
        end = candidate.rfind("}")
        if start != -1 and end > start:
            candidate = candidate[start : end + 1]
    data = json.loads(candidate)
    if not isinstance(data, dict):
        raise ValueError("llm response is not a JSON object")

    raw_rel = str(data.get("relevance") or "").strip().lower()
    relevance = raw_rel if raw_rel in RELEVANCES else (
        fallback_relevance if fallback_relevance in RELEVANCES else RELEVANCE_NONE
    )
    translation = _clean_text(data.get("translation"), 420)
    analysis = _clean_text(data.get("analysis"), 220)
    raw_phrases = data.get("phrases")
    if isinstance(raw_phrases, list):
        phrases = " · ".join(_clean_text(item, 48) for item in raw_phrases[:3] if str(item or "").strip())
    else:
        phrases = _clean_text(raw_phrases, 140)

    if not translation and not analysis:
        raise ValueError("llm response missing both translation and analysis")
    return LlmEnrichment(
        relevance=relevance,
        translation=translation,
        analysis=analysis,
        phrases=phrases,
    )


def _completions_url(base_url: str) -> str:
    cleaned = str(base_url or "").strip().rstrip("/")
    if not cleaned:
        cleaned = "https://api.deepseek.com"
    if cleaned.endswith("/chat/completions"):
        return cleaned
    if cleaned.endswith("/v1"):
        return f"{cleaned}/chat/completions"
    return f"{cleaned}/v1/chat/completions"


class TiboLlmAnalyzer:
    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = "https://api.deepseek.com",
        model: str = "deepseek-v4-flash",
        timeout_seconds: float = 20.0,
        max_per_refresh: int = 6,
    ) -> None:
        self.api_key = str(api_key or "").strip()
        self.base_url = str(base_url or "https://api.deepseek.com").strip()
        self.model = str(model or "deepseek-v4-flash").strip()
        self.timeout_seconds = max(5.0, min(60.0, float(timeout_seconds)))
        self.max_per_refresh = max(1, min(30, int(max_per_refresh)))
        self._sem = asyncio.Semaphore(2)

    @property
    def enabled(self) -> bool:
        return bool(self.api_key and self.model)

    def _build_payload(self, post: TiboPost, *, url: str) -> dict[str, Any]:
        user_prompt = f"推文时间（UTC）：{post.source_time.isoformat() if post.source_time else '未知'}\n英文原文：\n{post.text}"
        if post.translation:
            user_prompt += f"\n已有参考译文：\n{post.translation}"
        payload: dict[str, Any] = {
            "model": self.model,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
        }
        if urlsplit(url).hostname == "api.mistral.ai":
            payload["prompt_cache_key"] = "tibo-radar-v2"
        return payload

    async def analyze_post(self, post: TiboPost) -> LlmEnrichment | None:
        if not self.enabled or not post.text:
            return None
        url = _completions_url(self.base_url)
        payload = self._build_payload(post, url=url)
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "User-Agent": "otae-bot-entari-tibo-radar/2.0",
        }
        proxy_cfg = system_proxy()
        proxy = proxy_cfg.get("https") or proxy_cfg.get("http") or None

        async with self._sem:
            try:
                async with httpx.AsyncClient(
                    timeout=self.timeout_seconds,
                    proxy=proxy,
                    follow_redirects=True,
                ) as client:
                    resp = await client.post(url, headers=headers, json=payload)
                    resp.raise_for_status()
                    body = resp.json()
                choices = body.get("choices") or []
                content = (choices[0].get("message") or {}).get("content", "") if choices else ""
                return parse_llm_response(content, fallback_relevance=post.relevance)
            except asyncio.CancelledError:
                raise
            except httpx.HTTPStatusError as exc:
                logger.warning(
                    "[tibo_radar] llm analysis failed post_id={} status={}",
                    post.post_id,
                    exc.response.status_code,
                )
                return None
            except Exception as exc:
                logger.warning(
                    "[tibo_radar] llm analysis failed post_id={} error_type={}",
                    post.post_id,
                    type(exc).__name__,
                )
                return None
