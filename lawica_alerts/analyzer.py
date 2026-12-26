from __future__ import annotations

from datetime import datetime, timedelta
from typing import Iterable

from .models import (
    AlertEvent,
    ArrivalWave,
    DriverConfig,
    FlightArrival,
    FlightStatus,
    WavePriority,
)


def _flight_key(flight: FlightArrival) -> str:
    return f"{flight.normalized_flight_number}:{flight.scheduled_time.strftime('%Y%m%d%H%M')}"


def detect_waves(
    flights: Iterable[FlightArrival],
    now: datetime,
    config: DriverConfig,
) -> list[ArrivalWave]:
    """Group upcoming arrivals into passenger-exit waves."""
    horizon = now + timedelta(minutes=config.lookahead_minutes)
    past_cutoff = now - timedelta(minutes=10)

    candidates = [
        flight
        for flight in flights
        if flight.status != FlightStatus.CANCELLED
        and past_cutoff <= flight.passenger_exit_time(config) <= horizon
    ]
    candidates.sort(key=lambda f: f.passenger_exit_time(config))

    if not candidates:
        return []

    waves: list[ArrivalWave] = []
    window_delta = timedelta(minutes=config.wave_window_minutes)
    current_group: list[FlightArrival] = [candidates[0]]

    for flight in candidates[1:]:
        first_exit = current_group[0].passenger_exit_time(config)
        if flight.passenger_exit_time(config) - first_exit <= window_delta:
            current_group.append(flight)
        else:
            if len(current_group) >= config.min_flights_in_wave:
                waves.append(_build_wave(current_group, config))
            current_group = [flight]

    if len(current_group) >= config.min_flights_in_wave:
        waves.append(_build_wave(current_group, config))

    return waves


def _build_wave(group: list[FlightArrival], config: DriverConfig) -> ArrivalWave:
    landings = [f.effective_time for f in group]
    exits = [f.passenger_exit_time(config) for f in group]
    total_seats = sum(f.estimated_seats() for f in group)
    first_exit = min(exits)
    recommended = first_exit - timedelta(minutes=config.lead_minutes_before_exit)

    if len(group) >= 3 or total_seats >= config.min_passengers_for_high_wave:
        priority = WavePriority.HIGH
    elif len(group) >= 2:
        priority = WavePriority.MEDIUM
    else:
        priority = WavePriority.LOW

    return ArrivalWave(
        window_start=min(landings),
        window_end=max(landings),
        first_exit_time=first_exit,
        recommended_position_time=recommended,
        flights=list(group),
        total_estimated_seats=total_seats,
        priority=priority,
    )


def format_flight_line(flight: FlightArrival, config: DriverConfig) -> str:
    eta_str = flight.effective_time.strftime("%H:%M")
    exit_str = flight.passenger_exit_time(config).strftime("%H:%M")
    delay = flight.delay_minutes
    if flight.status == FlightStatus.LANDED:
        status_note = "wylądował"
    elif delay >= 5:
        status_note = f"+{delay} min opóźn."
    elif delay <= -5:
        status_note = f"{abs(delay)} min wcześniej"
    else:
        status_note = "planowo"

    origin_label = flight.origin or flight.origin_iata or "?"
    return (
        f"• {flight.normalized_flight_number} ({origin_label}) "
        f"przylot {eta_str}, wyjście ~{exit_str} [{status_note}]"
    )


