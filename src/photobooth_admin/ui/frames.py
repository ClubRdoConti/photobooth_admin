"""Gestion des jeux de cadres : activation et suppression."""

from __future__ import annotations

from typing import Any

from rich.table import Table
from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.widgets import Button, DataTable, Static

from .. import system
from ..actions import activate_frame_set, delete_frame_set
from .common import BasePane


def _dimensions(size: tuple[int, int] | None) -> str:
    return f"{size[0]}×{size[1]}" if size else "-"


class FramesPane(BasePane):
    def __init__(self, config, **kwargs: Any) -> None:
        super().__init__(config, **kwargs)
        self._frames: list[system.FrameSet] = []
        self._selected: str | None = None

    def compose(self) -> ComposeResult:
        yield Static(id="frames-summary", classes="card")
        with Horizontal(classes="actions"):
            yield Button("Rafraîchir", id="frames-refresh", variant="primary")
            yield Button("Activer le cadre", id="frames-activate")
            yield Button("Supprimer le modèle", id="frames-delete", variant="error")
        table = DataTable(id="frames-table", cursor_type="row", zebra_stripes=True)
        table.add_columns(
            "Cadre", "1 photo", "4 photos", "XML", "Taille", "Modifié", "Actif"
        )
        yield table
        yield Static(
            "L'activation copie le jeu vers cadre_1.png, cadre_4.png et template.xml "
            "dans le dossier des cadres actifs, comme le fait CadreSelecteur. "
            "Un redémarrage de pibooth peut être nécessaire pour recharger le cadre.",
            classes="hint",
        )

    def refresh_data(self, *args: Any, **kwargs: Any) -> None:
        if self._busy:
            return
        self._busy = True

        def collect() -> dict[str, Any]:
            frames = system.list_frames(
                self.config.templates_path(), self.config.frames_path()
            )
            active = system.read_active_frame(self.config.frames_path())
            return {"frames": frames, "active": active}

        def done(data: dict[str, Any]) -> None:
            self._busy = False
            self._render_data(data["frames"], data["active"])

        self.run_worker(
            lambda: self._collect_and_render(collect, done),
            thread=True,
            exit_on_error=False,
        )

    def _collect_and_render(self, collect, done) -> None:
        try:
            data = collect()
        except Exception as exc:  # noqa: BLE001
            self.app.call_from_thread(self._error, exc)
            return
        self.app.call_from_thread(done, data)

    def _error(self, exc: Exception) -> None:
        self._busy = False
        self.query_one("#frames-summary", Static).update(f"[red]{exc}[/red]")

    def _render_data(
        self, frames: list[system.FrameSet], active: dict[str, Any]
    ) -> None:
        self._frames = frames
        active_names = [item.name for item in frames if item.active]
        summary = Table.grid(padding=(0, 2))
        summary.add_column(style="bold cyan", no_wrap=True)
        summary.add_column()
        summary.add_row("Modèles", str(self.config.templates_path()))
        summary.add_row("Cadres actifs", str(self.config.frames_path()))
        summary.add_row("Jeux disponibles", str(len(frames)))
        summary.add_row(
            "Cadre actif", ", ".join(active_names) if active_names else "non identifié"
        )
        file_info = active.get("cadre_1.png", {})
        if isinstance(file_info, dict) and file_info.get("exists"):
            summary.add_row(
                "cadre_1.png",
                f"{_dimensions(file_info.get('dimensions'))} — {system.human_date(file_info.get('mtime'))}",
            )
        file_info = active.get("cadre_4.png", {})
        if isinstance(file_info, dict) and file_info.get("exists"):
            summary.add_row(
                "cadre_4.png",
                f"{_dimensions(file_info.get('dimensions'))} — {system.human_date(file_info.get('mtime'))}",
            )
        self.query_one("#frames-summary", Static).update(summary)

        table = self.query_one("#frames-table", DataTable)
        table.clear()
        for item in frames:
            table.add_row(
                item.name,
                _dimensions(item.size_1),
                _dimensions(item.size_4),
                "oui" if item.xml else "non",
                system.human_size(item.total_size),
                system.human_date(item.modified),
                "★" if item.active else "",
            )

    def _current(self) -> system.FrameSet | None:
        if self._selected:
            for item in self._frames:
                if item.name == self._selected:
                    return item
        try:
            index = self.query_one("#frames-table", DataTable).cursor_row
        except Exception:  # noqa: BLE001
            return None
        if 0 <= index < len(self._frames):
            return self._frames[index]
        return None

    @on(DataTable.RowSelected, "#frames-table")
    def _row_selected(self, event: DataTable.RowSelected) -> None:
        if 0 <= event.cursor_row < len(self._frames):
            self._selected = self._frames[event.cursor_row].name

    @on(Button.Pressed, "#frames-refresh")
    def _refresh_clicked(self) -> None:
        self.refresh_data()

    @on(Button.Pressed, "#frames-activate")
    def _activate_clicked(self) -> None:
        if (
            not self.config.templates_path().is_absolute()
            or not self.config.frames_path().is_absolute()
        ):
            self.notify(
                "Dossiers de cadres non configurés : renseigne des chemins absolus dans Réglages.",
                "error",
            )
            return
        item = self._current()
        if item is None:
            self.notify("Sélectionne d'abord un cadre dans la liste.", "warning")
            return
        if item.active:
            self.notify(f"Le cadre « {item.name} » est déjà actif.", "warning")
            return
        if not item.file_1 or not item.file_4:
            self.notify(f"Le cadre « {item.name} » est incomplet.", "error")
            return
        self.confirm(
            f"Activer le cadre [b]{item.name}[/b] ?\n\n"
            f"Le cadre actif sera sauvegardé dans {self.config.archive_path()}/cadres avant remplacement.",
            lambda: self._do_activate(item.name),
            label="Activer",
        )

    def _do_activate(self, name: str) -> None:
        self.start_action(
            f"Activation de « {name} »…",
            lambda: activate_frame_set(
                self.config.templates_path(),
                self.config.frames_path(),
                name,
                self.config.archive_path(),
            ),
            self._after_activate,
        )

    def _after_activate(self, result: dict[str, Any]) -> None:
        self.notify(f"Cadre « {result['name']} » activé.")
        self.log_action(f"Cadre activé : {result['name']}")
        self.refresh_data()

    @on(Button.Pressed, "#frames-delete")
    def _delete_clicked(self) -> None:
        if not self.config.templates_path().is_absolute():
            self.notify(
                "Dossier des modèles non configuré : renseigne un chemin absolu dans Réglages.",
                "error",
            )
            return
        item = self._current()
        if item is None:
            self.notify("Sélectionne d'abord un cadre dans la liste.", "warning")
            return
        if item.active:
            self.notify(
                "Impossible de supprimer le cadre actif. Active-en un autre d'abord.",
                "error",
            )
            return
        self.confirm(
            f"Archiver puis supprimer le modèle [b]{item.name}[/b] ?\n\n"
            f"Archive : {self.config.archive_path()}/cadres",
            lambda: self._do_delete(item.name),
            label="Supprimer",
        )

    def _do_delete(self, name: str) -> None:
        self.start_action(
            f"Suppression de « {name} »…",
            lambda: delete_frame_set(
                self.config.templates_path(),
                name,
                self.config.archive_path(),
            ),
            self._after_delete,
        )

    def _after_delete(self, result: dict[str, Any]) -> None:
        self.notify(f"Modèle « {result['name']} » archivé puis supprimé.")
        self.log_action(f"Modèle de cadre supprimé : {result['name']}")
        self._selected = None
        self.refresh_data()
