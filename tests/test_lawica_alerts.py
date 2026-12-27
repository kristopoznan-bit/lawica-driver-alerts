from __future__ import annotations

from datetime import datetime, timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from lawica_alerts.analyzer import build_alerts, build_daily_summary, detect_waves
from lawica_alerts.dashboard import render_dashboard_html
from lawica_alerts.models import DriverConfig, FlightArrival, FlightStatus, WavePriority
from lawica_alerts.notifier import NtfyNotifier, TelegramNotifier, TermuxNotifier
from lawica_alerts.runner import run_once
from lawica_alerts.sources import (
    AeroDataBoxSource,
    AirLabsSource,
    merge_sources,
    parse_lawica_html,
    parse_lawica_json,
)
from lawica_alerts.state import AlertStateStore


class LawicaAlertsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.now = datetime(2026, 12, 25, 14, 0)
        self.config = DriverConfig(
            wave_window_minutes=30,
            min_flights_in_wave=2,
            min_passengers_for_high_wave=320,
            lead_minutes_before_exit=15,
            schengen_exit_delay_minutes=15,
            non_schengen_exit_delay_minutes=30,
            significant_delay_change_minutes=15,
        )

    def test_detect_waves_aligns_non_schengen_and_schengen_exits(self) -> None:
        # STN (non-Schengen): lands 14:05 -> exit 14:35
        # WAW (Schengen): lands 14:20 -> exit 14:35 (same exit wave!)
        # FRA (Schengen): lands 16:00 -> exit 16:15 (isolated)
        flights = [
            FlightArrival(
                flight_number="FR1234",
                airline="Ryanair",
                origin="Londyn Stansted",
                origin_iata="STN",
                scheduled_time=self.now + timedelta(minutes=5),
                aircraft_type="B738",
            ),
            FlightArrival(
                flight_number="LO3945",
                airline="LOT",
                origin="Warszawa",
                origin_iata="WAW",
                scheduled_time=self.now + timedelta(minutes=20),
                aircraft_type="E195",
            ),
            FlightArrival(
                flight_number="LH1388",
                airline="Lufthansa",
                origin="Frankfurt",
                origin_iata="FRA",
                scheduled_time=self.now + timedelta(minutes=120),
                aircraft_type="A319",
            ),
        ]

        waves = detect_waves(flights, self.now, self.config)
        self.assertEqual(len(waves), 1)
        wave = waves[0]
        self.assertEqual(len(wave.flights), 2)
        self.assertEqual(wave.first_exit_time, datetime(2026, 12, 25, 14, 35))
        self.assertEqual(wave.recommended_position_time, datetime(2026, 12, 25, 14, 20))
        self.assertEqual(wave.priority, WavePriority.MEDIUM)

    def test_build_alerts_detects_wave_delay_and_cancellation(self) -> None:
        prev = [
            FlightArrival(
                flight_number="W61904",
                airline="Wizz Air",
                origin="Kutaisi",
                origin_iata="KUT",
                scheduled_time=self.now + timedelta(minutes=20),
                status=FlightStatus.EN_ROUTE,
                aircraft_type="A321",
            ),
            FlightArrival(
                flight_number="FR1234",
                airline="Ryanair",
                origin="Londyn Stansted",
                origin_iata="STN",
                scheduled_time=self.now + timedelta(minutes=10),
                status=FlightStatus.EN_ROUTE,
                aircraft_type="B738",
            ),
            FlightArrival(
                flight_number="LO3945",
                airline="LOT",
                origin="Warszawa",
                origin_iata="WAW",
                scheduled_time=self.now + timedelta(minutes=90),
                status=FlightStatus.SCHEDULED,
                aircraft_type="E195",
            ),
        ]
        curr = [
            FlightArrival(
                flight_number="W61904",
                airline="Wizz Air",
                origin="Kutaisi",
                origin_iata="KUT",
                scheduled_time=self.now + timedelta(minutes=20),
                estimated_time=self.now + timedelta(minutes=35),
                status=FlightStatus.DELAYED,
                aircraft_type="A321",
            ),
            FlightArrival(
                flight_number="FR1234",
                airline="Ryanair",
                origin="Londyn Stansted",
                origin_iata="STN",
                scheduled_time=self.now + timedelta(minutes=10),
                status=FlightStatus.EN_ROUTE,
                aircraft_type="B738",
            ),
            FlightArrival(
                flight_number="LO3945",
                airline="LOT",
                origin="Warszawa",
                origin_iata="WAW",
                scheduled_time=self.now + timedelta(minutes=90),
                status=FlightStatus.CANCELLED,
                aircraft_type="E195",
            ),
        ]

        alerts = build_alerts(prev, curr, self.now, self.config)
        kinds = {a.kind for a in alerts}
        self.assertIn("WAVE_APPROACHING", kinds)
        self.assertIn("DELAY_UPDATE", kinds)
        self.assertIn("FLIGHT_CANCELLED", kinds)

    def test_merge_sources_enriches_primary_with_secondary_eta(self) -> None:
        primary = [
            FlightArrival(
                flight_number="FR 1234",
                airline="Ryanair",
                origin="Londyn Stansted",
                origin_iata="STN",
                scheduled_time=self.now + timedelta(minutes=30),
                source="lawica_html",
            )
        ]
        secondary = [
            FlightArrival(
                flight_number="FR1234",
                airline="RYR",
                origin="STN",
                origin_iata="STN",
                scheduled_time=self.now + timedelta(minutes=30),
                estimated_time=self.now + timedelta(minutes=50),
                status=FlightStatus.DELAYED,
                aircraft_type="B738",
                source="fr24_official",
            )
        ]

        merged = merge_sources(primary, secondary)
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0].delay_minutes, 20)
        self.assertEqual(merged[0].aircraft_type, "B738")
        self.assertEqual(merged[0].status, FlightStatus.DELAYED)
        self.assertEqual(merged[0].source, "lawica_html+fr24_official")

    def test_parse_lawica_html_and_json(self) -> None:
        html = """
        <table>
          <tr><td>14:20</td><td>14:40</td><td>FR1234</td><td>Londyn (STN)</td><td>Opóźniony</td></tr>
          <tr><td>14:35</td><td></td><td>LO3945</td><td>Warszawa (WAW)</td><td>Planowy</td></tr>
        </table>
        """
        html_flights = parse_lawica_html(html, self.now)
        self.assertEqual(len(html_flights), 2)
        self.assertEqual(html_flights[0].normalized_flight_number, "FR1234")
        self.assertEqual(html_flights[0].origin_iata, "STN")
        self.assertEqual(html_flights[0].status, FlightStatus.DELAYED)

        payload = {
            "arrivals": [
                {
                    "flight_number": "W6 1904",
                    "origin": "Kutaisi (KUT)",
                    "scheduled": "14:50",
                    "estimated": "14:50",
                    "status": "W locie",
                    "aircraft": "A321",
                }
            ]
        }
        json_flights = parse_lawica_json(payload, self.now)
        self.assertEqual(len(json_flights), 1)
        self.assertEqual(json_flights[0].origin_iata, "KUT")
        self.assertEqual(json_flights[0].status, FlightStatus.EN_ROUTE)

    def test_airlabs_response_parsing(self) -> None:
        payload = {
            "response": [
                {
                    "flight_iata": "FR1234",
                    "airline_iata": "FR",
                    "dep_iata": "STN",
                    "arr_time": "2026-12-25 14:20",
                    "arr_estimated": "2026-12-25 14:40",
                    "status": "active",
                    "aircraft_icao": "B738",
                },
                {
                    "flight_iata": "LO3945",
                    "airline_iata": "LO",
                    "dep_iata": "WAW",
                    "arr_time": "2026-12-25 14:35",
                    "arr_estimated": None,
                    "status": "scheduled",
                },
            ]
        }
        flights = AirLabsSource("dummy-key").parse_response(payload, self.now)
        self.assertEqual(len(flights), 2)
        self.assertEqual(flights[0].normalized_flight_number, "LO3945")
        self.assertEqual(flights[0].status, FlightStatus.SCHEDULED)
        self.assertEqual(flights[1].normalized_flight_number, "FR1234")
        self.assertEqual(flights[1].origin_iata, "STN")
        self.assertEqual(flights[1].origin, "Londyn Stansted (STN)")
        self.assertEqual(flights[1].delay_minutes, 20)
        self.assertEqual(flights[1].status, FlightStatus.EN_ROUTE)

    def test_airlabs_deduplicates_codeshare_flights_for_same_plane(self) -> None:
        payload = {
            "response": [
                {
                    "flight_iata": "AF3227",
                    "airline_iata": "AF",
                    "dep_iata": "AMS",
                    "arr_time": "2026-12-25 22:25",
                    "cs_flight_iata": "KL1335",
                    "status": "scheduled",
                },
                {
                    "flight_iata": "DL9383",
                    "airline_iata": "DL",
                    "dep_iata": "AMS",
                    "arr_time": "2026-12-25 22:25",
                    "cs_flight_iata": "KL1335",
                    "status": "scheduled",
                },
                {
                    "flight_iata": "KL1335",
                    "airline_iata": "KL",
                    "dep_iata": "AMS",
                    "arr_time": "2026-12-25 22:25",
                    "status": "scheduled",
                },
                {
                    "flight_iata": "SK8170",
                    "airline_iata": "SK",
                    "dep_iata": "WAW",
                    "arr_time": "2026-12-26 00:05",
                    "status": "scheduled",
                },
                {
                    "flight_iata": "LO3941",
                    "airline_iata": "LO",
                    "dep_iata": "WAW",
                    "arr_time": "2026-12-26 00:05",
                    "status": "scheduled",
                },
            ]
        }
        flights = AirLabsSource("dummy-key").parse_response(payload, self.now)
        self.assertEqual(len(flights), 2)
        self.assertEqual([f.normalized_flight_number for f in flights], ["KL1335", "LO3941"])
        self.assertEqual(flights[0].origin, "Amsterdam (AMS)")
        self.assertEqual(flights[1].origin, "Warszawa (WAW)")

    def test_state_store_roundtrip_and_ttl_pruning(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_path = Path(tmpdir) / "state.json"
            store = AlertStateStore(state_path)
            flights = [
                FlightArrival(
                    flight_number="FR1234",
                    airline="Ryanair",
                    origin="Londyn",
                    origin_iata="STN",
                    scheduled_time=self.now + timedelta(minutes=20),
                )
            ]
            sent = {
                "fresh": (self.now - timedelta(hours=1)).isoformat(),
                "stale": (self.now - timedelta(hours=24)).isoformat(),
            }
            store.save(flights, sent, self.now)
            loaded_flights, loaded_sent = store.load()
            self.assertEqual(len(loaded_flights), 1)
            self.assertIn("fresh", loaded_sent)
            self.assertNotIn("stale", loaded_sent)

    def test_notifier_payloads_preserve_utf8_polish(self) -> None:
        summary = build_daily_summary(
            [
                FlightArrival(
                    flight_number="FR1234",
                    airline="Ryanair",
                    origin="Łódź / Londyn",
                    origin_iata="STN",
                    scheduled_time=self.now + timedelta(minutes=30),
                ),
                FlightArrival(
                    flight_number="LO3945",
                    airline="LOT",
                    origin="Warszawa",
                    origin_iata="WAW",
                    scheduled_time=self.now + timedelta(minutes=45),
                ),
            ],
            self.now,
            self.config,
        )
        ntfy_payload = NtfyNotifier("test-topic", click_url="https://example.com/").build_payload(summary)
        self.assertEqual(ntfy_payload["topic"], "test-topic")
        self.assertEqual(ntfy_payload["click"], "https://example.com/")
        self.assertEqual(ntfy_payload["actions"][0]["label"], "Tablica przylotów")
        self.assertIn("Ławica", ntfy_payload["title"])
        json.dumps(ntfy_payload, ensure_ascii=False).encode("utf-8")

        tg_payload = TelegramNotifier("tok", "123").build_payload(summary)
        self.assertEqual(tg_payload["chat_id"], "123")
        self.assertIn("Ławica", tg_payload["text"])

        termux_cmd = TermuxNotifier().build_command(summary)
        self.assertEqual(termux_cmd[0], "termux-notification")
        self.assertIn("--title", termux_cmd)
        self.assertIn(summary.title, termux_cmd)

    def test_runner_demo_dry_run_produces_wave_and_summary(self) -> None:
        events = run_once(config_path="nonexistent.json", demo=True, dry_run=True)
        self.assertTrue(any(e.kind == "WAVE_APPROACHING" for e in events))

        summary_events = run_once(
            config_path="nonexistent.json",
            demo=True,
            daily_summary=True,
            dry_run=True,
        )
        self.assertEqual(len(summary_events), 1)
        self.assertEqual(summary_events[0].kind, "DAILY_BRIEF")

    def test_dashboard_html_renders_flights_waves_and_escapes_html(self) -> None:
        flights = [
            FlightArrival(
                flight_number="FR1234",
                airline="Ryanair",
                origin="<script>TestCity</script>",
                origin_iata="ZZZ",
                scheduled_time=self.now + timedelta(minutes=15),
                estimated_time=self.now + timedelta(minutes=30),
                status=FlightStatus.DELAYED,
            ),
            FlightArrival(
                flight_number="LO3945",
                airline="LOT",
                origin="Warszawa",
                origin_iata="WAW",
                scheduled_time=self.now + timedelta(minutes=45),
                status=FlightStatus.EN_ROUTE,
            ),
        ]
        html_doc = render_dashboard_html(flights, self.now, self.config, is_demo=True)
        self.assertIn("Poznań–Ławica · Przyloty", html_doc)
        self.assertIn("TRYB DEMO", html_doc)
        self.assertIn("FR1234", html_doc)
        self.assertIn("&lt;script&gt;TestCity&lt;/script&gt;", html_doc)
        self.assertNotIn("<script>TestCity</script>", html_doc)
        self.assertIn("Podstaw się", html_doc)

    def test_morning_brief_is_emitted_once_per_morning_window(self) -> None:
        morning_now = datetime(2026, 12, 26, 7, 5)
        flights = [
            FlightArrival(
                flight_number="W67941",
                airline="Wizz Air",
                origin="Kutaisi (KUT)",
                origin_iata="KUT",
                scheduled_time=morning_now + timedelta(minutes=25),
                status=FlightStatus.EN_ROUTE,
            )
        ]
        alerts = build_alerts([], flights, morning_now, self.config)
        briefs = [a for a in alerts if a.kind == "DAILY_BRIEF"]
        self.assertEqual(len(briefs), 1)
        self.assertEqual(briefs[0].event_id, "morning_brief:20261226")
        self.assertEqual(briefs[0].priority, "default")
        self.assertIn("W67941", briefs[0].message)

        afternoon_alerts = build_alerts([], flights, self.now, self.config)
        self.assertFalse(any(a.kind == "DAILY_BRIEF" for a in afternoon_alerts))

    def test_aerodatabox_parses_charter_flight_and_non_schengen_exit(self) -> None:
        payload = {
            "arrivals": [
                {
                    "number": "ENT1144",
                    "status": "Expected",
                    "airline": {"name": "Enter Air"},
                    "aircraft": {"model": "Boeing 737-800"},
                    "departure": {"airport": {"iata": "BJL", "name": "Banjul"}},
                    "arrival": {
                        "scheduledTime": {"local": "2026-12-26 17:45+01:00"},
                        "revisedTime": {"local": "2026-12-26 18:10+01:00"},
                    },
                }
            ]
        }
        flights = AeroDataBoxSource("dummy-key").parse_response(payload, self.now)
        self.assertEqual(len(flights), 1)
        f = flights[0]
        self.assertEqual(f.normalized_flight_number, "ENT1144")
        self.assertEqual(f.origin, "Bandżul (BJL)")
        self.assertEqual(f.delay_minutes, 25)
        self.assertEqual(f.passenger_exit_time(self.config), datetime(2026, 12, 26, 18, 40))

    def test_dashboard_and_summary_cover_until_2am_next_day(self) -> None:
        morning = datetime(2026, 12, 26, 7, 15)
        flights = [
            FlightArrival(
                flight_number="FR1001",
                airline="Ryanair",
                origin="Alicante (ALC)",
                origin_iata="ALC",
                scheduled_time=datetime(2026, 12, 26, 22, 30),
            ),
            FlightArrival(
                flight_number="LO3941",
                airline="LOT",
                origin="Warszawa (WAW)",
                origin_iata="WAW",
                scheduled_time=datetime(2026, 12, 27, 1, 45),
            ),
            FlightArrival(
                flight_number="W61901",
                airline="Wizz Air",
                origin="Kutaisi (KUT)",
                origin_iata="KUT",
                scheduled_time=datetime(2026, 12, 27, 2, 15),
            ),
        ]
        html_doc = render_dashboard_html(flights, morning, self.config)
        self.assertIn("FR1001", html_doc)
        self.assertIn("LO3941", html_doc)
        self.assertNotIn("W61901", html_doc)

        summary = build_daily_summary(flights, morning, self.config)
        self.assertIn("LO3941", summary.message)
        self.assertNotIn("W61901", summary.message)

    def test_dashboard_hides_flights_whose_exit_already_passed(self) -> None:
        night = datetime(2026, 12, 26, 23, 0)
        flights = [
            FlightArrival(
                flight_number="FR1111",
                airline="Ryanair",
                origin="Malta (MLA)",
                origin_iata="MLA",
                scheduled_time=datetime(2026, 12, 26, 10, 50),
            ),
            FlightArrival(
                flight_number="LO3941",
                airline="LOT",
                origin="Warszawa (WAW)",
                origin_iata="WAW",
                scheduled_time=datetime(2026, 12, 27, 0, 5),
            ),
        ]
        html_doc = render_dashboard_html(flights, night, self.config)
        self.assertNotIn("FR1111", html_doc)
        self.assertIn("LO3941", html_doc)
        self.assertIn("refreshClientClockFilter", html_doc)

    def test_runner_does_not_crash_on_notifier_429(self) -> None:
        class FailingNotifier:
            def send(self, event) -> None:
                raise HTTPError("https://ntfy.sh", 429, "Too Many Requests", {}, None)

        with patch("lawica_alerts.runner.build_notifiers", return_value=[FailingNotifier()]):
            with patch("lawica_alerts.runner.time.sleep"):
                events = run_once(config_path="nonexistent.json", demo=True, dry_run=False)
        self.assertTrue(len(events) >= 1)


if __name__ == "__main__":
    unittest.main()
