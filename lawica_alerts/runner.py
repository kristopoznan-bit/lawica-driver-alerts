from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import time
from typing import Any
from urllib.error import HTTPError, URLError

from .analyzer import build_alerts, build_daily_summary
from .dashboard import write_dashboard
from .models import AlertEvent, DriverConfig, FlightArrival, to_warsaw_naive
from .notifier import ConsoleNotifier, Notifier, NtfyNotifier, TelegramNotifier, TermuxNotifier
from .sources import (
    AeroDataBoxSource,
    AirLabsSource,
    DemoSource,
    FlightradarOfficialSource,
    LawicaWebsiteSource,
    OpenSkySource,
    merge_sources,
    safe_fetch,
)
from .state import AlertStateStore


def current_warsaw_time() -> datetime:
    return to_warsaw_naive(datetime.now(timezone.utc))


def load_config(path: str | Path) -> dict[str, Any]:
    cfg_path = Path(path)
    if not cfg_path.exists():
        return {}
    return json.loads(cfg_path.read_text(encoding="utf-8"))


def build_driver_config(raw: dict[str, Any]) -> DriverConfig:
    d = raw.get("driver", {})
    return DriverConfig(
        airport_iata=d.get("airport_iata", "POZ"),
        airport_icao=d.get("airport_icao", "EPPO"),
        wave_window_minutes=int(d.get("wave_window_minutes", 30)),
        min_flights_in_wave=int(d.get("min_flights_in_wave", 2)),
        min_passengers_for_high_wave=int(d.get("min_passengers_for_high_wave", 320)),
        lead_minutes_before_exit=int(d.get("lead_minutes_before_exit", 15)),
        schengen_exit_delay_minutes=int(d.get("schengen_exit_delay_minutes", 15)),
        non_schengen_exit_delay_minutes=int(d.get("non_schengen_exit_delay_minutes", 30)),
        significant_delay_change_minutes=int(d.get("significant_delay_change_minutes", 15)),
        lookahead_minutes=int(d.get("lookahead_minutes", 180)),
        quiet_hours_start=int(d.get("quiet_hours_start", 1)),
        quiet_hours_end=int(d.get("quiet_hours_end", 5)),
    )


def build_notifiers(raw: dict[str, Any], dry_run: bool = False) -> list[Notifier]:
    notif_cfg = raw.get("notifications", {})
    notifiers: list[Notifier] = []

    if notif_cfg.get("console", True) or dry_run:
        notifiers.append(ConsoleNotifier())

    if dry_run:
        return notifiers

    ntfy_cfg = notif_cfg.get("ntfy", {})
    ntfy_topic = os.getenv("NTFY_TOPIC") or ntfy_cfg.get("topic", "")
    ntfy_server = os.getenv("NTFY_SERVER") or ntfy_cfg.get("server", "https://ntfy.sh")
    dashboard_url = os.getenv("DASHBOARD_URL") or ntfy_cfg.get("dashboard_url", "")
    if (ntfy_cfg.get("enabled") or os.getenv("NTFY_TOPIC")) and ntfy_topic:
        notifiers.append(
            NtfyNotifier(topic=ntfy_topic, server=ntfy_server, click_url=dashboard_url)
        )

    tg_cfg = notif_cfg.get("telegram", {})
    tg_token = os.getenv("TELEGRAM_BOT_TOKEN") or tg_cfg.get("bot_token", "")
    tg_chat = os.getenv("TELEGRAM_CHAT_ID") or tg_cfg.get("chat_id", "")
    if (tg_cfg.get("enabled") or (os.getenv("TELEGRAM_BOT_TOKEN") and os.getenv("TELEGRAM_CHAT_ID"))) and tg_token and tg_chat:
        notifiers.append(TelegramNotifier(bot_token=tg_token, chat_id=tg_chat))

    termux_cfg = notif_cfg.get("termux_local", {})
    if termux_cfg.get("enabled"):
        termux = TermuxNotifier()
        if termux.is_available():
            notifiers.append(termux)

    return notifiers


def is_quiet_hours(now: datetime, config: DriverConfig) -> bool:
    start = config.quiet_hours_start
    end = config.quiet_hours_end
    hour = now.hour
    if start == end:
        return False
    if start < end:
        return start <= hour < end
    return hour >= start or hour < end


