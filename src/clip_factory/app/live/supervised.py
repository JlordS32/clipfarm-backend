"""The live processes `clipfarm start` supervises: one `live` loop (observe, reconcile, find moments) and one
`recorder`. Both follow the Settings switch on every tick, so live watching turns on and off without a restart."""

import time
from collections.abc import Callable
from typing import Any

from clip_factory.app.live.observer import observe_once
from clip_factory.app.live.service import process_live_once, run_recorders
from clip_factory.app.live.settings import LiveSettings
from clip_factory.app.operational import effective_settings
from clip_factory.app.settings import ServiceSettings
from clip_factory.features.automations import capture_gate
from clip_factory.features.streamers import Streamers
from clip_factory.infrastructure.database import Database

Observe = Callable[[Streamers, str], int]


def observe_with_rules(streamers: Streamers, owner: str) -> int:
    return observe_once(streamers, owner, gate=capture_gate)


def live_enabled(database: Database, service: ServiceSettings) -> bool:
    return effective_settings(database, service).live_enabled


def live_tick(
    database: Database,
    service: ServiceSettings,
    settings: LiveSettings,
    owner: str,
    observe: Observe = observe_with_rules,
) -> dict[str, Any]:
    """One pass. With live watching off, channels are no longer checked, so sessions drain once their observations
    go stale, while moments already pinned still finish."""
    current = effective_settings(database, service)
    streamers = Streamers(database, settings.observer_policy)
    observed = observe(streamers, owner) if current.live_enabled else 0
    sessions = len(streamers.reconcile())
    return {
        "live_enabled": current.live_enabled,
        "observed_channels": observed,
        "sessions": sessions,
        **process_live_once(database, current, settings),
    }


def run_live(
    database: Database, service: ServiceSettings, owner: str, *, once: bool = False
) -> None:
    settings = LiveSettings.from_env(service)
    while True:
        live_tick(database, service, settings, owner)
        if once:
            return
        time.sleep(settings.tick_seconds)


def run_supervised_recorder(database: Database, service: ServiceSettings) -> None:
    run_recorders(
        database, LiveSettings.from_env(service), enabled=lambda: live_enabled(database, service)
    )
