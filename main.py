from __future__ import annotations

import argparse

from lawica_alerts.runner import run_once, watch_loop


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Powiadomienia dla kierowcy na lotnisku Poznan-Lawica (POZ)"
    )
    parser.add_argument(
        "--config",
        default="config.json",
        help="Sciezka do pliku konfiguracyjnego JSON (domyslnie: config.json)",
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Uruchom na przykladowych lotach dla Lawicy (test powiadomien)",
    )
    parser.add_argument(
        "--summary",
        action="store_true",
        help="Wyslij podsumowanie najlepszych fal przylotow",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Pokaz alerty tylko w konsoli bez wysylania na telefon",
    )
    parser.add_argument(
        "--watch",
        action="store_true",
        help="Dzialaj w petli w tle",
    )
    parser.add_argument(
        "--interval",
        type=int,
        default=300,
        help="Co ile sekund sprawdzac loty w trybie --watch (domyslnie: 300)",
    )
    parser.add_argument(
        "--html-out",
        default="",
        help="Sciezka do wygenerowania mobilnej tablicy HTML (np. _site/index.html)",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    html_out = args.html_out or None
    if args.watch:
        watch_loop(
            config_path=args.config,
            interval_seconds=args.interval,
            demo=args.demo,
            dry_run=args.dry_run,
            html_out=html_out,
        )
    else:
        run_once(
            config_path=args.config,
            demo=args.demo,
            daily_summary=args.summary,
            dry_run=args.dry_run,
            html_out=html_out,
        )


if __name__ == "__main__":
    main()
