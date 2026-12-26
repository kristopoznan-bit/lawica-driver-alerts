from __future__ import annotations

from datetime import datetime, timedelta
from html.parser import HTMLParser
import json
import re
from typing import Any, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .models import (
    FlightArrival,
    FlightStatus,
    format_airline_label,
    format_origin_label,
    to_warsaw_naive,
)


USER_AGENT = "LawicaDriverAlerts/1.0 (+https://github.com/local/lawica-driver-alerts)"
FLIGHT_CODE_RE = re.compile(r"\b([A-Z]{2,3}\s?\d{2,4})\b")
TIME_RE = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")
IATA_RE = re.compile(r"\(([A-Z]{3})\)")


def _http_get_text(url: str, headers: Optional[dict[str, str]] = None, timeout: int = 15) -> str:
    req_headers = {"User-Agent": USER_AGENT}
    if headers:
        req_headers.update(headers)
    req = Request(url, headers=req_headers, method="GET")
    with urlopen(req, timeout=timeout) as resp:
        charset = resp.headers.get_content_charset() or "utf-8"
        return resp.read().decode(charset, errors="replace")


def _parse_time_on_date(time_str: str, base_date: datetime) -> Optional[datetime]:
    match = TIME_RE.search(time_str or "")
    if not match:
        return None
    hour, minute = int(match.group(1)), int(match.group(2))
    candidate = base_date.replace(hour=hour, minute=minute, second=0, microsecond=0)
    # Handle flights just after midnight when queried late at night.
    if candidate < base_date - timedelta(hours=12):
        candidate += timedelta(days=1)
    return candidate


def _map_status(raw_status: str, scheduled: datetime, estimated: Optional[datetime]) -> FlightStatus:
    lower = (raw_status or "").lower()
    if any(word in lower for word in ("odwoł", "cancel", "cnl")):
        return FlightStatus.CANCELLED
    if any(word in lower for word in ("wyląd", "land", "arrived", "bieg")):
        return FlightStatus.LANDED
    if any(word in lower for word in ("opóźn", "delay")):
        return FlightStatus.DELAYED
    if any(word in lower for word in ("w locie", "airborne", "en route", "expected")):
        return FlightStatus.EN_ROUTE
    if estimated and (estimated - scheduled).total_seconds() >= 300:
        return FlightStatus.DELAYED
    return FlightStatus.SCHEDULED


class _TableRowParser(HTMLParser):
    """Minimal HTML table row extractor for airport arrival tables."""

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[list[str]] = []
        self._in_tr = False
        self._in_cell = False
        self._current_row: list[str] = []
        self._current_cell: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        if tag == "tr":
            self._in_tr = True
            self._current_row = []
        elif tag in ("td", "th") and self._in_tr:
            self._in_cell = True
            self._current_cell = []

    def handle_endtag(self, tag: str) -> None:
        if tag in ("td", "th") and self._in_cell:
            self._in_cell = False
            text = " ".join("".join(self._current_cell).split())
            self._current_row.append(text)
        elif tag == "tr" and self._in_tr:
            self._in_tr = False
            if any(self._current_row):
                self.rows.append(self._current_row)

    def handle_data(self, data: str) -> None:
        if self._in_cell:
            self._current_cell.append(data)


def parse_lawica_json(payload: Any, now: datetime) -> list[FlightArrival]:
    """Parse common JSON structures for airport arrival boards."""
    records: list[dict[str, Any]]
    if isinstance(payload, list):
        records = [r for r in payload if isinstance(r, dict)]
    elif isinstance(payload, dict):
        for key in ("arrivals", "flights", "data", "items", "results"):
            val = payload.get(key)
            if isinstance(val, list):
                records = [r for r in val if isinstance(r, dict)]
                break
        else:
            records = []
    else:
        return []

    flights: list[FlightArrival] = []
    for rec in records:
        flight_no = str(
            rec.get("flight_number")
            or rec.get("flightNumber")
            or rec.get("flight")
            or rec.get("number")
            or ""
        ).strip()
        if not flight_no:
            continue

        sched_raw = str(
            rec.get("scheduled_time")
            or rec.get("scheduled")
            or rec.get("std")
            or rec.get("sta")
            or rec.get("time")
            or ""
        )
        est_raw = str(
            rec.get("estimated_time")
            or rec.get("estimated")
            or rec.get("eta")
            or rec.get("expected")
            or ""
        )

        scheduled = _parse_iso_or_hhmm(sched_raw, now)
        if scheduled is None:
            continue
        estimated = _parse_iso_or_hhmm(est_raw, now)
        status_raw = str(rec.get("status") or rec.get("remark") or "")

        origin = str(rec.get("origin") or rec.get("from") or rec.get("city") or "")
        origin_iata = str(rec.get("origin_iata") or rec.get("iata") or "")
        if not origin_iata and origin:
            match = IATA_RE.search(origin)
            if match:
                origin_iata = match.group(1)

        flights.append(
            FlightArrival(
                flight_number=flight_no,
                airline=str(rec.get("airline") or rec.get("carrier") or ""),
                origin=origin,
                origin_iata=origin_iata,
                scheduled_time=scheduled,
                estimated_time=estimated,
                status=_map_status(status_raw, scheduled, estimated),
                aircraft_type=str(rec.get("aircraft") or rec.get("aircraft_type") or ""),
                source="lawica_json",
            )
        )
    return flights


