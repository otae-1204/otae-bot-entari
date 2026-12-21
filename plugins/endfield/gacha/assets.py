from __future__ import annotations

import asyncio
import json
import mimetypes
import re
import time
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Iterable

from PIL import Image
from loguru import logger

from otae_bot.infrastructure.http.asset_policy import asset_render_budget
from otae_bot.infrastructure.http.client import fetch_many_resilient

from ..account.store import GachaRecord
from ..cold_start import GACHA_IMAGE_NAMESPACE, shared_image_namespaces
from ..providers.assets import item_icon_urls, operator_icon_urls, operator_portrait_urls, sprite_png, unique_urls
from ..catalog.service import EndfieldService
from .pools import kind_for_record, resolve_pool_kind, series_key as build_series_key


GACHA_CACHE_DIR = Path("data") / "endfield" / "image_cache"
CATALOG_CACHE_PATH = GACHA_CACHE_DIR / "catalog.json"
CATALOG_TTL_SECONDS = 24 * 60 * 60
IMAGE_NAMESPACE = GACHA_IMAGE_NAMESPACE
POOL_ARTICLE_PREFIX = "卡池/"
KEEPSAKE_ARTICLE_PREFIX = "物品/干员信物/"
IMAGE_FETCH_MAX_BYTES = 24 * 1024 * 1024
# 角色池横幅从 characterportrait（2048² 全身立绘，人物位置各不相同）裁半身。单 UP 池的官方页签
# （gachapool_type_*，152×100）就是从这张立绘裁出的头像：在缩小的立绘里匹配到它就知道头在哪，
# 以头为中心裁。匹配不上时按现有限定干员的中位位置裁。头像图标是另画的大头，不能拿来裁。
BANNER_ASPECT = 86 / 80                 # v3 .pool-head 横幅框（最小高度时）
BANNER_TAB_WIDTHS = 2.8                 # 裁切宽 = 页签宽 × 2.8：头到胸
BANNER_WIDTH_RANGE = (0.25, 0.6)        # 裁切宽占立绘宽的上下限，误匹配也不会裁成大头
BANNER_FACE_POSITION = (0.48, 0.32)     # 头部中心在裁切框里的位置
BANNER_DEFAULT_FOCUS = (0.49, 0.34, 0.12)   # (中心 x, 中心 y, 页签宽)，按立绘宽度归一化
BANNER_MATCH_WIDTH = 512                # 匹配时立绘缩到的宽度
BANNER_MATCH_MIN_SCORE = 0.6            # 实测 11 名限定干员 0.91–0.98


@dataclass(frozen=True, slots=True)
class GachaItemMetadata:
    item_id: str
    name: str
    rarity: int
    item_type: str
    weapon_type: str = ""
    icon_url: str = ""
    icon_path: str = ""


@dataclass(frozen=True, slots=True)
class GachaPoolRule:
    pool_id: str
    up_item_ids: tuple[str, ...] = ()
    hard_guarantee: int = 0
    pool_name: str = ""
    pool_kind: str = ""
    type_code: int = -1           # AKE 池表 type；-1 = 未知（FZ-only 或 AKE 不可用）
    table: str = ""               # "char" | "weapon"（与 pool_kind 同义，保留两者以兼容旧调用）
    sort_id: int = 0
    pool_version: int = 0         # AKE gachaPoolVersion
    client_top_time_id: str = ""  # 武器表；"" 且 sort_id == 0 ⇒ 常驻申领
    kind_key: str = ""            # prepare_pool_rules 内识别后缓存
    series_key: str = ""
    tab_image: str = ""           # 角色池表 tabImage（sprites/gachapool 下的卡池页签）


@dataclass(frozen=True, slots=True)
class GachaPoolBanner:
    item_id: str
    name: str
    item_type: str
    image_path: str = ""


