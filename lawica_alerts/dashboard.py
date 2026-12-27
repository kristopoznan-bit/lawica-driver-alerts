from __future__ import annotations

from datetime import datetime, timedelta
import html
from pathlib import Path
from typing import Iterable

from .analyzer import detect_waves
from .models import (
    ArrivalWave,
    DriverConfig,
    FlightArrival,
    FlightStatus,
    WavePriority,
    format_airline_label,
    format_origin_label,
    next_day_horizon,
    warsaw_timestamp_ms,
    wide_lookahead_config,
)


STATUS_LABELS_PL = {
    FlightStatus.SCHEDULED: ("Planowy", "st-scheduled"),
    FlightStatus.EN_ROUTE: ("W locie", "st-enroute"),
    FlightStatus.DELAYED: ("Opóźniony", "st-delayed"),
    FlightStatus.LANDED: ("Wylądował", "st-landed"),
    FlightStatus.CANCELLED: ("Odwołany", "st-cancelled"),
}


def _is_non_schengen(flight: FlightArrival, config: DriverConfig) -> bool:
    if flight.is_non_schengen is not None:
        return flight.is_non_schengen
    return flight.origin_iata.upper().strip() in config.non_schengen_iata_codes


def _split_origin_parts(flight: FlightArrival) -> tuple[str, str]:
    iata = flight.origin_iata.upper().strip()
    label = format_origin_label(flight.origin, iata)
    if iata and label.endswith(f"({iata})"):
        city = label[: -(len(iata) + 2)].strip()
        return city or iata, iata
    return label or "Nieznane", iata


def _render_hero(
    waves: list[ArrivalWave],
    flights: list[FlightArrival],
    now: datetime,
    config: DriverConfig,
) -> str:
    if waves:
        next_wave = waves[0]
        pos_str = next_wave.recommended_position_time.strftime("%H:%M")
        exit_start = next_wave.first_exit_time.strftime("%H:%M")
        exit_end = max(f.passenger_exit_time(config) for f in next_wave.flights).strftime("%H:%M")
        is_now = next_wave.recommended_position_time <= now <= next_wave.first_exit_time + timedelta(minutes=15)
        badge = "MOCNA FALA" if next_wave.priority == WavePriority.HIGH else "FALA PRZYLOTÓW"
        hero_cls = "hero-high" if next_wave.priority == WavePriority.HIGH else "hero-med"
        headline = f"PODSTAW SIĘ TERAZ ({pos_str})" if is_now else f"Podstaw się na {pos_str}"
        codes = " · ".join(html.escape(f.normalized_flight_number) for f in next_wave.flights)

        wave_chips: list[str] = []
        for idx, wave in enumerate(waves[:5]):
            w_pos = wave.recommended_position_time.strftime("%H:%M")
            w_ex_start = wave.first_exit_time.strftime("%H:%M")
            w_ex_end = max(f.passenger_exit_time(config) for f in wave.flights).strftime("%H:%M")
            chip_cls = "wave-chip chip-high" if wave.priority == WavePriority.HIGH else "wave-chip"
            if idx == 0:
                chip_cls += " chip-active"
            wave_chips.append(
                f'<div class="{chip_cls}">'
                f'<span class="chip-time">{w_pos}</span>'
                f'<span class="chip-meta">{len(wave.flights)} loty · wyj. {w_ex_start}–{w_ex_end}</span>'
                f"</div>"
            )

        return f"""
        <section class="hero {hero_cls}">
          <div class="hero-row">
            <span class="hero-tag">{badge}</span>
            <span class="hero-cap">{len(next_wave.flights)} samoloty · ~{next_wave.total_estimated_seats} miejsc</span>
          </div>
          <h1>{headline}</h1>
          <div class="hero-sub">Wyjście pasażerów: <strong>{exit_start}–{exit_end}</strong> &nbsp;·&nbsp; {codes}</div>
          <div class="wave-strip">{''.join(wave_chips)}</div>
        </section>
        """

    active = [f for f in flights if f.status != FlightStatus.CANCELLED]
    if active:
        nxt = active[0]
        eta = nxt.effective_time.strftime("%H:%M")
        exit_t = nxt.passenger_exit_time(config).strftime("%H:%M")
        city, iata = _split_origin_parts(nxt)
        origin_txt = f"{html.escape(city)} ({html.escape(iata)})" if iata else html.escape(city)
        return f"""
        <section class="hero hero-calm">
          <div class="hero-row">
            <span class="hero-tag">POJEDYNCZE PRZYLOTY</span>
          </div>
          <h1>Brak fali 2+ samolotów</h1>
          <div class="hero-sub">
            Najbliższy przylot: <strong>{html.escape(nxt.normalized_flight_number)}</strong> z {origin_txt}
            o <strong>{eta}</strong> (wyjście ~{exit_t})
          </div>
        </section>
        """

    return """
    <section class="hero hero-calm">
      <div class="hero-row"><span class="hero-tag">BRAK LOTÓW</span></div>
      <h1>Brak nadchodzących przylotów</h1>
      <div class="hero-sub">Brak zaplanowanych przylotów na POZ do 02:00 następnego dnia.</div>
    </section>
    """