def _parse_iso_or_hhmm(value: str, now: datetime) -> Optional[datetime]:
    val = (value or "").strip()
    if not val:
        return None
    try:
        dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
        if dt.tzinfo is not None and now.tzinfo is None:
            return to_warsaw_naive(dt)
        return dt
    except ValueError:
        return _parse_time_on_date(val, now)


def parse_lawica_html(html_text: str, now: datetime) -> list[FlightArrival]:
    """Best-effort parser for server-rendered HTML arrival tables."""
    parser = _TableRowParser()
    parser.feed(html_text)
    flights: list[FlightArrival] = []

    for row in parser.rows:
        joined = " | ".join(row)
        flight_match = FLIGHT_CODE_RE.search(joined.upper())
        times = TIME_RE.findall(joined)
        if not flight_match or not times:
            continue

        flight_no = flight_match.group(1)
        sched = _parse_time_on_date(f"{times[0][0]}:{times[0][1]}", now)
        if sched is None:
            continue
        est = (
            _parse_time_on_date(f"{times[1][0]}:{times[1][1]}", now)
            if len(times) >= 2
            else None
        )

        iata_match = IATA_RE.search(joined.upper())
        origin_iata = iata_match.group(1) if iata_match else ""
        origin_parts = [
            cell
            for cell in row
            if cell
            and flight_no not in cell.upper()
            and not TIME_RE.fullmatch(cell.strip())
        ]
        origin = origin_parts[0] if origin_parts else origin_iata

        flights.append(
            FlightArrival(
                flight_number=flight_no,
                airline="",
                origin=origin,
                origin_iata=origin_iata,
                scheduled_time=sched,
                estimated_time=est,
                status=_map_status(joined, sched, est),
                source="lawica_html",
            )
        )
    return flights


class LawicaWebsiteSource:
    """Fetches arrivals from Poznan-Lawica airport website or configured JSON feed."""

    def __init__(self, page_url: str, json_url: str = "") -> None:
        self.page_url = page_url
        self.json_url = json_url

    def fetch(self, now: datetime) -> list[FlightArrival]:
        if self.json_url:
            raw = _http_get_text(self.json_url)
            return parse_lawica_json(json.loads(raw), now)

        raw = _http_get_text(self.page_url)
        stripped = raw.lstrip()
        if stripped.startswith("{") or stripped.startswith("["):
            return parse_lawica_json(json.loads(raw), now)
        return parse_lawica_html(raw, now)


