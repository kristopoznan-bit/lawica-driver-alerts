from __future__ import annotations

from datetime import datetime, timedelta
import html
from pathlib import Path
from typing import Iterable

from .analyzer import detect_waves
from .models import ArrivalWave, DriverConfig, FlightArrival, FlightStatus, WavePriority


STATUS_LABELS_PL = {
    FlightStatus.SCHEDULED: ("Planowy", "status-scheduled"),
    FlightStatus.EN_ROUTE: ("W locie", "status-enroute"),
    FlightStatus.DELAYED: ("Opóźniony", "status-delayed"),
    FlightStatus.LANDED: ("Wylądował", "status-landed"),
    FlightStatus.CANCELLED: ("Odwołany", "status-cancelled"),
}


def _is_non_schengen(flight: FlightArrival, config: DriverConfig) -> bool:
    if flight.is_non_schengen is not None:
        return flight.is_non_schengen
    return flight.origin_iata.upper().strip() in config.non_schengen_iata_codes


def _wide_wave_config(config: DriverConfig) -> DriverConfig:
    return DriverConfig(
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
        quiet_hours_start=config.quiet_hours_start,
        quiet_hours_end=config.quiet_hours_end,
        non_schengen_iata_codes=config.non_schengen_iata_codes,
    )


def _render_hero(waves: list[ArrivalWave], flights: list[FlightArrival], now: datetime, config: DriverConfig) -> str:
    if waves:
        next_wave = waves[0]
        pos_str = next_wave.recommended_position_time.strftime("%H:%M")
        exit_start = next_wave.first_exit_time.strftime("%H:%M")
        exit_end = max(f.passenger_exit_time(config) for f in next_wave.flights).strftime("%H:%M")
        badge = "MOCNA FALA" if next_wave.priority == WavePriority.HIGH else "FALA PRZYLOTÓW"
        hero_class = "hero-high" if next_wave.priority == WavePriority.HIGH else "hero-medium"
        codes = ", ".join(html.escape(f.normalized_flight_number) for f in next_wave.flights)
        if next_wave.recommended_position_time <= now <= next_wave.first_exit_time + timedelta(minutes=15):
            headline = f"PODSTAW SIĘ TERAZ (na {pos_str})"
        else:
            headline = f"Podstaw się na {pos_str}"
        return f"""
        <section class="hero {hero_class}">
          <div class="hero-tag">{badge}</div>
          <h1>{headline}</h1>
          <p class="hero-sub">
            Wyjście pasażerów: <strong>{exit_start}–{exit_end}</strong> ·
            {len(next_wave.flights)} samoloty (~{next_wave.total_estimated_seats} miejsc)
          </p>
          <p class="hero-flights">Loty: {codes}</p>
        </section>
        """

    active = [f for f in flights if f.status != FlightStatus.CANCELLED]
    if active:
        nxt = active[0]
        eta = nxt.effective_time.strftime("%H:%M")
        exit_t = nxt.passenger_exit_time(config).strftime("%H:%M")
        return f"""
        <section class="hero hero-calm">
          <div class="hero-tag">POJEDYNCZE PRZYLOTY</div>
          <h1>Brak fali 2+ samolotów</h1>
          <p class="hero-sub">
            Najbliższy przylot: <strong>{html.escape(nxt.normalized_flight_number)}</strong>
            o {eta} (wyjście ~{exit_t})
          </p>
        </section>
        """

    return """
    <section class="hero hero-calm">
      <div class="hero-tag">BRAK LOTÓW</div>
      <h1>Brak nadchodzących przylotów</h1>
      <p class="hero-sub">
        Brak zaplanowanych przylotów na POZ w najbliższych 12h (lub sprawdź klucz API w GitHub Secrets).
      </p>
    </section>
    """


def _render_waves(waves: list[ArrivalWave], config: DriverConfig) -> str:
    if not waves:
        return ""
    cards: list[str] = []
    for wave in waves:
        pos_str = wave.recommended_position_time.strftime("%H:%M")
        exit_start = wave.first_exit_time.strftime("%H:%M")
        exit_end = max(f.passenger_exit_time(config) for f in wave.flights).strftime("%H:%M")
        prio_label = "Mocna" if wave.priority == WavePriority.HIGH else "Średnia"
        prio_cls = "badge-high" if wave.priority == WavePriority.HIGH else "badge-med"
        items = ", ".join(
            f"{html.escape(f.normalized_flight_number)} ({html.escape(f.origin or f.origin_iata or '?')})"
            for f in wave.flights
        )
        cards.append(
            f"""
            <div class="wave-card">
              <div class="wave-top">
                <span class="wave-time">Podstaw się: <strong>{pos_str}</strong></span>
                <span class="badge {prio_cls}">{prio_label} · {len(wave.flights)} loty</span>
              </div>
              <div class="wave-meta">Wyjście: {exit_start}–{exit_end} · ~{wave.total_estimated_seats} miejsc</div>
              <div class="wave-list">{items}</div>
            </div>
            """
        )
    return f"""
    <section class="section">
      <h2>Fale przylotów (kolejne 12h)</h2>
      <div class="waves-grid">{''.join(cards)}</div>
    </section>
    """


