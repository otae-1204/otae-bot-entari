"""终末地插件配置：entari.yml 的 ``plugins: plugins.endfield:`` 段。"""

from __future__ import annotations

from otae_bot.config.model import Settings, field
from otae_bot.config.settings import plugin_settings


class EndfieldSettings(Settings):
    """明日方舟：终末地（/ef）"""

    credential_key: str = field(
        default="",
        description="账号凭据加密密钥（密钥）：Base64 编码的 32 字节，填 \"${{ env.ENDFIELD_CREDENTIAL_KEY :- }}\"；"
        "留空时禁用账号绑定与凭据读取",
    )
    skport_proxy: str = field(
        default="auto",
        description="仅用于 SKPORT 社区。auto 使用系统已配置的本机代理，无可用配置时直连。direct 强制直连，也可填写可信的 HTTP(S) 代理地址。",
    )
    gacha_layout: str = field(default="v3", description="抽卡分析版式：v3（三栏 + 按高度分页）或 v1（旧版两栏，回滚用）")
    gacha_forward_above: int = field(default=3, description="抽卡分析图超过几张改为合并转发（0 = 关闭合并转发）")
    gacha_show_standard: bool = field(default=True, description="是否展示基础寻访卡片（隐藏时仍计入总数）")
    gacha_rerun_side: str = field(default="right", description="重构侧栏放在哪一边：right 或 left")
    akegf_signing_key: str = field(
        default="",
        description="抽卡导出 AKEGF 签名私钥（密钥）：RSA PEM 或其 DER 的 Base64，填 \"${{ env.ENDFIELD_AKEGF_SIGNING_KEY :- }}\"；"
        "留空时导出未签名的 v1.1",
    )


def endfield_settings() -> EndfieldSettings:
    return plugin_settings("endfield", EndfieldSettings)
