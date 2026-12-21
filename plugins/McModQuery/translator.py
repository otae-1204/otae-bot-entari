"""可插拔正文机翻层：两层 Minecraft 术语保护 + 内容哈希 SQLite LRU 缓存。

支持：
- ``none``（默认）：不调用外部翻译 API，零费用，自动保留清洗原文；
- ``tencent``：腾讯云机器翻译（TMT v3 TextTranslateBatch，免费额度 500 万字符/月）；
- ``azure``：微软 Azure Translator v3（F0 免费层 200 万字符/月）。

缓存键为 ``(provider, source, project_id, sha256(cleaned_payload))``：
模组仅发版未改简介时永久复用，简介一旦修改即自动重新翻译并淘汰旧项。
"""

from __future__ import annotations

import asyncio
import datetime
import hashlib
import hmac
import json
import re
import sqlite3
import time
from pathlib import Path
from typing import Any

import httpx
from arclet.letoderea import ExitState
from loguru import logger

from otae_bot.infrastructure.http.tls import ashared_ssl_context

from .body_cleaner import normalize_pangu
from .catalog import GlossaryData, has_cjk, load_glossary
from .config import McModQuerySettings
from .models import ModIntro

_TOKEN_PREFIX = "MCX"
_TOKEN_RESTORE_RE = re.compile(r"MCX(\d{2,3})", flags=re.I)


def protect_terms(
    texts: list[str],
    glossary: GlossaryData,
    *,
    extra_protect: tuple[str, ...] = (),
) -> tuple[list[str], dict[str, str]]:
    """翻译前用不透明占位符保护专有名词与 CFPAOrg 术语表词条。"""
    # 合并：专名（原样还原）+ 术语表（译后替换为中文标准译名）
    mapping: dict[str, str] = {}
    for term in extra_protect:
        clean = term.strip()
        if len(clean) >= 2 and not has_cjk(clean):
            mapping.setdefault(clean, clean)
    for term in glossary.protect:
        if len(term) >= 2:
            mapping.setdefault(term, term)
    for en, zh in glossary.terms.items():
        if en not in mapping:
            mapping[en] = zh

    if not mapping:
        return list(texts), {}

    # 长词优先，避免短词抢占词组前缀
    ordered = sorted(mapping.items(), key=lambda kv: (-len(kv[0]), kv[0]))
    patterns = [
        (re.compile(rf"(?<![A-Za-z0-9]){re.escape(src)}(?![A-Za-z0-9])", flags=re.I), dst)
        for src, dst in ordered
    ]

    token_to_final: dict[str, str] = {}
    dst_to_token: dict[str, str] = {}
    out_texts: list[str] = []

    for text in texts:
        cur = text
        for pat, dst in patterns:
            if not pat.search(cur):
                continue
            token = dst_to_token.get(dst)
            if token is None:
                token = f"{_TOKEN_PREFIX}{len(token_to_final):02d}"
                token_to_final[token] = dst
                dst_to_token[dst] = token
            cur = pat.sub(token, cur)
        out_texts.append(cur)

    return out_texts, token_to_final


def restore_terms(texts: list[str], token_to_final: dict[str, str], glossary: GlossaryData) -> list[str]:
    """翻译后还原占位符并执行译后术语修正与盘古空格整理。"""
    restored: list[str] = []
    for text in texts:
        cur = _TOKEN_RESTORE_RE.sub(
            lambda m: token_to_final.get(f"{_TOKEN_PREFIX}{m.group(1)}", m.group(0)),
            text,
        )
        for wrong, right in glossary.post_replace.items():
            if wrong in cur:
                cur = cur.replace(wrong, right)
        restored.append(normalize_pangu(cur))
    return restored


def _payload_hash(provider: str, source: str, project_id: str, segments: list[str]) -> tuple[str, str]:
    joined = "\n".join(segments)
    body_hash = hashlib.sha256(joined.encode("utf-8")).hexdigest()[:16]
    return f"{provider}:{source}:{project_id}:{body_hash}", body_hash


_INITIALIZED_TRANSLATION_DBS: set[Path] = set()


