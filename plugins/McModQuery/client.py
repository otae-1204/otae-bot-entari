"""Modrinth 官方 API + MCIM 镜像（中文摘要 & CurseForge 独占模组）查询客户端。"""

from __future__ import annotations

import asyncio
from dataclasses import replace
import json
import re
import time
from typing import Any

import httpx
from arclet.letoderea import ExitState
from loguru import logger

from otae_bot.infrastructure.http.client import fetch_json
from otae_bot.infrastructure.http.tls import ashared_ssl_context

from .body_cleaner import clean_mod_body, normalize_pangu
from .catalog import AliasIndex, has_cjk, load_alias_index
from .config import McModQuerySettings, mcmod_settings
from .models import ModAlias, ModDetail, ModIntro, ModQueryResult, ModSummary
from .translator import translate_intro

MODRINTH_API = "https://api.modrinth.com/v2"
MCIM_API = "https://mod.mcimirror.top"

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")
_SEARCH_TTL = 300.0
_PROJECT_TTL = 3600.0
_MCIM_TRANS_TTL = 6 * 3600.0

# MCIM 批量中文摘要内存缓存：(source, project_id) -> (expires_at, translated_text)
_mcim_trans_cache: dict[tuple[str, str], tuple[float, str]] = {}

# CurseForge ModLoaderType 数值映射
_CF_LOADERS = {
    1: "forge",
    2: "cauldron",
    3: "liteloader",
    4: "fabric",
    5: "quilt",
    6: "neoforge",
}

_KNOWN_LOADERS = ("fabric", "forge", "neoforge", "quilt", "liteloader", "rift")


class ModQueryError(Exception):
    """上游模组接口不可用或超时。"""

    def __init__(self, message: str, *, timeout: bool = False) -> None:
        super().__init__(message)
        self.timeout = timeout


def _modrinth_headers(settings: McModQuerySettings) -> dict[str, str]:
    ua = settings.modrinth_user_agent.strip() or "otae-bot/1.0"
    return {"User-Agent": ua, "Accept": "application/json"}


def _mcim_headers(settings: McModQuerySettings) -> dict[str, str]:
    ua = settings.mcim_user_agent.strip() or "otae-bot/1.0"
    return {"User-Agent": ua, "Accept": "application/json"}


def _extract_loaders_from_categories(categories: list[str] | tuple[str, ...]) -> tuple[str, ...]:
    found = [c.lower() for c in categories if isinstance(c, str) and c.lower() in _KNOWN_LOADERS]
    return tuple(dict.fromkeys(found))


def _summary_from_modrinth_hit(hit: dict[str, Any], index: AliasIndex) -> ModSummary:
    slug = str(hit.get("slug") or "")
    alias = index.by_slug(slug) if slug else None
    cats = [str(c) for c in (hit.get("categories") or ()) if isinstance(c, str)]
    display_cats = [str(c) for c in (hit.get("display_categories") or cats) if isinstance(c, str)]
    loaders = _extract_loaders_from_categories(cats)
    non_loader_cats = tuple(c for c in display_cats if c.lower() not in _KNOWN_LOADERS)
    versions = tuple(str(v) for v in (hit.get("versions") or ()) if isinstance(v, str))
    pid = str(hit.get("project_id") or hit.get("id") or slug)
    return ModSummary(
        source="Modrinth",
        project_id=pid,
        slug=slug,
        title=str(hit.get("title") or slug),
        zh_name=alias.zh_name if alias else "",
        description=str(hit.get("description") or "").strip(),
        icon_url=str(hit.get("icon_url") or "").strip(),
        downloads=int(hit.get("downloads") or 0),
        loaders=loaders,
        game_versions=versions,
        categories=non_loader_cats,
        project_url=f"https://modrinth.com/mod/{slug}" if slug else "",
    )


