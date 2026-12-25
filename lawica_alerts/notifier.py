from __future__ import annotations

import json
import shutil
import subprocess
from typing import Protocol
from urllib.request import Request, urlopen

from .models import AlertEvent


NTFY_PRIORITY_MAP = {
    "min": 1,
    "low": 2,
    "default": 3,
    "high": 4,
    "urgent": 5,
}


class Notifier(Protocol):
    def send(self, event: AlertEvent) -> None:
        ...


class ConsoleNotifier:
    """Prints alerts to stdout for local runs and dry-run previews."""

    def send(self, event: AlertEvent) -> None:
        print(f"\n[{event.kind}] {event.title}")
        print(event.message)


class NtfyNotifier:
    """Sends UTF-8 push notifications to Android/iPhone via ntfy JSON API."""

    def __init__(
        self,
        topic: str,
        server: str = "https://ntfy.sh",
        timeout: int = 10,
        click_url: str = "",
    ) -> None:
        self.topic = topic.strip().lstrip("/")
        self.server = server.rstrip("/")
        self.timeout = timeout
        self.click_url = click_url.strip()

    def build_payload(self, event: AlertEvent) -> dict:
        payload: dict = {
            "topic": self.topic,
            "title": event.title,
            "message": event.message,
            "priority": NTFY_PRIORITY_MAP.get(event.priority, 3),
        }
        if event.tags:
            payload["tags"] = event.tags
        if self.click_url:
            payload["click"] = self.click_url
            payload["actions"] = [
                {
                    "action": "view",
                    "label": "Tablica przylotów",
                    "url": self.click_url,
                }
            ]
        return payload

    def send(self, event: AlertEvent) -> None:
        if not self.topic:
            raise ValueError("ntfy topic is empty")
        data = json.dumps(self.build_payload(event), ensure_ascii=False).encode("utf-8")
        req = Request(
            self.server,
            data=data,
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="POST",
        )
        with urlopen(req, timeout=self.timeout) as resp:
            resp.read()


class TermuxNotifier:
    """Shows native Android notifications directly via Termux:API (termux-notification)."""

    def is_available(self) -> bool:
        return shutil.which("termux-notification") is not None

    def build_command(self, event: AlertEvent) -> list[str]:
        priority_map = {
            "min": "min",
            "low": "low",
            "default": "default",
            "high": "high",
            "urgent": "max",
        }
        return [
            "termux-notification",
            "--id",
            event.event_id[:64],
            "--title",
            event.title,
            "--content",
            event.message,
            "--priority",
            priority_map.get(event.priority, "default"),
            "--sound",
            "--vibrate",
            "300,150,300",
        ]

    def send(self, event: AlertEvent) -> None:
        if not self.is_available():
            raise RuntimeError("termux-notification command not found (install Termux:API)")
        subprocess.run(self.build_command(event), check=True)


class TelegramNotifier:
    """Sends push notifications via Telegram Bot API."""

    def __init__(self, bot_token: str, chat_id: str, timeout: int = 10) -> None:
        self.bot_token = bot_token.strip()
        self.chat_id = str(chat_id).strip()
        self.timeout = timeout

    def build_payload(self, event: AlertEvent) -> dict:
        return {
            "chat_id": self.chat_id,
            "text": f"*{event.title}*\n\n{event.message}",
            "parse_mode": "Markdown",
            "disable_web_page_preview": True,
        }

    def send(self, event: AlertEvent) -> None:
        if not self.bot_token or not self.chat_id:
            raise ValueError("Telegram bot_token and chat_id are required")
        url = f"https://api.telegram.org/bot{self.bot_token}/sendMessage"
        payload = json.dumps(self.build_payload(event), ensure_ascii=False).encode("utf-8")
        req = Request(
            url,
            data=payload,
            headers={"Content-Type": "application/json; charset=utf-8"},
            method="POST",
        )
        with urlopen(req, timeout=self.timeout) as resp:
            resp.read()


class TermuxNotifier:
    """Shows native Android notifications directly via Termux:API (termux-notification)."""

    def is_available(self) -> bool:
        return shutil.which("termux-notification") is not None

    def build_command(self, event: AlertEvent) -> list[str]:
        priority_map = {
            "min": "min",
            "low": "low",
            "default": "default",
            "high": "high",
            "urgent": "max",
        }
        return [
            "termux-notification",
            "--id",
            event.event_id[:64],
            "--title",
            event.title,
            "--content",
            event.message,
            "--priority",
            priority_map.get(event.priority, "default"),
            "--sound",
            "--vibrate",
            "300,150,300",
        ]

    def send(self, event: AlertEvent) -> None:
        if not self.is_available():
            raise RuntimeError("termux-notification command not found (install Termux:API)")
        subprocess.run(self.build_command(event), check=True)