class TranslationCache:
    """按内容哈希索引的有界 SQLite LRU 翻译缓存（同步方法由调用方经 to_thread 运行）。"""

    def __init__(self, db_path: Path, max_entries: int = 2000) -> None:
        self.db_path = db_path
        self.max_entries = max(100, int(max_entries))

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        resolved = self.db_path.resolve()
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA temp_store=MEMORY")
        if resolved not in _INITIALIZED_TRANSLATION_DBS or not self.db_path.is_file():
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS translations (
                    cache_key TEXT PRIMARY KEY,
                    provider TEXT NOT NULL,
                    source TEXT NOT NULL,
                    project_id TEXT NOT NULL,
                    body_hash TEXT NOT NULL,
                    translated_json TEXT NOT NULL,
                    accessed_at REAL NOT NULL
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_translations_accessed ON translations(accessed_at)")
            _INITIALIZED_TRANSLATION_DBS.add(resolved)
        return conn

    def get(self, cache_key: str) -> list[str] | None:
        if not self.db_path.is_file():
            return None
        try:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT translated_json FROM translations WHERE cache_key = ?",
                    (cache_key,),
                ).fetchone()
                if row is None:
                    return None
                conn.execute(
                    "UPDATE translations SET accessed_at = ? WHERE cache_key = ?",
                    (time.time(), cache_key),
                )
                data = json.loads(row[0])
                return [str(x) for x in data] if isinstance(data, list) else None
        except (sqlite3.Error, ValueError, OSError) as exc:
            logger.warning(f"[mcmod] 读取翻译缓存失败：{exc}")
            return None

    def put(self, cache_key: str, provider: str, source: str, project_id: str, body_hash: str, segments: list[str]) -> None:
        try:
            now = time.time()
            with self._connect() as conn:
                # 同一模组简介更新后，清理该模组在同渠道下的旧哈希条目
                conn.execute(
                    "DELETE FROM translations WHERE provider = ? AND source = ? AND project_id = ? AND cache_key != ?",
                    (provider, source, project_id, cache_key),
                )
                conn.execute(
                    """
                    INSERT OR REPLACE INTO translations
                    (cache_key, provider, source, project_id, body_hash, translated_json, accessed_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (cache_key, provider, source, project_id, body_hash, json.dumps(segments, ensure_ascii=False), now),
                )
                total = conn.execute("SELECT COUNT(*) FROM translations").fetchone()[0]
                if total > self.max_entries:
                    overflow = total - self.max_entries
                    conn.execute(
                        """
                        DELETE FROM translations WHERE cache_key IN (
                            SELECT cache_key FROM translations ORDER BY accessed_at ASC LIMIT ?
                        )
                        """,
                        (overflow,),
                    )
        except (sqlite3.Error, OSError) as exc:
            logger.warning(f"[mcmod] 写入翻译缓存失败：{exc}")


def _tc3_sign(
    secret_id: str,
    secret_key: str,
    payload: str,
    *,
    service: str = "tmt",
    host: str = "tmt.tencentcloudapi.com",
    action: str = "TextTranslateBatch",
    version: str = "2018-03-21",
    region: str = "ap-beijing",
    timestamp: int | None = None,
) -> dict[str, str]:
    ts = int(time.time()) if timestamp is None else timestamp
    date = datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc).strftime("%Y-%m-%d")
    content_type = "application/json; charset=utf-8"
    hashed_payload = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    canonical_headers = f"content-type:{content_type}\nhost:{host}\nx-tc-action:{action.lower()}\n"
    signed_headers = "content-type;host;x-tc-action"
    canonical_request = f"POST\n/\n\n{canonical_headers}\n{signed_headers}\n{hashed_payload}"
    credential_scope = f"{date}/{service}/tc3_request"
    string_to_sign = (
        f"TC3-HMAC-SHA256\n{ts}\n{credential_scope}\n"
        f"{hashlib.sha256(canonical_request.encode('utf-8')).hexdigest()}"
    )

    def _hmac(key: bytes, msg: str) -> bytes:
        return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()

    secret_date = _hmac(f"TC3{secret_key}".encode("utf-8"), date)
    secret_service = _hmac(secret_date, service)
    secret_signing = _hmac(secret_service, "tc3_request")
    signature = hmac.new(secret_signing, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()

    authorization = (
        f"TC3-HMAC-SHA256 Credential={secret_id}/{credential_scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )
    return {
        "Authorization": authorization,
        "Content-Type": content_type,
        "Host": host,
        "X-TC-Action": action,
        "X-TC-Timestamp": str(ts),
        "X-TC-Version": version,
        "X-TC-Region": region,
    }


async def _translate_tencent(texts: list[str], settings: McModQuerySettings) -> list[str] | None:
    sid = settings.tencent_secret_id.strip()
    skey = settings.tencent_secret_key.strip()
    if not sid or not skey:
        return None
    body = json.dumps(
        {
            "Source": "en",
            "Target": "zh",
            "ProjectId": 0,
            "SourceTextList": texts,
        },
        ensure_ascii=False,
    )
    headers = _tc3_sign(sid, skey, body, region=settings.tencent_region.strip() or "ap-beijing")
    async with httpx.AsyncClient(timeout=8.0, verify=await ashared_ssl_context()) as client:
        resp = await client.post("https://tmt.tencentcloudapi.com/", content=body.encode("utf-8"), headers=headers)
        resp.raise_for_status()
        data = resp.json()
    response = data.get("Response") or {}
    if "Error" in response:
        logger.warning(f"[mcmod] 腾讯云 TMT 返回错误：{response['Error'].get('Code')}")
        return None
    out = response.get("TargetTextList")
    if isinstance(out, list) and len(out) == len(texts):
        return [str(x) for x in out]
    return None


async def _translate_azure(texts: list[str], settings: McModQuerySettings) -> list[str] | None:
    key = settings.azure_translator_key.strip()
    if not key:
        return None
    headers = {
        "Ocp-Apim-Subscription-Key": key,
        "Content-Type": "application/json",
    }
    region = settings.azure_translator_region.strip()
    if region and region.lower() != "global":
        headers["Ocp-Apim-Subscription-Region"] = region
    async with httpx.AsyncClient(timeout=8.0, verify=await ashared_ssl_context()) as client:
        resp = await client.post(
            "https://api.cognitive.microsofttranslator.com/translate",
            params={"api-version": "3.0", "from": "en", "to": "zh-Hans"},
            headers=headers,
            json=[{"Text": t} for t in texts],
        )
        resp.raise_for_status()
        data: Any = resp.json()
    if not isinstance(data, list) or len(data) != len(texts):
        return None
    out: list[str] = []
    for item in data:
        trs = item.get("translations") if isinstance(item, dict) else None
        if not trs or not isinstance(trs, list):
            return None
        out.append(str(trs[0].get("text") or ""))
    return out


async def translate_intro(
    intro: ModIntro,
    *,
    source: str,
    project_id: str,
    mod_title: str,
    settings: McModQuerySettings,
) -> ModIntro:
    """按配置尝试把清洗后的英文介绍翻译为中文；未配置或失败时无感返回原文。"""
    if not intro.lead and not intro.bullets:
        return intro
    # 已经是中文（如中文模组或本地手写介绍）时直接跳过
    sample_text = intro.lead + "".join(k + v for k, v in intro.bullets)
    if has_cjk(sample_text):
        return intro

    provider = settings.translate_provider.strip().lower()
    if provider not in ("tencent", "azure"):
        return intro

    segments: list[str] = []
    if intro.lead:
        segments.append(intro.lead)
    bullet_has_label: list[bool] = []
    for label, text in intro.bullets:
        if label:
            bullet_has_label.append(True)
            segments.append(label)
            segments.append(text)
        else:
            bullet_has_label.append(False)
            segments.append(text)

    if not segments:
        return intro

    cache = TranslationCache(Path(settings.translate_cache_path), settings.translate_cache_max_entries)
    cache_key, body_hash = _payload_hash(provider, source, project_id, segments)

    cached = await asyncio.to_thread(cache.get, cache_key)
    translated_segments: list[str] | None = cached

    if translated_segments is None:
        glossary = await asyncio.to_thread(load_glossary, tuple(settings.glossary_files))
        extra_protect = (mod_title,) if mod_title else ()
        protected, token_map = protect_terms(segments, glossary, extra_protect=extra_protect)
        try:
            if provider == "tencent":
                raw_out = await _translate_tencent(protected, settings)
            else:
                raw_out = await _translate_azure(protected, settings)
        except ExitState:
            raise
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(f"[mcmod] 正文机翻({provider})失败，降级显示原文：{exc}")
            return intro

        if not raw_out or len(raw_out) != len(segments):
            return intro
        translated_segments = restore_terms(raw_out, token_map, glossary)
        await asyncio.to_thread(cache.put, cache_key, provider, source, project_id, body_hash, translated_segments)

    idx = 0
    new_lead = ""
    if intro.lead:
        new_lead = translated_segments[idx]
        idx += 1
    new_bullets: list[tuple[str, str]] = []
    for has_label in bullet_has_label:
        if has_label:
            new_bullets.append((translated_segments[idx], translated_segments[idx + 1]))
            idx += 2
        else:
            new_bullets.append(("", translated_segments[idx]))
            idx += 1

    provider_label = "腾讯云机翻" if provider == "tencent" else "Azure 机翻"
    return ModIntro(
        lead=new_lead,
        bullets=tuple(new_bullets),
        source_label=f"正文节选 · {provider_label}",
        translated=True,
    )