def _render_flights(flights: list[FlightArrival], wave_flight_keys: set[str], config: DriverConfig) -> str:
    if not flights:
        return ""
    rows: list[str] = []
    for flight in flights:
        key = f"{flight.normalized_flight_number}:{flight.scheduled_time.strftime('%Y%m%d%H%M')}"
        in_wave = key in wave_flight_keys
        sched_str = flight.scheduled_time.strftime("%H:%M")
        eta_str = flight.effective_time.strftime("%H:%M")
        exit_str = flight.passenger_exit_time(config).strftime("%H:%M")
        delay = flight.delay_minutes
        non_schengen = _is_non_schengen(flight, config)
        zone_badge = (
            '<span class="pill pill-nonschengen">Poza Schengen +30m</span>'
            if non_schengen
            else '<span class="pill pill-schengen">Schengen +15m</span>'
        )
        wave_badge = '<span class="pill pill-wave">W FALI</span>' if in_wave else ""
        status_text, status_cls = STATUS_LABELS_PL.get(flight.status, ("Planowy", "status-scheduled"))

        if delay >= 5:
            time_html = f'<span class="time-old">{sched_str}</span> <strong class="time-late">{eta_str}</strong> <span class="delay-tag">+{delay}m</span>'
        elif delay <= -5:
            time_html = f'<span class="time-old">{sched_str}</span> <strong class="time-early">{eta_str}</strong> <span class="delay-tag">{delay}m</span>'
        else:
            time_html = f'<strong>{eta_str}</strong>'

        origin = html.escape(flight.origin or flight.origin_iata or "Nieznane")
        airline = html.escape(flight.airline)
        code = html.escape(flight.normalized_flight_number)
        row_cls = "flight-card flight-cancelled" if flight.status == FlightStatus.CANCELLED else "flight-card"

        rows.append(
            f"""
            <article class="{row_cls}">
              <div class="flight-head">
                <div>
                  <span class="flight-code">{code}</span>
                  <span class="flight-origin">{origin}</span>
                  {f'<span class="flight-airline">{airline}</span>' if airline else ''}
                </div>
                <span class="status-pill {status_cls}">{status_text}</span>
              </div>
              <div class="flight-times">
                <div><span class="lbl">Przylot:</span> {time_html}</div>
                <div><span class="lbl">Wyjście:</span> <strong>~{exit_str}</strong></div>
              </div>
              <div class="flight-badges">{zone_badge}{wave_badge}</div>
            </article>
            """
        )

    return f"""
    <section class="section">
      <h2>Wszystkie przyloty ({len(flights)})</h2>
      <div class="flights-list">{''.join(rows)}</div>
    </section>
    """


