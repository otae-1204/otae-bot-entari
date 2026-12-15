"""本地中英模组别名索引与 Minecraft 术语表加载器。

支持：
- 内置 ``data/aliases.json`` + 可选外部 JSON / CSV 模组映射表；
- 内置 ``data/glossary.json``（参考 CFPAOrg/Glossary CC BY-NC-SA 4.0）+ 可选外部 CFPAOrg TSV / JSON 术语表。
"""

from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from loguru import logger

from .models import ModAlias

DATA_DIR = Path(__file__).resolve().parent / "assets"
BUILTIN_ALIASES_PATH = DATA_DIR / "aliases.json"
BUILTIN_GLOSSARY_PATH = DATA_DIR / "glossary.json"

_NORM_RE = re.compile(r"[\s_\-:：'\"`·・/\\()（）\[\]【】]+")


def normalize_key(text: str) -> str:
    return _NORM_RE.sub("", text.strip().lower())


def has_cjk(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in text)


@dataclass(frozen=True, slots=True)
class AliasMatch:
    alias: ModAlias
    exact: bool
    score: int


class AliasIndex:
    """支持精确匹配（中文名/英文名/缩写/slug）与模糊候选检索。"""

    def __init__(self, entries: tuple[ModAlias, ...]) -> None:
        self.entries = entries
        self._exact: dict[str, ModAlias] = {}
        self._by_slug: dict[str, ModAlias] = {}
        self._by_cf_id: dict[int, ModAlias] = {}
        self._keys: list[tuple[ModAlias, tuple[str, ...]]] = []

        for entry in entries:
            if entry.modrinth_slug:
                self._by_slug.setdefault(entry.modrinth_slug.lower(), entry)
            if entry.curseforge_id is not None:
                self._by_cf_id.setdefault(entry.curseforge_id, entry)
            raw_keys = [entry.zh_name, entry.en_name, entry.modrinth_slug, *entry.aliases]
            norm_keys: list[str] = []
            for key in raw_keys:
                nk = normalize_key(key)
                if nk and nk not in norm_keys:
                    norm_keys.append(nk)
                    self._exact.setdefault(nk, entry)
            self._keys.append((entry, tuple(norm_keys)))

    def by_slug(self, slug: str) -> ModAlias | None:
        return self._by_slug.get(slug.strip().lower())

    def by_curseforge_id(self, cf_id: int) -> ModAlias | None:
        return self._by_cf_id.get(cf_id)

    def exact_match(self, query: str) -> ModAlias | None:
        return self._exact.get(normalize_key(query))

    def search(self, query: str, limit: int = 10) -> list[AliasMatch]:
        nk = normalize_key(query)
        if not nk:
            return []
        exact = self._exact.get(nk)
        results: list[AliasMatch] = []
        seen: set[int] = set()
        if exact is not None:
            results.append(AliasMatch(exact, exact=True, score=100))
            seen.add(id(exact))

        scored: list[tuple[int, ModAlias]] = []
        for entry, keys in self._keys:
            if id(entry) in seen:
                continue
            best = 0
            for key in keys:
                if key.startswith(nk):
                    best = max(best, 80)
                elif nk in key:
                    best = max(best, 60)
                elif len(key) >= 2 and key in nk:
                    best = max(best, 45)
            if best > 0:
                scored.append((best, entry))
        scored.sort(key=lambda pair: (-pair[0], len(pair[1].zh_name)))
        for score, entry in scored:
            results.append(AliasMatch(entry, exact=False, score=score))
            if len(results) >= limit:
                break
        return results[:limit]


@dataclass(frozen=True, slots=True)
class GlossaryData:
    """Minecraft 术语库：专名保护表 + EN->ZH 术语表 + 译后修正表。"""

    protect: tuple[str, ...]
    terms: dict[str, str]
    post_replace: dict[str, str]


def _parse_alias_json(path: Path) -> list[ModAlias]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        return []
    out: list[ModAlias] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        zh = str(item.get("zh_name") or "").strip()
        en = str(item.get("en_name") or "").strip()
        slug = str(item.get("modrinth_slug") or "").strip()
        cf_raw = item.get("curseforge_id")
        cf_id = int(cf_raw) if isinstance(cf_raw, int) or (isinstance(cf_raw, str) and cf_raw.isdigit()) else None
        aliases_raw = item.get("aliases") or ()
        aliases = tuple(str(a).strip() for a in aliases_raw if str(a).strip())
        zh_intro = str(item.get("zh_intro") or "").strip()
        if zh or en or slug or cf_id is not None:
            out.append(ModAlias(zh, en, aliases, slug, cf_id, zh_intro))
    return out


