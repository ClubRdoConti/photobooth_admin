"""File d'impression CUPS : état, travaux et purge."""

from __future__ import annotations

from typing import Any

from rich.table import Table
from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.widgets import Button, DataTable, Static

from .. import system
from ..actions import clear_print_queue, set_printer_enabled
from .common import BasePane


class PrinterPane(BasePane):
    def compose(self) -> ComposeResult:
        yield Static(id="printer-summary", classes="card")
        with Horizontal(classes="actions"):
            yield Button("Rafraîchir", id="printer-refresh", variant="primary")
            yield Button("Vider le buffer", id="printer-clear", variant="error")
            yield Button("Activer la file", id="printer-enable")
            yield Button("Désactiver la file", id="printer-disable", variant="warning")
        table = DataTable(id="printer-jobs", cursor_type="row", zebra_stripes=True)
        table.add_columns("Travail", "Utilisateur", "Taille", "Détail")
        yield table
        yield Static(
            "« Vider le buffer » annule les travaux en attente de la file CUPS. "
            "Cela n'éteint pas l'imprimante et ne vide pas sa mémoire interne.",
            classes="hint",
        )

    def refresh_data(self, *args: Any, **kwargs: Any) -> None:
        if self._busy:
            return
        self._busy = True

        def collect() -> system.PrinterStatus:
            return system.printer_status(self.config.printer.queue)

        def done(status: system.PrinterStatus) -> None:
            self._busy = False
            self._render_data(status)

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
        self.query_one("#printer-summary", Static).update(f"[red]{exc}[/red]")

    def _render_data(self, status: system.PrinterStatus) -> None:
        table = Table.grid(padding=(0, 2))
        table.add_column(style="bold cyan", no_wrap=True)
        table.add_column()
        table.add_row("File CUPS", status.queue or "(non configurée)")
        table.add_row("État", status.state)
        table.add_row("Activée", "oui" if status.enabled else "non")
        table.add_row("File par défaut", status.default or "-")
        table.add_row("Travaux en attente", str(len(status.jobs)))
        if status.error:
            table.add_row("[red]Erreur[/red]", status.error)
        self.query_one("#printer-summary", Static).update(table)

        jobs = self.query_one("#printer-jobs", DataTable)
        jobs.clear()
        for job in status.jobs:
            jobs.add_row(job.job_id, job.user, job.size, job.date)

    @on(Button.Pressed, "#printer-refresh")
    def _refresh_clicked(self) -> None:
        self.refresh_data()

    @on(Button.Pressed, "#printer-clear")
    def _clear_clicked(self) -> None:
        queue = self.config.printer.queue
        if not queue:
            self.notify("Aucune file CUPS configurée.", "warning")
            return
        self.confirm(
            f"Annuler tous les travaux en attente de [b]{queue}[/b] ?",
            lambda: self._do_clear(queue),
            label="Vider le buffer",
        )

    def _do_clear(self, queue: str) -> None:
        self.start_action(
            f"Purge de la file {queue}…",
            lambda: clear_print_queue(queue),
            self._after_result,
        )

    @on(Button.Pressed, "#printer-enable")
    def _enable_clicked(self) -> None:
        self._set_enabled(True)

    @on(Button.Pressed, "#printer-disable")
    def _disable_clicked(self) -> None:
        self._set_enabled(False)

    def _set_enabled(self, enabled: bool) -> None:
        queue = self.config.printer.queue
        if not queue:
            self.notify("Aucune file CUPS configurée.", "warning")
            return
        self.start_action(
            f"{'Activation' if enabled else 'Désactivation'} de la file {queue}…",
            lambda: set_printer_enabled(queue, enabled),
            self._after_result,
        )

    def _after_result(self, result) -> None:
        if result.ok:
            self.notify("Opération réussie.")
        else:
            self.notify(f"Échec : {result.text}", "error")
        self.refresh_data()