def _summary_from_modrinth_project(proj: dict[str, Any], index: AliasIndex) -> ModSummary:
    slug = str(proj.get("slug") or "")
    alias = index.by_slug(slug) if slug else None
    loaders = tuple(str(x).lower() for x in (proj.get("loaders") or ()) if str(x).lower() in _KNOWN_LOADERS)
    versions = tuple(str(v) for v in (proj.get("game_versions") or ()) if isinstance(v, str))
    cats = tuple(str(c) for c in (proj.get("categories") or ()) if isinstance(c, str))
    return ModSummary(
        source="Modrinth",
        project_id=str(proj.get("id") or slug),
        slug=slug,
        title=str(proj.get("title") or slug),
        zh_name=alias.zh_name if alias else "",
        description=str(proj.get("description") or "").strip(),
        icon_url=str(proj.get("icon_url") or "").strip(),
        downloads=int(proj.get("downloads") or 0),
        loaders=loaders,
        game_versions=versions,
        categories=cats,
        project_url=f"https://modrinth.com/mod/{slug}" if slug else "",
    )


def _detail_from_modrinth_project(
    proj: dict[str, Any],
    *,
    alias: ModAlias | None,
    zh_desc: str,
) -> ModDetail:
    slug = str(proj.get("slug") or "")
    loaders = tuple(str(x).lower() for x in (proj.get("loaders") or ()) if str(x).lower() in _KNOWN_LOADERS)
    versions = tuple(str(v) for v in (proj.get("game_versions") or ()) if isinstance(v, str))
    cats = tuple(str(c) for c in (proj.get("categories") or ()) if isinstance(c, str))
    gallery = [g for g in (proj.get("gallery") or ()) if isinstance(g, dict)]

    featured_url = ""
    extra_urls: list[str] = []
    for item in gallery:
        raw_u = str(item.get("raw_url") or item.get("url") or "").strip()
        thumb_u = str(item.get("url") or item.get("raw_url") or "").strip()
        if item.get("featured") and not featured_url and raw_u:
            featured_url = raw_u
        elif thumb_u:
            extra_urls.append(thumb_u)
    if not featured_url and gallery:
        first = gallery[0]
        featured_url = str(first.get("raw_url") or first.get("url") or "").strip()
        extra_urls = [
            str(g.get("url") or g.get("raw_url") or "").strip()
            for g in gallery[1:]
            if str(g.get("url") or g.get("raw_url") or "").strip()
        ]

    lic = proj.get("license")
    lic_id = str(lic.get("id") or "") if isinstance(lic, dict) else ""
    return ModDetail(
        source="Modrinth",
        project_id=str(proj.get("id") or slug),
        slug=slug,
        title=str(proj.get("title") or slug),
        zh_name=alias.zh_name if alias else "",
        description=str(proj.get("description") or "").strip(),
        zh_description=normalize_pangu(zh_desc) if zh_desc else "",
        body_raw=str(proj.get("body") or ""),
        icon_url=str(proj.get("icon_url") or "").strip(),
        featured_image_url=featured_url,
        gallery_urls=tuple(extra_urls[:2]),
        gallery_total=len(gallery),
        downloads=int(proj.get("downloads") or 0),
        followers=int(proj["followers"]) if proj.get("followers") is not None else None,
        updated_date=str(proj.get("updated") or "")[:10],
        loaders=loaders,
        game_versions=versions,
        categories=cats,
        client_side=str(proj.get("client_side") or "unknown"),
        server_side=str(proj.get("server_side") or "unknown"),
        license_id=lic_id,
        project_url=f"https://modrinth.com/mod/{slug}" if slug else "",
    )


