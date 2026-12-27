from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def _last_sunday_utc(year: int, month: int) -> datetime:
    if month == 12:
        last_day = datetime(year, 12, 31, 1, 0, tzinfo=timezone.utc)
    else:
        last_day = datetime(year, month + 1, 1, 1, 0, tzinfo=timezone.utc) - timedelta(days=1)
    offset = (last_day.weekday() + 1) % 7
    return last_day - timedelta(days=offset)


def to_warsaw_naive(dt: datetime) -> datetime:
    """Convert an aware or UTC/local datetime to naive Europe/Warsaw wall-clock time."""
    if dt.tzinfo is None:
        return dt
    try:
        return dt.astimezone(ZoneInfo("Europe/Warsaw")).replace(tzinfo=None)
    except ZoneInfoNotFoundError:
        utc_dt = dt.astimezone(timezone.utc)
        dst_start = _last_sunday_utc(utc_dt.year, 3)
        dst_end = _last_sunday_utc(utc_dt.year, 10)
        offset_hours = 2 if dst_start <= utc_dt < dst_end else 1
        return (utc_dt + timedelta(hours=offset_hours)).replace(tzinfo=None)


def warsaw_timestamp_ms(dt: datetime) -> int:
    """Convert a naive Europe/Warsaw wall-clock datetime to UTC epoch milliseconds."""
    if dt.tzinfo is not None:
        return int(dt.timestamp() * 1000)
    try:
        aware = dt.replace(tzinfo=ZoneInfo("Europe/Warsaw"))
    except ZoneInfoNotFoundError:
        approx_utc = dt - timedelta(hours=1)
        dst_start = _last_sunday_utc(dt.year, 3).replace(tzinfo=None)
        dst_end = _last_sunday_utc(dt.year, 10).replace(tzinfo=None)
        offset_hours = 2 if dst_start <= approx_utc < dst_end else 1
        aware = dt.replace(tzinfo=timezone(timedelta(hours=offset_hours)))
    return int(aware.timestamp() * 1000)


def next_day_horizon(now: datetime, end_hour: int = 2) -> datetime:
    """Return 02:00 of the next calendar day as the driver's operational cutoff."""
    return (now + timedelta(days=1)).replace(
        hour=end_hour,
        minute=0,
        second=0,
        microsecond=0,
    )


def wide_lookahead_config(config: "DriverConfig", now: datetime) -> "DriverConfig":
    """Return a config whose lookahead covers arrivals until 02:00 the next day."""
    minutes_until_cutoff = int((next_day_horizon(now) - now).total_seconds() // 60) + 60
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
        lookahead_minutes=max(config.lookahead_minutes, minutes_until_cutoff),
        quiet_hours_start=config.quiet_hours_start,
        quiet_hours_end=config.quiet_hours_end,
        non_schengen_iata_codes=config.non_schengen_iata_codes,
    )


class FlightStatus(str, Enum):
    SCHEDULED = "scheduled"
    EN_ROUTE = "en_route"
    DELAYED = "delayed"
    LANDED = "landed"
    CANCELLED = "cancelled"