def render_dashboard_html(
    flights: Iterable[FlightArrival],
    now: datetime,
    config: DriverConfig,
    is_demo: bool = False,
) -> str:
    """Render a mobile-friendly HTML arrivals & waves board for Poznan-Lawica."""
    horizon = now + timedelta(hours=12)
    recent_cutoff = now - timedelta(minutes=35)
    relevant = [
        f
        for f in flights
        if recent_cutoff <= f.effective_time <= horizon
    ]
    relevant.sort(key=lambda f: f.effective_time)

    wide_cfg = _wide_wave_config(config)
    waves = detect_waves(relevant, now, wide_cfg)
    wave_keys = {
        f"{f.normalized_flight_number}:{f.scheduled_time.strftime('%Y%m%d%H%M')}"
        for w in waves
        for f in w.flights
    }

    demo_banner = (
        '<div class="demo-banner">TRYB DEMO – przykładowe dane testowe</div>'
        if is_demo
        else ""
    )
    updated_str = now.strftime("%d.%m.%Y %H:%M")

    return f"""<!doctype html>
<html lang="pl">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="theme-color" content="#0f172a">
  <title>POZ Ławica – Tablica dla kierowcy</title>
  <style>
    :root {{
      --bg: #0b1120;
      --card: #162033;
      --border: #26344d;
      --text: #f1f5f9;
      --muted: #94a3b8;
      --green: #22c55e;
      --amber: #f59e0b;
      --red: #ef4444;
      --blue: #38bdf8;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      padding: 14px;
      line-height: 1.4;
    }}
    .wrap {{ max-width: 720px; margin: 0 auto; }}
    .topbar {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 10px;
      margin-bottom: 12px;
      flex-wrap: wrap;
    }}
    .brand {{ font-weight: 700; font-size: 1rem; }}
    .updated {{ color: var(--muted); font-size: 0.85rem; }}
    .refresh-btn {{
      background: #1e293b;
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 7px 12px;
      font-size: 0.85rem;
      cursor: pointer;
    }}
    .demo-banner {{
      background: #78350f;
      color: #fef3c7;
      padding: 8px 12px;
      border-radius: 8px;
      margin-bottom: 12px;
      font-weight: 600;
      font-size: 0.85rem;
      text-align: center;
    }}
    .hero {{
      border-radius: 14px;
      padding: 16px;
      margin-bottom: 18px;
      border: 1px solid var(--border);
    }}
    .hero-high {{ background: linear-gradient(135deg, #14532d, #0f172a); border-color: #22c55e; }}
    .hero-medium {{ background: linear-gradient(135deg, #1e3a8a, #0f172a); border-color: #38bdf8; }}
    .hero-calm {{ background: var(--card); }}
    .hero-tag {{
      display: inline-block;
      font-size: 0.72rem;
      font-weight: 700;
      letter-spacing: 0.06em;
      padding: 3px 8px;
      border-radius: 999px;
      background: rgba(255,255,255,0.12);
      margin-bottom: 8px;
    }}
    .hero h1 {{ margin: 0 0 6px 0; font-size: 1.4rem; }}
    .hero-sub, .hero-flights {{ margin: 4px 0; color: #e2e8f0; font-size: 0.95rem; }}
    .section {{ margin-bottom: 20px; }}
    .section h2 {{ font-size: 1rem; color: var(--muted); margin: 0 0 10px 0; text-transform: uppercase; letter-spacing: 0.04em; }}
    .waves-grid, .flights-list {{ display: grid; gap: 10px; }}
    .wave-card, .flight-card {{
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 12px 14px;
    }}
    .wave-top, .flight-head {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 8px;
      flex-wrap: wrap;
    }}
    .wave-time {{ font-size: 1.05rem; }}
    .wave-meta {{ color: var(--muted); font-size: 0.85rem; margin-top: 4px; }}
    .wave-list {{ margin-top: 6px; font-size: 0.9rem; }}
    .badge, .pill, .status-pill {{
      display: inline-block;
      font-size: 0.75rem;
      font-weight: 600;
      padding: 2px 8px;
      border-radius: 999px;
    }}
    .badge-high {{ background: rgba(34,197,94,0.2); color: #86efac; }}
    .badge-med {{ background: rgba(56,189,248,0.2); color: #7dd3fc; }}
    .flight-code {{ font-weight: 700; font-size: 1.05rem; margin-right: 6px; }}
    .flight-origin {{ font-weight: 600; }}
    .flight-airline {{ color: var(--muted); font-size: 0.85rem; margin-left: 6px; }}
    .flight-times {{
      display: flex;
      gap: 18px;
      margin-top: 8px;
      font-size: 0.95rem;
      flex-wrap: wrap;
    }}
    .lbl {{ color: var(--muted); }}
    .time-old {{ text-decoration: line-through; color: var(--muted); margin-right: 4px; }}
    .time-late {{ color: #fbbf24; }}
    .time-early {{ color: #4ade80; }}
    .delay-tag {{ color: #fca5a5; font-size: 0.82rem; font-weight: 700; }}
    .flight-badges {{ display: flex; gap: 6px; margin-top: 8px; flex-wrap: wrap; }}
    .pill-schengen {{ background: rgba(148,163,184,0.16); color: #cbd5e1; }}
    .pill-nonschengen {{ background: rgba(245,158,11,0.18); color: #fcd34d; }}
    .pill-wave {{ background: rgba(34,197,94,0.2); color: #86efac; }}
    .status-scheduled {{ background: rgba(148,163,184,0.18); color: #e2e8f0; }}
    .status-enroute {{ background: rgba(56,189,248,0.2); color: #7dd3fc; }}
    .status-delayed {{ background: rgba(245,158,11,0.22); color: #fcd34d; }}
    .status-landed {{ background: rgba(34,197,94,0.22); color: #86efac; }}
    .status-cancelled {{ background: rgba(239,68,68,0.22); color: #fca5a5; }}
    .flight-cancelled {{ opacity: 0.65; }}
  </style>
</head>
<body>
  <main class="wrap">
    <header class="topbar">
      <div>
        <div class="brand">POZ Poznań–Ławica · Kierowca</div>
        <div class="updated">Aktualizacja: {updated_str}</div>
      </div>
      <button class="refresh-btn" onclick="location.reload()">Odśwież</button>
    </header>
    {demo_banner}
    {_render_hero(waves, relevant, now, config)}
    {_render_waves(waves, config)}
    {_render_flights(relevant, wave_keys, config)}
  </main>
</body>
</html>
"""


def write_dashboard(
    output_path: str | Path,
    flights: Iterable[FlightArrival],
    now: datetime,
    config: DriverConfig,
    is_demo: bool = False,
) -> Path:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    html_doc = render_dashboard_html(flights, now, config, is_demo=is_demo)
    path.write_text(html_doc, encoding="utf-8")
    return path
