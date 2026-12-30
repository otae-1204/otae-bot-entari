from __future__ import annotations

import hashlib
import re
import sqlite3
import threading
import time
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, Iterable, Sequence

from loguru import logger

from otae_bot.hypergryph.identity import merge_game_user

from .build.models import AccountScore, BuildEntry, BuildReport, OperatorScore
from .crypto import CredentialCipher, EncryptedCredential
from .i18n import SERVER_REGIONS


DATA_DIR = Path("data") / "endfield"
DB_PATH = DATA_DIR / "endfield.db"


@dataclass(frozen=True, slots=True)
class RoleCandidate:
    binding_uid: str
    role_id: str
    server_id: str
    nickname: str
    server_name: str = ""
    # 森空岛 binding 层的渠道名（官服/B服），与明日方舟取的是同一个字段。
    channel_name: str = ""


@dataclass(frozen=True, slots=True)
class EndfieldRole:
    id: int
    credential_id: int
    qq_user_id: str
    binding_uid: str
    role_id: str
    server_id: str
    nickname: str
    server_name: str
    is_primary: bool
    channel_name: str = ""

    @property
    def masked_uid(self) -> str:
        suffix = self.role_id[-4:] if self.role_id else "----"
        return f"****{suffix}"


@dataclass(frozen=True, slots=True)
class GachaRecord:
    role_id: str
    server_id: str
    pool_id: str
    pool_name: str
    pool_type: str
    seq_id: str
    gacha_ts: int
    item_id: str
    item_name: str
    rarity: int
    item_type: str
    weapon_type: str = ""
    is_new: bool = False
    is_free: bool = False
    pool_version: int = 0
    # 官方 kind：draw 为抽取，gift_* 为赠礼（不计入抽数与保底）。
    kind: str = "draw"
    name_text: str = ""
    gacha_ts_ms: int = 0  # 官方毫秒时间；补齐前入库的旧记录为 0
    gift_reward_label: str = ""
    # 官方返回的这一条原样 JSON，只在写入时带着，存进 gacha_record_raw；读出的记录为空。
    raw: str = field(default="", compare=False, repr=False)


GACHA_DRAW = "draw"


@dataclass(frozen=True, slots=True)
class SyncState:
    role_id: str
    server_id: str
    stream_key: str
    newest_seq_id: str = ""
    page_cursor: str = ""
    last_sync_at: int = 0
    last_error: str = ""


@dataclass(frozen=True, slots=True)
class SettlementSnapshot:
    role_id: str
    server_id: str
    settlement_id: str
    settlement_level: int
    money_max: int
    officer_signature: str
    remain_money: int
    captured_at: int


@dataclass(frozen=True, slots=True)
class OperatorCatalogEntry:
    operator_key: str
    source_id: str
    name: str
    rarity: int
    profession: str
    sort_order: int
    source: str = "akedata"
    version: str = ""
    available_cn: bool = True
    available_asia: bool = True
    #: In AKEData's standard gacha pool; None = unknown (observed operators, catalogs stored before the column).
    standard_pool: bool | None = None
    #: The profession's game order (AKEData CharProfessionTable.sortId); -1 = unknown.
    profession_order: int = -1
    available_americas_europe: bool = True

    def available_in(self, region: str) -> bool:
        if region == "cn":
            return self.available_cn
        if region == "asia":
            return self.available_asia
        if region == "americas_europe":
            return self.available_americas_europe
        return self.available_cn or self.available_asia or self.available_americas_europe


@dataclass(frozen=True, slots=True)
class OperatorSnapshotMember:
    operator_key: str
    potential_level: int | None
    source_id: str = ""
    name: str = ""
    rarity: int = 0
    profession: str = ""


@dataclass(frozen=True, slots=True)
class OperatorRosterSnapshot:
    role_id: str
    server_id: str
    region: str
    fetched_at: int
    game_saved_at: int
    last_attempt_at: int
    last_error: str
    operator_count: int
    failure_count: int = 0
    next_attempt_at: int = 0
    roster_fingerprint: str = ""
    members: tuple[OperatorSnapshotMember, ...] = ()


@dataclass(frozen=True, slots=True)
class XhhGachaPool:
    pool_id: str
    pool_name: str
    pool_type: str
    item_type: str
    total_count: int
    current_count: int = 0
    free_count: int = 0
    latest_ts: int = 0
    is_current: bool = False
    sort_order: int = -1


@dataclass(frozen=True, slots=True)
class XhhSixStar:
    pool_id: str
    unique_key: str
    item_name: str
    item_type: str
    gacha_ts: int
    interval: int
    pool_position: int = 0
    item_id: str = ""
    miss_up: bool = False
    is_free: bool = False


@dataclass(frozen=True, slots=True)
class XhhGachaImport:
    source_uid: str
    nickname: str
    total_count: int
    imported_at: int
    pools: tuple[XhhGachaPool, ...]
    six_stars: tuple[XhhSixStar, ...]


@dataclass(frozen=True, slots=True)
class ChallengeRecordMember:
    slot: int
    operator_key: str
    level: int = 0
    potential: int = 0


@dataclass(frozen=True, slots=True)
class ChallengeRecordRow:
    """一次最佳记录落库后的一行（不含成员）。"""

    activity_id: str
    activity_name: str
    stage_id: str
    stage_name: str
    difficulty: str
    scope_id: str = ""
    scope_name: str = ""
    activity_start_ts: int = 0
    activity_end_ts: int = 0
    scope_start_ts: int = 0
    scope_end_ts: int = 0
    passed: bool = False
    record_ts: int = 0
    pass_time: int = 0
    first_pass_ts: int = 0
    members: tuple[ChallengeRecordMember, ...] = ()


@dataclass(frozen=True, slots=True)
class ChallengeSnapshotState:
    role_id: str
    server_id: str
    family: str
    fetched_at: int = 0
    last_attempt_at: int = 0
    last_error: str = ""
    failure_count: int = 0
    next_attempt_at: int = 0
    record_count: int = 0


@dataclass(frozen=True, slots=True)
class ChallengeMemberRow:
    """聚合查询用的一行：一条记录的元信息 + 一个上场成员。"""

    role_id: str
    server_id: str
    activity_id: str
    activity_name: str
    scope_id: str
    scope_name: str
    stage_id: str
    stage_name: str
    difficulty: str
    activity_start_ts: int
    activity_end_ts: int
    scope_start_ts: int
    scope_end_ts: int
    passed: bool
    record_ts: int
    pass_time: int
    slot: int
    operator_key: str


