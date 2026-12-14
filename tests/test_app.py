from __future__ import annotations

import asyncio
import base64
from pathlib import Path

from textual.widgets import TabbedContent

from photobooth_admin.app import PhotoboothAdminApp
from photobooth_admin.config import Config
from photobooth_admin.ui import logs as logs_module
from photobooth_admin.ui.common import ConfirmScreen
from photobooth_admin.ui.photos import PhotosPane

PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAFgwJ/lK3r9wAAAABJRU5ErkJggg=="
)


def _config(tmp_path: Path) -> Config:
    photos = tmp_path / "photos"
    photos.mkdir()
    templates = tmp_path / "Templates"
    frames = tmp_path / "Cadres"
    frames.mkdir()
    folder = templates / "modele"
    folder.mkdir(parents=True)
    (folder / "modele_1.png").write_bytes(PNG_1X1)
    (folder / "modele_4.png").write_bytes(PNG_1X1)
    (folder / "modele.xml").write_text("<template/>", encoding="utf-8")
    cfg = Config(config_path=tmp_path / "config.toml")
    cfg.paths.photo_dir = str(photos)
    cfg.paths.templates_dir = str(templates)
    cfg.paths.frames_dir = str(frames)
    cfg.paths.archive_dir = str(tmp_path / "archives")
    cfg.updates.python = "python3"
    return cfg


def test_app_starts(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(logs_module, "LOG_DIR", tmp_path / "state")
    monkeypatch.setattr(logs_module, "LOG_PATH", tmp_path / "state" / "admin.log")
    app = PhotoboothAdminApp(_config(tmp_path))

    async def scenario() -> None:
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause(0.2)
            assert app.query_one("#pane-dashboard")
            assert app.query_one("#pane-photos")
            assert app.query_one("#pane-frames")
            assert app.query_one("#pane-settings")
            assert app.query_one("#pane-logs")
            # Les onglets sont présents et les panneaux montés.
            assert app.query_one("#tab-dashboard")
            tabs = app.query_one(TabbedContent)
            for tab in (
                "tab-photos",
                "tab-frames",
                "tab-printer",
                "tab-gallery",
                "tab-settings",
                "tab-logs",
            ):
                tabs.active = tab
                await pilot.pause(0.2)

    asyncio.run(scenario())


def test_confirmation_popup(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(logs_module, "LOG_DIR", tmp_path / "state")
    monkeypatch.setattr(logs_module, "LOG_PATH", tmp_path / "state" / "admin.log")
    app = PhotoboothAdminApp(_config(tmp_path))
    called: list[bool] = []

    async def scenario() -> None:
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause(0.2)
            app.query_one(TabbedContent).active = "tab-photos"
            await pilot.pause(0.3)
            pane = app.query_one(PhotosPane)
            pane.confirm("Tester la confirmation ?", lambda: called.append(True))
            await pilot.pause(0.3)
            assert isinstance(app.screen, ConfirmScreen)
            assert app.focused is not None
            await pilot.press("enter")
            await pilot.pause(0.2)
            assert called == [True]
            assert not isinstance(app.screen, ConfirmScreen)

    asyncio.run(scenario())
