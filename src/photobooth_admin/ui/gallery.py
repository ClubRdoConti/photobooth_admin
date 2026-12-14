"""Galerie distante : état, synchronisation et vidage."""

from __future__ import annotations

from typing import Any

from rich.table import Table
from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.widgets import Button, Static

from .. import system
from ..actions import clear_gallery, sync_gallery
from .common import BasePane


class GalleryPane(BasePane):
    def compose(self) -> ComposeResult:
        yield Static(id="gallery-summary", classes="card")
        with Horizontal(classes="actions"):
            yield Button("Rafraîchir", id="gallery-refresh", variant="primary")
            yield Button("Synchroniser maintenant", id="gallery-sync")
            yield Button("Vider la galerie", id="gallery-clear", variant="error")
        yield Static(
            "La galerie est jointe par SSH via le câble Ethernet dédié "
            "(configuration /etc/photo-sync.conf). « Vider la galerie » supprime les photos, "
            "miniatures et versions d'affichage ; les photos du Pi ne sont pas touchées.",
            classes="hint",
        )

    def refresh_data(self, *args: Any, **kwargs: Any) -> None:
        if self._busy:
            return
        self._busy = True

        def collect() -> dict[str, Any]:
            info = system.gallery_sync_info(self.config)
            status = system.gallery_status(self.config.gallery)
            return {"info": info, "status": status}

        def done(data: dict[str, Any]) -> None:
            self._busy = False
            self._render_data(data["info"], data["status"])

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
        self.query_one("#gallery-summary", Static).update(f"[red]{exc}[/red]")

    def _render_data(self, info: dict[str, str], status: system.GalleryStatus) -> None:
        table = Table.grid(padding=(0, 2))
        table.add_column(style="bold cyan", no_wrap=True)
        table.add_column()
        table.add_row("Hôte", status.host or "(non configuré)")
        table.add_row("Destination", info.get("remote") or "-")
        table.add_row("Dossier distant", info.get("remote_dir") or "-")
        key = self.config.gallery_key_path()
        table.add_row("Clé SSH", f"{key} {'(ok)' if key.is_file() else '(absente)'}")
        table.add_row("Service galerie", status.galerie)
        table.add_row("Service nginx", status.nginx)
        table.add_row(
            "Photos",
            f"{status.photo_count if status.photo_count is not None else '?'} "
            f"({status.size}) — miniatures : {status.thumb_count if status.thumb_count is not None else '?'}",
        )
        if status.error:
            table.add_row("[red]Erreur[/red]", status.error)
            table.add_row(
                "Piste",
                "Vérifie le câble Ethernet, l'adresse 192.168.50.1 et la clé SSH id_galerie.",
            )
        self.query_one("#gallery-summary", Static).update(table)

    @on(Button.Pressed, "#gallery-refresh")
    def _refresh_clicked(self) -> None:
        self.refresh_data()

    @on(Button.Pressed, "#gallery-sync")
    def _sync_clicked(self) -> None:
        self.start_action(
            "Synchronisation des photos vers la galerie…",
            lambda: sync_gallery(self.config),
            self._after_sync,
        )

    def _after_sync(self, result) -> None:
        if result.ok:
            self.notify("Synchronisation terminée.")
        else:
            self.notify(f"Échec de la synchronisation : {result.text}", "error")
        self.refresh_data()

    @on(Button.Pressed, "#gallery-clear")
    def _clear_clicked(self) -> None:
        if not self.config.gallery.host:
            self.notify(
                "Galerie non configurée : renseigne l'hôte dans Réglages.", "warning"
            )
            return
        self.confirm(
            "Vider entièrement la galerie distante ?\n\n"
            "Les photos, miniatures et versions d'affichage seront supprimées sur le Pi galerie.\n"
            "Les photos du photobooth ne sont pas concernées.",
            self._do_clear,
            label="Vider la galerie",
        )

    def _do_clear(self) -> None:
        self.start_action(
            "Vidage de la galerie distante…",
            lambda: clear_gallery(self.config.gallery),
            self._after_clear,
        )

    def _after_clear(self, result) -> None:
        if result.ok:
            self.notify("Galerie vidée.")
            self.log_action("Galerie distante vidée")
        else:
            self.notify(f"Échec du vidage : {result.text}", "error")
        self.refresh_data()
