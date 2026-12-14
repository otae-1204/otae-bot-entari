"""Proactive (non-reply) message delivery: ``deliver(Target, message)``."""

from otae_bot.delivery.send import (
    FAILED,
    NO_ACCOUNT,
    SENT,
    SUPPRESSED,
    DeliveryResult,
    DeliverySuppressed,
    deliver,
    is_not_in_group,
    resolve_account,
    subscription_block_reason,
    suppressed_account,
)
from otae_bot.delivery.target import Target

__all__ = [
    "FAILED",
    "NO_ACCOUNT",
    "SENT",
    "SUPPRESSED",
    "DeliveryResult",
    "DeliverySuppressed",
    "Target",
    "deliver",
    "is_not_in_group",
    "resolve_account",
    "subscription_block_reason",
    "suppressed_account",
]