def fetch_all_flights(raw: dict[str, Any], now: datetime, demo: bool = False) -> tuple[list[FlightArrival], list[str]]:
    if demo:
        return DemoSource().fetch(now), []

    src_cfg = raw.get("sources", {})
    errors: list[str] = []
    primary: list[FlightArrival] = []
    secondary: list[FlightArrival] = []

    lawica_json = os.getenv("LAWICA_JSON_URL") or src_cfg.get("lawica_json_url", "")
    lawica_url = os.getenv("LAWICA_URL") or src_cfg.get("lawica_url", "")
    if src_cfg.get("lawica_enabled", False) or lawica_json or os.getenv("LAWICA_URL"):
        lawica = LawicaWebsiteSource(
            page_url=lawica_url or "https://poznanairport.pl/",
            json_url=lawica_json,
        )
        primary, err = safe_fetch("lawica", lawica, now)
        if err:
            errors.append(err)

    airlabs_key = os.getenv("AIRLABS_API_KEY") or src_cfg.get("airlabs_api_key", "")
    if (src_cfg.get("airlabs_enabled") or airlabs_key) and airlabs_key:
        airlabs = AirLabsSource(
            api_key=airlabs_key,
            airport_iata=raw.get("driver", {}).get("airport_iata", "POZ"),
        )
        al_flights, err = safe_fetch("airlabs", airlabs, now)
        if err:
            errors.append(err)
        primary = merge_sources(primary, al_flights) if primary else al_flights

    adb_key = os.getenv("AERODATABOX_API_KEY") or src_cfg.get("aerodatabox_api_key", "")
    if (src_cfg.get("aerodatabox_enabled") or adb_key) and adb_key:
        adb = AeroDataBoxSource(
            api_key=adb_key,
            airport_icao=raw.get("driver", {}).get("airport_icao", "EPPO"),
        )
        adb_flights, err = safe_fetch("aerodatabox", adb, now)
        if err:
            errors.append(err)
        primary = merge_sources(primary, adb_flights) if primary else adb_flights

    fr24_token = os.getenv("FR24_API_TOKEN") or src_cfg.get("fr24_api_token", "")
    if (src_cfg.get("fr24_enabled") or fr24_token) and fr24_token:
        fr24 = FlightradarOfficialSource(
            api_token=fr24_token,
            airport_icao=raw.get("driver", {}).get("airport_icao", "EPPO"),
        )
        fr_flights, err = safe_fetch("fr24", fr24, now)
        if err:
            errors.append(err)
        secondary.extend(fr_flights)

    if src_cfg.get("opensky_enabled", False):
        opensky = OpenSkySource(airport_icao=raw.get("driver", {}).get("airport_icao", "EPPO"))
        os_flights, err = safe_fetch("opensky", opensky, now)
        if err:
            errors.append(err)
        secondary = merge_sources(secondary, os_flights) if secondary else os_flights

    flights = merge_sources(primary, secondary)
    return flights, errors


def run_once(
    config_path: str | Path = "config.json",
    demo: bool = False,
    daily_summary: bool = False,
    dry_run: bool = False,
    html_out: str | Path | None = None,
) -> list[AlertEvent]:
    raw = load_config(config_path)
    config = build_driver_config(raw)
    now = current_warsaw_time()

    state_file = raw.get("state_file", "state.json")
    store = AlertStateStore(state_file)
    prev_flights, sent_alerts = store.load()

    if not demo and is_quiet_hours(now, config):
        if html_out:
            write_dashboard(html_out, prev_flights, now, config, is_demo=False)
        return []

    current_flights, errors = fetch_all_flights(raw, now, demo=demo)
    for err in errors:
        print(f"[WARN] {err}")

    if html_out:
        write_dashboard(html_out, current_flights, now, config, is_demo=demo)

    events: list[AlertEvent]
    if daily_summary:
        events = [build_daily_summary(current_flights, now, config)]
    else:
        events = build_alerts(prev_flights, current_flights, now, config)

    fresh_events = [e for e in events if e.event_id not in sent_alerts]
    notifiers = build_notifiers(raw, dry_run=dry_run)

    for idx, event in enumerate(fresh_events):
        if idx > 0 and not dry_run:
            time.sleep(1.5)
        any_delivered = False
        for notifier in notifiers:
            if _send_with_retry(notifier, event):
                any_delivered = True
        if any_delivered:
            sent_alerts[event.event_id] = now.isoformat()

    if not demo:
        store.save(current_flights, sent_alerts, now)

    return fresh_events


def _send_with_retry(notifier: Notifier, event: AlertEvent) -> bool:
    for attempt in range(2):
        try:
            notifier.send(event)
            return True
        except HTTPError as exc:
            if exc.code == 429 and attempt == 0:
                time.sleep(3)
                continue
            print(f"[WARN] Notifier failed ({type(notifier).__name__}): {exc}")
            return False
        except (URLError, TimeoutError, OSError, RuntimeError, ValueError) as exc:
            print(f"[WARN] Notifier failed ({type(notifier).__name__}): {exc}")
            return False
    return False


def watch_loop(
    config_path: str | Path = "config.json",
    interval_seconds: int = 300,
    demo: bool = False,
    dry_run: bool = False,
    html_out: str | Path | None = None,
) -> None:
    while True:
        run_once(
            config_path=config_path,
            demo=demo,
            dry_run=dry_run,
            html_out=html_out,
        )
        time.sleep(interval_seconds)