class EndfieldGachaAssetCache:
    def __init__(
        self,
        service: EndfieldService,
        *,
        cache_dir: str | Path = GACHA_CACHE_DIR,
        catalog_ttl_seconds: int = CATALOG_TTL_SECONDS,
    ):
        self.service = service
        self.cache_dir = Path(cache_dir)
        self.catalog_path = self.cache_dir / "catalog.json"
        self.catalog_ttl_seconds = int(catalog_ttl_seconds)
        self._catalog_lock = asyncio.Lock()
        self._generation = 0
        self._invalidated_at = 0.0
        self._catalog_memory: tuple[int, dict[str, GachaItemMetadata]] | None = None
        self._catalog_source = "AKEData (fallback permitted)"
        self._catalog_revision = ""
        self._catalog_schema = 0

    def clear_caches(self) -> int:
        """Invalidate disposable catalogs/images without touching account records."""
        self._generation += 1
        self._invalidated_at = time.time()
        self._catalog_memory = None
        self._catalog_lock = asyncio.Lock()
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            marker = self.cache_dir / "invalidated-at"
            marker.write_text(str(self._invalidated_at), encoding="ascii")
        except OSError:
            pass  # Read-only/full cache disks must not prevent memory clearing.
        return 1

    def _fresh_file(self, path: Path) -> bool:
        try:
            modified = path.stat().st_mtime
            marker = self.cache_dir / "invalidated-at"
            invalidated = float(marker.read_text(encoding="ascii")) if marker.exists() else 0
            invalidated = max(invalidated, self._invalidated_at)
            return modified > invalidated and time.time() - modified < self.catalog_ttl_seconds
        except (OSError, ValueError):
            return False

    async def prepare(
        self,
        records: Iterable[GachaRecord],
        *,
        download_all: bool = False,
    ) -> dict[str, GachaItemMetadata]:
        record_list = list(records)
        requested_ids = {record.item_id for record in record_list if record.item_id}
        catalog = await self._load_catalog(required_ids=requested_ids)
        catalog = _merge_records_into_catalog(catalog, record_list)
        selected = {item_id: catalog[item_id] for item_id in requested_ids if item_id in catalog}
        image_items = [
            item
            for item in selected.values()
            if download_all or item.rarity >= 6
        ]
        cached_paths = await self._cache_images(image_items)
        return {
            item_id: replace(item, icon_path=cached_paths.get(item_id, self._existing_icon_path(item_id)))
            for item_id, item in selected.items()
        }

    async def prepare_names(self, names: Iterable[str]) -> dict[str, GachaItemMetadata]:
        requested = {_normalized_name(name) for name in names if str(name or "").strip()}
        if not requested:
            return {}
        catalog = await self._load_catalog()
        selected = {
            _normalized_name(item.name): item
            for item in catalog.values()
            if _normalized_name(item.name) in requested
        }
        if requested - set(selected):
            catalog = await self._load_catalog(force=True)
            selected = {
                _normalized_name(item.name): item
                for item in catalog.values()
                if _normalized_name(item.name) in requested
            }
        cached_paths = await self._cache_images(
            [item for item in selected.values() if item.rarity >= 6]
        )
        return {
            name: replace(item, icon_path=cached_paths.get(item.item_id, self._existing_icon_path(item.item_id)))
            for name, item in selected.items()
        }

    async def prepare_keepsakes(
        self,
        pool_rules: dict[str, GachaPoolRule],
    ) -> dict[str, GachaItemMetadata]:
        catalog = await self._load_catalog(required_ids=(
            item_id
            for rule in pool_rules.values()
            for item_id in rule.up_item_ids
        ))
        operator_ids = tuple(dict.fromkeys(
            item_id
            for rule in pool_rules.values()
            for item_id in rule.up_item_ids
            if item_id.startswith("chr_")
            or (item_id in catalog and catalog[item_id].item_type == "角色")
        ))
        result: dict[str, GachaItemMetadata] = {}
        requests: list[tuple[str, str, GachaItemMetadata]] = []
        try:
            ake_items = await self.service.get_ake_items(f"item_charpotentialup_{key}" for key in operator_ids)
        except Exception as exc:
            logger.warning("[endfield] AKE keepsake metadata unavailable; FZ fallback ({})", type(exc).__name__)
            ake_items = {}
        for operator_id in operator_ids:
            operator = catalog.get(operator_id)
            keepsake_id = f"item_charpotentialup_{operator_id}"
            fallback = GachaItemMetadata(
                keepsake_id,
                f"{operator.name}的信物" if operator else "干员信物",
                6,
                "信物",
                icon_path=self._existing_icon_path(keepsake_id),
            )
            result[operator_id] = fallback
            native = ake_items.get(keepsake_id)
            if native and native.get("name") and native.get("iconId"):
                result[operator_id] = replace(fallback, name=native["name"], rarity=int(native.get("rarity") or 6),
                    icon_url=(item_icon_urls(native["iconId"]) or ("",))[0])
            elif not fallback.icon_path and operator:
                requests.append((operator_id, f"{KEEPSAKE_ARTICLE_PREFIX}{fallback.name}", fallback))
        payloads = await asyncio.gather(
            *(self.service.client.fz_article_by_title(title) for _, title, _ in requests),
            return_exceptions=True,
        )
        for (operator_id, _title, fallback), payload in zip(requests, payloads):
            if isinstance(payload, dict):
                result[operator_id] = extract_keepsake_metadata(payload, fallback)
        cached_paths = await self._cache_images([
            item for item in result.values() if not item.icon_path
        ])
        prepared = {
            operator_id: replace(
                item,
                icon_path=cached_paths.get(item.item_id, item.icon_path or self._existing_icon_path(item.item_id)),
            )
            for operator_id, item in result.items()
        }
        return {
            operator_id: replace(
                item,
                icon_path=self._normalize_keepsake_icon(item.item_id, item.icon_path),
            )
            if item.icon_path else item
            for operator_id, item in prepared.items()
        }

    async def prepare_pool_banners(
        self,
        pool_rules: dict[str, GachaPoolRule],
    ) -> dict[str, tuple[GachaPoolBanner, ...]]:
        requested_ids = tuple(dict.fromkeys(
            item_id
            for rule in pool_rules.values()
            for item_id in rule.up_item_ids
            if item_id
        ))
        catalog = await self._load_catalog(required_ids=requested_ids)
        # 联合池的页签是多人拼图，只取单 UP 池的页签来定位头部。
        tab_ids: dict[str, str] = {}
        for rule in pool_rules.values():
            if rule.tab_image and len(rule.up_item_ids) == 1:
                tab_ids.setdefault(rule.up_item_ids[0], f"pooltab_{rule.tab_image}")
        cache_items: list[GachaItemMetadata] = []
        banner_candidates: dict[str, tuple[str, ...]] = {}
        resolved_items: dict[str, GachaItemMetadata] = {}
        portrait_ids: dict[str, str] = {}
        character_paths: dict[str, str] = {}
        for item_id in requested_ids:
            item = catalog.get(item_id) or GachaItemMetadata(
                item_id,
                item_id,
                6,
                "角色" if item_id.startswith("chr_") else "武器",
            )
            resolved_items[item_id] = item
            if item.item_type == "角色" or item_id.startswith("chr_"):
                # 半身图还新鲜就直接用，不必再取十几 MB 的立绘。
                if existing := self._existing_character_banner(item_id):
                    character_paths[item_id] = existing
                    continue
                cache_id = portrait_ids[item_id] = f"banner_{item_id}"
                cache_items.append(replace(item, item_id=cache_id, item_type="角色"))
                banner_candidates[cache_id] = operator_portrait_urls(item_id)
                tab_id = tab_ids.get(item_id)
                if tab_id and tab_id not in banner_candidates:
                    tab = tab_id.removeprefix("pooltab_")
                    cache_items.append(GachaItemMetadata(tab_id, tab, 0, "卡池"))
                    banner_candidates[tab_id] = unique_urls(sprite_png("gachapool", tab))
            else:
                cache_items.append(item)
                banner_candidates[item_id] = item_icon_urls(item_id, item.icon_url)
        cached_paths = await self._cache_images(cache_items, candidates=banner_candidates)
        # 立绘取不到就不放横幅，不拿头像图标顶替。
        crops = {
            item_id: (cached_paths[cache_id], cached_paths.get(tab_ids.get(item_id, ""), ""))
            for item_id, cache_id in portrait_ids.items()
            if cached_paths.get(cache_id)
        }
        cropped = await asyncio.gather(*(
            asyncio.to_thread(self._crop_character_banner, item_id, source, tab)
            for item_id, (source, tab) in crops.items()
        ))
        character_paths.update(zip(crops, cropped))
        banners_by_item: dict[str, GachaPoolBanner] = {}
        for item_id in requested_ids:
            item = resolved_items[item_id]
            if item.item_type == "角色" or item_id.startswith("chr_"):
                image_path = character_paths.get(item_id, "")
            else:
                image_path = cached_paths.get(item_id) or self._existing_icon_path(item_id)
            banners_by_item[item_id] = GachaPoolBanner(
                item_id,
                item.name,
                item.item_type,
                image_path,
            )
        return {
            pool_id: tuple(
                banners_by_item[item_id]
                for item_id in rule.up_item_ids
                if item_id in banners_by_item
            )
            for pool_id, rule in pool_rules.items()
        }

    async def prepare_pool_rules(self, records: Iterable[GachaRecord]) -> dict[str, GachaPoolRule]:
        records = list(records)
        try:
            native = await self.service.get_ake_pool_metadata()
        except Exception as exc:
            logger.warning("[endfield] AKE pool metadata unavailable; FZ fallback ({})", type(exc).__name__)
            native = {}
        # Client pool tables do not contain server-side hard-guarantee counts.
        # Keep that explicitly scoped fallback; never infer counts from names.
        rules = await self._prepare_pool_rules_fz(records)
        for key, row in native.items():
            previous = rules.get(key)
            table = str(row.get("pool_kind") or "").strip().casefold()
            rules[key] = GachaPoolRule(
                key, tuple(row.get("up_item_ids") or ()),
                previous.hard_guarantee if previous else 0,
                str(row.get("pool_name") or ""), table,
                type_code=_safe_int(row.get("type_code"), -1),
                table=table,
                sort_id=_safe_int(row.get("sort_id"), 0),
                pool_version=_safe_int(row.get("pool_version"), 0),
                client_top_time_id=str(row.get("client_top_time_id") or ""),
                tab_image=str(row.get("tab_image") or ""),
            )
        if native:
            logger.info("[endfield] gacha pool metadata source=AKEData guarantee source=FZ-or-unknown")
        return {key: classify_pool_rule(rule) for key, rule in rules.items()}

    async def _prepare_pool_rules_fz(self, records: Iterable[GachaRecord]) -> dict[str, GachaPoolRule]:
        # 每种池类型（特许 / 重构 / 限时 / 点绘……）各取最近一条记录去查 FZ「卡池/*」文章拿 hardGuarantee。
        current_by_kind: dict[str, GachaRecord] = {}
        for item in records:
            kind = kind_for_record(item, None)
            if kind.key == "standard":
                continue
            current = current_by_kind.get(kind.key)
            if current is None or (item.gacha_ts, item.seq_id) > (current.gacha_ts, current.seq_id):
                current_by_kind[kind.key] = item
        fallback_titles = tuple(
            f"{POOL_ARTICLE_PREFIX}{item.pool_name}"
            for item in current_by_kind.values()
            if item.pool_name
        )
        try:
            summaries = await self.service.client.fz_article_summaries(POOL_ARTICLE_PREFIX)
        except Exception:
            summaries = {}
        directory_titles = tuple(
            str(item.get("title") or "").strip()
            for item in summaries.get("articles") or []
            if isinstance(item, dict)
            and str(item.get("title") or "").strip().startswith(POOL_ARTICLE_PREFIX)
        )
        titles = tuple(dict.fromkeys((*directory_titles, *fallback_titles)))
        if not titles:
            return {}
        payloads = await asyncio.gather(
            *(self.service.client.fz_article_by_title(title) for title in titles),
            return_exceptions=True,
        )
        rules: dict[str, GachaPoolRule] = {}
        for payload in payloads:
            if isinstance(payload, dict):
                rules.update(extract_gacha_pool_rules(payload))
        return rules

    async def _load_catalog(
        self,
        *,
        required_ids: Iterable[str] = (),
        force: bool = False,
    ) -> dict[str, GachaItemMetadata]:
        wanted = {item_id for item_id in required_ids if item_id}
        latest_revision = ""
        if hasattr(self.service, "get_public_data_revision"):
            try:
                latest_revision = await self.service.get_public_data_revision()
            except Exception:
                pass  # AKE outage must not invalidate a usable local catalog.
        generation = self._generation
        async with self._catalog_lock:
            cached = self._read_catalog()
            missing = [item_id for item_id in wanted if item_id not in cached]
            current_version = not latest_revision or latest_revision == self._catalog_revision
            if cached and self._catalog_is_fresh() and current_version and not missing and not force:
                return cached
            try:
                if hasattr(self.service, "get_gacha_catalog_views"):
                    operators, weapons = await self.service.get_gacha_catalog_views()
                else:
                    operators, weapons = await asyncio.gather(
                        self.service.get_operator_catalog_view(), self.service.get_weapon_catalog_view())
                self._catalog_source = " + ".join(dict.fromkeys(getattr(view, "source_name", "") or "legacy" for view in (operators, weapons)))
                items: dict[str, GachaItemMetadata] = {}
                for element in operators.elements:
                    for profession in element.professions:
                        for item in profession.items:
                            if item.operator_id:
                                items[item.operator_id] = GachaItemMetadata(
                                    item_id=item.operator_id,
                                    name=item.name,
                                    rarity=int(item.rarity),
                                    item_type="角色",
                                    icon_url=item.icon_url,
                                )
                for group in weapons.groups:
                    for item in group.items:
                        if item.weapon_id:
                            items[item.weapon_id] = GachaItemMetadata(
                                item_id=item.weapon_id,
                                name=item.name,
                                rarity=int(item.rarity),
                                item_type="武器",
                                weapon_type=item.weapon_type,
                                icon_url=item.icon_url,
                            )
                if items and generation == self._generation:
                    self._catalog_revision = latest_revision
                    self._catalog_schema = 2
                    self._write_catalog(items)
                    return items
            except Exception:
                if cached:
                    return cached
            return cached

    def _catalog_is_fresh(self) -> bool:
        return self._catalog_schema == 2 and self._fresh_file(self.catalog_path)

    def _read_catalog(self) -> dict[str, GachaItemMetadata]:
        try:
            revision = self.catalog_path.stat().st_mtime_ns
            if self._catalog_memory is not None and self._catalog_memory[0] == revision:
                return dict(self._catalog_memory[1])
            raw = json.loads(self.catalog_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return {}
        items = raw.get("items") if isinstance(raw, dict) else None
        if not isinstance(items, list):
            return {}
        self._catalog_schema = 2 if raw.get("schema") == 2 else 0
        self._catalog_revision = str(raw.get("revision") or "")
        self._catalog_source = str(raw.get("source") or "legacy")
        result: dict[str, GachaItemMetadata] = {}
        for item in items:
            if not isinstance(item, dict) or not item.get("item_id"):
                continue
            try:
                metadata = GachaItemMetadata(
                    item_id=str(item["item_id"]),
                    name=str(item.get("name") or ""),
                    rarity=int(item.get("rarity") or 0),
                    item_type=str(item.get("item_type") or ""),
                    weapon_type=str(item.get("weapon_type") or ""),
                    icon_url=str(item.get("icon_url") or ""),
                )
            except (TypeError, ValueError):
                continue
            result[metadata.item_id] = metadata
        self._catalog_memory = revision, result
        return dict(result)

    def _write_catalog(self, items: dict[str, GachaItemMetadata]) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema": 2,
            "revision": self._catalog_revision,
            "updated_at": int(time.time()),
            "source": self._catalog_source,
            "items": [asdict(items[key]) for key in sorted(items)],
        }
        temporary = self.catalog_path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        temporary.replace(self.catalog_path)

    async def _cache_images(
        self,
        items: list[GachaItemMetadata],
        *,
        candidates: dict[str, tuple[str, ...]] | None = None,
    ) -> dict[str, str]:
        generation = self._generation
        result = {
            item.item_id: path
            for item in items
            if (path := self._existing_icon_path(item.item_id))
        }
        missing = [item for item in items if item.item_id not in result]
        if not missing:
            return result
        # 首选与备用两批共用一个素材预算，到点按已取到的出图。
        with asset_render_budget():
            return await self._download_images(missing, result, generation, candidates)

    async def _download_images(
        self,
        missing: list[GachaItemMetadata],
        result: dict[str, str],
        generation: int,
        candidates: dict[str, tuple[str, ...]] | None,
    ) -> dict[str, str]:
        pending: dict[str, tuple[GachaItemMetadata, tuple[str, ...]]] = {}
        first_batch: list[str] = []
        for item in missing:
            urls = unique_urls(*(candidates[item.item_id] if candidates and item.item_id in candidates else _gacha_icon_urls(item)))
            if not urls:
                continue
            pending[item.item_id] = (item, urls)
            first_batch.append(urls[0])
        resources = await self._fetch_image_urls(first_batch)
        if generation != self._generation:
            return result
        retry_urls: list[str] = []
        retry_ids: list[str] = []
        for item_id, (item, urls) in pending.items():
            path = self._store_resource(item_id, resources.get(urls[0]), urls[0])
            if path:
                result[item_id] = path
                continue
            rest = urls[1:]
            if rest:
                retry_urls.extend(rest)
                pending[item_id] = (item, rest)
                retry_ids.append(item_id)
        if retry_urls:
            extra = await self._fetch_image_urls(retry_urls)
            if generation != self._generation:
                return result
            resources.update(extra)
            for item_id in retry_ids:
                _item, urls = pending[item_id]
                for url in urls:
                    path = self._store_resource(item_id, resources.get(url), url)
                    if path:
                        result[item_id] = path
                        break
        return result

    async def _fetch_image_urls(self, urls: Iterable[str]) -> dict[str, object]:
        # 超时、重试与按主机熔断取素材通道配置（OTAE_HTTP_ASSET_*）。
        fetched = await fetch_many_resilient(
            urls,
            namespace=IMAGE_NAMESPACE,
            max_bytes=IMAGE_FETCH_MAX_BYTES,
            log_prefix="[endfield-gacha]",
            disk_aliases=shared_image_namespaces(IMAGE_NAMESPACE),
        )
        if isinstance(fetched, tuple):
            resources, _failures = fetched
        else:
            resources = fetched
        return dict(resources)

    def _store_resource(self, item_id: str, resource, url: str) -> str:
        if resource is None:
            return ""
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        suffix = _image_suffix(getattr(resource, "content_type", ""), url)
        path = self.cache_dir / f"{_safe_item_id(item_id)}{suffix}"
        try:
            temporary = path.with_suffix(path.suffix + ".tmp")
            temporary.write_bytes(resource.content)
            temporary.replace(path)
        except OSError:
            return ""
        return str(path.resolve())

    def _existing_icon_path(self, item_id: str) -> str:
        stem = _safe_item_id(item_id)
        for suffix in (".png", ".webp", ".jpg", ".jpeg"):
            path = self.cache_dir / f"{stem}{suffix}"
            if path.is_file() and path.stat().st_size > 0 and self._fresh_file(path):
                return str(path.resolve())
        return ""

    def _normalize_keepsake_icon(self, item_id: str, source_path: str) -> str:
        source = Path(source_path)
        target = self.cache_dir / f"keepsake_v1_{_safe_item_id(item_id)}.png"
        try:
            if (target.is_file() and target.stat().st_size > 0 and self._fresh_file(target)
                    and target.stat().st_mtime_ns >= source.stat().st_mtime_ns):
                return str(target.resolve())
            image = Image.open(source).convert("RGBA")
            bounds = image.getchannel("A").getbbox()
            if bounds is None:
                return str(source.resolve())
            cropped = image.crop(bounds)
            padding = max(4, round(max(cropped.size) * 0.06))
            side = max(cropped.size) + padding * 2
            normalized = Image.new("RGBA", (side, side), (0, 0, 0, 0))
            normalized.alpha_composite(
                cropped,
                ((side - cropped.width) // 2, (side - cropped.height) // 2),
            )
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_suffix(".png.tmp")
            normalized.save(temporary, format="PNG", compress_level=3)
            temporary.replace(target)
            return str(target.resolve())
        except (OSError, ValueError):
            return str(source.resolve()) if source.is_file() else source_path

    def _character_banner_path(self, item_id: str) -> Path:
        # v1 可能是拿头像图标裁出的眼部特写，换版本号整批作废。
        return self.cache_dir / f"banner_bust_v2_{_safe_item_id(item_id)}.webp"

    def _existing_character_banner(self, item_id: str) -> str:
        path = self._character_banner_path(item_id)
        if path.is_file() and path.stat().st_size > 0 and self._fresh_file(path):
            return str(path.resolve())
        return ""

    def _crop_character_banner(self, item_id: str, source_path: str, tab_path: str = "") -> str:
        source = Path(source_path)
        target = self._character_banner_path(item_id)
        try:
            if (target.is_file() and target.stat().st_size > 0 and self._fresh_file(target)
                    and target.stat().st_mtime_ns >= source.stat().st_mtime_ns):
                return str(target.resolve())
            with Image.open(source) as opened:
                image = opened.convert("RGBA")
            focus = (_locate_pool_tab(image, tab_path) if tab_path else None) or BANNER_DEFAULT_FOCUS
            cropped = image.crop(_character_banner_box(image.size, focus))
            target.parent.mkdir(parents=True, exist_ok=True)
            temporary = target.with_suffix(".webp.tmp")
            cropped.save(temporary, format="WEBP", quality=90, method=4)
            temporary.replace(target)
            return str(target.resolve())
        except (OSError, ValueError):
            return str(source.resolve()) if source.is_file() else source_path


def _grey_backed_luma_image(image: Image.Image) -> Image.Image:
    """透明处垫中灰再转灰度：立绘是透明底，页签是满底，两边按同一底色比。"""
    rgba = image.convert("RGBA")
    backed = Image.new("RGBA", rgba.size, (200, 200, 200, 255))
    backed.alpha_composite(rgba)
    return backed.convert("L")


def _grey_backed_luma(image: Image.Image):
    import numpy as np

    return np.asarray(_grey_backed_luma_image(image))


def _fast_fft_len(n: int) -> int:
    best = 1 << max(0, n - 1).bit_length()
    p2 = 1
    while p2 < best:
        p3 = p2
        while p3 < best:
            p5 = p3
            while p5 < best:
                if n <= p5 < best:
                    best = p5
                p5 *= 5
            p3 *= 3
        p2 *= 2
    return max(1, best)


def _ncc_fft_map(np, height_h: int, width_w: int, hay_fft, sat, sat2, fh: int, fw: int, tmpl_f32):
    th, tw = tmpl_f32.shape
    t_zero = tmpl_f32 - tmpl_f32.mean()
    t_energy = float(np.sum(t_zero * t_zero, dtype=np.float64))
    if t_energy <= 1e-12:
        return None
    t_fft = np.fft.rfft2(t_zero, s=(fh, fw))
    corr = np.fft.irfft2(hay_fft * np.conj(t_fft), s=(fh, fw))
    oh, ow = height_h - th + 1, width_w - tw + 1
    num = corr[:oh, :ow]
    s1 = sat[th:, tw:] - sat[:-th, tw:] - sat[th:, :-tw] + sat[:-th, :-tw]
    s2 = sat2[th:, tw:] - sat2[:-th, tw:] - sat2[th:, :-tw] + sat2[:-th, :-tw]
    var = np.maximum(0.0, s2 - (s1 * s1) / (tw * th))
    denom = np.sqrt(var * t_energy)
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(denom > 1e-12, num / denom, -1.0)


def _integral_pair(np, arr_f32):
    h, w = arr_f32.shape
    sat = np.zeros((h + 1, w + 1), dtype=np.float64)
    sat2 = np.zeros((h + 1, w + 1), dtype=np.float64)
    a64 = arr_f32.astype(np.float64)
    np.cumsum(np.cumsum(a64, axis=0), axis=1, out=sat[1:, 1:])
    np.cumsum(np.cumsum(a64 * a64, axis=0), axis=1, out=sat2[1:, 1:])
    return sat, sat2


def _locate_pool_tab(portrait: Image.Image, tab_path: str) -> tuple[float, float, float] | None:
    """在缩小的立绘里粗到细多尺度匹配卡池页签；返回 (中心 x, 中心 y, 页签宽)，按立绘宽度归一化。"""
    import numpy as np

    try:
        with Image.open(tab_path) as opened:
            tab_img = _grey_backed_luma_image(opened)
        if float(np.asarray(tab_img).std()) < 4:  # 纯色图在哪儿都能“匹配”
            return None
        tw0, th0 = tab_img.size
        if tw0 <= 0 or th0 <= 0 or portrait.width <= 0 or portrait.height <= 0:
            return None
        scale = BANNER_MATCH_WIDTH / portrait.width
        hay_f_img = _grey_backed_luma_image(
            portrait.resize((BANNER_MATCH_WIDTH, max(1, round(portrait.height * scale))), Image.Resampling.BOX)
        )
        hay_f = np.asarray(hay_f_img, dtype=np.float32)
        hf, wf = hay_f.shape

        # Stage 1: coarse multi-scale search on 1/4-scale pyramid (or 1/2 if small).
        coarse_div = 4 if BANNER_MATCH_WIDTH >= 256 and hf >= 64 else 2
        coarse_w = max(32, BANNER_MATCH_WIDTH // coarse_div)
        coarse_h = max(8, round(hf * coarse_w / wf))
        hay_c = np.asarray(hay_f_img.resize((coarse_w, coarse_h), Image.Resampling.BOX), dtype=np.float32)
        hc, wc = hay_c.shape
        sat_c, sat2_c = _integral_pair(np, hay_c)
        fhc, fwc = _fast_fft_len(hc), _fast_fft_len(wc)
        hay_c_fft = np.fft.rfft2(hay_c, s=(fhc, fwc))

        candidates: list[tuple[float, int, int, int]] = []
        min_wc = max(4, coarse_w // 20)
        max_wc = max(min_wc + 1, coarse_w // 3 + 1)
        scale_ratio = wf / wc
        for w_c in range(min_wc, max_wc):
            h_c = round(w_c * th0 / tw0)
            if h_c < 4 or h_c > hc:
                continue
            tmpl = np.asarray(tab_img.resize((w_c, h_c), Image.Resampling.BOX), dtype=np.float32)
            scores = _ncc_fft_map(np, hc, wc, hay_c_fft, sat_c, sat2_c, fhc, fwc, tmpl)
            if scores is None:
                continue
            idx = int(np.argmax(scores))
            yc, xc = divmod(idx, wc - w_c + 1)
            sc = float(scores[yc, xc])
            if sc > BANNER_MATCH_MIN_SCORE - 0.25:
                candidates.append((sc, round(w_c * scale_ratio), round(xc * scale_ratio), round(yc * scale_ratio)))

        if not candidates:
            return None
        candidates.sort(reverse=True)
        top: list[tuple[float, int, int, int]] = []
        for cand in candidates:
            if all(
                abs(cand[1] - prev[1]) >= 8 or abs(cand[2] - prev[2]) >= 16 or abs(cand[3] - prev[3]) >= 16
                for prev in top
            ):
                top.append(cand)
                if len(top) >= 3:
                    break

        # Stage 2: exact fine refinement at BANNER_MATCH_WIDTH inside tight ROIs around top peaks.
        best_score, best = BANNER_MATCH_MIN_SCORE, None
        min_w, max_w = BANNER_MATCH_WIDTH // 20, BANNER_MATCH_WIDTH // 3
        for _, w0, x0, y0 in top:
            start_w = max(min_w, w0 - 6)
            if (start_w - min_w) % 2:
                start_w += 1
            for width in range(start_w, min(max_w, w0 + 7), 2):
                height = round(width * th0 / tw0)
                if height < 8 or height > hf:
                    continue
                pad = 16
                rx0 = max(0, x0 - pad)
                ry0 = max(0, y0 - pad)
                rx1 = min(wf, x0 + width + pad + 4)
                ry1 = min(hf, y0 + height + pad + 4)
                if rx1 - rx0 < width or ry1 - ry0 < height:
                    continue
                roi = hay_f[ry0:ry1, rx0:rx1]
                rh, rw = roi.shape
                sat_r, sat2_r = _integral_pair(np, roi)
                fhr, fwr = _fast_fft_len(rh), _fast_fft_len(rw)
                roi_fft = np.fft.rfft2(roi, s=(fhr, fwr))
                tmpl = np.asarray(tab_img.resize((width, height), Image.Resampling.BOX), dtype=np.float32)
                scores = _ncc_fft_map(np, rh, rw, roi_fft, sat_r, sat2_r, fhr, fwr, tmpl)
                if scores is None:
                    continue
                idx = int(np.argmax(scores))
                dy, dx = divmod(idx, rw - width + 1)
                score = float(scores[dy, dx])
                if score > best_score:
                    best_score = score
                    x, y = rx0 + dx, ry0 + dy
                    best = (x + width / 2, y + height / 2, width)
    except (OSError, ValueError):
        return None
    if best is None:
        return None
    return tuple(value / BANNER_MATCH_WIDTH for value in best)


def _character_banner_box(
    size: tuple[int, int],
    focus: tuple[float, float, float],
) -> tuple[int, int, int, int]:
    image_width, image_height = size
    center_x, center_y, tab_width = (value * image_width for value in focus)
    low, high = BANNER_WIDTH_RANGE
    width = max(1, round(min(max(tab_width * BANNER_TAB_WIDTHS, image_width * low), image_width * high)))
    height = min(image_height, max(1, round(width / BANNER_ASPECT)))
    face_x, face_y = BANNER_FACE_POSITION
    left = max(0, min(image_width - width, round(center_x - width * face_x)))
    top = max(0, min(image_height - height, round(center_y - height * face_y)))
    return left, top, left + width, top + height


def apply_gacha_metadata(
    records: Iterable[GachaRecord],
    metadata: dict[str, GachaItemMetadata],
) -> list[GachaRecord]:
    result: list[GachaRecord] = []
    for record in records:
        item = metadata.get(record.item_id)
        if item is None:
            result.append(record)
            continue
        result.append(
            replace(
                record,
                item_name=item.name or record.item_name,
                rarity=item.rarity or record.rarity,
                item_type=item.item_type or record.item_type,
                weapon_type=item.weapon_type or record.weapon_type,
            )
        )
    return result


def _gacha_icon_urls(item: GachaItemMetadata) -> tuple[str, ...]:
    if item.item_type == "角色" or str(item.item_id).startswith("chr_"):
        return operator_icon_urls(item.item_id, item.icon_url)
    return item_icon_urls(item.item_id, item.icon_url)


def _merge_records_into_catalog(
    catalog: dict[str, GachaItemMetadata],
    records: Iterable[GachaRecord],
) -> dict[str, GachaItemMetadata]:
    result = dict(catalog)
    for record in records:
        if not record.item_id or record.item_id in result:
            continue
        result[record.item_id] = GachaItemMetadata(
            record.item_id,
            record.item_name,
            record.rarity or 0,
            record.item_type or ("角色" if record.item_id.startswith("chr_") else "武器"),
            weapon_type=record.weapon_type or "",
        )
    return result


def _normalized_name(value: str) -> str:
    return "".join(str(value or "").split()).casefold()


def extract_keepsake_metadata(
    payload: object,
    fallback: GachaItemMetadata,
) -> GachaItemMetadata:
    for item in _walk_dicts(payload):
        if str(item.get("typeCode") or "").casefold() != "charpotentialup":
            continue
        item_id = str(item.get("id") or item.get("iconId") or fallback.item_id).strip()
        name = str(item.get("name") or fallback.name).strip()
        icon_url = str(item.get("iconUrl") or "").strip()
        try:
            rarity = max(0, int(item.get("rarity") or fallback.rarity))
        except (TypeError, ValueError):
            rarity = fallback.rarity
        return replace(
            fallback,
            item_id=item_id or fallback.item_id,
            name=name or fallback.name,
            rarity=rarity,
            icon_url=icon_url,
        )
    return fallback


def extract_gacha_pool_rules(payload: object) -> dict[str, GachaPoolRule]:
    result: dict[str, GachaPoolRule] = {}
    for item in _walk_dicts(payload):
        pool_id = str(item.get("poolId") or "").strip()
        if not pool_id or ("upItemIds" not in item and "upItems" not in item):
            continue
        existing = result.get(pool_id)
        up_item_ids = _pool_up_item_ids(item.get("upItemIds"))
        up_items = item.get("upItems")
        if isinstance(up_items, dict):
            up_items = [up_items]
        if isinstance(up_items, list):
            up_item_ids = tuple(
                str(up_item.get("id") or up_item.get("itemId") or "")
                for up_item in up_items if isinstance(up_item, dict)
            )
        try:
            hard_guarantee = max(0, int(item.get("hardGuarantee") or 0))
        except (TypeError, ValueError):
            hard_guarantee = 0
        pool_name = str(item.get("poolName") or "").strip()
        pool_kind = str(item.get("poolKind") or "").strip().casefold()
        if not pool_kind:
            normalized_pool_id = pool_id.casefold()
            pool_kind = "weapon" if normalized_pool_id.startswith(("weapon", "wepon", "rerun_wpn")) else "char"
        table = pool_kind or (existing.pool_kind if existing else "")
        result[pool_id] = GachaPoolRule(
            pool_id,
            up_item_ids or (existing.up_item_ids if existing else ()),
            hard_guarantee or (existing.hard_guarantee if existing else 0),
            pool_name or (existing.pool_name if existing else ""),
            table,
            table=table,
        )
    return result


def classify_pool_rule(rule: GachaPoolRule) -> GachaPoolRule:
    """识别池类型并缓存 kind_key / series_key（AKE 表字段优先，其次前缀与名称）。"""
    table = (rule.table or rule.pool_kind or "").strip().casefold()
    item_type = "武器" if table == "weapon" else "角色"
    kind = resolve_pool_kind(
        pool_id=rule.pool_id, pool_type="", pool_name=rule.pool_name, item_type=item_type, rule=rule,
    )
    return replace(
        rule,
        table=table,
        kind_key=kind.key,
        series_key=build_series_key(kind, rule, rule.pool_id, rule.pool_name),
    )


def _safe_int(value: object, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _walk_dicts(value: object):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk_dicts(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_dicts(child)


def _pool_up_item_ids(value: object) -> tuple[str, ...]:
    if isinstance(value, str):
        values = re.split(r"[\s,，]+", value.strip())
    elif isinstance(value, list):
        values = [
            str(item.get("id") or item.get("itemId") or "") if isinstance(item, dict) else str(item)
            for item in value
        ]
    else:
        values = []
    return tuple(dict.fromkeys(item for item in values if item))


def _safe_item_id(item_id: str) -> str:
    value = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(item_id or "")).strip("._")
    return value or "unknown"


def _image_suffix(content_type: str, url: str) -> str:
    normalized = str(content_type or "").split(";", 1)[0].lower()
    if normalized == "image/jpeg":
        return ".jpg"
    if normalized == "image/webp":
        return ".webp"
    if normalized == "image/png":
        return ".png"
    guessed = mimetypes.guess_extension(normalized) if normalized else None
    if guessed in {".png", ".jpg", ".jpeg", ".webp"}:
        return guessed
    path = str(url or "").split("?", 1)[0].split("@", 1)[0].lower()
    return next((suffix for suffix in (".png", ".webp", ".jpg", ".jpeg") if path.endswith(suffix)), ".png")
