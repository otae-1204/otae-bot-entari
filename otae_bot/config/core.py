"""Core (non-plugin) settings: the ``otae:`` section at the root of ``entari.yml``.

Entari's own ``basic:`` section keeps what Entari defines (connections, prefix,
superusers, log); everything the bot core itself needs lives here. Plugin settings
live under ``plugins: plugins.<目录名>:`` and are declared next to each plugin.
"""

from __future__ import annotations

from typing import Literal

from .model import Settings, _warn, field


class LlmSettings(Settings):
    """通用 LLM 配置（部署诊断等；HYW 选择 config_source: llm 时也用这一组）"""

    api_key: str = field(default="", description="API Key（密钥），填 \"${{ env.LLM_API_KEY :- }}\"")
    base_url: str = field(default="", description="OpenAI 兼容接口基址；留空 = https://api.deepseek.com")
    model: str = field(default="", description="模型名；留空 = deepseek-v4-flash")


class HttpAssetSettings(Settings):
    """素材通道（图片/图标/头像），见 docs/development/http_asset_lane.md；留空的项用内置默认值"""

    connect_timeout: float | None = field(default=None, description="连接超时秒数（默认 4）")
    read_timeout: float | None = field(default=None, description="读超时秒数（默认 10）")
    retries: int | None = field(default=None, description="失败重试次数（默认 1）")
    concurrency: int | None = field(default=None, description="总并发（默认 8）")
    breaker_threshold: int | None = field(default=None, description="同一主机连续几次连接失败后熔断（默认 3；0 = 关闭）")
    breaker_cooldown: float | None = field(default=None, description="熔断冷却秒数（默认 300）")
    render_budget: float | None = field(default=None, description="每张卡素材准备总预算秒数（默认 25；0 = 不限时）")
    proxy: str | None = field(default=None, description="素材代理，如 http://127.0.0.1:7897（默认不走代理）")
    proxy_hosts: str | None = field(default=None, description="只让这些主机走素材代理，逗号分隔，支持 *.example.com")
    proxy_mode: str | None = field(default=None, description="fallback（默认，直连失败才走代理）或 always")
    direct_cooldown: float | None = field(default=None, description="fallback 下直连失败后多少秒内直接走代理（默认 300）")
    trust_env: bool | None = field(default=None, description="素材客户端是否读取 HTTP(S)_PROXY / NO_PROXY（默认 false）")
    host_rewrite: str | None = field(default=None, description="主机改写，如 源主机=目标主机,源2=目标2（默认关闭）")
    host_max_age: str | None = field(default=None, description="按主机后缀的磁盘缓存新鲜期，如 hycdn.cn=604800；off = 全部 600s")
    host_concurrency: str | None = field(default=None, description="按主机后缀的并发上限，如 hycdn.cn=4,fz.wiki=2；off = 只受总并发限制")
    hard_deadline: float | None = field(default=None, description="后台续传超过多少秒仍未完成才取消（默认 180）")
    queue_limit: int | None = field(default=None, description="未完成下载超过多少个时丢弃新的预取（默认 2000）")
    prefetch: bool | None = field(default=None, description="是否预取最近用过的素材（默认 true）")
    prefetch_daily_mb: int | None = field(default=None, description="预取每日流量上限 MB（默认 300，北京时间按天）")


class HttpCacheSettings(Settings):
    """共享 HTTP 客户端的内存与磁盘缓存预算"""

    api_mib: int = field(default=8, description="API 响应内存缓存 MiB")
    table_mib: int = field(default=64, description="数据表内存缓存 MiB")
    i18n_mib: int = field(default=64, description="I18n 文本表常驻内存 MiB")
    asset_mib: int = field(default=64, description="小图内存缓存 MiB")
    asset_large_entry_kib: int = field(default=1024, description="超过这个体积 (KiB) 的图有磁盘副本时不进内存")
    public_image_path: str = field(default="data/cache/public-images-v1.sqlite3", description="公共图片磁盘缓存文件")
    public_image_mib: int = field(default=256, description="公共图片磁盘缓存上限 MiB（0 = 不缓存）")
    public_table_path: str = field(default="data/cache/akedata-tables-v1.sqlite3", description="公共数据表磁盘缓存文件")
    public_table_mib: int = field(default=256, description="公共数据表磁盘缓存上限 MiB（0 = 不缓存）")


class BrowserSettings(Settings):
    """出图用的共享浏览器"""

    concurrency: int = field(default=3, description="同一浏览器同时渲染几张图（1–4；每多一张约多占 150–300 MB 内存）")
    idle_seconds: float = field(default=180.0, description="共享浏览器连续闲置多少秒后自动关闭以释放内存（0 = 不自动关闭）")


class RenderSettings(Settings):
    """出图服务（Afterglow Frame render-server，独立常驻进程），见 docs/operations/render_server.md"""

    url: str = field(
        default="http://127.0.0.1:41770",
        description="render-server 地址；留空 = 不用新出图管线。Windows 上端口避开 49152–65535",
    )
    timeout: float = field(default=30.0, description="单次出图等待秒数（不含连接）")
    connect_timeout: float = field(default=2.0, description="连接超时秒数；连不上时 SDK 会退避重试 2 次")


