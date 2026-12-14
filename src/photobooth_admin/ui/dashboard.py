"""Tableau de bord : état du Pi, des services, de l'imprimante et de la galerie."""

from __future__ import annotations

from typing import Any

from rich.table import Table
from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.widgets import Button, Static

from .. import system
from ..actions import reboot_pi, restart_service, shutdown_pi, stop_pibooth
from .common import BasePane


class DashboardPane(BasePane):
    def __init__(self, config, **kwargs: Any) -> None:
        super().__init__(config, **kwargs)
        self._last_gallery: system.GalleryStatus | None = None

    def compose(self) -> ComposeResult:
        yield Static(id="dash-system", classes="card")
        yield Static(id="dash-services", classes="card")
        with Horizontal(classes="actions"):
            yield Button("Rafraîchir", id="dash-refresh", variant="primary")
            yield Button("Arrêter pibooth", id="dash-stop-pibooth", variant="warning")
            yield Button("Redémarrer pibooth", id="dash-restart-pibooth")
            yield Button("Redémarrer le Pi", id="dash-reboot", variant="error")
            yield Button("Éteindre le Pi", id="dash-shutdown", variant="error")

    def on_mount(self) -> None:
        self.refresh_data(full=True)
        self.set_interval(15, self.refresh_data)

    def refresh_data(self, full: bool = False) -> None:  # type: ignore[override]
        if self._busy:
            return
        self._busy = True

        def collect() -> dict[str, Any]:
            info = system.system_info(self.config)
            services = [
                system.service_status(self.config.services.pibooth),
                system.service_status(self.config.services.photo_sync),
                system.service_status("cups"),
                system.service_status("smbd"),
            ]
            printer = system.printer_status(self.config.printer.queue)
            photos = system.photo_stats(self.config.photography_dir())
            gallery = system.gallery_status(self.config.gallery) if full else None
            processes = system.process_matches("pibooth")
            return {
                "info": info,
                "services": services,
                "printer": printer,
                "photos": photos,
                "gallery": gallery,
                "processes": processes,
            }

        def done(data: dict[str, Any]) -> None:
            self._busy = False
            if data.get("gallery") is not None:
                self._last_gallery = data["gallery"]
            self._render_data(data)

        self.run_worker(
            lambda: self._collect_and_render(collect, done),
            thread=True,
            exit_on_error=False,
        )

    def _collect_and_render(self, collect, done) -> None:
        try:
            data = collect()
        except Exception as exc:  # noqa: BLE001
            self.app.call_from_thread(self._render_error, exc)
            return
        self.app.call_from_thread(done, data)

    def _render_error(self, exc: Exception) -> None:
        self._busy = False
        self.query_one("#dash-system", Static).update(
            f"[red]Erreur de collecte : {exc}[/red]"
        )

    def _render_data(self, data: dict[str, Any]) -> None:
        info = data["info"]
        photos: system.PhotoStats = data["photos"]
        printer: system.PrinterStatus = data["printer"]
        services: list[dict[str, str]] = data["services"]
        processes: list[str] = data["processes"]

        system_table = Table.grid(padding=(0, 2))
        system_table.add_column(style="bold cyan", no_wrap=True)
        system_table.add_column()
        system_table.add_row("Hôte", str(info["hostname"]))
        system_table.add_row("Modèle", str(info["model"]))
        system_table.add_row("Système", str(info["os"]))
        system_table.add_row("Noyau", str(info["kernel"]))
        system_table.add_row("Uptime", system.human_duration(info["uptime"]))
        load = info["load"]
        system_table.add_row("Charge", f"{load[0]:.2f}  {load[1]:.2f}  {load[2]:.2f}")
        temp = info["cpu_temp"]
        system_table.add_row(
            "Température CPU", f"{temp:.1f} °C" if temp is not None else "-"
        )
        total = int(info["mem_total"])
        used = int(info["mem_used"])
        system_table.add_row(
            "Mémoire",
            f"{system.human_size(used)} / {system.human_size(total)}"
            + (f" ({used * 100 / total:.0f} %)" if total else ""),
        )
        root = info["disk_root"]
        if root:
            system_table.add_row(
                "Disque racine",
                f"{system.human_size(root.used)} / {system.human_size(root.total)} "
                f"({root.used * 100 / root.total:.0f} %)",
            )
        disk_photos = info["disk_photos"]
        if disk_photos:
            system_table.add_row(
                "Disque photos",
                f"{system.human_size(disk_photos.used)} / {system.human_size(disk_photos.total)} "
                f"({disk_photos.used * 100 / disk_photos.total:.0f} %)",
            )
        system_table.add_row(
            "Photos",
            f"{photos.count} fichier(s), {system.human_size(photos.size)}"
            + (
                f" + {photos.raw_count} RAW ({system.human_size(photos.raw_size)})"
                if photos.raw_count
                else ""
            )
            + (
                f" — dernière : {system.human_date(photos.newest)}"
                if photos.newest
                else ""
            ),
        )
        if info.get("throttled") and info["throttled"] != "aucun":
            system_table.add_row("Alimentation", f"[red]{info['throttled']}[/red]")

        self.query_one("#dash-system", Static).update(system_table)

        service_table = Table.grid(padding=(0, 2))
        service_table.add_column(style="bold cyan", no_wrap=True)
        service_table.add_column()
        service_table.add_column()
        service_table.add_column(style="dim")
        service_table.add_row("Service", "État", "Démarrage", "Nom")
        for service in services:
            name = service["name"] or "(aucun)"
            colour = "green" if service["active"] == "actif" else "yellow"
            service_table.add_row(
                name,
                f"[{colour}]{service['active']}[/{colour}]",
                service["enabled"],
                "",
            )
        if not self.config.services.pibooth:
            state = "en cours" if processes else "arrêté"
            colour = "green" if processes else "yellow"
            service_table.add_row(
                "pibooth (processus)",
                f"[{colour}]{state}[/{colour}]",
                "-",
                "non détecté",
            )

        service_table.add_row("", "", "", "")
        service_table.add_row("Imprimante", printer.queue or "(non configurée)", "", "")
        service_table.add_row("État", printer.state, "", "")
        service_table.add_row("Travaux en attente", f"{len(printer.jobs)}", "", "")
        if printer.error:
            service_table.add_row("[red]Erreur imprimante[/red]", printer.error, "", "")

        gallery = self._last_gallery
        service_table.add_row("", "", "", "")
        if gallery is None:
            service_table.add_row("Galerie", "(non vérifiée)", "", "")
        elif gallery.error:
            service_table.add_row("Galerie", "[red]injoignable[/red]", gallery.host, "")
            service_table.add_row("Détail", gallery.error, "", "")
        else:
            service_table.add_row("Galerie", "[green]OK[/green]", gallery.host, "")
            service_table.add_row(
                "Services",
                f"galerie : {gallery.galerie} / nginx : {gallery.nginx}",
                "",
                "",
            )
            service_table.add_row(
                "Photos",
                f"{gallery.photo_count if gallery.photo_count is not None else '?'} "
                f"({gallery.size})",
                "",
                "",
            )
        self.query_one("#dash-services", Static).update(service_table)

    @on(Button.Pressed, "#dash-refresh")
    def _refresh_clicked(self) -> None:
        self.refresh_data(full=True)

    @on(Button.Pressed, "#dash-stop-pibooth")
    def _stop_pibooth(self) -> None:
        self.confirm(
            "Arrêter pibooth ?\n\n"
            "Le photobooth ne prendra plus de photos. Le Raspberry Pi restera allumé.",
            self._do_stop_pibooth,
            label="Arrêter pibooth",
        )

    def _do_stop_pibooth(self) -> None:
        self.start_action(
            "Arrêt de pibooth…",
            lambda: stop_pibooth(self.config),
            self._after_simple_result,
        )

    @on(Button.Pressed, "#dash-restart-pibooth")
    def _restart_pibooth(self) -> None:
        name = self.config.services.pibooth
        if not name:
            self.notify(
                "Aucun service pibooth détecté. Renseigne-le dans l'onglet Réglages.",
                "warning",
            )
            return
        self.confirm(
            f"Redémarrer le service [b]{name}[/b] ?",
            lambda: self._do_restart(name),
        )

    def _do_restart(self, name: str) -> None:
        self.start_action(
            f"Redémarrage de {name}…",
            lambda: restart_service(name),
            self._after_simple_result,
        )

    def _after_simple_result(self, result) -> None:
        if result.ok:
            self.notify("Opération réussie.")
        else:
            self.notify(f"Échec : {result.text}", "error")
        self.refresh_data(full=False)

    @on(Button.Pressed, "#dash-reboot")
    def _reboot(self) -> None:
        self.confirm(
            "Redémarrer le Raspberry Pi ?\n\nLa connexion SSH sera interrompue.",
            self._do_reboot,
            label="Redémarrer",
        )

    def _do_reboot(self) -> None:
        self.start_action(
            "Redémarrage du Pi…",
            reboot_pi,
            lambda result: self.notify(
                "Redémarrage demandé. La connexion va se couper."
                if result.ok
                else f"Échec : {result.text}",
                "information" if result.ok else "error",
            ),
        )

    @on(Button.Pressed, "#dash-shutdown")
    def _shutdown(self) -> None:
        self.confirm(
            "Éteindre complètement le Raspberry Pi ?\n\n"
            "Le photobooth et le Pi vont s'arrêter. Il faudra le rallumer "
            "physiquement pour le réutiliser.",
            self._do_shutdown,
            label="Éteindre le Pi",
        )

    def _do_shutdown(self) -> None:
        self.start_action(
            "Extinction du Raspberry Pi…",
            shutdown_pi,
            lambda result: self.notify(
                "Extinction demandée. La connexion va se couper."
                if result.ok
                else f"Échec : {result.text}",
                "information" if result.ok else "error",
            ),
        )