def _extract_cf_loaders_and_versions(mod: dict[str, Any]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    loaders: list[str] = []
    versions: list[str] = []
    for entry in mod.get("latestFilesIndexes") or ():
        if not isinstance(entry, dict):
            continue
        gv = str(entry.get("gameVersion") or "").strip()
        if gv and gv not in versions:
            versions.append(gv)
        ml = entry.get("modLoader")
        if isinstance(ml, int) and ml in _CF_LOADERS:
            name = _CF_LOADERS[ml]
            if name not in loaders:
                loaders.append(name)
    # 升序排列版本号以便区间计算
    def _ver_key(v: str) -> tuple[int, ...]:
        parts = [int(x) for x in v.split(".") if x.isdigit()]
        return tuple(parts) if parts else (0,)

    versions.sort(key=_ver_key)
    return tuple(loaders), tuple(versions)


def _detail_from_curseforge_mod(
    mod: dict[str, Any],
    *,
    alias: ModAlias | None,
    zh_desc: str,
) -> ModDetail:
    mod_id = int(mod.get("id") or 0)
    slug = str(mod.get("slug") or mod_id)
    loaders, versions = _extract_cf_loaders_and_versions(mod)
    cats = tuple(
        str(c.get("slug") or c.get("name") or "").lower()
        for c in (mod.get("categories") or ())
        if isinstance(c, dict) and (c.get("slug") or c.get("name"))
    )
    logo = mod.get("logo")
    icon_url = str(logo.get("thumbnailUrl") or logo.get("url") or "").strip() if isinstance(logo, dict) else ""
    screenshots = [s for s in (mod.get("screenshots") or ()) if isinstance(s, dict)]
    featured_url = str(screenshots[0].get("url") or screenshots[0].get("thumbnailUrl") or "").strip() if screenshots else ""
    extra_urls = tuple(
        str(s.get("thumbnailUrl") or s.get("url") or "").strip()
        for s in screenshots[1:3]
        if str(s.get("thumbnailUrl") or s.get("url") or "").strip()
    )
    links = mod.get("links") if isinstance(mod.get("links"), dict) else {}
    project_url = str(links.get("websiteUrl") or f"https://www.curseforge.com/minecraft/mc-mods/{slug}")
    return ModDetail(
        source="CurseForge",
        project_id=str(mod_id),
        slug=slug,
        title=str(mod.get("name") or slug),
        zh_name=alias.zh_name if alias else "",
        description=str(mod.get("summary") or "").strip(),
        zh_description=normalize_pangu(zh_desc) if zh_desc else "",
        body_raw="",
        icon_url=icon_url,
        featured_image_url=featured_url,
        gallery_urls=extra_urls,
        gallery_total=len(screenshots),
        downloads=int(mod.get("downloadCount") or 0),
        followers=None,
        updated_date=str(mod.get("dateModified") or "")[:10],
        loaders=loaders,
        game_versions=versions,
        categories=cats,
        client_side="unknown",
        server_side="unknown",
        license_id="",
        project_url=project_url,
    )


def _summary_from_detail(detail: ModDetail) -> ModSummary:
    return ModSummary(
        source=detail.source,
        project_id=detail.project_id,
        slug=detail.slug,
        title=detail.title,
        zh_name=detail.zh_name,
        description=detail.description,
        zh_description=detail.zh_description,
        icon_url=detail.icon_url,
        downloads=detail.downloads,
        loaders=detail.loaders,
        game_versions=detail.game_versions,
        categories=detail.categories,
        project_url=detail.project_url,
    )


async def fetch_modrinth_search(query: str, limit: int, settings: McModQuerySettings) -> list[dict[str, Any]]:
    try:
        data = await fetch_json(
            f"{MODRINTH_API}/search",
            namespace="mcmod-modrinth",
            params={
                "query": query,
                "limit": max(1, min(20, limit)),
                "facets": '[["project_type:mod"]]',
            },
            headers=_modrinth_headers(settings),
            timeout_seconds=10.0,
            ttl_seconds=_SEARCH_TTL,
        )
    except httpx.TimeoutException as exc:
        raise ModQueryError("Modrinth 搜索请求超时", timeout=True) from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise ModQueryError("Modrinth 搜索请求失败", timeout=False) from exc
    hits = data.get("hits") if isinstance(data, dict) else None
    return [h for h in hits if isinstance(h, dict)] if isinstance(hits, list) else []


async def fetch_modrinth_project(id_or_slug: str, settings: McModQuerySettings) -> dict[str, Any] | None:
    try:
        data = await fetch_json(
            f"{MODRINTH_API}/project/{id_or_slug}",
            namespace="mcmod-modrinth",
            headers=_modrinth_headers(settings),
            timeout_seconds=10.0,
            ttl_seconds=_PROJECT_TTL,
        )
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            return None
        raise ModQueryError("Modrinth 详情请求失败", timeout=False) from exc
    except httpx.TimeoutException as exc:
        raise ModQueryError("Modrinth 详情请求超时", timeout=True) from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise ModQueryError("Modrinth 详情请求失败", timeout=False) from exc
    return data if isinstance(data, dict) else None


async def fetch_modrinth_projects_batch(ids: list[str], settings: McModQuerySettings) -> list[dict[str, Any]]:
    if not ids:
        return []
    try:
        data = await fetch_json(
            f"{MODRINTH_API}/projects",
            namespace="mcmod-modrinth",
            params={"ids": json.dumps(ids)},
            headers=_modrinth_headers(settings),
            timeout_seconds=10.0,
            ttl_seconds=_PROJECT_TTL,
        )
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning(f"[mcmod] Modrinth 批量详情失败：{exc}")
        return []
    return [p for p in data if isinstance(p, dict)] if isinstance(data, list) else []


async def fetch_mcim_curseforge_mod(mod_id: int, settings: McModQuerySettings) -> dict[str, Any] | None:
    if not settings.mcim_enabled:
        return None
    try:
        data = await fetch_json(
            f"{MCIM_API}/curseforge/v1/mods/{mod_id}",
            namespace="mcmod-mcim",
            headers=_mcim_headers(settings),
            timeout_seconds=8.0,
            ttl_seconds=_PROJECT_TTL,
        )
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 404:
            return None
        logger.warning(f"[mcmod] MCIM CurseForge 详情获取失败 ({mod_id})：{exc}")
        return None
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning(f"[mcmod] MCIM CurseForge 详情获取失败 ({mod_id})：{exc}")
        return None
    if isinstance(data, dict):
        inner = data.get("data") if "data" in data else data
        return inner if isinstance(inner, dict) else None
    return None


async def fetch_mcim_translations_modrinth(project_ids: list[str], settings: McModQuerySettings) -> dict[str, str]:
    """批量获取 Modrinth 模组的 MCIM 中文一句话摘要；失败时安静返回已有缓存。"""
    if not settings.mcim_enabled or not project_ids:
        return {}
    now = time.monotonic()
    result: dict[str, str] = {}
    missing: list[str] = []
    for pid in dict.fromkeys(project_ids):
        cached = _mcim_trans_cache.get(("Modrinth", pid))
        if cached and cached[0] > now:
            if cached[1]:
                result[pid] = cached[1]
        else:
            missing.append(pid)

    if not missing:
        return result

    try:
        async with httpx.AsyncClient(timeout=4.5, verify=await ashared_ssl_context()) as client:
            resp = await client.post(
                f"{MCIM_API}/translate/modrinth",
                headers=_mcim_headers(settings),
                json={"project_ids": missing},
            )
            if resp.status_code == 200:
                payload = resp.json()
                rows = payload if isinstance(payload, list) else [payload] if isinstance(payload, dict) else []
                seen: set[str] = set()
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    pid = str(row.get("project_id") or "")
                    tr = str(row.get("translated") or "").strip()
                    if pid:
                        seen.add(pid)
                        _mcim_trans_cache[("Modrinth", pid)] = (now + _MCIM_TRANS_TTL, tr)
                        if tr:
                            result[pid] = tr
                for pid in missing:
                    if pid not in seen:
                        _mcim_trans_cache[("Modrinth", pid)] = (now + 1800.0, "")
    except ExitState:
        raise
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.debug(f"[mcmod] MCIM Modrinth 中文摘要批量请求失败（已降级）：{exc}")

    return result


async def fetch_mcim_translation_curseforge(mod_id: int, settings: McModQuerySettings) -> str:
    if not settings.mcim_enabled:
        return ""
    now = time.monotonic()
    key = ("CurseForge", str(mod_id))
    cached = _mcim_trans_cache.get(key)
    if cached and cached[0] > now:
        return cached[1]
    try:
        data = await fetch_json(
            f"{MCIM_API}/translate/curseforge/{mod_id}",
            namespace="mcmod-mcim",
            headers=_mcim_headers(settings),
            timeout_seconds=4.5,
            ttl_seconds=_MCIM_TRANS_TTL,
        )
        tr = str(data.get("translated") or "").strip() if isinstance(data, dict) else ""
        _mcim_trans_cache[key] = (now + _MCIM_TRANS_TTL, tr)
        return tr
    except ExitState:
        raise
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.debug(f"[mcmod] MCIM CurseForge 中文摘要请求失败（已降级）：{exc}")
        return ""


async def _enrich_detail_intro(
    detail: ModDetail,
    alias: ModAlias | None,
    settings: McModQuerySettings,
) -> ModDetail:
    # 1. 本地中文别名表已配精简中文介绍时优先使用（零费用、术语最准）
    if alias and alias.zh_intro:
        intro = ModIntro(lead=alias.zh_intro, bullets=(), source_label="本地模组简述", translated=True)
        return replace(detail, intro=intro)

    # 2. 否则清洗 Modrinth 正文并按配置尝试机翻
    cleaned = clean_mod_body(detail.body_raw, mod_title=detail.title)
    if not cleaned.lead and not cleaned.bullets:
        return detail

    translated = await translate_intro(
        cleaned,
        source=detail.source,
        project_id=detail.project_id,
        mod_title=detail.title,
        settings=settings,
    )
    return replace(detail, intro=translated)


async def _resolve_alias_detail(alias: ModAlias, settings: McModQuerySettings) -> ModDetail | None:
    if alias.modrinth_slug:
        proj = await fetch_modrinth_project(alias.modrinth_slug, settings)
        if proj:
            pid = str(proj.get("id") or alias.modrinth_slug)
            trans_map = await fetch_mcim_translations_modrinth([pid], settings)
            detail = _detail_from_modrinth_project(proj, alias=alias, zh_desc=trans_map.get(pid, ""))
            return await _enrich_detail_intro(detail, alias, settings)
    if alias.curseforge_id is not None and settings.mcim_enabled:
        cf_mod = await fetch_mcim_curseforge_mod(alias.curseforge_id, settings)
        if cf_mod:
            zh_desc = await fetch_mcim_translation_curseforge(alias.curseforge_id, settings)
            detail = _detail_from_curseforge_mod(cf_mod, alias=alias, zh_desc=zh_desc)
            return await _enrich_detail_intro(detail, alias, settings)
    return None


async def query_mods(
    raw_query: str,
    *,
    explicit_count: int | None = None,
    settings: McModQuerySettings | None = None,
) -> ModQueryResult:
    """执行一次完整的模组查询：自动决定返回详情卡还是搜索列表卡。"""
    cfg = settings or mcmod_settings()
    query = raw_query.strip()
    if not query:
        return ModQueryResult(query="")

    limit = max(1, min(10, explicit_count)) if explicit_count is not None else 3
    index = await asyncio.to_thread(load_alias_index, tuple(cfg.alias_files))
    exact_alias = index.exact_match(query)

    # 路径 1：精确命中别名且未要求多条列表（未填数量或数量 == 1）-> 直接出详情卡
    if exact_alias is not None and (explicit_count is None or limit == 1):
        detail = await _resolve_alias_detail(exact_alias, cfg)
        if detail is not None:
            return ModQueryResult(
                query=query,
                resolved_query=exact_alias.en_name or exact_alias.modrinth_slug,
                detail=detail,
                used_mcim_translation=bool(detail.zh_description),
            )

    # 路径 2：纯 ASCII 精确 slug 且未要求多条列表 -> 直接查 Modrinth 详情卡
    slug_candidate = query.lower().replace(" ", "-")
    if exact_alias is None and (explicit_count is None or limit == 1) and _SLUG_RE.match(slug_candidate):
        proj = await fetch_modrinth_project(slug_candidate, cfg)
        if proj and proj.get("project_type") == "mod":
            pid = str(proj.get("id") or slug_candidate)
            trans_map = await fetch_mcim_translations_modrinth([pid], cfg)
            alias = index.by_slug(str(proj.get("slug") or ""))
            detail = _detail_from_modrinth_project(proj, alias=alias, zh_desc=trans_map.get(pid, ""))
            detail = await _enrich_detail_intro(detail, alias, cfg)
            return ModQueryResult(
                query=query,
                resolved_query=detail.title,
                detail=detail,
                used_mcim_translation=bool(detail.zh_description),
            )

    # 路径 3：多条列表检索（含中文模糊别名优先 + Modrinth 补全）
    items: list[ModSummary] = []
    seen_keys: set[tuple[str, str]] = set()
    search_term = query

    alias_matches = index.search(query, limit=limit)
    if exact_alias is not None:
        search_term = exact_alias.en_name or exact_alias.modrinth_slug or query
    elif alias_matches and has_cjk(query):
        top = alias_matches[0].alias
        search_term = top.en_name or top.modrinth_slug or query

    # 先批量拉取本地命中别名的 Modrinth / CurseForge 条目，确保本体排在最前
    alias_mr_slugs = [m.alias.modrinth_slug for m in alias_matches if m.alias.modrinth_slug][:limit]
    if alias_mr_slugs:
        projs = await fetch_modrinth_projects_batch(alias_mr_slugs, cfg)
        by_slug = {str(p.get("slug") or "").lower(): p for p in projs}
        for slug in alias_mr_slugs:
            proj = by_slug.get(slug.lower())
            if proj:
                summary = _summary_from_modrinth_project(proj, index)
                key = (summary.source, summary.project_id)
                if key not in seen_keys:
                    seen_keys.add(key)
                    items.append(summary)

    # 补充纯 CurseForge 独占别名（如暮色森林、匠魂、夸克）
    for match in alias_matches:
        if len(items) >= limit:
            break
        al = match.alias
        if not al.modrinth_slug and al.curseforge_id is not None and cfg.mcim_enabled:
            cf_mod = await fetch_mcim_curseforge_mod(al.curseforge_id, cfg)
            if cf_mod:
                zh_desc = await fetch_mcim_translation_curseforge(al.curseforge_id, cfg)
                det = _detail_from_curseforge_mod(cf_mod, alias=al, zh_desc=zh_desc)
                summary = _summary_from_detail(det)
                key = (summary.source, summary.project_id)
                if key not in seen_keys:
                    seen_keys.add(key)
                    items.append(summary)

    # 仍不足 limit 时用 Modrinth 搜索补足
    if len(items) < limit:
        hits = await fetch_modrinth_search(search_term, limit=max(limit + 3, 6), settings=cfg)
        for hit in hits:
            summary = _summary_from_modrinth_hit(hit, index)
            key = (summary.source, summary.project_id)
            if key not in seen_keys:
                seen_keys.add(key)
                items.append(summary)
                if len(items) >= limit:
                    break

    items = items[:limit]
    if not items:
        return ModQueryResult(query=query, resolved_query=search_term if search_term != query else "")

    # 仅 1 条结果（或用户明确指定数量为 1）-> 升级为详情卡
    if len(items) == 1:
        only = items[0]
        if only.source == "Modrinth":
            proj = await fetch_modrinth_project(only.project_id or only.slug, cfg)
            if proj:
                trans_map = await fetch_mcim_translations_modrinth([only.project_id], cfg)
                alias = index.by_slug(only.slug)
                detail = _detail_from_modrinth_project(proj, alias=alias, zh_desc=trans_map.get(only.project_id, ""))
                detail = await _enrich_detail_intro(detail, alias, cfg)
                return ModQueryResult(
                    query=query,
                    resolved_query=search_term if search_term != query else "",
                    detail=detail,
                    used_mcim_translation=bool(detail.zh_description),
                )
        elif only.source == "CurseForge" and only.project_id.isdigit():
            cf_mod = await fetch_mcim_curseforge_mod(int(only.project_id), cfg)
            if cf_mod:
                alias = index.by_curseforge_id(int(only.project_id))
                zh_desc = only.zh_description or await fetch_mcim_translation_curseforge(int(only.project_id), cfg)
                detail = _detail_from_curseforge_mod(cf_mod, alias=alias, zh_desc=zh_desc)
                detail = await _enrich_detail_intro(detail, alias, cfg)
                return ModQueryResult(
                    query=query,
                    resolved_query=search_term if search_term != query else "",
                    detail=detail,
                    used_mcim_translation=bool(detail.zh_description),
                )

    # 列表卡批量补全 MCIM 中文一句话摘要
    mr_ids = [it.project_id for it in items if it.source == "Modrinth" and not it.zh_description]
    trans_map = await fetch_mcim_translations_modrinth(mr_ids, cfg)
    enriched_items: list[ModSummary] = []
    used_mcim = False
    for it in items:
        zh = it.zh_description or trans_map.get(it.project_id, "")
        if zh:
            used_mcim = True
            enriched_items.append(replace(it, zh_description=normalize_pangu(zh)))
        else:
            enriched_items.append(it)

    return ModQueryResult(
        query=query,
        resolved_query=search_term if search_term != query else "",
        items=tuple(enriched_items),
        used_mcim_translation=used_mcim,
    )