class MediaSettings(Settings):
    """媒体发送（图片、语音、视频、文件）"""

    shared_filesystem: bool = field(
        default=False,
        description="OneBot 接入端（LLBot）与 bot 在同一台机器、以同一用户运行时设 true：上传的图片以 file:// 路径交给它，省去 base64；默认 false。LLBot 无头协议（--protocol=linux）下不要开：它收到 file:// 图片会卡住",
    )
    webp_above_kb: int = field(
        default=0,
        description="发出的 PNG 超过多少 KB 时改为无损 WebP（像素不变、体积更小；转换后不小于原图 90% 则仍发 PNG）；0 = 关闭。LLBot 无头协议下不要开：实测 QQ 里显示为空消息",
    )


class AccountProfile(Settings):
    """单个账号的能力配置（未列出的账号使用各项默认值；代码按能力查表，不按平台名分支）"""

    id: str = field(
        default="",
        description="账号标识：写「平台:账号ID」（如 qq:123456）或只写账号ID；前者优先匹配",
    )
    name: str = field(
        default="",
        description="备注名，仅用于日志（可选）",
    )
    user_id_scope: Literal["platform", "account"] = field(
        default="platform",
        description="用户 ID 的有效范围：platform 同平台共享，account 按机器人账号隔离",
    )
    proactive: bool = field(
        default=True,
        description="是否允许主动推送（定时、后台任务）；false = 不发主动消息，指令内回复不受影响",
    )
    links: Literal["allow", "rewrite"] = field(
        default="allow",
        description="文本里的网址处理：allow = 原样发送；rewrite = 改写非白名单域名（. 换 ·）避免被拦截",
    )
    link_allowlist: list[str] = field(
        default_factory=list,
        description="links 为 rewrite 时原样放行的域名后缀（如 example.com 同时放行子域名）",
    )
    files: bool = field(
        default=True,
        description="是否允许发送文件附件；false = 不发文件，改为文字说明",
    )
    qr_login: Literal["auto", "allow", "deny"] = field(
        default="auto",
        description="国服扫码绑定仅限 QQ 官方机器人。auto 随接入端能力开启，allow 允许，deny 关闭",
    )
    quote_reply: Literal["quote", "next"] = field(
        default="quote",
        description="引用回复选择模式：quote = 等用户引用机器人消息回复；next = 改为等同一用户的下一条消息",
    )


class AutoSigninSettings(Settings):
    """森空岛自动签到（双游戏统一调度、打散防撞 WAF/RPM）"""

    enabled: bool = field(default=True, description="是否启用自动签到后台调度")
    window_start: str = field(default="00:20", description="每日打散窗口起始时间（上海时间 HH:MM）")
    window_minutes: int = field(default=120, description="每日打散窗口长度（分钟）")
    poll_interval_minutes: int = field(default=5, description="后台扫描到期任务的间隔（分钟）")
    batch_limit: int = field(default=15, description="每轮最多处理的订阅用户数")
    exchange_interval_seconds: float = field(default=2.5, description="后台换签最小间隔秒数（防撞 WAF）")
    max_daily_attempts: int = field(default=3, description="单角色临时失败当日最多尝试次数")
    pause_after_auth_failure_days: int = field(default=3, description="连续凭据失效多少天后自动暂停")
    default_notify_mode: Literal["summary", "failure_only", "card", "silent"] = field(
        default="summary",
        description="新开启自动签到时的默认通知模式：summary（每日私聊文字简报）/ failure_only（仅失败提醒）/ card（每日签到卡）/ silent（静默）",
    )
    db_path: str = field(
        default="data/hypergryph/auto_signin.sqlite3",
        description="自动签到订阅与执行流水数据库路径（相对仓库根）",
    )


class CoreSettings(Settings):
    """otae_bot 核心配置（entari.yml 根部的 otae: 段）"""

    llm: LlmSettings = field(default_factory=LlmSettings, description="通用 LLM")
    http_asset: HttpAssetSettings = field(default_factory=HttpAssetSettings, description="素材通道")
    http_cache: HttpCacheSettings = field(default_factory=HttpCacheSettings, description="HTTP 缓存预算")
    browser: BrowserSettings = field(default_factory=BrowserSettings, description="出图浏览器")
    render: RenderSettings = field(default_factory=RenderSettings, description="出图服务")
    media: MediaSettings = field(default_factory=MediaSettings, description="媒体发送")
    auto_signin: AutoSigninSettings = field(default_factory=AutoSigninSettings, description="森空岛自动签到")
    accounts: list[AccountProfile] = field(
        default_factory=list,
        description="按账号声明的能力配置清单（未列出的账号使用各项默认值）",
    )
    help_cache_path: str = field(default="data/cache/help-cards", description="运行时帮助卡片缓存目录（相对仓库根）")

    def __post_init__(self) -> None:
        seen = set()
        accounts = []
        for index, profile in enumerate(self.accounts):
            account_id = profile.id.strip()
            if not account_id or account_id in seen:
                reason = "is empty" if not account_id else "is a duplicate"
                _warn(f"otae.accounts[{index}]", "id", f"{reason} and the entry is ignored")
                continue
            seen.add(account_id)
            accounts.append(profile)
        self.accounts = accounts