class AirLabsSource:
    """AirLabs Schedules API adapter (free tier: ~1,000 requests/month, no card)."""

    API_URL = "https://airlabs.co/api/v9/schedules"

    def __init__(self, api_key: str, airport_iata: str = "POZ") -> None:
        self.api_key = api_key.strip()
        self.airport_iata = airport_iata.upper().strip()

    def parse_response(self, payload: dict[str, Any], now: datetime) -> list[FlightArrival]:
        items = payload.get("response", []) if isinstance(payload, dict) else []
        operating_candidates: list[FlightArrival] = []
        codeshare_candidates: list[FlightArrival] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            flight_no = str(item.get("flight_iata") or item.get("flight_icao") or "").strip()
            if not flight_no:
                continue

            sched_raw = str(
                item.get("arr_time")
                or item.get("arr_estimated")
                or item.get("arr_actual")
                or ""
            )
            est_raw = str(item.get("arr_actual") or item.get("arr_estimated") or "")
            scheduled = _parse_iso_or_hhmm(sched_raw.replace(" ", "T"), now)
            if scheduled is None:
                continue
            estimated = _parse_iso_or_hhmm(est_raw.replace(" ", "T"), now) if est_raw else None

            raw_status = str(item.get("status") or "")
            if raw_status == "active" or raw_status == "en-route":
                status = FlightStatus.EN_ROUTE
            else:
                status = _map_status(raw_status, scheduled, estimated)

            origin_iata = str(item.get("dep_iata") or "").upper()
            raw_airline = str(item.get("airline_iata") or "")
            arrival = FlightArrival(
                flight_number=flight_no,
                airline=format_airline_label(raw_airline, flight_no),
                origin=format_origin_label("", origin_iata),
                origin_iata=origin_iata,
                scheduled_time=scheduled,
                estimated_time=estimated,
                status=status,
                aircraft_type=str(item.get("aircraft_icao") or ""),
                source="airlabs",
            )
            if item.get("cs_flight_iata") or item.get("cs_flight_icao"):
                codeshare_candidates.append(arrival)
            else:
                operating_candidates.append(arrival)

        return deduplicate_codeshares(operating_candidates + codeshare_candidates)

    def fetch(self, now: datetime) -> list[FlightArrival]:
        if not self.api_key:
            return []
        params = urlencode(
            {
                "arr_iata": self.airport_iata,
                "api_key": self.api_key,
            }
        )
        raw = _http_get_text(f"{self.API_URL}?{params}")
        payload = json.loads(raw)
        if isinstance(payload, dict) and payload.get("error"):
            err_msg = payload["error"].get("message", str(payload["error"]))
            raise ValueError(f"AirLabs API error: {err_msg}")
        return self.parse_response(payload, now)


class AeroDataBoxSource:
    """AeroDataBox FIDS API via RapidAPI (better coverage for charter flights)."""

    API_HOST = "aerodatabox.p.rapidapi.com"

    def __init__(self, api_key: str, airport_icao: str = "EPPO") -> None:
        self.api_key = api_key.strip()
        self.airport_icao = airport_icao.upper().strip()

    def parse_response(self, payload: dict[str, Any], now: datetime) -> list[FlightArrival]:
        items = payload.get("arrivals", []) if isinstance(payload, dict) else []
        flights: list[FlightArrival] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            flight_no = str(item.get("number") or "").strip()
            if not flight_no:
                continue

            movement = item.get("arrival") or {}
            sched_dict = movement.get("scheduledTime") or {}
            rev_dict = movement.get("revisedTime") or movement.get("predictedTime") or {}
            sched_raw = str(sched_dict.get("local") or sched_dict.get("utc") or "")
            est_raw = str(rev_dict.get("local") or rev_dict.get("utc") or "")

            scheduled = _parse_iso_or_hhmm(sched_raw, now) or _parse_iso_or_hhmm(est_raw, now)
            if scheduled is None:
                continue
            estimated = _parse_iso_or_hhmm(est_raw, now) if est_raw else None

            dep_airport = (item.get("departure") or {}).get("airport") or {}
            origin_iata = str(dep_airport.get("iata") or "").upper()
            origin_name = str(dep_airport.get("name") or "")
            airline_name = str((item.get("airline") or {}).get("name") or "")
            aircraft_model = str((item.get("aircraft") or {}).get("model") or "")
            status = _map_status(str(item.get("status") or ""), scheduled, estimated)

            flights.append(
                FlightArrival(
                    flight_number=flight_no,
                    airline=airline_name,
                    origin=format_origin_label(origin_name, origin_iata),
                    origin_iata=origin_iata,
                    scheduled_time=scheduled,
                    estimated_time=estimated,
                    status=status,
                    aircraft_type=aircraft_model,
                    source="aerodatabox",
                )
            )
        return deduplicate_codeshares(flights)

    def fetch(self, now: datetime) -> list[FlightArrival]:
        if not self.api_key:
            return []
        params = urlencode(
            {
                "offsetMinutes": -60,
                "durationMinutes": 720,
                "direction": "Arrival",
                "withLeg": "true",
                "withCancelled": "true",
                "withCodeshared": "false",
            }
        )
        url = f"https://{self.API_HOST}/flights/airports/icao/{self.airport_icao}?{params}"
        headers = {
            "X-RapidAPI-Key": self.api_key,
            "X-RapidAPI-Host": self.API_HOST,
            "Accept": "application/json",
        }
        raw = _http_get_text(url, headers=headers)
        return self.parse_response(json.loads(raw), now)