class WavePriority(str, Enum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


# Airports outside the Schengen Area typically add passport control time at POZ.
NON_SCHENGEN_AIRPORTS = {
    "STN", "LTN", "LGW", "LHR", "MAN", "LPL", "BHX", "EDI", "BRS", "LBA",  # UK
    "DUB", "SNN", "ORK",  # Ireland
    "AYT", "BJV", "DLM", "ADB", "IST",  # Turkey
    "HRG", "SSH", "RMF", "CAI",  # Egypt
    "MIR", "NBE", "TUN",  # Tunisia
    "DXB", "SHJ", "AUH",  # UAE
    "BJL",  # Gambia
    "TIA",  # Albania
    "KUT",  # Georgia
    "TLV",  # Israel
    "BOJ", "VAR",  # Bulgaria (air borders joined Schengen in 2024, keep configurable)
}


AIRCRAFT_SEAT_ESTIMATES = {
    "B738": 189,
    "B38M": 197,
    "B737": 149,
    "A320": 180,
    "A20N": 186,
    "A321": 220,
    "A21N": 236,
    "A319": 150,
    "E195": 118,
    "E190": 106,
    "E175": 82,
    "E170": 76,
    "DH8D": 78,
    "AT76": 72,
    "CRJ9": 90,
}


ORIGIN_CITY_NAMES = {
    "WAW": "Warszawa",
    "AMS": "Amsterdam",
    "FRA": "Frankfurt",
    "MUC": "Monachium",
    "CPH": "Kopenhaga",
    "OSL": "Oslo",
    "TRF": "Oslo Torp",
    "ARN": "Sztokholm",
    "STN": "Londyn Stansted",
    "LTN": "Londyn Luton",
    "LGW": "Londyn Gatwick",
    "LHR": "Londyn Heathrow",
    "MAN": "Manchester",
    "LPL": "Liverpool",
    "BHX": "Birmingham",
    "EDI": "Edynburg",
    "BRS": "Bristol",
    "LBA": "Leeds",
    "DUB": "Dublin",
    "SNN": "Shannon",
    "ORK": "Cork",
    "BJL": "Bandżul",
    "CDG": "Paryż",
    "BVA": "Paryż Beauvais",
    "BRU": "Bruksela",
    "CRL": "Bruksela Charleroi",
    "EIN": "Eindhoven",
    "BGY": "Mediolan Bergamo",
    "CIA": "Rzym Ciampino",
    "FCO": "Rzym Fiumicino",
    "BRI": "Bari",
    "PMO": "Palermo",
    "CAG": "Cagliari",
    "PSA": "Piza",
    "VCE": "Wenecja",
    "TSF": "Wenecja Treviso",
    "BCN": "Barcelona",
    "ALC": "Alicante",
    "AGP": "Malaga",
    "PMI": "Palma de Mallorca",
    "VLC": "Walencja",
    "TFS": "Teneryfa",
    "LPA": "Gran Canaria",
    "LIS": "Lizbona",
    "OPO": "Porto",
    "PRG": "Praga",
    "BLL": "Billund",
    "GOT": "Göteborg",
    "HEL": "Helsinki",
    "KEF": "Reykjavik",
    "ZAD": "Zadar",
    "SPU": "Split",
    "DBV": "Dubrownik",
    "CHQ": "Chania",
    "HER": "Heraklion",
    "RHO": "Rodos",
    "CFU": "Korfu",
    "ZTH": "Zakynthos",
    "LCA": "Larnaka",
    "PFO": "Pafos",
    "MLA": "Malta",
    "AYT": "Antalya",
    "BJV": "Bodrum",
    "DLM": "Dalaman",
    "IST": "Stambuł",
    "HRG": "Hurghada",
    "SSH": "Sharm El Sheikh",
    "RMF": "Marsa Alam",
    "MIR": "Monastyr",
    "NBE": "Enfidha",
    "DXB": "Dubaj",
    "KUT": "Kutaisi",
    "TIA": "Tirana",
    "TLV": "Tel Awiw",
}


AIRLINE_NAMES = {
    "FR": "Ryanair",
    "W6": "Wizz Air",
    "W9": "Wizz Air",
    "W4": "Wizz Air",
    "LO": "LOT",
    "LH": "Lufthansa",
    "KL": "KLM",
    "WA": "KLM Cityhopper",
    "AF": "Air France",
    "DL": "Delta",
    "SK": "SAS",
    "OS": "Austrian",
    "LX": "Swiss",
    "BA": "British Airways",
    "ENT": "Enter Air",
    "E4": "Enter Air",
    "QS": "Smartwings",
    "3Z": "Smartwings Poland",
    "DY": "Norwegian",
    "HV": "Transavia",
    "U2": "easyJet",
    "PC": "Pegasus",
    "XQ": "SunExpress",
    "FZ": "flydubai",
}


def format_origin_label(origin: str, origin_iata: str) -> str:
    code = origin_iata.upper().strip()
    city = ORIGIN_CITY_NAMES.get(code)
    if city:
        return f"{city} ({code})"
    return origin or code


def format_airline_label(airline: str, flight_number: str = "") -> str:
    raw = (airline or "").strip()
    upper = raw.upper()
    if upper in AIRLINE_NAMES:
        return AIRLINE_NAMES[upper]
    if raw and len(raw) > 3:
        return raw
    code = "".join(flight_number.upper().split())
    for prefix in sorted(AIRLINE_NAMES.keys(), key=len, reverse=True):
        if code.startswith(prefix):
            return AIRLINE_NAMES[prefix]
    return raw


@dataclass(frozen=True)
class DriverConfig:
    airport_iata: str = "POZ"
    airport_icao: str = "EPPO"
    wave_window_minutes: int = 30
    min_flights_in_wave: int = 2
    min_passengers_for_high_wave: int = 320
    lead_minutes_before_exit: int = 15
    schengen_exit_delay_minutes: int = 15
    non_schengen_exit_delay_minutes: int = 30
    significant_delay_change_minutes: int = 15
    lookahead_minutes: int = 180
    quiet_hours_start: int = 1
    quiet_hours_end: int = 5
    non_schengen_iata_codes: frozenset[str] = field(
        default_factory=lambda: frozenset(NON_SCHENGEN_AIRPORTS)
    )


@dataclass
class FlightArrival:
    flight_number: str
    airline: str
    origin: str
    origin_iata: str
    scheduled_time: datetime
    estimated_time: Optional[datetime] = None
    status: FlightStatus = FlightStatus.SCHEDULED
    aircraft_type: str = ""
    source: str = "unknown"
    is_non_schengen: Optional[bool] = None

    @property
    def normalized_flight_number(self) -> str:
        return "".join(self.flight_number.upper().split())

    @property
    def effective_time(self) -> datetime:
        return self.estimated_time or self.scheduled_time

    @property
    def delay_minutes(self) -> int:
        if self.estimated_time is None:
            return 0
        delta = self.estimated_time - self.scheduled_time
        return int(round(delta.total_seconds() / 60))

    def estimated_seats(self, default_seats: int = 170) -> int:
        code = self.aircraft_type.upper().strip()
        return AIRCRAFT_SEAT_ESTIMATES.get(code, default_seats)

    def passenger_exit_time(self, config: DriverConfig) -> datetime:
        non_schengen = (
            self.is_non_schengen
            if self.is_non_schengen is not None
            else self.origin_iata.upper().strip() in config.non_schengen_iata_codes
        )
        walk_out_minutes = (
            config.non_schengen_exit_delay_minutes
            if non_schengen
            else config.schengen_exit_delay_minutes
        )
        return self.effective_time + timedelta(minutes=walk_out_minutes)

    def to_dict(self) -> dict:
        return {
            "flight_number": self.normalized_flight_number,
            "airline": self.airline,
            "origin": self.origin,
            "origin_iata": self.origin_iata.upper(),
            "scheduled_time": self.scheduled_time.isoformat(),
            "estimated_time": self.estimated_time.isoformat() if self.estimated_time else None,
            "status": self.status.value,
            "aircraft_type": self.aircraft_type,
            "source": self.source,
            "is_non_schengen": self.is_non_schengen,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "FlightArrival":
        est = data.get("estimated_time")
        return cls(
            flight_number=data["flight_number"],
            airline=data.get("airline", ""),
            origin=data.get("origin", ""),
            origin_iata=data.get("origin_iata", ""),
            scheduled_time=datetime.fromisoformat(data["scheduled_time"]),
            estimated_time=datetime.fromisoformat(est) if est else None,
            status=FlightStatus(data.get("status", FlightStatus.SCHEDULED.value)),
            aircraft_type=data.get("aircraft_type", ""),
            source=data.get("source", "unknown"),
            is_non_schengen=data.get("is_non_schengen"),
        )


@dataclass
class ArrivalWave:
    window_start: datetime
    window_end: datetime
    first_exit_time: datetime
    recommended_position_time: datetime
    flights: list[FlightArrival]
    total_estimated_seats: int
    priority: WavePriority

    @property
    def wave_id(self) -> str:
        codes = "-".join(f.normalized_flight_number for f in self.flights)
        return f"wave:{self.window_start.strftime('%Y%m%d%H%M')}:{codes}"


@dataclass
class AlertEvent:
    event_id: str
    kind: str
    title: str
    message: str
    priority: str = "default"
    tags: list[str] = field(default_factory=list)
