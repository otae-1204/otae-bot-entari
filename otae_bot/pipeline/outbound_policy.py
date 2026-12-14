"""Apply account capabilities before the outbound media pipeline."""

from __future__ import annotations

import re
from copy import deepcopy

from arclet.entari import File, Text
from arclet.entari.event.api import SendRequest
from arclet.letoderea import Contexts, define
from satori.element import Element

from otae_bot.accounts.runtime import account_profile
from otae_bot.config.core import AccountProfile

_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_DOMAIN = rf"(?:{_LABEL}\.)+(?:xn--[a-z0-9-]+|[a-z]{{2,63}})"
_IPV4 = r"(?:[0-9]{1,3}\.){3}[0-9]{1,3}"
_LINK = re.compile(
    rf"(?:https?://(?P<url_host>{_DOMAIN}|{_IPV4})|(?<![a-z0-9_.@-])(?P<bare_host>{_DOMAIN}))"
    r"(?![a-z0-9_-])(?::[0-9]+)?(?:[/?#][^\s<>\x22'，。！？、；：）】》]*)?",
    re.IGNORECASE | re.ASCII,
)
_FILES_UNAVAILABLE = "当前机器人暂不支持发送文件附件。"


def _rewrite_links(text: str, allowlist: tuple[str, ...]) -> str:
    def rewrite(match: re.Match[str]) -> str:
        group = match.lastgroup
        host = match[group]
        normalized = host.casefold()
        if any(normalized == suffix or normalized.endswith("." + suffix) for suffix in allowlist):
            return match[0]
        start, end = match.span(group)
        offset = match.start()
        return match[0][:start - offset] + host.replace(".", "·") + match[0][end - offset:]

    return _LINK.sub(rewrite, text)


def _apply_policy(elements: list[Element], profile: AccountProfile, allowlist: tuple[str, ...]) -> None:
    for index, element in enumerate(elements):
        if isinstance(element, File) and not profile.files:
            elements[index] = Text(_FILES_UNAVAILABLE)
        elif isinstance(element, Text) and profile.links == "rewrite":
            text = _rewrite_links(element.text, allowlist)
            if text != element.text:
                elements[index] = Text(text)
        elif element.children:
            _apply_policy(element.children, profile, allowlist)


async def apply_outbound_policy(event: SendRequest) -> None:
    profile = account_profile(event.account)
    if profile.links == "allow" and profile.files:
        return
    allowlist = tuple(
        domain for item in profile.link_allowlist
        if (domain := item.strip().casefold().removeprefix("*.").strip("."))
    )
    elements = deepcopy(event.message.content)
    _apply_policy(elements, profile, allowlist)
    # SendRequest stops on the first returned MessageChain. Keep the same chain
    # so outbound_media can prepare the remaining images and Entari sees both changes.
    event.message.content[:] = elements


async def _no_lookup(event: SendRequest, context: Contexts) -> None:
    return None


publisher = define(SendRequest, _no_lookup, lambda _event: True, name="otae.pipeline/outbound-policy")
_installed = False


def install_outbound_policy() -> None:
    global _installed
    if _installed:
        return
    from arclet.letoderea import use

    use(publisher, apply_outbound_policy, priority=-10)
    _installed = True