class EndfieldStore:
    def __init__(self, db_path: str | Path = DB_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        # WAL like the bot's other stores: readers no longer wait for a writer's
        # commit, and a commit stops creating and deleting a -journal file each
        # time (slow on the Windows host). The mode persists in the file; back up
        # with the sqlite backup API, not by copying endfield.db alone.
        self.conn.execute("PRAGMA busy_timeout = 5000")
        self.conn.execute("PRAGMA journal_mode = WAL")
        self.conn.execute("PRAGMA synchronous = NORMAL")
        self.conn.execute("PRAGMA temp_store = MEMORY")
        self._init_schema()

    def close(self) -> None:
        with self._lock:
            if self.conn is not None:
                self.conn.close()
                self.conn = None

    def _init_schema(self) -> None:
        added_snapshot_columns: list[str] = []
        with self._lock:
            self.conn.executescript(
                """
                PRAGMA foreign_keys = ON;
                CREATE TABLE IF NOT EXISTS credentials (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    qq_user_id TEXT NOT NULL,
                    token_fingerprint TEXT NOT NULL,
                    token_nonce BLOB NOT NULL,
                    token_ciphertext BLOB NOT NULL,
                    token_tag BLOB NOT NULL,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    UNIQUE(qq_user_id, token_fingerprint)
                );
                CREATE TABLE IF NOT EXISTS roles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    credential_id INTEGER NOT NULL REFERENCES credentials(id) ON DELETE CASCADE,
                    qq_user_id TEXT NOT NULL,
                    binding_uid TEXT NOT NULL,
                    role_id TEXT NOT NULL,
                    server_id TEXT NOT NULL,
                    nickname TEXT NOT NULL DEFAULT '',
                    server_name TEXT NOT NULL DEFAULT '',
                    channel_name TEXT NOT NULL DEFAULT '',
                    is_primary INTEGER NOT NULL DEFAULT 0,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    UNIQUE(qq_user_id, role_id, server_id)
                );
                CREATE UNIQUE INDEX IF NOT EXISTS idx_endfield_primary_role
                    ON roles(qq_user_id) WHERE is_primary = 1;
                CREATE INDEX IF NOT EXISTS idx_endfield_roles_user ON roles(qq_user_id, id);
                CREATE TABLE IF NOT EXISTS operator_catalog (
                    operator_key TEXT PRIMARY KEY,
                    source_id TEXT NOT NULL DEFAULT '',
                    name TEXT NOT NULL DEFAULT '',
                    rarity INTEGER NOT NULL DEFAULT 0,
                    profession TEXT NOT NULL DEFAULT '',
                    sort_order INTEGER NOT NULL DEFAULT 0,
                    source TEXT NOT NULL DEFAULT 'akedata',
                    version TEXT NOT NULL DEFAULT '',
                    available_cn INTEGER NOT NULL DEFAULT 1,
                    available_asia INTEGER NOT NULL DEFAULT 1,
                    available_americas_europe INTEGER NOT NULL DEFAULT 1,
                    updated_at INTEGER NOT NULL,
                    standard_pool INTEGER,
                    profession_order INTEGER NOT NULL DEFAULT -1
                );
                CREATE INDEX IF NOT EXISTS idx_endfield_operator_catalog_sort
                    ON operator_catalog(rarity DESC, sort_order ASC, operator_key ASC);
                CREATE TABLE IF NOT EXISTS build_account_snapshots (
                    role_id TEXT NOT NULL, server_id TEXT NOT NULL,
                    nickname TEXT NOT NULL, avatar TEXT NOT NULL, authority INTEGER NOT NULL,
                    operator_count INTEGER NOT NULL, high_count INTEGER NOT NULL,
                    top4_body_avg REAL NOT NULL, team_body_avg REAL NOT NULL,
                    team_rank_avg REAL NOT NULL, team_base_avg REAL NOT NULL,
                    stage_90p INTEGER NOT NULL, stage_90 INTEGER NOT NULL,
                    stage_80 INTEGER NOT NULL, stage_60 INTEGER NOT NULL, m3_total INTEGER NOT NULL,
                    gem_maxed INTEGER NOT NULL, full_equips INTEGER NOT NULL, stamina REAL,
                    saved_at INTEGER NOT NULL, updated_at INTEGER NOT NULL, schema_version INTEGER NOT NULL,
                    PRIMARY KEY(role_id, server_id)
                );
                CREATE TABLE IF NOT EXISTS build_operator_snapshots (
                    role_id TEXT NOT NULL, server_id TEXT NOT NULL, operator_key TEXT NOT NULL,
                    name TEXT NOT NULL, english TEXT NOT NULL, portrait TEXT NOT NULL, category TEXT NOT NULL,
                    stage INTEGER NOT NULL, body_pct REAL NOT NULL, gear_pct REAL NOT NULL,
                    potential INTEGER NOT NULL, weapon_name TEXT NOT NULL, weapon_potential INTEGER NOT NULL,
                    pot_bonus REAL NOT NULL, rank_score REAL NOT NULL, active_suit TEXT NOT NULL,
                    active_form TEXT NOT NULL, attack INTEGER NOT NULL, main_attr TEXT NOT NULL,
                    main_value INTEGER NOT NULL, skill_gap INTEGER NOT NULL,
                    forge INTEGER NOT NULL, forge_max INTEGER NOT NULL, all_forge INTEGER NOT NULL,
                    all_max INTEGER NOT NULL, achieved_at INTEGER NOT NULL,
                    PRIMARY KEY(role_id, server_id, operator_key),
                    FOREIGN KEY(role_id, server_id) REFERENCES build_account_snapshots ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_endfield_build_operator ON build_operator_snapshots(operator_key);
                CREATE TABLE IF NOT EXISTS operator_roster_snapshots (
                    role_id TEXT NOT NULL,
                    server_id TEXT NOT NULL,
                    region TEXT NOT NULL DEFAULT 'cn',
                    fetched_at INTEGER NOT NULL DEFAULT 0,
                    game_saved_at INTEGER NOT NULL DEFAULT 0,
                    last_attempt_at INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT NOT NULL DEFAULT '',
                    operator_count INTEGER NOT NULL DEFAULT 0,
                    failure_count INTEGER NOT NULL DEFAULT 0,
                    next_attempt_at INTEGER NOT NULL DEFAULT 0,
                    roster_fingerprint TEXT NOT NULL DEFAULT '',
                    PRIMARY KEY(role_id, server_id)
                );
                CREATE INDEX IF NOT EXISTS idx_endfield_operator_snapshot_freshness
                    ON operator_roster_snapshots(region, fetched_at DESC);
                CREATE TABLE IF NOT EXISTS operator_roster_members (
                    role_id TEXT NOT NULL,
                    server_id TEXT NOT NULL,
                    operator_key TEXT NOT NULL,
                    potential_level INTEGER,
                    PRIMARY KEY(role_id, server_id, operator_key),
                    FOREIGN KEY(role_id, server_id)
                        REFERENCES operator_roster_snapshots(role_id, server_id)
                        ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS endfield_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL DEFAULT '',
                    updated_at INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS gacha_records (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    role_id TEXT NOT NULL,
                    server_id TEXT NOT NULL,
                    pool_id TEXT NOT NULL,
                    pool_name TEXT NOT NULL DEFAULT '',
                    pool_type TEXT NOT NULL DEFAULT '',
                    seq_id TEXT NOT NULL,
                    gacha_ts INTEGER NOT NULL DEFAULT 0,
                    item_id TEXT NOT NULL DEFAULT '',
                    item_name TEXT NOT NULL DEFAULT '',
                    rarity INTEGER NOT NULL DEFAULT 0,
                    item_type TEXT NOT NULL,
                    weapon_type TEXT NOT NULL DEFAULT '',
                    is_new INTEGER NOT NULL DEFAULT 0,
                    is_free INTEGER NOT NULL DEFAULT 0,
                    pool_version INTEGER NOT NULL DEFAULT 0,
                    created_at INTEGER NOT NULL,
                    kind TEXT NOT NULL DEFAULT 'draw',
                    name_text TEXT NOT NULL DEFAULT '',
                    gacha_ts_ms INTEGER NOT NULL DEFAULT 0,
                    gift_reward_label TEXT NOT NULL DEFAULT '',
                    source TEXT NOT NULL DEFAULT 'official',
                    UNIQUE(role_id, server_id, pool_id, seq_id)
                );
                CREATE TABLE IF NOT EXISTS gacha_record_raw (
                    record_id INTEGER PRIMARY KEY REFERENCES gacha_records(id) ON DELETE CASCADE,
                    raw TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_endfield_gacha_history
                    ON gacha_records(role_id, server_id, gacha_ts DESC, id DESC);
                CREATE TABLE IF NOT EXISTS gacha_pool_totals (
                    role_id TEXT NOT NULL,
                    server_id TEXT NOT NULL,
                    pool_id TEXT NOT NULL,
                    total_count INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    PRIMARY KEY(role_id, server_id, pool_id)
                );
                CREATE TABLE IF NOT EXISTS xhh_gacha_imports (
                    role_id TEXT NOT NULL,
                    server_id TEXT NOT NULL,
                    source_uid TEXT NOT NULL,
                    nickname TEXT NOT NULL DEFAULT '',
                    total_count INTEGER NOT NULL DEFAULT 0,
                    imported_at INTEGER NOT NULL,
                    PRIMARY KEY(role_id, server_id)
                );
                CREATE TABLE IF NOT EXISTS xhh_gacha_pools (
                    role_id TEXT NOT NULL,
                    server_id TEXT NOT NULL,
                    pool_id TEXT NOT NULL,
                    pool_name TEXT NOT NULL DEFAULT '',
                    pool_type TEXT NOT NULL DEFAULT '',
                    item_type TEXT NOT NULL,
                    total_count INTEGER NOT NULL DEFAULT 0,
                    current_count INTEGER NOT NULL DEFAULT 0,
                    free_count INTEGER NOT NULL DEFAULT 0,
                    latest_ts INTEGER NOT NULL DEFAULT 0,
                    is_current INTEGER NOT NULL DEFAULT 0,
                    sort_order INTEGER NOT NULL DEFAULT -1,
                    PRIMARY KEY(role_id, server_id, pool_id)
                );
                CREATE TABLE IF NOT EXISTS xhh_gacha_six_stars (
                    role_id TEXT NOT NULL,
                    server_id TEXT NOT NULL,
                    pool_id TEXT NOT NULL,
                    unique_key TEXT NOT NULL,
                    item_name TEXT NOT NULL,
                    item_type TEXT NOT NULL,
                    gacha_ts INTEGER NOT NULL DEFAULT 0,
                    interval INTEGER NOT NULL DEFAULT 0,
                    pool_position INTEGER NOT NULL DEFAULT 0,
                    item_id TEXT NOT NULL DEFAULT '',
                    miss_up INTEGER NOT NULL DEFAULT 0,
                    is_free INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY(role_id, server_id, pool_id, unique_key)
                );
                CREATE TABLE IF NOT EXISTS sync_states (
                    role_id TEXT NOT NULL,
                    server_id TEXT NOT NULL,
                    stream_key TEXT NOT NULL,
                    newest_seq_id TEXT NOT NULL DEFAULT '',
                    page_cursor TEXT NOT NULL DEFAULT '',
                    last_sync_at INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT NOT NULL DEFAULT '',
                    PRIMARY KEY(role_id, server_id, stream_key)
                );
                CREATE TABLE IF NOT EXISTS currency_logs (
                    role_id TEXT NOT NULL,
                    server_id TEXT NOT NULL,
                    currency_type INTEGER NOT NULL,
                    change_type INTEGER NOT NULL,
                    change_reason TEXT NOT NULL DEFAULT '',
                    change_num INTEGER NOT NULL DEFAULT 0,
                    after_balance INTEGER NOT NULL DEFAULT 0,
                    change_time INTEGER NOT NULL DEFAULT 0,
                    seq_id INTEGER NOT NULL,
                    fetched_at INTEGER NOT NULL,
                    PRIMARY KEY(role_id, server_id, currency_type, seq_id)
                );
                CREATE INDEX IF NOT EXISTS idx_endfield_currency_history
                    ON currency_logs(role_id, server_id, currency_type, change_time DESC, seq_id DESC);
                CREATE TABLE IF NOT EXISTS settlement_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    role_id TEXT NOT NULL,
                    server_id TEXT NOT NULL,
                    settlement_id TEXT NOT NULL,
                    settlement_level INTEGER NOT NULL,
                    money_max INTEGER NOT NULL,
                    officer_signature TEXT NOT NULL DEFAULT '',
                    remain_money INTEGER NOT NULL,
                    captured_at INTEGER NOT NULL,
                    UNIQUE(role_id, server_id, settlement_id, captured_at)
                );
                CREATE INDEX IF NOT EXISTS idx_endfield_settlement_snapshots
                    ON settlement_snapshots(
                        role_id, server_id, settlement_id, captured_at DESC
                    );
                CREATE TABLE IF NOT EXISTS challenge_snapshots (
                    role_id TEXT NOT NULL,
                    server_id TEXT NOT NULL,
                    family TEXT NOT NULL,
                    fetched_at INTEGER NOT NULL DEFAULT 0,
                    last_attempt_at INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT NOT NULL DEFAULT '',
                    failure_count INTEGER NOT NULL DEFAULT 0,
                    next_attempt_at INTEGER NOT NULL DEFAULT 0,
                    record_count INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY(role_id, server_id, family)
                );
                CREATE INDEX IF NOT EXISTS idx_endfield_challenge_snapshot_freshness
                    ON challenge_snapshots(family, fetched_at DESC);
                CREATE TABLE IF NOT EXISTS challenge_records (
                    role_id TEXT NOT NULL,
                    server_id TEXT NOT NULL,
                    family TEXT NOT NULL,
                    activity_id TEXT NOT NULL DEFAULT '',
                    activity_name TEXT NOT NULL DEFAULT '',
                    scope_id TEXT NOT NULL DEFAULT '',
                    scope_name TEXT NOT NULL DEFAULT '',
                    stage_id TEXT NOT NULL,
                    stage_name TEXT NOT NULL DEFAULT '',
                    activity_start_ts INTEGER NOT NULL DEFAULT 0,
                    activity_end_ts INTEGER NOT NULL DEFAULT 0,
                    scope_start_ts INTEGER NOT NULL DEFAULT 0,
                    scope_end_ts INTEGER NOT NULL DEFAULT 0,
                    difficulty TEXT NOT NULL,
                    passed INTEGER NOT NULL DEFAULT 0,
                    record_ts INTEGER NOT NULL DEFAULT 0,
                    pass_time INTEGER NOT NULL DEFAULT 0,
                    first_pass_ts INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY(role_id, server_id, family, activity_id, scope_id, stage_id, difficulty),
                    FOREIGN KEY(role_id, server_id, family)
                        REFERENCES challenge_snapshots(role_id, server_id, family)
                        ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS challenge_record_members (
                    role_id TEXT NOT NULL,
                    server_id TEXT NOT NULL,
                    family TEXT NOT NULL,
                    activity_id TEXT NOT NULL DEFAULT '',
                    scope_id TEXT NOT NULL DEFAULT '',
                    stage_id TEXT NOT NULL,
                    difficulty TEXT NOT NULL,
                    slot INTEGER NOT NULL,
                    operator_key TEXT NOT NULL,
                    level INTEGER NOT NULL DEFAULT 0,
                    potential INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY(role_id, server_id, family, activity_id, scope_id, stage_id, difficulty, slot)
                );
                CREATE INDEX IF NOT EXISTS idx_endfield_challenge_member_agg
                    ON challenge_record_members(family, stage_id, difficulty, operator_key);
                """
            )
            member_columns = {
                str(row["name"])
                for row in self.conn.execute(
                    "PRAGMA table_info(challenge_record_members)"
                ).fetchall()
            }
            if "activity_id" not in member_columns:
                self._upgrade_challenge_keys()
            role_columns = {
                str(row["name"])
                for row in self.conn.execute("PRAGMA table_info(roles)").fetchall()
            }
            catalog_columns = {
                str(row["name"])
                for row in self.conn.execute("PRAGMA table_info(operator_catalog)").fetchall()
            }
            if "available_americas_europe" not in catalog_columns:
                # 旧版仅收录国服和亚服样本。公共目录三服通用，观测补录须在新服实际出现后再计入。
                self.conn.execute(
                    "ALTER TABLE operator_catalog ADD COLUMN available_americas_europe INTEGER NOT NULL DEFAULT 1"
                )
                self.conn.execute(
                    "UPDATE operator_catalog SET available_americas_europe = 0 WHERE source = 'observed'"
                )
            if "standard_pool" not in catalog_columns:
                # 常驻卡池标记：旧目录留 NULL（未知，持有率按内置名单兜底），下次目录刷新时写入。
                self.conn.execute("ALTER TABLE operator_catalog ADD COLUMN standard_pool INTEGER")
            if "profession_order" not in catalog_columns:
                # 职业的游戏内顺序：旧目录留 -1（按职业名排），下次目录刷新时写入。
                self.conn.execute(
                    "ALTER TABLE operator_catalog ADD COLUMN profession_order INTEGER NOT NULL DEFAULT -1"
                )
            if "channel_name" not in role_columns:
                # 渠道名（官服/B服）来自森空岛 binding。旧绑定没有这一列，留空后由
                # 签到卡回退到 server_name 的地区标签，重新绑定一次即回填。
                self.conn.execute(
                    "ALTER TABLE roles ADD COLUMN channel_name TEXT NOT NULL DEFAULT ''"
                )
            columns = {
                str(row["name"])
                for row in self.conn.execute("PRAGMA table_info(gacha_records)").fetchall()
            }
            if "is_free" not in columns:
                self.conn.execute(
                    "ALTER TABLE gacha_records ADD COLUMN is_free INTEGER NOT NULL DEFAULT 0"
                )
                self.conn.execute("DELETE FROM sync_states")
            for column, ddl in (
                ("kind", "TEXT NOT NULL DEFAULT 'draw'"),
                ("name_text", "TEXT NOT NULL DEFAULT ''"),
                ("gacha_ts_ms", "INTEGER NOT NULL DEFAULT 0"),
                ("gift_reward_label", "TEXT NOT NULL DEFAULT ''"),
                ("source", "TEXT NOT NULL DEFAULT 'official'"),  # official：官方同步；import：AKEGF 导入
            ):
                # 抽卡记录补齐（AKEGF）：旧行都是抽取；毫秒、赠礼等由之后的全量同步补写（只能补近 90 天）。
                if column not in columns:
                    self.conn.execute(f"ALTER TABLE gacha_records ADD COLUMN {column} {ddl}")
            if "pool_version" not in columns:
                # 复刻期号：旧行保持 0；新流首拉即写入，存量武器重构记录在 --full 时由 upsert 回填。
                # 不清空 sync_states（Rerun 是新流，本来就会全量拉取）。
                self.conn.execute(
                    "ALTER TABLE gacha_records ADD COLUMN pool_version INTEGER NOT NULL DEFAULT 0"
                )
            xhh_pool_columns = {
                str(row["name"])
                for row in self.conn.execute("PRAGMA table_info(xhh_gacha_pools)").fetchall()
            }
            if "sort_order" not in xhh_pool_columns:
                self.conn.execute(
                    "ALTER TABLE xhh_gacha_pools ADD COLUMN sort_order INTEGER NOT NULL DEFAULT -1"
                )
                rows = self.conn.execute(
                    """
                    SELECT rowid AS storage_rowid, role_id, server_id
                    FROM xhh_gacha_pools
                    ORDER BY role_id, server_id, rowid
                    """
                ).fetchall()
                counters: dict[tuple[str, str], int] = {}
                for row in rows:
                    identity = (str(row["role_id"]), str(row["server_id"]))
                    sort_order = counters.get(identity, 0)
                    self.conn.execute(
                        "UPDATE xhh_gacha_pools SET sort_order = ? WHERE rowid = ?",
                        (sort_order, int(row["storage_rowid"])),
                    )
                    counters[identity] = sort_order + 1
            xhh_six_columns = {
                str(row["name"])
                for row in self.conn.execute("PRAGMA table_info(xhh_gacha_six_stars)").fetchall()
            }
            if "is_free" not in xhh_six_columns:
                self.conn.execute(
                    "ALTER TABLE xhh_gacha_six_stars ADD COLUMN is_free INTEGER NOT NULL DEFAULT 0"
                )
            snapshot_columns = {
                str(row["name"])
                for row in self.conn.execute(
                    "PRAGMA table_info(operator_roster_snapshots)"
                ).fetchall()
            }
            if "failure_count" not in snapshot_columns:
                self.conn.execute(
                    "ALTER TABLE operator_roster_snapshots "
                    "ADD COLUMN failure_count INTEGER NOT NULL DEFAULT 0"
                )
                added_snapshot_columns.append("failure_count")
            if "next_attempt_at" not in snapshot_columns:
                self.conn.execute(
                    "ALTER TABLE operator_roster_snapshots "
                    "ADD COLUMN next_attempt_at INTEGER NOT NULL DEFAULT 0"
                )
                added_snapshot_columns.append("next_attempt_at")
            if "roster_fingerprint" not in snapshot_columns:
                self.conn.execute(
                    "ALTER TABLE operator_roster_snapshots "
                    "ADD COLUMN roster_fingerprint TEXT NOT NULL DEFAULT ''"
                )
                added_snapshot_columns.append("roster_fingerprint")
            self.conn.commit()
        if added_snapshot_columns:
            logger.info(
                "[endfield-ownership] snapshot schema migrated "
                f"added_columns={','.join(added_snapshot_columns)}"
            )

    def get_meta(self, key: str, default: str = "") -> str:
        with self._lock:
            row = self.conn.execute(
                "SELECT value FROM endfield_meta WHERE key = ?",
                (str(key),),
            ).fetchone()
        return str(row["value"]) if row is not None else str(default)

    def _upgrade_challenge_keys(self) -> None:
        """把老主键的挑战表升级成按赛季 + 轮换区分。

        老表主键少了 activity_id/scope_id,官方复用的关卡会互相覆盖。这里保留
        已有记录(关卡清单还能用,查询端不会突然说"没有记录"),只重建成员表并
        把快照标成过期,让下一批刷新立刻重抓成员。
        """
        existing = {
            str(row["name"])
            for row in self.conn.execute(
                "PRAGMA table_info(challenge_records)"
            ).fetchall()
        }
        wanted = (
            "role_id", "server_id", "family", "activity_id", "activity_name",
            "scope_id", "scope_name", "stage_id", "stage_name",
            "activity_start_ts", "activity_end_ts", "scope_start_ts", "scope_end_ts",
            "difficulty", "passed", "record_ts", "pass_time", "first_pass_ts",
        )
        select = ", ".join(
            name if name in existing else f"0 AS {name}" if name.endswith("_ts") else f"'' AS {name}"
            for name in wanted
        )
        rows = self.conn.execute(f"SELECT {select} FROM challenge_records").fetchall()
        logger.info(
            f"[endfield] upgrading challenge keys rows={len(rows)} "
            f"legacy_columns={len(existing)}"
        )
        with self._lock:
            try:
                self.conn.execute("BEGIN")
                self.conn.execute("DROP TABLE IF EXISTS challenge_record_members")
                self.conn.execute("DROP TABLE IF EXISTS challenge_records")
                self.conn.executescript(
                    """
                    CREATE TABLE challenge_records (
                        role_id TEXT NOT NULL,
                        server_id TEXT NOT NULL,
                        family TEXT NOT NULL,
                        activity_id TEXT NOT NULL DEFAULT '',
                        activity_name TEXT NOT NULL DEFAULT '',
                        scope_id TEXT NOT NULL DEFAULT '',
                        scope_name TEXT NOT NULL DEFAULT '',
                        stage_id TEXT NOT NULL,
                        stage_name TEXT NOT NULL DEFAULT '',
                        activity_start_ts INTEGER NOT NULL DEFAULT 0,
                        activity_end_ts INTEGER NOT NULL DEFAULT 0,
                        scope_start_ts INTEGER NOT NULL DEFAULT 0,
                        scope_end_ts INTEGER NOT NULL DEFAULT 0,
                        difficulty TEXT NOT NULL,
                        passed INTEGER NOT NULL DEFAULT 0,
                        record_ts INTEGER NOT NULL DEFAULT 0,
                        pass_time INTEGER NOT NULL DEFAULT 0,
                        first_pass_ts INTEGER NOT NULL DEFAULT 0,
                        PRIMARY KEY(role_id, server_id, family, activity_id, scope_id, stage_id, difficulty),
                        FOREIGN KEY(role_id, server_id, family)
                            REFERENCES challenge_snapshots(role_id, server_id, family)
                            ON DELETE CASCADE
                    );
                    CREATE TABLE challenge_record_members (
                        role_id TEXT NOT NULL,
                        server_id TEXT NOT NULL,
                        family TEXT NOT NULL,
                        activity_id TEXT NOT NULL DEFAULT '',
                        scope_id TEXT NOT NULL DEFAULT '',
                        stage_id TEXT NOT NULL,
                        difficulty TEXT NOT NULL,
                        slot INTEGER NOT NULL,
                        operator_key TEXT NOT NULL,
                        level INTEGER NOT NULL DEFAULT 0,
                        potential INTEGER NOT NULL DEFAULT 0,
                        PRIMARY KEY(role_id, server_id, family, activity_id, scope_id, stage_id, difficulty, slot)
                    );
                    CREATE INDEX idx_endfield_challenge_member_agg
                        ON challenge_record_members(family, stage_id, difficulty, operator_key);
                    """
                )
                if rows:
                    self.conn.executemany(
                        f"INSERT OR REPLACE INTO challenge_records({', '.join(wanted)}) "
                        f"VALUES({', '.join('?' for _ in wanted)})",
                        [tuple(row) for row in rows],
                    )
                # 成员表重建后为空,清掉新鲜度让下一批立刻重抓。
                self.conn.execute(
                    "UPDATE challenge_snapshots "
                    "SET fetched_at = 0, next_attempt_at = 0, last_attempt_at = 0"
                )
                self.conn.commit()
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

    def merge_user(self, source_id: str, target_id: str) -> None:
        """Move the source bindings, keeping the target's primary and duplicate roles."""
        merge_game_user(self.conn, self.db_path, self._lock, source_id, target_id, "role_id,server_id")

    def bind_roles(
        self,
        qq_user_id: str,
        account_token: str,
        roles: Sequence[RoleCandidate],
        cipher: CredentialCipher,
    ) -> list[EndfieldRole]:
        if not roles:
            return []
        encrypted = cipher.encrypt(account_token)
        fingerprint = hashlib.sha256(account_token.encode("utf-8")).hexdigest()[:24]
        now = int(time.time())
        with self._lock:
            try:
                self.conn.execute("BEGIN")
                self.conn.execute(
                    """
                    INSERT INTO credentials(
                        qq_user_id, token_fingerprint, token_nonce, token_ciphertext, token_tag, created_at, updated_at
                    ) VALUES(?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(qq_user_id, token_fingerprint) DO UPDATE SET
                        token_nonce = excluded.token_nonce,
                        token_ciphertext = excluded.token_ciphertext,
                        token_tag = excluded.token_tag,
                        updated_at = excluded.updated_at
                    """,
                    (
                        str(qq_user_id), fingerprint, encrypted.nonce, encrypted.ciphertext, encrypted.tag, now, now,
                    ),
                )
                credential_id = int(
                    self.conn.execute(
                        "SELECT id FROM credentials WHERE qq_user_id = ? AND token_fingerprint = ?",
                        (str(qq_user_id), fingerprint),
                    ).fetchone()["id"]
                )
                has_primary = bool(
                    self.conn.execute(
                        "SELECT 1 FROM roles WHERE qq_user_id = ? AND is_primary = 1", (str(qq_user_id),)
                    ).fetchone()
                )
                for candidate in roles:
                    make_primary = 0 if has_primary else 1
                    self.conn.execute(
                        """
                        INSERT INTO roles(
                            credential_id, qq_user_id, binding_uid, role_id, server_id,
                            nickname, server_name, channel_name, is_primary, created_at, updated_at
                        ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(qq_user_id, role_id, server_id) DO UPDATE SET
                            credential_id = excluded.credential_id,
                            binding_uid = CASE WHEN excluded.binding_uid = ''
                                THEN roles.binding_uid ELSE excluded.binding_uid END,
                            nickname = excluded.nickname,
                            server_name = excluded.server_name,
                            channel_name = CASE WHEN excluded.channel_name != ''
                                THEN excluded.channel_name ELSE roles.channel_name END,
                            is_primary = CASE WHEN roles.is_primary = 1 OR excluded.is_primary = 1 THEN 1 ELSE 0 END,
                            updated_at = excluded.updated_at
                        """,
                        (
                            credential_id, str(qq_user_id), candidate.binding_uid, candidate.role_id,
                            candidate.server_id, candidate.nickname, candidate.server_name,
                            getattr(candidate, "channel_name", "") or "",
                            make_primary, now, now,
                        ),
                    )
                    if make_primary:
                        has_primary = True
                self.conn.execute(
                    """
                    DELETE FROM credentials
                    WHERE qq_user_id = ?
                      AND NOT EXISTS (SELECT 1 FROM roles WHERE roles.credential_id = credentials.id)
                    """,
                    (str(qq_user_id),),
                )
                self.conn.commit()
            except Exception:
                self.conn.rollback()
                raise
        return self.list_roles(qq_user_id)

    def credential_fingerprints(self, qq_user_id: str) -> dict[int, str]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT id, token_fingerprint FROM credentials WHERE qq_user_id = ?",
                (str(qq_user_id),),
            ).fetchall()
            return {int(row["id"]): str(row["token_fingerprint"] or "") for row in rows}

    def list_roles(self, qq_user_id: str) -> list[EndfieldRole]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM roles WHERE qq_user_id = ? ORDER BY id ASC",
                (str(qq_user_id),),
            ).fetchall()
        return [self._role(row) for row in rows]

    def get_role(self, role_id: int) -> EndfieldRole | None:
        with self._lock:
            row = self.conn.execute("SELECT * FROM roles WHERE id = ?", (int(role_id),)).fetchone()
        return self._role(row) if row else None

    def resolve_role(self, qq_user_id: str, selector: str = "") -> EndfieldRole | None:
        roles = self.list_roles(qq_user_id)
        if not roles:
            return None
        value = str(selector or "").strip()
        if not value or value.casefold() in {"主账号", "主账户", "primary", "main"}:
            return next((role for role in roles if role.is_primary), roles[0])
        if value.isdecimal() and len(value) <= 3:
            index = int(value) - 1
            if 0 <= index < len(roles):
                return roles[index]
        # 群聊中的 UID 会遮住前几位。优先匹配完整 UID，尾号只接受唯一匹配。
        match = re.fullmatch(r"(?:UID\s*)?(?:\*{4})?(\d{4,})", value, re.IGNORECASE)
        uid = match[1] if match else value
        exact = [role for role in roles if role.role_id == uid]
        if not exact:
            exact = [role for role in roles if role.nickname.casefold() == value.casefold()]
        if not exact and match:
            exact = [role for role in roles if role.role_id.endswith(uid)]
        return exact[0] if len(exact) == 1 else None


    def resolve_roles(self, qq_user_id: str, selector: str = "全部") -> list[EndfieldRole]:
        if str(selector or "").strip().casefold() in {"", "全部", "all"}:
            return self.list_roles(qq_user_id)
        role = self.resolve_role(qq_user_id, selector)
        return [role] if role else []

    def list_all_roles(self, qq_user_ids: Iterable[str] | None = None) -> list[EndfieldRole]:
        allowed = None if qq_user_ids is None else {str(user_id) for user_id in qq_user_ids}
        if allowed is not None and not allowed:
            return []
        with self._lock:
            if allowed is not None and len(allowed) <= 900:
                placeholders = ",".join("?" for _ in allowed)
                rows = self.conn.execute(
                    f"SELECT * FROM roles WHERE qq_user_id IN ({placeholders}) "
                    "ORDER BY updated_at DESC, id DESC",
                    sorted(allowed),
                ).fetchall()
            else:
                rows = self.conn.execute(
                    "SELECT * FROM roles ORDER BY updated_at DESC, id DESC"
                ).fetchall()
        if allowed is not None and len(allowed) > 900:
            rows = [row for row in rows if str(row["qq_user_id"]) in allowed]
        return [self._role(row) for row in rows]

    def replace_build_snapshot(self, role: EndfieldRole, report: BuildReport, saved_at: int) -> None:
        """Atomically replace a roster. A delayed reply cannot overwrite a newer save or undo unbinding."""
        key = (role.role_id, role.server_id)
        now = int(time.time())
        with self._lock, self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            if not self.conn.execute("SELECT 1 FROM roles WHERE role_id=? AND server_id=?", key).fetchone():
                return
            old = self.conn.execute(
                "SELECT saved_at FROM build_account_snapshots WHERE role_id=? AND server_id=?", key
            ).fetchone()
            if old and old["saved_at"] > saved_at:
                return
            records = self.conn.execute(
                "SELECT operator_key, rank_score, achieved_at FROM build_operator_snapshots "
                "WHERE role_id=? AND server_id=?", key,
            )
            reached = {(r["operator_key"], r["rank_score"]): r["achieved_at"] for r in records}
            self.conn.execute(
                """INSERT OR REPLACE INTO build_account_snapshots VALUES (
                    :role, :server, :nickname, :avatar, :authority, :operator_count, :high_count,
                    :top4_body_avg, :team_body_avg, :team_rank_avg, :team_base_avg,
                    :stage_90p, :stage_90, :stage_80, :stage_60, :m3_total, :gem_maxed, :full_equips, :stamina,
                    :saved, :updated, 1)""",
                dict(asdict(report.account), role=key[0], server=key[1], saved=saved_at, updated=now),
            )
            self.conn.executemany(
                """INSERT INTO build_operator_snapshots VALUES (
                    :role, :server, :operator_key, :name, :english, :portrait, :category,
                    :stage, :body_pct, :gear_pct, :potential, :weapon_name, :weapon_potential,
                    :pot_bonus, :rank_score, :active_suit, :active_form, :attack, :main_attr,
                    :main_value, :skill_gap, :forge, :forge_max, :all_forge, :all_max, :achieved)""",
                (dict(asdict(op.score), role=key[0], server=key[1],
                      achieved=reached.get((op.score.operator_key, op.score.rank_score), now))
                 for op in report.operators),
            )

    def build_operator_names(self) -> dict[str, tuple[str, str]]:
        with self._lock:
            return {r[0]: (r[1], r[2]) for r in self.conn.execute(
                "SELECT DISTINCT operator_key, name, english FROM build_operator_snapshots"
            )}

    def list_build_entries(self, roles: Sequence[EndfieldRole], mine: EndfieldRole | None,
                           operator_key: str = "") -> list[BuildEntry]:
        allowed = {(r.role_id, r.server_id) for r in roles}
        own_key = (mine.role_id, mine.server_id) if mine else None
        results = []
        if not allowed:
            return results
        query = "SELECT * FROM build_account_snapshots"
        params = ()
        if operator_key:
            query += " JOIN build_operator_snapshots USING(role_id,server_id)"
            params = (operator_key,)
        query += " WHERE schema_version=1"
        if operator_key:
            query += " AND operator_key=?"
        if len(allowed) <= 900:
            query += " AND role_id IN (" + ",".join("?" for _ in allowed) + ")"
            params += tuple(key[0] for key in allowed)
        with self._lock:
            rows = self.conn.execute(query, params).fetchall()
        for row in rows:
            key = (row["role_id"], row["server_id"])
            if key not in allowed:
                continue
            account = AccountScore(**{f.name: row[f.name] for f in fields(AccountScore)})
            operator = OperatorScore(**{f.name: row[f.name] for f in fields(OperatorScore)}) if operator_key else None
            results.append(BuildEntry(
                account, operator, key == own_key, row["achieved_at"] if operator else 0,
                server_id=row["server_id"],
            ))
        return results

    def replace_operator_catalog(
        self,
        entries: Sequence[OperatorCatalogEntry],
        version: str,
        *,
        updated_at: int | None = None,
        revision: str = "",
    ) -> int:
        normalized: dict[str, OperatorCatalogEntry] = {
            str(entry.operator_key).strip(): entry
            for entry in entries
            if str(entry.operator_key).strip()
        }
        if not normalized:
            raise ValueError("干员目录不能为空")
        current = int(updated_at or time.time())
        with self._lock:
            try:
                self.conn.execute("BEGIN")
                self.conn.execute("DELETE FROM operator_catalog WHERE source = 'akedata'")
                self.conn.executemany(
                    """
                    INSERT INTO operator_catalog(
                        operator_key, source_id, name, rarity, profession, sort_order,
                        source, version, available_cn, available_asia, available_americas_europe,
                        updated_at, standard_pool,
                        profession_order
                    ) VALUES(?, ?, ?, ?, ?, ?, 'akedata', ?, 1, 1, 1, ?, ?, ?)
                    ON CONFLICT(operator_key) DO UPDATE SET
                        source_id = excluded.source_id,
                        name = excluded.name,
                        rarity = excluded.rarity,
                        profession = excluded.profession,
                        sort_order = excluded.sort_order,
                        source = 'akedata',
                        version = excluded.version,
                        available_cn = 1,
                        available_asia = 1,
                        available_americas_europe = 1,
                        updated_at = excluded.updated_at,
                        standard_pool = excluded.standard_pool,
                        profession_order = excluded.profession_order
                    """,
                    [
                        (
                            key,
                            str(entry.source_id or ""),
                            str(entry.name or "未知干员"),
                            max(0, int(entry.rarity)),
                            str(entry.profession or "未知职业"),
                            int(entry.sort_order),
                            str(version or entry.version or ""),
                            current,
                            None if entry.standard_pool is None else int(bool(entry.standard_pool)),
                            int(entry.profession_order),
                        )
                        for key, entry in normalized.items()
                    ],
                )
                if revision:
                    self.conn.execute(
                        """
                        INSERT INTO endfield_meta(key, value, updated_at)
                        VALUES('operator_catalog_revision', ?, ?)
                        ON CONFLICT(key) DO UPDATE SET
                            value = excluded.value,
                            updated_at = excluded.updated_at
                        """,
                        (str(revision), current),
                    )
                self.conn.commit()
            except Exception:
                self.conn.rollback()
                raise
        return len(normalized)

    def list_operator_catalog(self) -> list[OperatorCatalogEntry]:
        with self._lock:
            rows = self.conn.execute(
                """
                SELECT operator_key, source_id, name, rarity, profession, sort_order,
                       source, version, available_cn, available_asia, available_americas_europe,
                       standard_pool, profession_order
                FROM operator_catalog
                ORDER BY rarity DESC, sort_order ASC, operator_key ASC
                """
            ).fetchall()
        return [
            OperatorCatalogEntry(
                operator_key=str(row["operator_key"]),
                source_id=str(row["source_id"]),
                name=str(row["name"]),
                rarity=int(row["rarity"]),
                profession=str(row["profession"]),
                sort_order=int(row["sort_order"]),
                source=str(row["source"]),
                version=str(row["version"]),
                available_cn=bool(row["available_cn"]),
                available_asia=bool(row["available_asia"]),
                available_americas_europe=bool(row["available_americas_europe"]),
                standard_pool=None if row["standard_pool"] is None else bool(row["standard_pool"]),
                profession_order=int(row["profession_order"]),
            )
            for row in rows
        ]

    def replace_operator_snapshot(
        self,
        role: EndfieldRole,
        region: str,
        members: Sequence[OperatorSnapshotMember],
        *,
        fetched_at: int | None = None,
        game_saved_at: int = 0,
    ) -> int:
        normalized = {
            str(member.operator_key).strip(): member
            for member in members
            if str(member.operator_key).strip()
        }
        if not normalized:
            raise ValueError("干员快照不能为空")
        current = int(fetched_at or time.time())
        normalized_region = SERVER_REGIONS.get(str(role.server_id), str(region).casefold())
        roster_fingerprint = hashlib.sha256(
            "\n".join(
                (
                    f"{key}:{member.potential_level}:"
                    f"{member.source_id}:{member.name}:{member.rarity}:{member.profession}"
                )
                for key, member in sorted(normalized.items())
            ).encode("utf-8")
        ).hexdigest()
        with self._lock:
            try:
                self.conn.execute("BEGIN")
                previous = self.conn.execute(
                    """
                    SELECT snapshots.roster_fingerprint, snapshots.operator_count,
                           (
                               SELECT COUNT(*)
                               FROM operator_roster_members AS members
                               WHERE members.role_id = snapshots.role_id
                                 AND members.server_id = snapshots.server_id
                           ) AS stored_member_count
                    FROM operator_roster_snapshots AS snapshots
                    WHERE snapshots.role_id = ? AND snapshots.server_id = ?
                    """,
                    (role.role_id, role.server_id),
                ).fetchone()
                roster_changed = (
                    previous is None
                    or str(previous["roster_fingerprint"] or "") != roster_fingerprint
                    or int(previous["operator_count"] or 0) != len(normalized)
                    or int(previous["stored_member_count"] or 0) != len(normalized)
                )
                self.conn.execute(
                    """
                    INSERT INTO operator_roster_snapshots(
                        role_id, server_id, region, fetched_at, game_saved_at,
                        last_attempt_at, last_error, operator_count,
                        failure_count, next_attempt_at, roster_fingerprint
                    ) VALUES(?, ?, ?, ?, ?, ?, '', ?, 0, 0, ?)
                    ON CONFLICT(role_id, server_id) DO UPDATE SET
                        region = excluded.region,
                        fetched_at = excluded.fetched_at,
                        game_saved_at = excluded.game_saved_at,
                        last_attempt_at = excluded.last_attempt_at,
                        last_error = '',
                        operator_count = excluded.operator_count,
                        failure_count = 0,
                        next_attempt_at = 0,
                        roster_fingerprint = excluded.roster_fingerprint
                    """,
                    (
                        role.role_id,
                        role.server_id,
                        normalized_region,
                        current,
                        max(0, int(game_saved_at)),
                        current,
                        len(normalized),
                        roster_fingerprint,
                    ),
                )
                if roster_changed:
                    self.conn.execute(
                        "DELETE FROM operator_roster_members WHERE role_id = ? AND server_id = ?",
                        (role.role_id, role.server_id),
                    )
                    self.conn.executemany(
                        """
                        INSERT INTO operator_roster_members(
                            role_id, server_id, operator_key, potential_level
                        ) VALUES(?, ?, ?, ?)
                        """,
                        [
                            (
                                role.role_id,
                                role.server_id,
                                key,
                                member.potential_level,
                            )
                            for key, member in normalized.items()
                        ],
                    )
                    self.conn.executemany(
                        """
                        INSERT INTO operator_catalog(
                            operator_key, source_id, name, rarity, profession, sort_order,
                            source, version, available_cn, available_asia, available_americas_europe, updated_at
                        ) VALUES(?, ?, ?, ?, ?, 1000000, 'observed', 'observed', ?, ?, ?, ?)
                        ON CONFLICT(operator_key) DO UPDATE SET
                            source_id = CASE
                                WHEN operator_catalog.source_id = '' THEN excluded.source_id
                                ELSE operator_catalog.source_id
                            END,
                            name = CASE
                                WHEN excluded.name <> '' THEN excluded.name
                                ELSE operator_catalog.name
                            END,
                            rarity = CASE
                                WHEN excluded.rarity > 0 THEN excluded.rarity
                                ELSE operator_catalog.rarity
                            END,
                            profession = CASE
                                WHEN excluded.profession <> '' THEN excluded.profession
                                ELSE operator_catalog.profession
                            END,
                            available_cn = MAX(operator_catalog.available_cn, excluded.available_cn),
                            available_asia = MAX(operator_catalog.available_asia, excluded.available_asia),
                            available_americas_europe = MAX(
                                operator_catalog.available_americas_europe, excluded.available_americas_europe
                            ),
                            updated_at = MAX(operator_catalog.updated_at, excluded.updated_at)
                        WHERE operator_catalog.source = 'observed'
                        """,
                        [
                            (
                                key,
                                str(member.source_id or ""),
                                str(member.name or "未知干员"),
                                max(0, int(member.rarity)),
                                str(member.profession or "未知职业"),
                                int(normalized_region == "cn"),
                                int(normalized_region == "asia"),
                                int(normalized_region == "americas_europe"),
                                current,
                            )
                            for key, member in normalized.items()
                        ],
                    )
                self.conn.commit()
            except Exception:
                self.conn.rollback()
                raise
        return len(normalized)

    def record_operator_snapshot_failure(
        self,
        role: EndfieldRole,
        region: str,
        error: str,
        *,
        attempted_at: int | None = None,
        retry_after_seconds: int = 0,
    ) -> None:
        current = int(attempted_at or time.time())
        next_attempt_at = current + max(0, int(retry_after_seconds))
        normalized_region = SERVER_REGIONS.get(str(role.server_id), str(region).casefold())
        safe_error = " ".join(str(error or "刷新失败").split())[:300]
        with self._lock:
            self.conn.execute(
                """
                INSERT INTO operator_roster_snapshots(
                    role_id, server_id, region, fetched_at, game_saved_at,
                    last_attempt_at, last_error, operator_count,
                    failure_count, next_attempt_at, roster_fingerprint
                ) VALUES(?, ?, ?, 0, 0, ?, ?, 0, 1, ?, '')
                ON CONFLICT(role_id, server_id) DO UPDATE SET
                    region = excluded.region,
                    last_attempt_at = excluded.last_attempt_at,
                    last_error = excluded.last_error,
                    failure_count = operator_roster_snapshots.failure_count + 1,
                    next_attempt_at = excluded.next_attempt_at
                """,
                (
                    role.role_id,
                    role.server_id,
                    normalized_region,
                    current,
                    safe_error,
                    next_attempt_at,
                ),
            )
            self.conn.commit()

    def list_operator_snapshots(
        self,
        role_keys: Iterable[tuple[str, str]] | None = None,
        *,
        include_members: bool = True,
    ) -> list[OperatorRosterSnapshot]:
        allowed = (
            None
            if role_keys is None
            else {(str(server_id), str(role_id)) for server_id, role_id in role_keys}
        )
        if allowed is not None and not allowed:
            return []
        sql_filtered = allowed is not None and len(allowed) <= 400
        where_sql = ""
        params: list[str] = []
        if sql_filtered:
            where_sql = " WHERE " + " OR ".join(
                "(server_id = ? AND role_id = ?)" for _ in allowed
            )
            for server_id, role_id in sorted(allowed):
                params.extend((server_id, role_id))
        with self._lock:
            snapshots = self.conn.execute(
                f"""
                SELECT role_id, server_id, region, fetched_at, game_saved_at,
                       last_attempt_at, last_error, operator_count,
                       failure_count, next_attempt_at, roster_fingerprint
                FROM operator_roster_snapshots
                {where_sql}
                """,
                params,
            ).fetchall()
            member_rows = (
                self.conn.execute(
                    f"""
                    SELECT role_id, server_id, operator_key, potential_level
                    FROM operator_roster_members
                    {where_sql}
                    ORDER BY operator_key
                    """,
                    params,
                ).fetchall()
                if include_members
                else ()
            )
        if allowed is not None and not sql_filtered:
            snapshots = [
                row
                for row in snapshots
                if (str(row["server_id"]), str(row["role_id"])) in allowed
            ]
            member_rows = [
                row
                for row in member_rows
                if (str(row["server_id"]), str(row["role_id"])) in allowed
            ]
        grouped: dict[tuple[str, str], list[OperatorSnapshotMember]] = {}
        for row in member_rows:
            grouped.setdefault((str(row["server_id"]), str(row["role_id"])), []).append(
                OperatorSnapshotMember(
                    operator_key=str(row["operator_key"]),
                    potential_level=(
                        int(row["potential_level"])
                        if row["potential_level"] is not None
                        else None
                    ),
                )
            )
        return [
            OperatorRosterSnapshot(
                role_id=str(row["role_id"]),
                server_id=str(row["server_id"]),
                region=str(row["region"]),
                fetched_at=int(row["fetched_at"]),
                game_saved_at=int(row["game_saved_at"]),
                last_attempt_at=int(row["last_attempt_at"]),
                last_error=str(row["last_error"]),
                operator_count=int(row["operator_count"]),
                failure_count=int(row["failure_count"]),
                next_attempt_at=int(row["next_attempt_at"]),
                roster_fingerprint=str(row["roster_fingerprint"]),
                members=tuple(grouped.get((str(row["server_id"]), str(row["role_id"])), ())),
            )
            for row in snapshots
        ]

    def cleanup_orphan_operator_snapshots(self) -> int:
        with self._lock:
            before = self.conn.total_changes
            self.conn.execute(
                """
                DELETE FROM operator_roster_snapshots
                WHERE NOT EXISTS (
                    SELECT 1 FROM roles
                    WHERE roles.role_id = operator_roster_snapshots.role_id
                      AND roles.server_id = operator_roster_snapshots.server_id
                )
                """
            )
            removed = self.conn.total_changes - before
            self.conn.commit()
        return int(removed)

    def upsert_currency_logs(self, role: EndfieldRole, items: Iterable[Any]) -> int:
        rows = []
        fetched_at = int(time.time())
        for item in items:
            rows.append(
                (
                    str(role.role_id),
                    str(role.server_id),
                    int(getattr(item, "currency_type", 0)),
                    int(getattr(item, "change_type", 0)),
                    str(getattr(item, "change_reason", "") or ""),
                    int(getattr(item, "change_num", 0)),
                    int(getattr(item, "after", 0)),
                    int(getattr(item, "change_time", 0)),
                    int(getattr(item, "seq_id", 0)),
                    fetched_at,
                )
            )
        if not rows:
            return 0
        with self._lock:
            try:
                self.conn.execute("BEGIN")
                self.conn.executemany(
                    """
                    INSERT INTO currency_logs(
                        role_id, server_id, currency_type, change_type, change_reason,
                        change_num, after_balance, change_time, seq_id, fetched_at
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(role_id, server_id, currency_type, seq_id) DO UPDATE SET
                        change_type = excluded.change_type,
                        change_reason = excluded.change_reason,
                        change_num = excluded.change_num,
                        after_balance = excluded.after_balance,
                        change_time = excluded.change_time,
                        fetched_at = excluded.fetched_at
                    """,
                    rows,
                )
                self.conn.commit()
            except Exception:
                self.conn.rollback()
                raise
        return len(rows)

    def record_currency_sync(
        self, role: EndfieldRole, currency_type: int, *, started_at: int,
        items: tuple = (), error: str = "", retry: str = "",
    ) -> None:
        """先保存流水再推进同步时间。旧请求不得覆盖手动刷新或重新绑定后的数据。"""
        key = f"currency:{currency_type}"
        with self._lock:
            current = self.get_role(role.id)
            if current is None or current.credential_id != role.credential_id or (
                current.role_id, current.server_id, current.qq_user_id
            ) != (role.role_id, role.server_id, role.qq_user_id):
                return
            previous = self.get_sync_state(role, key)
            if previous.last_sync_at > started_at or (error and previous.last_sync_at == started_at):
                return
            newest = previous.newest_seq_id
            if not error and items:
                self.upsert_currency_logs(role, items)
                newest = str(max(int(newest or 0), max(item.seq_id for item in items)))
            self.save_sync_state(
                role, key, newest_seq_id=newest, page_cursor=retry, error=error,
                synced_at=previous.last_sync_at if error else started_at,
            )

    def list_currency_logs(
        self,
        role: EndfieldRole,
        currency_types: Sequence[int],
        *,
        start_ts: int | None = None,
        end_ts: int | None = None,
        change_type: int = 0,
    ) -> dict[int, tuple[Any, ...]]:
        requested_types = tuple(dict.fromkeys(int(item) for item in currency_types))
        if not requested_types:
            return {}
        clauses = [
            "role_id = ?",
            "server_id = ?",
            f"currency_type IN ({', '.join('?' for _ in requested_types)})",
        ]
        params: list[Any] = [str(role.role_id), str(role.server_id), *requested_types]
        if start_ts is not None:
            clauses.append("change_time >= ?")
            params.append(int(start_ts))
        if end_ts is not None:
            clauses.append("change_time <= ?")
            params.append(int(end_ts))
        if int(change_type) in {1, 2}:
            clauses.append("change_type = ?")
            params.append(int(change_type))
        with self._lock:
            rows = self.conn.execute(
                f"""
                SELECT currency_type, change_type, change_reason, change_num,
                       after_balance, change_time, seq_id
                FROM currency_logs
                WHERE {' AND '.join(clauses)}
                ORDER BY change_time ASC, seq_id ASC
                """,
                params,
            ).fetchall()
        # Import lazily: account_client imports this store module for the
        # existing role/gacha dataclasses.
        from .client import CurrencyLogItem

        grouped: dict[int, list[CurrencyLogItem]] = {item: [] for item in requested_types}
        for row in rows:
            grouped[int(row["currency_type"])].append(
                CurrencyLogItem(
                    currency_type=int(row["currency_type"]),
                    change_type=int(row["change_type"]),
                    change_reason=str(row["change_reason"] or "0"),
                    change_num=int(row["change_num"]),
                    after=int(row["after_balance"]),
                    change_time=int(row["change_time"]),
                    seq_id=int(row["seq_id"]),
                )
            )
        return {currency_type: tuple(items) for currency_type, items in grouped.items()}

    def set_primary(self, qq_user_id: str, selector: str) -> EndfieldRole | None:
        role = self.resolve_role(qq_user_id, selector)
        if role is None:
            return None
        with self._lock:
            try:
                self.conn.execute("BEGIN")
                self.conn.execute("UPDATE roles SET is_primary = 0 WHERE qq_user_id = ?", (str(qq_user_id),))
                self.conn.execute("UPDATE roles SET is_primary = 1 WHERE id = ?", (role.id,))
                self.conn.commit()
            except Exception:
                self.conn.rollback()
                raise
        return self.get_role(role.id)

    def unbind(self, qq_user_id: str, selector: str) -> EndfieldRole | None:
        role = self.resolve_role(qq_user_id, selector)
        if role is None:
            return None
        with self._lock:
            try:
                self.conn.execute("BEGIN")
                self.conn.execute("DELETE FROM roles WHERE id = ?", (role.id,))
                self.conn.execute(
                    """
                    DELETE FROM operator_roster_snapshots
                    WHERE role_id = ? AND server_id = ?
                      AND NOT EXISTS (
                          SELECT 1 FROM roles
                          WHERE roles.role_id = ? AND roles.server_id = ?
                      )
                    """,
                    (role.role_id, role.server_id, role.role_id, role.server_id),
                )
                self.conn.execute(
                    "DELETE FROM build_account_snapshots WHERE role_id=? AND server_id=? "
                    "AND NOT EXISTS (SELECT 1 FROM roles WHERE role_id=? AND server_id=?)",
                    (role.role_id, role.server_id, role.role_id, role.server_id),
                )
                remaining = self.conn.execute(
                    "SELECT id FROM roles WHERE credential_id = ? LIMIT 1", (role.credential_id,)
                ).fetchone()
                if not remaining:
                    self.conn.execute("DELETE FROM credentials WHERE id = ?", (role.credential_id,))
                if role.is_primary:
                    replacement = self.conn.execute(
                        "SELECT id FROM roles WHERE qq_user_id = ? ORDER BY id LIMIT 1", (str(qq_user_id),)
                    ).fetchone()
                    if replacement:
                        self.conn.execute("UPDATE roles SET is_primary = 1 WHERE id = ?", (replacement["id"],))
                self.conn.commit()
            except Exception:
                self.conn.rollback()
                raise
        return role

    def decrypt_token(self, role: EndfieldRole, cipher: CredentialCipher) -> str:
        with self._lock:
            row = self.conn.execute(
                "SELECT token_nonce, token_ciphertext, token_tag FROM credentials WHERE id = ?",
                (role.credential_id,),
            ).fetchone()
        if row is None:
            raise LookupError("账号凭据不存在")
        return cipher.decrypt(EncryptedCredential(row["token_nonce"], row["token_ciphertext"], row["token_tag"]))

    def insert_gacha_records(self, records: Iterable[GachaRecord]) -> int:
        """写入官方记录（抽取与赠礼），返回新增的抽取条数。

        已有的行按官方最新返回更新。同一卡池同一流水号上，已存的 kind 与新来的不同时不覆盖、只记日志，
        免得赠礼与抽取撞号时把抽取冲掉。带 ``raw`` 的记录同时写入 ``gacha_record_raw``。
        """
        now = int(time.time())
        records = tuple(records)
        if not records:
            return 0
        groups: dict[tuple[str, str, str], dict[str, GachaRecord]] = {}
        for record in records:
            groups.setdefault((record.role_id, record.server_id, record.pool_id), {})[record.seq_id] = record
        inserted = 0
        with self._lock:
            try:
                self.conn.execute("BEGIN")
                for identity, by_seq in groups.items():
                    sequences = tuple(by_seq)
                    stored: dict[str, sqlite3.Row] = {}
                    for offset in range(0, len(sequences), 400):
                        batch = sequences[offset : offset + 400]
                        placeholders = ",".join("?" for _ in batch)
                        for row in self.conn.execute(
                            "SELECT seq_id, gacha_ts, kind FROM gacha_records WHERE role_id=? "
                            "AND server_id=? AND pool_id=? AND seq_id IN ("
                            + placeholders
                            + ")",
                            (*identity, *batch),
                        ).fetchall():
                            stored[str(row["seq_id"])] = row
                    for seq_id, record in by_seq.items():
                        row = stored.get(seq_id)
                        if row is None:
                            inserted += record.kind == GACHA_DRAW
                            continue
                        if str(row["kind"]) != record.kind:
                            logger.warning(
                                "[endfield] gacha kind collision pool={} seq={} stored={} new={}; kept stored row",
                                identity[2], seq_id, row["kind"], record.kind,
                            )
                        elif abs(int(row["gacha_ts"]) - int(record.gacha_ts)) > 86_400:
                            # 碰撞探针：同 poolId 复刻若重置 seqId，会命中唯一键覆盖旧行；只记日志。
                            logger.warning(
                                "[endfield] gacha seq collision pool={} seq={} stored_ts={} new_ts={}",
                                identity[2], seq_id, int(row["gacha_ts"]), int(record.gacha_ts),
                            )
                self.conn.executemany(
                    """
                    INSERT INTO gacha_records(
                        role_id, server_id, pool_id, pool_name, pool_type, seq_id, gacha_ts,
                        item_id, item_name, rarity, item_type, weapon_type, is_new, is_free,
                        pool_version, created_at, kind, name_text, gacha_ts_ms, gift_reward_label
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(role_id, server_id, pool_id, seq_id) DO UPDATE SET
                        pool_name = excluded.pool_name,
                        pool_type = excluded.pool_type,
                        gacha_ts = excluded.gacha_ts,
                        item_id = excluded.item_id,
                        item_name = excluded.item_name,
                        rarity = excluded.rarity,
                        item_type = excluded.item_type,
                        weapon_type = excluded.weapon_type,
                        is_new = excluded.is_new,
                        is_free = excluded.is_free,
                        pool_version = excluded.pool_version,
                        name_text = excluded.name_text,
                        gacha_ts_ms = excluded.gacha_ts_ms,
                        gift_reward_label = excluded.gift_reward_label,
                        source = 'official'
                    WHERE gacha_records.kind = excluded.kind
                    """,
                    [
                        (
                            record.role_id,
                            record.server_id,
                            record.pool_id,
                            record.pool_name,
                            record.pool_type,
                            record.seq_id,
                            int(record.gacha_ts),
                            record.item_id,
                            record.item_name,
                            int(record.rarity),
                            record.item_type,
                            record.weapon_type,
                            1 if record.is_new else 0,
                            1 if record.is_free else 0,
                            int(record.pool_version or 0),
                            now,
                            record.kind,
                            record.name_text,
                            int(record.gacha_ts_ms or 0),
                            record.gift_reward_label,
                        )
                        for record in records
                    ],
                )
                self.conn.executemany(
                    """
                    INSERT INTO gacha_record_raw(record_id, raw)
                    SELECT id, ? FROM gacha_records
                    WHERE role_id = ? AND server_id = ? AND pool_id = ? AND seq_id = ? AND kind = ?
                    ON CONFLICT(record_id) DO UPDATE SET raw = excluded.raw
                    """,
                    [
                        (record.raw, record.role_id, record.server_id, record.pool_id, record.seq_id, record.kind)
                        for record in records
                        if record.raw
                    ],
                )
                self.conn.commit()
            except BaseException:
                self.conn.rollback()
                raise
        return inserted

    def import_gacha_records(self, records: Iterable[GachaRecord]) -> tuple[int, int]:
        """写入导入的记录（source=import），已有的同卡池同流水号一律不动。返回新增的 (抽取, 赠礼) 条数。

        官方同步之后遇到同一条会照常覆盖并改回 official，所以官方记录始终优先。
        """
        now = int(time.time())
        draws = gifts = 0
        with self._lock:
            try:
                self.conn.execute("BEGIN")
                for record in records:
                    cursor = self.conn.execute(
                        """
                        INSERT INTO gacha_records(
                            role_id, server_id, pool_id, pool_name, pool_type, seq_id, gacha_ts,
                            item_id, item_name, rarity, item_type, weapon_type, is_new, is_free,
                            pool_version, created_at, kind, name_text, gacha_ts_ms, gift_reward_label, source
                        ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, 'import')
                        ON CONFLICT(role_id, server_id, pool_id, seq_id) DO NOTHING
                        """,
                        (
                            record.role_id, record.server_id, record.pool_id, record.pool_name, record.pool_type,
                            record.seq_id, int(record.gacha_ts), record.item_id, record.item_name, int(record.rarity),
                            record.item_type, record.weapon_type, 1 if record.is_new else 0, 1 if record.is_free else 0,
                            now, record.kind, record.name_text, int(record.gacha_ts_ms or 0), record.gift_reward_label,
                        ),
                    )
                    if cursor.rowcount:
                        if record.kind == GACHA_DRAW:
                            draws += 1
                        else:
                            gifts += 1
                self.conn.commit()
            except BaseException:
                self.conn.rollback()
                raise
        return draws, gifts

    def get_sync_state(self, role: EndfieldRole, stream_key: str) -> SyncState:
        with self._lock:
            row = self.conn.execute(
                "SELECT * FROM sync_states WHERE role_id = ? AND server_id = ? AND stream_key = ?",
                (role.role_id, role.server_id, stream_key),
            ).fetchone()
        if row is None:
            return SyncState(role.role_id, role.server_id, stream_key)
        return SyncState(**dict(row))

    def set_gacha_pool_total(self, role: EndfieldRole, pool_id: str, total_count: int) -> None:
        total = max(0, int(total_count))
        with self._lock:
            self.conn.execute(
                """
                INSERT INTO gacha_pool_totals(role_id, server_id, pool_id, total_count, updated_at)
                VALUES(?, ?, ?, ?, ?)
                ON CONFLICT(role_id, server_id, pool_id) DO UPDATE SET
                    total_count = excluded.total_count,
                    updated_at = excluded.updated_at
                """,
                (role.role_id, role.server_id, str(pool_id), total, int(time.time())),
            )
            self.conn.commit()

    def list_gacha_pool_totals(self, role: EndfieldRole) -> dict[str, int]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT pool_id, total_count FROM gacha_pool_totals WHERE role_id = ? AND server_id = ?",
                (role.role_id, role.server_id),
            ).fetchall()
        return {str(row["pool_id"]): max(0, int(row["total_count"])) for row in rows}

    def replace_xhh_gacha_import(self, role: EndfieldRole, imported: XhhGachaImport) -> None:
        if str(imported.source_uid).strip() != role.role_id:
            raise ValueError("小黑盒绑定的终末地 UID 与当前角色不一致。")
        imported_at = int(imported.imported_at or time.time())
        with self._lock:
            try:
                self.conn.execute("BEGIN")
                identity = (role.role_id, role.server_id)
                self.conn.execute(
                    """
                    INSERT INTO xhh_gacha_imports(
                        role_id, server_id, source_uid, nickname, total_count, imported_at
                    ) VALUES(?, ?, ?, ?, ?, ?)
                    ON CONFLICT(role_id, server_id) DO UPDATE SET
                        source_uid = excluded.source_uid,
                        nickname = excluded.nickname,
                        total_count = excluded.total_count,
                        imported_at = excluded.imported_at
                    """,
                    (*identity, imported.source_uid, imported.nickname, max(0, int(imported.total_count)), imported_at),
                )
                self.conn.execute(
                    "DELETE FROM xhh_gacha_pools WHERE role_id = ? AND server_id = ?", identity
                )
                self.conn.execute(
                    "DELETE FROM xhh_gacha_six_stars WHERE role_id = ? AND server_id = ?", identity
                )
                self.conn.executemany(
                    """
                    INSERT INTO xhh_gacha_pools(
                        role_id, server_id, pool_id, pool_name, pool_type, item_type,
                        total_count, current_count, free_count, latest_ts, is_current, sort_order
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            *identity, item.pool_id, item.pool_name, item.pool_type, item.item_type,
                            max(0, int(item.total_count)), max(0, int(item.current_count)),
                            max(0, int(item.free_count)), max(0, int(item.latest_ts)),
                            1 if item.is_current else 0, int(item.sort_order),
                        )
                        for item in imported.pools
                    ],
                )
                self.conn.executemany(
                    """
                    INSERT INTO xhh_gacha_six_stars(
                        role_id, server_id, pool_id, unique_key, item_name, item_type,
                        gacha_ts, interval, pool_position, item_id, miss_up, is_free
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            *identity, item.pool_id, item.unique_key, item.item_name, item.item_type,
                            max(0, int(item.gacha_ts)), max(0, int(item.interval)),
                            max(0, int(item.pool_position)), item.item_id, 1 if item.miss_up else 0,
                            1 if item.is_free else 0,
                        )
                        for item in imported.six_stars
                    ],
                )
                self.conn.commit()
            except Exception:
                self.conn.rollback()
                raise

    def get_xhh_gacha_import(self, role: EndfieldRole) -> XhhGachaImport | None:
        identity = (role.role_id, role.server_id)
        with self._lock:
            header = self.conn.execute(
                "SELECT * FROM xhh_gacha_imports WHERE role_id = ? AND server_id = ?", identity
            ).fetchone()
            if header is None:
                return None
            pool_rows = self.conn.execute(
                """
                SELECT * FROM xhh_gacha_pools
                WHERE role_id = ? AND server_id = ?
                ORDER BY CASE WHEN sort_order >= 0 THEN 0 ELSE 1 END,
                         sort_order ASC, latest_ts DESC, pool_name
                """,
                identity,
            ).fetchall()
            six_rows = self.conn.execute(
                "SELECT * FROM xhh_gacha_six_stars WHERE role_id = ? AND server_id = ? ORDER BY gacha_ts DESC, rowid DESC",
                identity,
            ).fetchall()
        pools = tuple(
            XhhGachaPool(
                pool_id=str(row["pool_id"]), pool_name=str(row["pool_name"]),
                pool_type=str(row["pool_type"]), item_type=str(row["item_type"]),
                total_count=max(0, int(row["total_count"])),
                current_count=max(0, int(row["current_count"])),
                free_count=max(0, int(row["free_count"])), latest_ts=max(0, int(row["latest_ts"])),
                is_current=bool(row["is_current"]),
                sort_order=int(row["sort_order"]),
            )
            for row in pool_rows
        )
        six_stars = tuple(
            XhhSixStar(
                pool_id=str(row["pool_id"]), unique_key=str(row["unique_key"]),
                item_name=str(row["item_name"]), item_type=str(row["item_type"]),
                gacha_ts=max(0, int(row["gacha_ts"])), interval=max(0, int(row["interval"])),
                pool_position=max(0, int(row["pool_position"])), item_id=str(row["item_id"]),
                miss_up=bool(row["miss_up"]),
                is_free=bool(row["is_free"]),
            )
            for row in six_rows
        )
        return XhhGachaImport(
            source_uid=str(header["source_uid"]), nickname=str(header["nickname"]),
            total_count=max(0, int(header["total_count"])), imported_at=int(header["imported_at"]),
            pools=pools, six_stars=six_stars,
        )

    def save_sync_state(
        self,
        role: EndfieldRole,
        stream_key: str,
        *,
        newest_seq_id: str = "",
        page_cursor: str = "",
        error: str = "",
        synced_at: int | None = None,
    ) -> None:
        with self._lock:
            self.conn.execute(
                """
                INSERT INTO sync_states(
                    role_id, server_id, stream_key, newest_seq_id, page_cursor, last_sync_at, last_error
                ) VALUES(?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(role_id, server_id, stream_key) DO UPDATE SET
                    newest_seq_id = excluded.newest_seq_id,
                    page_cursor = excluded.page_cursor,
                    last_sync_at = excluded.last_sync_at,
                    last_error = excluded.last_error
                """,
                (
                    role.role_id, role.server_id, stream_key, newest_seq_id, page_cursor,
                    int(time.time() if synced_at is None else synced_at), str(error or "")[:240],
                ),
            )
            self.conn.commit()

    def add_settlement_snapshots(
        self,
        snapshots: Iterable[SettlementSnapshot],
        *,
        retention_seconds: int = 30 * 24 * 60 * 60,
        now: int | None = None,
    ) -> int:
        rows = list(snapshots)
        if not rows:
            return 0
        current = int(now or time.time())
        with self._lock:
            before = self.conn.total_changes
            self.conn.executemany(
                """
                INSERT OR IGNORE INTO settlement_snapshots(
                    role_id, server_id, settlement_id, settlement_level,
                    money_max, officer_signature, remain_money, captured_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        row.role_id,
                        row.server_id,
                        row.settlement_id,
                        max(0, int(row.settlement_level)),
                        max(0, int(row.money_max)),
                        str(row.officer_signature or ""),
                        max(0, int(row.remain_money)),
                        int(row.captured_at),
                    )
                    for row in rows
                ],
            )
            inserted = self.conn.total_changes - before
            self.conn.execute(
                "DELETE FROM settlement_snapshots WHERE captured_at < ?",
                (current - max(60, int(retention_seconds)),),
            )
            self.conn.commit()
        return int(inserted)

    def list_settlement_snapshots(
        self,
        role_id: str,
        server_id: str,
        settlement_id: str,
        *,
        since: int = 0,
    ) -> list[SettlementSnapshot]:
        with self._lock:
            rows = self.conn.execute(
                """
                SELECT role_id, server_id, settlement_id, settlement_level,
                       money_max, officer_signature, remain_money, captured_at
                FROM settlement_snapshots
                WHERE role_id = ? AND server_id = ? AND settlement_id = ?
                  AND captured_at >= ?
                ORDER BY captured_at ASC
                """,
                (str(role_id), str(server_id), str(settlement_id), max(0, int(since))),
            ).fetchall()
        return [SettlementSnapshot(**dict(row)) for row in rows]

    def list_sync_states(self, role: EndfieldRole, *, gacha_only: bool = False) -> list[SyncState]:
        scope = " AND (stream_key LIKE 'char:%' OR stream_key LIKE 'weapon:%')" if gacha_only else ""
        with self._lock:
            rows = self.conn.execute(
                f"SELECT * FROM sync_states WHERE role_id = ? AND server_id = ?{scope} ORDER BY stream_key",
                (role.role_id, role.server_id),
            ).fetchall()
        return [SyncState(**dict(row)) for row in rows]

    def list_gacha_records(
        self,
        role: EndfieldRole,
        *,
        page: int = 1,
        page_size: int = 20,
        pool_filter: str = "",
        limit: int | None = None,
    ) -> list[GachaRecord]:
        sql = "SELECT * FROM gacha_records WHERE role_id = ? AND server_id = ? AND kind = 'draw' AND item_id <> ''"
        params: list[object] = [role.role_id, role.server_id]
        if pool_filter:
            sql += " AND (pool_name LIKE ? OR pool_id = ? OR pool_type LIKE ?)"
            like = f"%{pool_filter}%"
            params.extend([like, pool_filter, like])
        sql += " ORDER BY gacha_ts DESC, id DESC"
        size = int(limit or page_size)
        sql += " LIMIT ? OFFSET ?"
        params.extend([size, 0 if limit else (max(1, page) - 1) * page_size])
        with self._lock:
            rows = self.conn.execute(sql, tuple(params)).fetchall()
        return [self._gacha_record(row) for row in rows]

    def list_gacha_events(self, role: EndfieldRole) -> list[GachaRecord]:
        """抽取与赠礼全部记录（导出用），按写入顺序。统计、保底一律用 ``list_gacha_records``（只含抽取）。"""
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM gacha_records WHERE role_id = ? AND server_id = ? ORDER BY id",
                (role.role_id, role.server_id),
            ).fetchall()
        return [self._gacha_record(row) for row in rows]

    def count_gacha_records(self, role: EndfieldRole, pool_filter: str = "") -> int:
        sql = "SELECT COUNT(*) AS count FROM gacha_records WHERE role_id = ? AND server_id = ? AND kind = 'draw' AND item_id <> ''"
        params: list[object] = [role.role_id, role.server_id]
        if pool_filter:
            sql += " AND (pool_name LIKE ? OR pool_id = ? OR pool_type LIKE ?)"
            like = f"%{pool_filter}%"
            params.extend([like, pool_filter, like])
        with self._lock:
            return int(self.conn.execute(sql, tuple(params)).fetchone()["count"])

    # --- 挑战记录快照（影拓丰碑 / 战争回响） ---------------------------------

    def replace_challenge_snapshot(
        self,
        role_id: str,
        server_id: str,
        family: str,
        records: Sequence[ChallengeRecordRow],
        *,
        fetched_at: int | None = None,
    ) -> bool:
        """整族覆盖写一次抓取的挑战记录。

        只有 fetched_at 不比库里旧时才写，避免搭便车的旧响应覆盖后台批次刚
        写入的新数据；返回是否真的写入。
        """
        current = int(fetched_at or time.time())
        key = (str(role_id), str(server_id), str(family))
        rows = [
            (
                key[0],
                key[1],
                key[2],
                str(item.activity_id or ""),
                str(item.activity_name or ""),
                str(item.scope_id or ""),
                str(item.scope_name or ""),
                str(item.stage_id or ""),
                str(item.stage_name or ""),
                int(item.activity_start_ts or 0),
                int(item.activity_end_ts or 0),
                int(item.scope_start_ts or 0),
                int(item.scope_end_ts or 0),
                str(item.difficulty or ""),
                1 if item.passed else 0,
                int(item.record_ts or 0),
                int(item.pass_time or 0),
                int(item.first_pass_ts or 0),
            )
            for item in records
            if str(item.stage_id or "").strip() and str(item.difficulty or "").strip()
        ]
        with self._lock:
            try:
                self.conn.execute("BEGIN")
                previous = self.conn.execute(
                    "SELECT fetched_at FROM challenge_snapshots "
                    "WHERE role_id = ? AND server_id = ? AND family = ?",
                    key,
                ).fetchone()
                if previous is not None and int(previous["fetched_at"] or 0) > current:
                    self.conn.execute("ROLLBACK")
                    return False
                self.conn.execute(
                    """
                    INSERT INTO challenge_snapshots(
                        role_id, server_id, family, fetched_at, last_attempt_at,
                        last_error, failure_count, next_attempt_at, record_count
                    ) VALUES (?, ?, ?, ?, ?, '', 0, 0, ?)
                    ON CONFLICT(role_id, server_id, family) DO UPDATE SET
                        fetched_at = excluded.fetched_at,
                        last_attempt_at = excluded.last_attempt_at,
                        last_error = '',
                        failure_count = 0,
                        next_attempt_at = 0,
                        record_count = excluded.record_count
                    """,
                    (*key, current, current, len(rows)),
                )
                self.conn.execute(
                    "DELETE FROM challenge_record_members "
                    "WHERE role_id = ? AND server_id = ? AND family = ?",
                    key,
                )
                self.conn.execute(
                    "DELETE FROM challenge_records "
                    "WHERE role_id = ? AND server_id = ? AND family = ?",
                    key,
                )
                if rows:
                    self.conn.executemany(
                        """
                        INSERT OR REPLACE INTO challenge_records(
                            role_id, server_id, family, activity_id, activity_name,
                            scope_id, scope_name, stage_id, stage_name,
                            activity_start_ts, activity_end_ts,
                            scope_start_ts, scope_end_ts, difficulty,
                            passed, record_ts, pass_time, first_pass_ts
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        rows,
                    )
                    member_rows = [
                        (
                            key[0],
                            key[1],
                            key[2],
                            str(item.activity_id or ""),
                            str(item.scope_id or ""),
                            str(item.stage_id or ""),
                            str(item.difficulty or ""),
                            int(member.slot),
                            str(member.operator_key or ""),
                            int(member.level or 0),
                            int(member.potential or 0),
                        )
                        for item in records
                        if str(item.stage_id or "").strip() and str(item.difficulty or "").strip()
                        for member in item.members
                        if str(member.operator_key or "").strip()
                    ]
                    if member_rows:
                        self.conn.executemany(
                            """
                            INSERT OR REPLACE INTO challenge_record_members(
                                role_id, server_id, family, activity_id, scope_id,
                                stage_id, difficulty, slot, operator_key, level, potential
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            member_rows,
                        )
                self.conn.commit()
                return True
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

    def mark_challenge_failure(
        self,
        role_id: str,
        server_id: str,
        family: str,
        *,
        error: str = "",
        attempted_at: int | None = None,
        next_attempt_at: int = 0,
    ) -> None:
        current = int(attempted_at or time.time())
        with self._lock:
            self.conn.execute(
                """
                INSERT INTO challenge_snapshots(
                    role_id, server_id, family, fetched_at, last_attempt_at,
                    last_error, failure_count, next_attempt_at, record_count
                ) VALUES (?, ?, ?, 0, ?, ?, 1, ?, 0)
                ON CONFLICT(role_id, server_id, family) DO UPDATE SET
                    last_attempt_at = excluded.last_attempt_at,
                    last_error = excluded.last_error,
                    failure_count = challenge_snapshots.failure_count + 1,
                    next_attempt_at = excluded.next_attempt_at
                """,
                (
                    str(role_id),
                    str(server_id),
                    str(family),
                    current,
                    str(error or ""),
                    int(next_attempt_at or 0),
                ),
            )
            self.conn.commit()

    def list_challenge_snapshots(
        self,
        role_keys: Iterable[tuple[str, str]] | None = None,
        *,
        family: str | None = None,
    ) -> list[ChallengeSnapshotState]:
        allowed = (
            None
            if role_keys is None
            else {(str(role_id), str(server_id)) for role_id, server_id in role_keys}
        )
        if allowed is not None and not allowed:
            return []
        where: list[str] = []
        params: list[object] = []
        if family:
            where.append("family = ?")
            params.append(str(family))
        with self._lock:
            rows = self.conn.execute(
                "SELECT role_id, server_id, family, fetched_at, last_attempt_at, "
                "last_error, failure_count, next_attempt_at, record_count "
                "FROM challenge_snapshots"
                + (" WHERE " + " AND ".join(where) if where else ""),
                tuple(params),
            ).fetchall()
        states: list[ChallengeSnapshotState] = []
        for row in rows:
            identity = (str(row["role_id"]), str(row["server_id"]))
            if allowed is not None and identity not in allowed:
                continue
            states.append(
                ChallengeSnapshotState(
                    role_id=str(row["role_id"]),
                    server_id=str(row["server_id"]),
                    family=str(row["family"]),
                    fetched_at=int(row["fetched_at"] or 0),
                    last_attempt_at=int(row["last_attempt_at"] or 0),
                    last_error=str(row["last_error"] or ""),
                    failure_count=int(row["failure_count"] or 0),
                    next_attempt_at=int(row["next_attempt_at"] or 0),
                    record_count=int(row["record_count"] or 0),
                )
            )
        return states

    def list_challenge_member_rows(
        self,
        family: str,
        role_keys: Iterable[tuple[str, str]] | None = None,
    ) -> list[ChallengeMemberRow]:
        allowed = (
            None
            if role_keys is None
            else {(str(role_id), str(server_id)) for role_id, server_id in role_keys}
        )
        if allowed is not None and not allowed:
            return []
        with self._lock:
            rows = self.conn.execute(
                """
                SELECT records.role_id, records.server_id, records.activity_id,
                       records.activity_name, records.scope_id, records.scope_name,
                       records.stage_id, records.stage_name, records.difficulty,
                       records.activity_start_ts, records.activity_end_ts,
                       records.scope_start_ts, records.scope_end_ts,
                       records.passed, records.record_ts, records.pass_time,
                       members.slot, members.operator_key
                FROM challenge_records AS records
                JOIN challenge_record_members AS members
                  ON members.role_id = records.role_id
                 AND members.server_id = records.server_id
                 AND members.family = records.family
                 AND members.activity_id = records.activity_id
                 AND members.scope_id = records.scope_id
                 AND members.stage_id = records.stage_id
                 AND members.difficulty = records.difficulty
                WHERE records.family = ? AND records.passed = 1
                ORDER BY records.record_ts DESC
                """,
                (str(family),),
            ).fetchall()
        return [
            ChallengeMemberRow(
                role_id=str(row["role_id"]),
                server_id=str(row["server_id"]),
                activity_id=str(row["activity_id"] or ""),
                activity_name=str(row["activity_name"] or ""),
                scope_id=str(row["scope_id"] or ""),
                scope_name=str(row["scope_name"] or ""),
                stage_id=str(row["stage_id"] or ""),
                stage_name=str(row["stage_name"] or ""),
                difficulty=str(row["difficulty"] or ""),
                activity_start_ts=int(row["activity_start_ts"] or 0),
                activity_end_ts=int(row["activity_end_ts"] or 0),
                scope_start_ts=int(row["scope_start_ts"] or 0),
                scope_end_ts=int(row["scope_end_ts"] or 0),
                passed=bool(row["passed"]),
                record_ts=int(row["record_ts"] or 0),
                pass_time=int(row["pass_time"] or 0),
                slot=int(row["slot"] or 0),
                operator_key=str(row["operator_key"] or ""),
            )
            for row in rows
            if allowed is None or (str(row["role_id"]), str(row["server_id"])) in allowed
        ]

    def list_challenge_stage_rows(
        self,
        family: str,
        role_keys: Iterable[tuple[str, str]] | None = None,
    ) -> list[ChallengeMemberRow]:
        """列出快照里出现过的关卡(不要求有最佳记录)。

        聚合只能看到"有人打过"的关卡,轮换里没被通关的关卡会整块消失。
        这里按写入顺序(即官方响应顺序)给出关卡清单,缺成员的用 slot=-1 占位。
        """
        allowed = (
            None
            if role_keys is None
            else {(str(role_id), str(server_id)) for role_id, server_id in role_keys}
        )
        if allowed is not None and not allowed:
            return []
        with self._lock:
            rows = self.conn.execute(
                """
                SELECT role_id, server_id, activity_id, activity_name,
                       scope_id, scope_name, stage_id, stage_name, difficulty,
                       activity_start_ts, activity_end_ts,
                       scope_start_ts, scope_end_ts, passed, record_ts, pass_time
                FROM challenge_records
                WHERE family = ?
                ORDER BY rowid
                """,
                (str(family),),
            ).fetchall()
        return [
            ChallengeMemberRow(
                role_id=str(row["role_id"]),
                server_id=str(row["server_id"]),
                activity_id=str(row["activity_id"] or ""),
                activity_name=str(row["activity_name"] or ""),
                scope_id=str(row["scope_id"] or ""),
                scope_name=str(row["scope_name"] or ""),
                stage_id=str(row["stage_id"] or ""),
                stage_name=str(row["stage_name"] or ""),
                difficulty=str(row["difficulty"] or ""),
                activity_start_ts=int(row["activity_start_ts"] or 0),
                activity_end_ts=int(row["activity_end_ts"] or 0),
                scope_start_ts=int(row["scope_start_ts"] or 0),
                scope_end_ts=int(row["scope_end_ts"] or 0),
                passed=bool(row["passed"]),
                record_ts=int(row["record_ts"] or 0),
                pass_time=int(row["pass_time"] or 0),
                slot=-1,
                operator_key="",
            )
            for row in rows
            if allowed is None or (str(row["role_id"]), str(row["server_id"])) in allowed
        ]

    def cleanup_orphan_challenge_snapshots(self) -> int:
        with self._lock:
            cursor = self.conn.execute(
                """
                DELETE FROM challenge_snapshots
                WHERE NOT EXISTS (
                    SELECT 1 FROM roles
                    WHERE roles.role_id = challenge_snapshots.role_id
                      AND roles.server_id = challenge_snapshots.server_id
                )
                """
            )
            self.conn.commit()
            return int(cursor.rowcount or 0)

    @staticmethod
    def _role(row: sqlite3.Row) -> EndfieldRole:
        return EndfieldRole(
            id=int(row["id"]), credential_id=int(row["credential_id"]), qq_user_id=str(row["qq_user_id"]),
            binding_uid=str(row["binding_uid"]), role_id=str(row["role_id"]), server_id=str(row["server_id"]),
            nickname=str(row["nickname"]), server_name=str(row["server_name"]),
            is_primary=bool(row["is_primary"]),
            channel_name=str(row["channel_name"]) if "channel_name" in row.keys() else "",
        )

    @staticmethod
    def _gacha_record(row: sqlite3.Row) -> GachaRecord:
        return GachaRecord(
            role_id=str(row["role_id"]), server_id=str(row["server_id"]), pool_id=str(row["pool_id"]),
            pool_name=str(row["pool_name"]), pool_type=str(row["pool_type"]), seq_id=str(row["seq_id"]),
            gacha_ts=int(row["gacha_ts"]), item_id=str(row["item_id"]), item_name=str(row["item_name"]),
            rarity=int(row["rarity"]), item_type=str(row["item_type"]), weapon_type=str(row["weapon_type"]),
            is_new=bool(row["is_new"]), is_free=bool(row["is_free"]),
            pool_version=int(row["pool_version"] or 0) if "pool_version" in row.keys() else 0,
            kind=str(row["kind"]), name_text=str(row["name_text"]), gacha_ts_ms=int(row["gacha_ts_ms"] or 0),
            gift_reward_label=str(row["gift_reward_label"]),
        )
