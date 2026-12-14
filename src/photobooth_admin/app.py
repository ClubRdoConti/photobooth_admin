"""Application Textual de maintenance du photobooth."""

from __future__ import annotations

import logging
import os
from typing import ClassVar

from textual import on
from textual.app import App, ComposeResult
from textual.widgets import Footer, Header, TabbedContent, TabPane

from . import __version__
from .config import Config, load_config
from .ui.common import BasePane
from .ui.dashboard import DashboardPane
from .ui.frames import FramesPane
from .ui.gallery import GalleryPane
from .ui.logs import LogsPane, setup_logging
from .ui.photos import PhotosPane
from .ui.printer import PrinterPane
from .ui.settings import SettingsPane
from .ui.updates import UpdatesPane


class PhotoboothAdminApp(App):
    """Interface terminal plein écran."""

    TITLE = "Photobooth Admin"
    SUB_TITLE = "Maintenance à distance"
    VERSION = __version__

    CSS = """
    Screen {
        background: $surface;
    }

    Header {
        background: $primary;
        color: $text;
    }

    TabbedContent {
        height: 1fr;
    }

    TabPane {
        padding: 1 2;
    }

    .card {
        border: round $primary;
        padding: 1 2;
        margin-bottom: 1;
        height: auto;
    }

    .section-title {
        text-style: bold;
        color: $accent;
        margin: 1 0 0 0;
        height: auto;
    }

    .actions {
        height: auto;
        margin: 0 0 1 0;
    }

    .actions Button {
        margin-right: 1;
    }

    .hint {
        color: $text-muted;
        margin-top: 1;
        height: auto;
    }

    .field-label {
        padding: 1 1 0 0;
        height: auto;
    }

    #photos-keep {
        width: 8;
    }

    .form-row {        height: 3;
    }

    .form-label {
        width: 34;
        padding: 1 1 0 0;
    }

    .form-row Input {
        width: 1fr;
    }

    DataTable {
        height: 15;
        min-height: 8;
        border: round $primary;
    }

    RichLog {
        height: 18;
        min-height: 8;
        border: round $primary;
    }

    ConfirmScreen {
        align: center middle;
        background: $background;
    }

    #confirm-dialog {
        width: 80;
        height: auto;
        max-height: 80%;
        border: thick $error;
        background: $panel;
        padding: 1 2;
    }

    #confirm-message {
        margin-bottom: 1;
        height: auto;
    }

    #confirm-buttons {
        height: auto;
        margin-top: 1;
    }

    FrameImportScreen {
        align: center middle;
        background: $background;
    }

    #frame-import-dialog {
        width: 80;
        height: auto;
        max-height: 80%;
        border: thick $primary;
        background: $panel;
        padding: 1 2;
    }

    #frame-import-message {
        margin-bottom: 1;
        height: auto;
    }

    #frame-import-path {
        margin-bottom: 1;
    }

    #frame-import-buttons {
        height: auto;
    }
    """

    BINDINGS: ClassVar[list[tuple[str, str, str]]] = [
        ("q", "quit", "Quitter"),
        ("r", "refresh_all", "Rafraîchir"),
        ("f1", "about", "Aide"),
    ]

    def __init__(self, config: Config | None = None) -> None:
        super().__init__()
        self.config = config or load_config()

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with TabbedContent(initial="tab-dashboard"):
            with TabPane("Tableau de bord", id="tab-dashboard"):
                yield DashboardPane(self.config, id="pane-dashboard")
            with TabPane("Photos", id="tab-photos"):
                yield PhotosPane(self.config, id="pane-photos")
            with TabPane("Cadres", id="tab-frames"):
                yield FramesPane(self.config, id="pane-frames")
            with TabPane("Impression", id="tab-printer"):
                yield PrinterPane(self.config, id="pane-printer")
            with TabPane("Galerie", id="tab-gallery"):
                yield GalleryPane(self.config, id="pane-gallery")
            with TabPane("Mises à jour", id="tab-updates"):
                yield UpdatesPane(self.config, id="pane-updates")
            with TabPane("Réglages", id="tab-settings"):
                yield SettingsPane(self.config, id="pane-settings")
            with TabPane("Journal", id="tab-logs"):
                yield LogsPane(self.config, id="pane-logs")
        yield Footer()

    def on_mount(self) -> None:
        setup_logging()
        hostname = os.uname().nodename
        self.title = f"Photobooth Admin — {hostname}"
        self.sub_title = f"v{__version__}"
        self.log_action(f"Démarrage de photobooth-admin sur {hostname}")
        missing = self.config.missing()
        if missing:
            self.notify(
                "Chemins à vérifier dans Réglages : " + " · ".join(missing),
                severity="warning",
                timeout=10,
            )

    def log_action(self, message: str) -> None:
        logging.getLogger("photobooth_admin.actions").info(message)

    @on(TabbedContent.TabActivated)
    def _tab_activated(self, event: TabbedContent.TabActivated) -> None:
        try:
            pane = event.pane.query_one(BasePane)
        except Exception:  # noqa: BLE001
            return
        if isinstance(pane, DashboardPane):
            pane.refresh_data(full=True)
        else:
            pane.refresh_data()

    def action_refresh_all(self) -> None:
        try:
            self.query_one("#pane-dashboard", DashboardPane).refresh_data(full=True)
        except Exception:
            logging.getLogger(__name__).debug(
                "Rafraîchissement du tableau de bord impossible", exc_info=True
            )
        for selector in (
            "#pane-photos",
            "#pane-frames",
            "#pane-printer",
            "#pane-gallery",
            "#pane-updates",
            "#pane-settings",
            "#pane-logs",
        ):
            try:
                self.query_one(selector).refresh_data()  # type: ignore[attr-defined]
            except Exception:
                logging.getLogger(__name__).debug(
                    "Rafraîchissement de %s impossible", selector, exc_info=True
                )

    def action_about(self) -> None:
        self.notify(
            "q : quitter · r : rafraîchir · F1 : cette aide\n"
            "Les actions sensibles demandent une confirmation.",
            title="Aide",
            timeout=10,
        )


def run(config: Config | None = None) -> None:
    PhotoboothAdminApp(config).run()
