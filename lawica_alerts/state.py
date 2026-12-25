from __future__ import annotations

from datetime import datetime, timedelta
import json
from pathlib import Path

from .models import FlightArrival


class AlertStateStore:
    """Persists previous flight snapshots and sent alert IDs to avoid duplicate spam."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def load(self) -> tuple[list[FlightArrival], dict[str, str]]:
        if not self.path.exists():
            return [], {}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return [], {}

        flights = [FlightArrival.from_dict(item) for item in raw.get("flights", [])]
        sent_alerts = dict(raw.get("sent_alerts", {}))
        return flights, sent_alerts

    def save(
        self,
        flights: list[FlightArrival],
        sent_alerts: dict[str, str],
        now: datetime,
        ttl_hours: int = 18,
    ) -> None:
        cutoff = now - timedelta(hours=ttl_hours)
        pruned_alerts: dict[str, str] = {}
        for event_id, ts_str in sent_alerts.items():
            try:
                if datetime.fromisoformat(ts_str) >= cutoff:
                    pruned_alerts[event_id] = ts_str
            except ValueError:
                continue

        payload = {
            "updated_at": now.isoformat(),
            "flights": [f.to_dict() for f in flights],
            "sent_alerts": pruned_alerts,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