def build_alerts(
    previous_flights: list[FlightArrival],
    current_flights: list[FlightArrival],
    now: datetime,
    config: DriverConfig,
    notify_within_minutes: int = 30,
) -> list[AlertEvent]:
    """Generate actionable driver alerts for approaching waves and flight changes."""
    alerts: list[AlertEvent] = []
    waves = detect_waves(current_flights, now, config)

    for wave in waves:
        until_position = (wave.recommended_position_time - now).total_seconds() / 60
        until_exit = (wave.first_exit_time - now).total_seconds() / 60
        if until_position <= notify_within_minutes and until_exit >= -5:
            pos_str = wave.recommended_position_time.strftime("%H:%M")
            exit_start = wave.first_exit_time.strftime("%H:%M")
            exit_end = max(f.passenger_exit_time(config) for f in wave.flights).strftime("%H:%M")
            lines = [format_flight_line(f, config) for f in wave.flights]
            badge = "MOCNA FALA" if wave.priority == WavePriority.HIGH else "FALA PRZYLOTÓW"
            title = f"POZ {badge}: podstaw się na {pos_str} ({len(wave.flights)} samoloty)"
            body = (
                f"Wyjście pasażerów: {exit_start}-{exit_end}\n"
                f"Szac. pojemność: ~{wave.total_estimated_seats} miejsc\n"
                + "\n".join(lines)
            )
            alerts.append(
                AlertEvent(
                    event_id=wave.wave_id,
                    kind="WAVE_APPROACHING",
                    title=title,
                    message=body,
                    priority="high" if wave.priority == WavePriority.HIGH else "default",
                    tags=["airplane", "taxi"],
                )
            )

    prev_map = {_flight_key(f): f for f in previous_flights}
    horizon = now + timedelta(minutes=config.lookahead_minutes)

    for flight in current_flights:
        if not (now - timedelta(minutes=15) <= flight.effective_time <= horizon):
            continue
        key = _flight_key(flight)
        prev = prev_map.get(key)
        if prev is None:
            continue

        if flight.status == FlightStatus.CANCELLED and prev.status != FlightStatus.CANCELLED:
            alerts.append(
                AlertEvent(
                    event_id=f"cancelled:{key}",
                    kind="FLIGHT_CANCELLED",
                    title=f"POZ ODWOŁANY: {flight.normalized_flight_number} ({flight.origin})",
                    message=(
                        f"Lot {flight.normalized_flight_number} z {flight.origin} "
                        f"({flight.scheduled_time.strftime('%H:%M')}) został odwołany. "
                        "Nie czekaj na niego przy wyjściu."
                    ),
                    priority="high",
                    tags=["x", "airplane"],
                )
            )
            continue

        delay_diff = flight.delay_minutes - prev.delay_minutes
        if abs(delay_diff) >= config.significant_delay_change_minutes:
            direction = "opóźniony" if delay_diff > 0 else "przyspieszony"
            exit_str = flight.passenger_exit_time(config).strftime("%H:%M")
            eta_str = flight.effective_time.strftime("%H:%M")
            alerts.append(
                AlertEvent(
                    event_id=f"delay:{key}:{flight.delay_minutes}",
                    kind="DELAY_UPDATE",
                    title=(
                        f"POZ ZMIANA: {flight.normalized_flight_number} "
                        f"({flight.origin}) {direction}"
                    ),
                    message=(
                        f"Nowy przylot: {eta_str} (opóźnienie: {flight.delay_minutes:+d} min).\n"
                        f"Szacowane wyjście pasażerów: ~{exit_str}."
                    ),
                    priority="default",
                    tags=["clock3", "airplane"],
                )
            )

        if flight.status == FlightStatus.LANDED and prev.status != FlightStatus.LANDED:
            exit_str = flight.passenger_exit_time(config).strftime("%H:%M")
            alerts.append(
                AlertEvent(
                    event_id=f"landed:{key}",
                    kind="FLIGHT_LANDED",
                    title=f"POZ WYLĄDOWAŁ: {flight.normalized_flight_number} ({flight.origin})",
                    message=(
                        f"Samolot siadł na Ławicy ({flight.effective_time.strftime('%H:%M')}). "
                        f"Pasażerowie przy wyjściu ok. {exit_str}."
                    ),
                    priority="low",
                    tags=["airplane_arriving"],
                )
            )

    if 5 <= now.hour < 11:
        morning_event = build_daily_summary(
            current_flights,
            now,
            config,
            event_id=f"morning_brief:{now.strftime('%Y%m%d')}",
            priority="default",
        )
        alerts.append(morning_event)

    return alerts


def build_daily_summary(
    flights: Iterable[FlightArrival],
    now: datetime,
    config: DriverConfig,
    event_id: str | None = None,
    priority: str = "low",
) -> AlertEvent:
    """Create a summary of upcoming flights and best arrival waves."""
    wide_config = DriverConfig(
        airport_iata=config.airport_iata,
        airport_icao=config.airport_icao,
        wave_window_minutes=config.wave_window_minutes,
        min_flights_in_wave=config.min_flights_in_wave,
        min_passengers_for_high_wave=config.min_passengers_for_high_wave,
        lead_minutes_before_exit=config.lead_minutes_before_exit,
        schengen_exit_delay_minutes=config.schengen_exit_delay_minutes,
        non_schengen_exit_delay_minutes=config.non_schengen_exit_delay_minutes,
        significant_delay_change_minutes=config.significant_delay_change_minutes,
        lookahead_minutes=720,
        non_schengen_iata_codes=config.non_schengen_iata_codes,
    )
    active = [
        f
        for f in flights
        if f.status != FlightStatus.CANCELLED
        and f.effective_time >= now - timedelta(minutes=15)
    ]
    active.sort(key=lambda f: f.effective_time)
    waves = detect_waves(active, now, wide_config)

    if not active:
        return AlertEvent(
            event_id=event_id or f"summary:{now.strftime('%Y%m%d%H')}",
            kind="DAILY_BRIEF",
            title="POZ Ławica: brak nadchodzących przylotów",
            message="W najbliższych godzinach brak zaplanowanych przylotów.",
            priority=priority,
            tags=["information_source"],
        )

    lines: list[str] = [f"Aktywne przyloty w kolejnych 12h: {len(active)}"]
    if waves:
        lines.append("\nNajlepsze fale (kiedy warto się podstawić):")
        for wave in waves[:5]:
            pos = wave.recommended_position_time.strftime("%H:%M")
            ex = wave.first_exit_time.strftime("%H:%M")
            codes = ", ".join(f.normalized_flight_number for f in wave.flights)
            lines.append(
                f"• Podstaw się {pos} (wyjście ~{ex}) — {len(wave.flights)} samoloty "
                f"(~{wave.total_estimated_seats} miejsc): {codes}"
            )
        lines.append("\nNajbliższe przyloty:")
        for flight in active[:5]:
            lines.append(format_flight_line(flight, config))
    else:
        lines.append("\nBrak fal 2+ samolotów — przyloty pojedyncze:")
        for flight in active[:6]:
            lines.append(format_flight_line(flight, config))

    return AlertEvent(
        event_id=event_id or f"summary:{now.strftime('%Y%m%d%H')}",
        kind="DAILY_BRIEF",
        title=f"POZ Ławica: plan przylotów ({now.strftime('%H:%M')})",
        message="\n".join(lines),
        priority=priority,
        tags=["calendar"],
    )
