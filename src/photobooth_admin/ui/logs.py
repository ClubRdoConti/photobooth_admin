"""Journalisation fichier et écran Journal."""

from __future__ import annotations

import logging
import os
from pathlib import Path

from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.widgets import Button, RichLog, Static

from .common import BasePane

LOG_DIR = (
    Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state"))
    / "photobooth-admin"
)
LOG_PATH = LOG_DIR / "admin.log"


def setup_logging() -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    handler = logging.FileHandler(LOG_PATH, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    if not any(isinstance(h, logging.FileHandler) for h in root.handlers):
        root.addHandler(handler)


def tail_log(lines: int = 300) -> list[str]:
    try:
        return LOG_PATH.read_text(encoding="utf-8", errors="replace").splitlines()[
            -lines:
        ]
    except OSError:
        return []


class LogsPane(BasePane):
    def compose(self) -> ComposeResult:
        yield Static(id="logs-path", classes="card")
        with Horizontal(classes="actions"):
            yield Button("Rafraîchir", id="logs-refresh", variant="primary")
        yield RichLog(id="logs-view", highlight=False, markup=False, wrap=True)

    def refresh_data(self, *args, **kwargs) -> None:
        self.query_one("#logs-path", Static).update(f"Journal : {LOG_PATH}")
        view = self.query_one("#logs-view", RichLog)
        view.clear()
        for line in tail_log():
            view.write(line)

    @on(Button.Pressed, "#logs-refresh")
    def _refresh_clicked(self) -> None:
        self.refresh_data()