class FlightradarOfficialSource:
    """Official Flightradar24 API adapter (requires user's FR24 API bearer token)."""

    API_BASE = "https://fr24api.flightradar24.com/api"

    def __init__(self, api_token: str, airport_icao: str = "EPPO") -> None:
        self.api_token = api_token
        self.airport_icao = airport_icao

    def fetch(self, now: datetime) -> list[FlightArrival]:
        if not self.api_token:
            return []
        params = urlencode({"airports": f"inbound:{self.airport_icao}"})
        url = f"{self.API_BASE}/live/flight-positions/full?{params}"
        headers = {
            "Authorization": f"Bearer {self.api_token}",
            "Accept": "application/json",
            "Accept-Version": "v1",
        }
        raw = _http_get_text(url, headers=headers)
        payload = json.loads(raw)
        items = payload.get("data", []) if isinstance(payload, dict) else []

        flights: list[FlightArrival] = []
        for item in items:
            flight_no = str(item.get("flight") or item.get("callsign") or "").strip()
            if not flight_no:
                continue
            eta_str = str(item.get("eta") or item.get("datetime_eta") or "")
            eta = _parse_iso_or_hhmm(eta_str, now) or now
            sched = _parse_iso_or_hhmm(str(item.get("datetime_scheduled") or ""), now) or eta
            origin_iata = str(item.get("orig_iata") or "")
            flights.append(
                FlightArrival(
                    flight_number=flight_no,
                    airline=str(item.get("operating_as") or ""),
                    origin=origin_iata,
                    origin_iata=origin_iata,
                    scheduled_time=sched,
                    estimated_time=eta,
                    status=FlightStatus.EN_ROUTE,
                    aircraft_type=str(item.get("type") or ""),
                    source="fr24_official",
                )
            )
        return flights


class OpenSkySource:
    """Free OpenSky Network fallback checking airborne traffic approaching EPPO."""

    def __init__(self, airport_icao: str = "EPPO") -> None:
        self.airport_icao = airport_icao

    def fetch(self, now: datetime) -> list[FlightArrival]:
        # Query recent arrivals (last 2 hours) to spot just-landed flights at EPPO.
        end_ts = int(now.timestamp())
        begin_ts = end_ts - 7200
        params = urlencode({"airport": self.airport_icao, "begin": begin_ts, "end": end_ts})
        url = f"https://opensky-network.org/api/flights/arrival?{params}"
        raw = _http_get_text(url)
        items = json.loads(raw)
        if not isinstance(items, list):
            return []

        flights: list[FlightArrival] = []
        for item in items:
            callsign = str(item.get("callsign") or "").strip()
            last_seen = item.get("lastSeen")
            if not callsign or not last_seen:
                continue
            landed_at = datetime.fromtimestamp(int(last_seen))
            origin_icao = str(item.get("estDepartureAirport") or "")
            flights.append(
                FlightArrival(
                    flight_number=callsign,
                    airline="",
                    origin=origin_icao,
                    origin_iata="",
                    scheduled_time=landed_at,
                    estimated_time=landed_at,
                    status=FlightStatus.LANDED,
                    source="opensky",
                )
            )
        return flights


class DemoSource:
    """Realistic offline demo data for testing Poznan-Lawica waves and delays."""

    def fetch(self, now: datetime) -> list[FlightArrival]:
        base = now.replace(second=0, microsecond=0)
        return [
            FlightArrival(
                flight_number="FR1234",
                airline="Ryanair",
                origin="Londyn Stansted",
                origin_iata="STN",
                scheduled_time=base + timedelta(minutes=2),
                estimated_time=base + timedelta(minutes=12),
                status=FlightStatus.DELAYED,
                aircraft_type="B738",
                source="demo",
            ),
            FlightArrival(
                flight_number="LO3945",
                airline="LOT",
                origin="Warszawa",
                origin_iata="WAW",
                scheduled_time=base + timedelta(minutes=25),
                estimated_time=base + timedelta(minutes=25),
                status=FlightStatus.EN_ROUTE,
                aircraft_type="E195",
                source="demo",
            ),
            FlightArrival(
                flight_number="W61904",
                airline="Wizz Air",
                origin="Kutaisi",
                origin_iata="KUT",
                scheduled_time=base + timedelta(minutes=20),
                estimated_time=base + timedelta(minutes=20),
                status=FlightStatus.EN_ROUTE,
                aircraft_type="A321",
                source="demo",
            ),
            FlightArrival(
                flight_number="LH1388",
                airline="Lufthansa",
                origin="Frankfurt",
                origin_iata="FRA",
                scheduled_time=base + timedelta(minutes=120),
                estimated_time=base + timedelta(minutes=120),
                status=FlightStatus.SCHEDULED,
                aircraft_type="A319",
                source="demo",
            ),
            FlightArrival(
                flight_number="ENT7412",
                airline="Enter Air",
                origin="Antalya",
                origin_iata="AYT",
                scheduled_time=base + timedelta(minutes=110),
                estimated_time=base + timedelta(minutes=115),
                status=FlightStatus.EN_ROUTE,
                aircraft_type="B738",
                source="demo",
            ),
        ]


