"""Gestion du dossier photo : inventaire, archivage et nettoyage."""

from __future__ import annotations

import os
from typing import Any

from rich.table import Table
from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.widgets import Button, DataTable, Input, Label, Static

from .. import system
from ..actions import archive_and_clear, clear_photos
from .common import BasePane


class PhotosPane(BasePane):
    def compose(self) -> ComposeResult:
        yield Static(id="photos-summary", classes="card")
        with Horizontal(classes="actions"):
            yield Label("Conserver les", classes="field-label")
            yield Input(placeholder="0", id="photos-keep", value="0")
            yield Label("dernières", classes="field-label")
            yield Button("Rafraîchir", id="photos-refresh", variant="primary")
            yield Button("Archiver et vider", id="photos-clear", variant="error")
            yield Button("Juste vider", id="photos-empty", variant="error")
        table = DataTable(id="photos-table", cursor_type="row", zebra_stripes=True)
        table.add_columns("Fichier", "Taille", "Date")
        yield table
        yield Static(
            "Les photos finales et tous les fichiers de raw/ sont archivés ensemble puis nettoyés. "
            "Le téléchargement se fait sur le PC via ./connect.sh pi. "
            "La galerie conserve ses propres copies : vide-la depuis l'onglet Galerie.",
            classes="hint",
        )

    def refresh_data(self, *args: Any, **kwargs: Any) -> None:
        if self._busy:
            return
        self._busy = True

        def collect() -> dict[str, Any]:
            stats = system.photo_stats(self.config.photography_dir())
            files = system.list_photo_files(self.config.photography_dir(), limit=40)
            return {"stats": stats, "files": files}

        def done(data: dict[str, Any]) -> None:
            self._busy = False
            self._render_data(data["stats"], data["files"])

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
        self.query_one("#photos-summary", Static).update(f"[red]{exc}[/red]")

    def _render_data(
        self, stats: system.PhotoStats, files: list[dict[str, Any]]
    ) -> None:
        table = Table.grid(padding=(0, 2))
        table.add_column(style="bold cyan", no_wrap=True)
        table.add_column()
        table.add_row("Dossier", str(stats.directory))
        table.add_row(
            "Photos", f"{stats.count} fichier(s) — {system.human_size(stats.size)}"
        )
        table.add_row(
            "Captures RAW",
            f"{stats.raw_count} fichier(s) — {system.human_size(stats.raw_size)}",
        )
        table.add_row("Plus récente", system.human_date(stats.newest))
        table.add_row("Plus ancienne", system.human_date(stats.oldest))
        if stats.other_count:
            table.add_row("Autres fichiers", f"{stats.other_count} (conservés)")
        table.add_row("Téléchargement", "PC local (lancer avec ./connect.sh pi)")
        if stats.error:
            table.add_row("[red]Erreur[/red]", stats.error)
        self.query_one("#photos-summary", Static).update(table)

        data_table = self.query_one("#photos-table", DataTable)
        data_table.clear()
        for item in files:
            data_table.add_row(
                str(item["name"]),
                system.human_size(int(item["size"])),
                system.human_date(float(item["mtime"])),
            )

    @on(Button.Pressed, "#photos-refresh")
    def _refresh_clicked(self) -> None:
        self.refresh_data()

    @on(Button.Pressed, "#photos-clear")
    def _clear_clicked(self) -> None:
        photo_dir = self.config.photography_dir()
        if not photo_dir.is_absolute():
            self.notify(
                "Dossier photos non configuré : renseigne un chemin absolu dans Réglages.",
                "error",
            )
            return
        stats = system.photo_stats(photo_dir)
        if stats.count == 0 and stats.raw_count == 0:
            self.notify("Aucune photo à nettoyer.", "warning")
            return
        download_url = os.environ.get("PHOTOBOOTH_ADMIN_ARCHIVE_URL", "")
        download_token = os.environ.get("PHOTOBOOTH_ADMIN_ARCHIVE_TOKEN", "")
        if not download_url or not download_token:
            self.notify(
                "Pour télécharger l'archive sur le PC, lance la TUI depuis le PC "
                "avec « ./connect.sh pi ».",
                "error",
            )
            return
        keep_raw = self.query_one("#photos-keep", Input).value.strip() or "0"
        try:
            keep = max(0, int(keep_raw))
        except ValueError:
            self.notify("Le nombre de photos à conserver doit être un entier.", "error")
            return
        count = max(0, stats.count - keep)
        message = (
            f"Archiver sur le PC puis nettoyer [b]{count}[/b] photo(s) finale(s) "
            f"et les captures RAW ?\n\n"
            f"Dossier : {stats.directory}\n"
            f"Destination : Téléchargements du PC\n"
            f"Photos conservées : {keep}\n"
            f"RAW présents : {stats.raw_count} fichier(s), "
            f"{system.human_size(stats.raw_size)}\n"
            "Les RAW associés aux photos conservées restent sur le Pi.\n\n"
            "L'archive est vérifiée et téléchargée avant toute suppression."
        )
        self.confirm(
            message,
            lambda: self._do_clear(keep, download_url, download_token),
            label="Télécharger et vider",
        )

    @on(Button.Pressed, "#photos-empty")
    def _empty_clicked(self) -> None:
        photo_dir = self.config.photography_dir()
        if not photo_dir.is_absolute():
            self.notify(
                "Dossier photos non configuré : renseigne un chemin absolu dans Réglages.",
                "error",
            )
            return
        stats = system.photo_stats(photo_dir)
        if stats.count == 0 and stats.raw_count == 0:
            self.notify("Aucune photo à vider.", "warning")
            return
        self.confirm(
            "[b red]Suppression définitive sans archive[/b red]\n\n"
            f"Dossier : {stats.directory}\n"
            f"{stats.count} photo(s) et {stats.raw_count} fichier(s) RAW "
            f"({system.human_size(stats.size + stats.raw_size)}) seront supprimés "
            "sans sauvegarde. Cette action est irréversible.",
            self._do_empty,
            label="Supprimer sans archive",
        )

    def _do_empty(self) -> None:
        self.start_action(
            "Suppression définitive des photos et RAW sans archive…",
            lambda: clear_photos(self.config.photography_dir()),
            self._after_empty,
        )

    def _after_empty(self, result: dict[str, Any]) -> None:
        deleted = result["deleted"]
        errors = result["errors"]
        if errors:
            self.notify(
                f"{deleted} fichier(s) supprimé(s), {len(errors)} erreur(s) — voir le journal.",
                "warning",
            )
        else:
            self.notify(f"{deleted} fichier(s) supprimé(s) sans archive.")
        self.log_action(f"Suppression photos sans archive : {deleted} fichier(s)")
        self.refresh_data()

    def _do_clear(self, keep: int, download_url: str, download_token: str) -> None:
        self.start_action(
            "Archivage, téléchargement sur le PC et nettoyage des photos/RAW…",
            lambda: archive_and_clear(
                self.config.photography_dir(),
                self.config.archive_path(),
                keep=keep,
                download_url=download_url,
                download_token=download_token,
                require_download=True,
            ),
            self._after_clear,
        )

    def _after_clear(self, result: dict[str, Any]) -> None:
        archive = result.get("archive")
        if archive is None:
            self.notify("Aucune photo à supprimer.", "warning")
        else:
            downloaded = result.get("downloaded")
            location = (
                f"téléchargée sur le PC : {downloaded}" if downloaded else str(archive)
            )
            message = (
                f"{result['archived']} photo(s) et {result['raw_archived']} fichier(s) RAW "
                f"archivés ({system.human_size(result['bytes'])}), archive {location}"
            )
            if result["errors"]:
                self.notify(
                    message
                    + f" — {len(result['errors'])} erreur(s) de suppression, voir le journal.",
                    "warning",
                )
            else:
                self.notify(message)
            self.log_action(f"Nettoyage photos : {message}")
        self.refresh_data()
