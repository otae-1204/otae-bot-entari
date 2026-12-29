"""Build and run the Entari application."""

from __future__ import annotations

import asyncio

from arclet.entari import Cleanup, MessageCreatedEvent, Startup, listen, load_plugin
from arclet.entari.event.plugin import PluginUnloaded
from loguru import logger

from otae_bot.accounts.event_login import EventLoginEntari
from otae_bot.command_usage import close_command_usage, install_command_usage_recorders
from otae_bot.config.settings import core_settings, loaded_config, server_declaration
from otae_bot.groups.seen_members import close_seen_members, record_group_member
from otae_bot.hypergryph.attendance_registry import on_plugin_unloaded
from otae_bot.hypergryph.auto_signin import close_auto_signin, install_auto_signin
from otae_bot.hypergryph.skland_coordinator import close_shared_skland_coordinator
from otae_bot.identity import close_identity
from otae_bot.identity.commands import install_identity_commands
from otae_bot.identity.registry import on_identity_plugin_unloaded
from otae_bot.infrastructure.changelog import ChangelogDataError, load_changelog
from otae_bot.infrastructure.http.tls import prewarm_shared_ssl_context
from otae_bot.infrastructure.loop_watchdog import (
    close_loop_watchdog,
    start_loop_watchdog,
)
from otae_bot.infrastructure.recent_alerts import install_recent_alerts
from otae_bot.infrastructure.rendering.afterglow import probe_render_server
from otae_bot.lifecycle import acquire_run_lock, close_shared_resources
from otae_bot.pipeline.command_input import install_command_input_normalizers
from otae_bot.pipeline.feature_gate import install_group_feature_gates
from otae_bot.pipeline.message_log import install_message_log_redaction
from otae_bot.pipeline.outbound_media import install_outbound_media
from otae_bot.pipeline.outbound_policy import install_outbound_policy
from otae_bot.pipeline.quote_fallback import install_quote_fetch_fallback
from otae_bot.plugin_registry import discover_plugins


async def _preload_changelog() -> None:
    try:
        await asyncio.to_thread(load_changelog)
    except ChangelogDataError as error:
        logger.warning("[changelog] data unavailable: {}", error)

def create_app() -> EventLoginEntari:
    # Connections, log level and prefix come from entari.yml (see bot.py, which loads it
    # before anything else); without a loaded configuration the app has no connection.
    # EventLoginEntari: events from native Satori servers carry a partial login (see there).
    config = loaded_config()
    app = EventLoginEntari.from_config(config) if config is not None else EventLoginEntari()
    server = server_declaration()
    if server is not None:
        # Loaded here, before Entari would load `server` from the file with its own
        # defaults (a TCP listener): the boundary forces loopback/unix socket and a fresh token.
        from otae_bot.boundary import SERVER_PLUGIN, server_plugin_config
        from otae_bot.boundary.onebot11 import share_uploads_by_path

        share_uploads_by_path(core_settings().media.shared_filesystem)

        loaded = load_plugin(SERVER_PLUGIN, server_plugin_config(server))
        if not loaded:
            # Without it the configured accounts never come online; fail loudly.
            raise RuntimeError(f"plugins.server is declared but {SERVER_PLUGIN} failed to load: {loaded.error!r}")
    if config is not None and not config.basic.network and server is None:
        logger.warning("[config] entari.yml declares no connection (basic.network / plugins.server)")
    install_message_log_redaction()
    install_recent_alerts()
    install_quote_fetch_fallback()
    install_outbound_policy()
    # Media leave as uploads or inline data, whichever way a message is sent.
    install_outbound_media()
    install_command_input_normalizers()
    # Before any plugin loads: both attach to every plugin subscriber registered
    # from now on, so hot-reloaded plugins are covered without reinstalling.
    install_group_feature_gates()
    install_command_usage_recorders()
    install_identity_commands()
    install_auto_signin()
    listen(MessageCreatedEvent, priority=0)(record_group_member)
    listen(Startup)(start_loop_watchdog)
    listen(Startup)(_preload_changelog)
    # The render-server is a separate long-lived process: a missing one only costs a warning.
    listen(Startup)(probe_render_server)
    listen(Cleanup)(close_loop_watchdog)
    listen(Cleanup)(close_shared_resources)
    listen(Cleanup)(close_command_usage)
    listen(Cleanup)(close_seen_members)
    listen(Cleanup)(close_identity)
    listen(Cleanup)(close_auto_signin)
    listen(Cleanup)(close_shared_skland_coordinator)
    # A game plugin that is unloaded for good must stop advertising its
    # attendance capability to the other game's /ak 签到 or /ef 签到.
    listen(PluginUnloaded)(on_plugin_unloaded)
    listen(PluginUnloaded)(on_identity_plugin_unloaded)
    for name in discover_plugins():
        load_plugin(name)
    return app


def main() -> int:
    run_lock = acquire_run_lock()
    if run_lock is None:
        print("[ERROR] Another bot-entari instance is already running.")
        print("[ERROR] Run scripts\\stop.bat first if you need to restart it.")
        return 2
    prewarm_shared_ssl_context()
    try:
        create_app().run()
    finally:
        run_lock.close()
    return 0