PRIMARY_POZ_CARRIERS = ("FR", "W6", "LO", "LH", "KL", "ENT", "QS", "SK", "OS", "LX")


def _carrier_rank(flight: FlightArrival) -> tuple[int, str]:
    code = flight.normalized_flight_number
    for idx, prefix in enumerate(PRIMARY_POZ_CARRIERS):
        if code.startswith(prefix):
            return (idx, code)
    return (len(PRIMARY_POZ_CARRIERS), code)


def deduplicate_codeshares(flights: list[FlightArrival]) -> list[FlightArrival]:
    """Collapse codeshare marketing flights sharing origin and scheduled arrival time."""
    by_physical: dict[tuple[str, str], FlightArrival] = {}
    passthrough: list[FlightArrival] = []

    for flight in flights:
        origin_code = flight.origin_iata.upper().strip()
        if not origin_code:
            passthrough.append(flight)
            continue
        key = (origin_code, flight.scheduled_time.strftime("%Y%m%d%H%M"))
        existing = by_physical.get(key)
        if existing is None:
            by_physical[key] = flight
            continue
        # Prefer operating/primary POZ carrier, preserving richer fields.
        if _carrier_rank(flight) < _carrier_rank(existing):
            if not flight.aircraft_type and existing.aircraft_type:
                flight.aircraft_type = existing.aircraft_type
            if flight.estimated_time is None and existing.estimated_time is not None:
                flight.estimated_time = existing.estimated_time
            by_physical[key] = flight
        else:
            if not existing.aircraft_type and flight.aircraft_type:
                existing.aircraft_type = flight.aircraft_type
            if existing.estimated_time is None and flight.estimated_time is not None:
                existing.estimated_time = flight.estimated_time

    combined = list(by_physical.values()) + passthrough
    combined.sort(key=lambda f: f.effective_time)
    return combined


def merge_sources(
    primary: list[FlightArrival],
    secondary: list[FlightArrival],
) -> list[FlightArrival]:
    """Merge flights from airport board (primary) and radar API (secondary)."""
    merged = [FlightArrival.from_dict(f.to_dict()) for f in primary]

    for sec in secondary:
        match = _find_matching_flight(merged, sec)
        if match is None:
            merged.append(sec)
            continue

        if sec.estimated_time is not None:
            match.estimated_time = sec.estimated_time
        if not match.aircraft_type and sec.aircraft_type:
            match.aircraft_type = sec.aircraft_type
        if not match.origin_iata and sec.origin_iata:
            match.origin_iata = sec.origin_iata
        if sec.status in (FlightStatus.LANDED, FlightStatus.CANCELLED, FlightStatus.DELAYED):
            match.status = sec.status
        match.source = f"{match.source}+{sec.source}"

    return deduplicate_codeshares(merged)


def _find_matching_flight(
    candidates: list[FlightArrival],
    target: FlightArrival,
) -> Optional[FlightArrival]:
    target_no = target.normalized_flight_number
    for cand in candidates:
        if cand.normalized_flight_number != target_no:
            continue
        diff_seconds = abs((cand.scheduled_time - target.scheduled_time).total_seconds())
        if diff_seconds <= 45 * 60:
            return cand
    return None


def safe_fetch(source_name: str, fetcher: Any, now: datetime) -> tuple[list[FlightArrival], Optional[str]]:
    """Fetch from a source without crashing the whole run if one endpoint fails."""
    try:
        return fetcher.fetch(now), None
    except (HTTPError, URLError, TimeoutError, ValueError, json.JSONDecodeError) as exc:
        return [], f"{source_name}: {exc}"