def _parse_alias_csv(path: Path) -> list[ModAlias]:
    """兼容常见中英模组 CSV（含 zh_name/en_name/modrinth_slug/curseforge_id 列）。"""
    out: list[ModAlias] = []
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            if not row:
                continue
            zh = (row.get("zh_name") or row.get("name_zh") or row.get("chinese") or "").strip()
            en = (row.get("en_name") or row.get("name_en") or row.get("english") or "").strip()
            slug = (row.get("modrinth_slug") or row.get("modrinth") or "").strip()
            cf_raw = (row.get("curseforge_id") or row.get("curseforge") or "").strip()
            cf_id = int(cf_raw) if cf_raw.isdigit() else None
            alias_cell = (row.get("aliases") or row.get("abbr") or "").strip()
            aliases = tuple(a.strip() for a in re.split(r"[|,;，；]", alias_cell) if a.strip())
            zh_intro = (row.get("zh_intro") or "").strip()
            if zh or en or slug or cf_id is not None:
                out.append(ModAlias(zh, en, aliases, slug, cf_id, zh_intro))
    return out


@lru_cache(maxsize=8)
def load_alias_index(extra_paths: tuple[str, ...] = ()) -> AliasIndex:
    entries: list[ModAlias] = []
    if BUILTIN_ALIASES_PATH.is_file():
        entries.extend(_parse_alias_json(BUILTIN_ALIASES_PATH))
    for raw_path in extra_paths:
        text = raw_path.strip()
        if not text:
            continue
        p = Path(text)
        if not p.is_file():
            logger.warning(f"[mcmod] 外部模组别名文件不存在，已忽略：{p}")
            continue
        try:
            if p.suffix.lower() == ".csv":
                entries.extend(_parse_alias_csv(p))
            else:
                entries.extend(_parse_alias_json(p))
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            logger.warning(f"[mcmod] 读取外部模组别名文件失败 {p}：{exc}")
    return AliasIndex(tuple(entries))


def _is_safe_external_term(en: str, zh: str) -> bool:
    """过滤掉过短或过泛的普通英文词，避免从 CFPAOrg TSV 加载时误替换正常句子。"""
    if not en or not zh or "/" in en:
        return False
    # 词组（含空格）一般较明确；单词至少 6 个字母且首字母大写的专有词或连字符词
    if " " in en:
        return len(en) >= 6
    return len(en) >= 7 and (en[0].isupper() or "-" in en)


def _load_external_glossary_file(path: Path, protect: list[str], terms: dict[str, str], post_replace: dict[str, str]) -> None:
    suffix = path.suffix.lower()
    if suffix == ".json":
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            protect.extend(str(x).strip() for x in raw.get("protect", ()) if str(x).strip())
            for k, v in (raw.get("terms") or {}).items():
                if str(k).strip() and str(v).strip():
                    terms[str(k).strip()] = str(v).strip()
            for k, v in (raw.get("post_replace") or {}).items():
                if str(k).strip() and str(v).strip():
                    post_replace[str(k).strip()] = str(v).strip()
        return

    # CFPAOrg/Glossary TSV: columns Term/Translation or en/zh
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f, delimiter="\t")
        for row in reader:
            if not row:
                continue
            en = (row.get("Term") or row.get("en") or "").strip()
            zh = (row.get("Translation") or row.get("zh") or "").strip()
            if _is_safe_external_term(en, zh) and en not in terms:
                terms[en] = zh


@lru_cache(maxsize=8)
def load_glossary(extra_paths: tuple[str, ...] = ()) -> GlossaryData:
    protect: list[str] = []
    terms: dict[str, str] = {}
    post_replace: dict[str, str] = {}

    if BUILTIN_GLOSSARY_PATH.is_file():
        _load_external_glossary_file(BUILTIN_GLOSSARY_PATH, protect, terms, post_replace)

    for raw_path in extra_paths:
        text = raw_path.strip()
        if not text:
            continue
        p = Path(text)
        if not p.is_file():
            logger.warning(f"[mcmod] 外部术语表文件不存在，已忽略：{p}")
            continue
        try:
            _load_external_glossary_file(p, protect, terms, post_replace)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            logger.warning(f"[mcmod] 读取外部术语表失败 {p}：{exc}")

    # 去重并按长度倒序，确保长词优先匹配
    unique_protect = tuple(sorted(set(protect), key=lambda s: (-len(s), s)))
    return GlossaryData(protect=unique_protect, terms=terms, post_replace=post_replace)