def _render_timetable_rows(
    flights: list[FlightArrival],
    wave_flight_keys: set[str],
    config: DriverConfig,
) -> str:
    if not flights:
        return '<div class="empty-msg">Brak lotów do wyświetlenia.</div>'

    rows: list[str] = []
    for flight in flights:
        key = f"{flight.normalized_flight_number}:{flight.scheduled_time.strftime('%Y%m%d%H%M')}"
        in_wave = key in wave_flight_keys
        sched_str = flight.scheduled_time.strftime("%H:%M")
        eta_str = flight.effective_time.strftime("%H:%M")
        exit_str = flight.passenger_exit_time(config).strftime("%H:%M")
        delay = flight.delay_minutes
        non_schengen = _is_non_schengen(flight, config)
        status_text, status_cls = STATUS_LABELS_PL.get(flight.status, ("Planowy", "st-scheduled"))

        if delay >= 5:
            time_html = (
                f'<div class="t-main t-late">{eta_str}</div>'
                f'<div class="t-sub"><span class="t-old">{sched_str}</span> <span class="t-diff-late">+{delay}m</span></div>'
            )
        elif delay <= -5:
            time_html = (
                f'<div class="t-main t-early">{eta_str}</div>'
                f'<div class="t-sub"><span class="t-old">{sched_str}</span> <span class="t-diff-early">{delay}m</span></div>'
            )
        else:
            time_html = f'<div class="t-main">{eta_str}</div>'

        city, iata = _split_origin_parts(flight)
        code = html.escape(flight.normalized_flight_number)
        airline = html.escape(format_airline_label(flight.airline, flight.normalized_flight_number))
        aircraft = html.escape(flight.aircraft_type.upper())

        meta_parts = [f'<span class="f-code">{code}</span>']
        if airline:
            meta_parts.append(airline)
        if aircraft:
            meta_parts.append(f'<span class="f-ac">{aircraft}</span>')

        tags_html: list[str] = []
        if in_wave:
            tags_html.append('<span class="tag tag-wave">FALA</span>')
        if non_schengen:
            tags_html.append('<span class="tag tag-ns">Poza Schengen +30m</span>')

        is_live_or_landed = "1" if flight.status in (FlightStatus.EN_ROUTE, FlightStatus.LANDED) else "0"
        is_wave_attr = "1" if in_wave else "0"
        exit_ms = warsaw_timestamp_ms(flight.passenger_exit_time(config))
        row_cls = "f-row f-row-cancelled" if flight.status == FlightStatus.CANCELLED else "f-row"
        if in_wave and flight.status != FlightStatus.CANCELLED:
            row_cls += " f-row-wave"

        rows.append(
            f"""
            <div class="{row_cls}" data-wave="{is_wave_attr}" data-live="{is_live_or_landed}" data-exit-ms="{exit_ms}">
              <div class="col-time">
                {time_html}
                <div class="t-exit">Wyj. ~{exit_str}</div>
              </div>
              <div class="col-flight">
                <div class="f-dest">
                  <span class="f-city">{html.escape(city)}</span>
                  {f'<span class="f-iata">{html.escape(iata)}</span>' if iata else ''}
                </div>
                <div class="f-meta">{' · '.join(meta_parts)}</div>
                {f'<div class="f-tags">{"".join(tags_html)}</div>' if tags_html else ''}
              </div>
              <div class="col-status">
                <span class="st-badge {status_cls}"><span class="st-dot"></span>{status_text}</span>
              </div>
            </div>
            """
        )

    return "".join(rows)


def render_dashboard_html(
    flights: Iterable[FlightArrival],
    now: datetime,
    config: DriverConfig,
    is_demo: bool = False,
) -> str:
    """Render a Flightradar-inspired mobile arrivals timetable until 02:00 next day."""
    horizon = next_day_horizon(now)
    recent_exit_cutoff = now - timedelta(minutes=15)
    relevant = [
        f
        for f in flights
        if f.passenger_exit_time(config) >= recent_exit_cutoff
        and f.effective_time <= horizon
    ]
    relevant.sort(key=lambda f: f.effective_time)

    wide_cfg = wide_lookahead_config(config, now)
    waves = detect_waves(relevant, now, wide_cfg)
    wave_keys = {
        f"{f.normalized_flight_number}:{f.scheduled_time.strftime('%Y%m%d%H%M')}"
        for w in waves
        for f in w.flights
    }
    wave_count = sum(
        1
        for f in relevant
        if f"{f.normalized_flight_number}:{f.scheduled_time.strftime('%Y%m%d%H%M')}" in wave_keys
    )
    live_count = sum(
        1
        for f in relevant
        if f.status in (FlightStatus.EN_ROUTE, FlightStatus.LANDED)
    )

    demo_banner = (
        '<div class="demo-banner">TRYB DEMO – przykładowe dane testowe</div>'
        if is_demo
        else ""
    )
    updated_str = f'{now.strftime("%d.%m.%Y · %H:%M")} · widok do 02:00'

    return f"""<!doctype html>
<html lang="pl">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta http-equiv="Cache-Control" content="no-cache, no-store, must-revalidate">
  <meta http-equiv="Pragma" content="no-cache">
  <meta http-equiv="Expires" content="0">
  <meta name="theme-color" content="#111827">
  <title>POZ Ławica · Przyloty na żywo</title>
  <style>
    :root {{
      --bg: #0f172a;
      --panel: #182235;
      --panel-hover: #1e293b;
      --border: #283548;
      --text: #f8fafc;
      --muted: #94a3b8;
      --gold: #fbbf24;
      --green: #22c55e;
      --blue: #38bdf8;
      --red: #f87171;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      padding: 10px 12px 28px;
      line-height: 1.35;
      -webkit-font-smoothing: antialiased;
    }}
    .wrap {{ max-width: 720px; margin: 0 auto; }}
    .topbar {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 10px;
      padding: 4px 2px 10px;
      border-bottom: 1px solid var(--border);
      margin-bottom: 10px;
    }}
    .brand-row {{ display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }}
    .iata-box {{
      background: var(--gold);
      color: #111827;
      font-weight: 800;
      font-size: 0.85rem;
      padding: 2px 7px;
      border-radius: 5px;
      letter-spacing: 0.04em;
    }}
    .brand {{ font-weight: 700; font-size: 1.02rem; }}
    .updated {{ color: var(--muted); font-size: 0.78rem; margin-top: 2px; }}
    .refresh-btn {{
      background: var(--panel);
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 7px 12px;
      font-size: 0.82rem;
      font-weight: 600;
      cursor: pointer;
    }}
    .demo-banner {{
      background: #78350f;
      color: #fef3c7;
      padding: 7px 10px;
      border-radius: 8px;
      margin-bottom: 10px;
      font-weight: 600;
      font-size: 0.82rem;
      text-align: center;
    }}
    .hero {{
      border-radius: 12px;
      padding: 12px 14px;
      margin-bottom: 12px;
      border: 1px solid var(--border);
    }}
    .hero-high {{ background: linear-gradient(135deg, #134e2a, #162033); border-color: #22c55e; }}
    .hero-med {{ background: linear-gradient(135deg, #173463, #162033); border-color: #38bdf8; }}
    .hero-calm {{ background: var(--panel); }}
    .hero-row {{ display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 4px; }}
    .hero-tag {{
      font-size: 0.7rem;
      font-weight: 800;
      letter-spacing: 0.06em;
      color: var(--gold);
    }}
    .hero-cap {{ font-size: 0.78rem; color: #cbd5e1; }}
    .hero h1 {{ margin: 0 0 4px; font-size: 1.25rem; letter-spacing: -0.01em; }}
    .hero-sub {{ font-size: 0.86rem; color: #e2e8f0; }}
    .wave-strip {{
      display: flex;
      gap: 8px;
      overflow-x: auto;
      padding-top: 10px;
      margin-top: 10px;
      border-top: 1px solid rgba(255,255,255,0.1);
    }}
    .wave-chip {{
      flex: 0 0 auto;
      background: rgba(15, 23, 42, 0.55);
      border: 1px solid rgba(255,255,255,0.14);
      border-radius: 8px;
      padding: 6px 10px;
      font-variant-numeric: tabular-nums;
    }}
    .chip-active {{ border-color: var(--gold); }}
    .chip-high .chip-time {{ color: #86efac; }}
    .chip-time {{ display: block; font-weight: 800; font-size: 0.95rem; }}
    .chip-meta {{ display: block; font-size: 0.72rem; color: #cbd5e1; }}
    .filters {{
      display: flex;
      gap: 6px;
      margin-bottom: 8px;
      overflow-x: auto;
    }}
    .flt-btn {{
      background: var(--panel);
      color: var(--muted);
      border: 1px solid var(--border);
      border-radius: 999px;
      padding: 6px 12px;
      font-size: 0.8rem;
      font-weight: 600;
      cursor: pointer;
      white-space: nowrap;
    }}
    .flt-btn.active {{
      background: var(--gold);
      color: #111827;
      border-color: var(--gold);
    }}
    .board {{
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 12px;
      overflow: hidden;
    }}
    .board-head {{
      display: grid;
      grid-template-columns: 82px 1fr auto;
      gap: 10px;
      padding: 8px 12px;
      font-size: 0.68rem;
      font-weight: 700;
      letter-spacing: 0.06em;
      color: var(--muted);
      text-transform: uppercase;
      background: rgba(15, 23, 42, 0.45);
      border-bottom: 1px solid var(--border);
    }}
    .f-row {{
      display: grid;
      grid-template-columns: 82px 1fr auto;
      gap: 10px;
      align-items: center;
      padding: 11px 12px;
      border-bottom: 1px solid var(--border);
    }}
    .f-row:last-child {{ border-bottom: none; }}
    .f-row-wave {{ border-left: 3px solid var(--green); padding-left: 9px; }}
    .f-row-cancelled {{ opacity: 0.55; }}
    .col-time {{ font-variant-numeric: tabular-nums; }}
    .t-main {{ font-size: 1.15rem; font-weight: 800; letter-spacing: -0.02em; }}
    .t-late {{ color: var(--gold); }}
    .t-early {{ color: #4ade80; }}
    .t-sub {{ font-size: 0.72rem; margin-top: 1px; }}
    .t-old {{ text-decoration: line-through; color: var(--muted); }}
    .t-diff-late {{ color: var(--red); font-weight: 700; }}
    .t-diff-early {{ color: #4ade80; font-weight: 700; }}
    .t-exit {{ font-size: 0.74rem; color: #cbd5e1; margin-top: 3px; font-weight: 600; }}
    .col-flight {{ min-width: 0; }}
    .f-dest {{ display: flex; align-items: baseline; gap: 6px; flex-wrap: wrap; }}
    .f-city {{ font-size: 1rem; font-weight: 700; color: var(--text); }}
    .f-iata {{
      font-size: 0.72rem;
      font-weight: 700;
      color: var(--gold);
      background: rgba(251, 191, 36, 0.12);
      padding: 1px 5px;
      border-radius: 4px;
    }}
    .f-meta {{ font-size: 0.8rem; color: var(--muted); margin-top: 2px; }}
    .f-code {{ color: #e2e8f0; font-weight: 700; }}
    .f-ac {{ color: var(--muted); }}
    .f-tags {{ display: flex; gap: 5px; margin-top: 5px; flex-wrap: wrap; }}
    .tag {{
      font-size: 0.68rem;
      font-weight: 700;
      padding: 1px 6px;
      border-radius: 4px;
    }}
    .tag-wave {{ background: rgba(34, 197, 94, 0.18); color: #86efac; }}
    .tag-ns {{ background: rgba(245, 158, 11, 0.16); color: #fcd34d; }}
    .col-status {{ text-align: right; }}
    .st-badge {{
      display: inline-flex;
      align-items: center;
      gap: 5px;
      font-size: 0.76rem;
      font-weight: 700;
      white-space: nowrap;
    }}
    .st-dot {{ width: 7px; height: 7px; border-radius: 50%; display: inline-block; }}
    .st-scheduled {{ color: #cbd5e1; }}
    .st-scheduled .st-dot {{ background: #94a3b8; }}
    .st-enroute {{ color: var(--blue); }}
    .st-enroute .st-dot {{ background: var(--blue); }}
    .st-delayed {{ color: var(--gold); }}
    .st-delayed .st-dot {{ background: var(--gold); }}
    .st-landed {{ color: #4ade80; }}
    .st-landed .st-dot {{ background: var(--green); }}
    .st-cancelled {{ color: var(--red); }}
    .st-cancelled .st-dot {{ background: var(--red); }}
    .empty-msg {{ padding: 18px; text-align: center; color: var(--muted); font-size: 0.9rem; }}
    .hidden {{ display: none !important; }}
  </style>
</head>
<body>
  <main class="wrap">
    <header class="topbar">
      <div>
        <div class="brand-row">
          <span class="iata-box">POZ</span>
          <span class="brand">Poznań–Ławica · Przyloty</span>
        </div>
        <div class="updated">Aktualizacja: {updated_str}</div>
      </div>
      <button class="refresh-btn" onclick="location.reload()">Odśwież</button>
    </header>
    {demo_banner}
    {_render_hero(waves, relevant, now, config)}
    <div class="filters">
      <button class="flt-btn active" data-mode="all" onclick="filterRows('all', this)">Wszystkie (<span id="cnt-all">{len(relevant)}</span>)</button>
      <button class="flt-btn" data-mode="wave" onclick="filterRows('wave', this)">Tylko fale (<span id="cnt-wave">{wave_count}</span>)</button>
      <button class="flt-btn" data-mode="live" onclick="filterRows('live', this)">W locie / Wylądowały (<span id="cnt-live">{live_count}</span>)</button>
      <button class="flt-btn" data-mode="past" onclick="filterRows('past', this)">Minione (<span id="cnt-past">0</span>)</button>
    </div>
    <section class="board">
      <div class="board-head">
        <div>Przylot</div>
        <div>Kierunek / Lot</div>
        <div style="text-align:right">Status</div>
      </div>
      <div id="flights-body">
        {_render_timetable_rows(relevant, wave_keys, config)}
      </div>
    </section>
  </main>
  <script>
    const GENERATED_MS = {warsaw_timestamp_ms(now)};
    let currentMode = 'all';

    function refreshClientClockFilter() {{
      const cutoff = Date.now() - 15 * 60 * 1000;
      let cntAll = 0, cntWave = 0, cntLive = 0, cntPast = 0;
      document.querySelectorAll('#flights-body .f-row').forEach(row => {{
        const exitMs = Number(row.dataset.exitMs || 0);
        const isPast = exitMs > 0 && exitMs < cutoff;
        row.dataset.past = isPast ? '1' : '0';
        if (isPast) {{
          cntPast++;
        }} else {{
          cntAll++;
          if (row.dataset.wave === '1') cntWave++;
          if (row.dataset.live === '1') cntLive++;
        }}
      }});
      document.getElementById('cnt-all').textContent = cntAll;
      document.getElementById('cnt-wave').textContent = cntWave;
      document.getElementById('cnt-live').textContent = cntLive;
      document.getElementById('cnt-past').textContent = cntPast;
      applyFilter();
    }}

    function applyFilter() {{
      document.querySelectorAll('#flights-body .f-row').forEach(row => {{
        const isPast = row.dataset.past === '1';
        const show =
          (currentMode === 'past' && isPast) ||
          (!isPast && (
            currentMode === 'all' ||
            (currentMode === 'wave' && row.dataset.wave === '1') ||
            (currentMode === 'live' && row.dataset.live === '1')
          ));
        row.classList.toggle('hidden', !show);
      }});
    }}

    function filterRows(mode, btn) {{
      currentMode = mode;
      document.querySelectorAll('.flt-btn').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      applyFilter();
    }}

    function maybeReloadIfStale() {{
      if (Date.now() - GENERATED_MS > 25 * 60 * 1000 && !sessionStorage.getItem('lawica_reloaded')) {{
        sessionStorage.setItem('lawica_reloaded', '1');
        location.replace(location.pathname + '?v=' + Date.now());
      }}
    }}

    refreshClientClockFilter();
    maybeReloadIfStale();
    document.addEventListener('visibilitychange', () => {{
      if (!document.hidden) {{
        refreshClientClockFilter();
        maybeReloadIfStale();
      }}
    }});
  </script>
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
