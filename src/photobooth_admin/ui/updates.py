"""Mises à jour du système, de pibooth et des plugins."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from rich.table import Table
from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.widgets import Button, RichLog, Static

from .. import system
from ..actions import (
    apt_update,
    apt_upgrade,
    reboot_pi,
    update_oled_repo,
    upgrade_pibooth,
    upgrade_template,
    upgrade_twoflash,
)
from ..config import expand_path
from .common import BasePane


class UpdatesPane(BasePane):
    def compose(self) -> ComposeResult:
        yield Static(id="updates-summary", classes="card")
        with Horizontal(classes="actions"):
            yield Button("Rafraîchir", id="updates-refresh", variant="primary")
            yield Button("apt update", id="updates-apt-update")
            yield Button("apt upgrade", id="updates-apt-upgrade", variant="warning")
        with Horizontal(classes="actions"):
            yield Button("Mettre à jour pibooth", id="updates-pibooth")
            yield Button("Mettre à jour twoflash", id="updates-twoflash")
            yield Button("Mettre à jour OLED", id="updates-oled")
            yield Button("Mettre à jour modèle", id="updates-template")
        with Horizontal(classes="actions"):
            yield Button("Redémarrer le Pi", id="updates-reboot", variant="error")
        yield RichLog(id="updates-log", highlight=True, markup=False, wrap=True)
        yield Static(
            "Les commandes pip utilisent l'interpréteur défini dans Réglages. "
            "Si pibooth vient d'un dépôt git local, la mise à jour fait un git pull "
            "puis une réinstallation éditable (les correctifs locaux sont conservés). "
            "Sur un Python système verrouillé, ajoute « --break-system-packages ».",
            classes="hint",
        )

    def refresh_data(self, *args: Any, **kwargs: Any) -> None:
        if self._busy:
            return
        self._busy = True

        def collect() -> dict[str, Any]:
            cfg = self.config
            pibooth = system.pip_package_info(
                cfg.updates.python, cfg.updates.pibooth_package
            )
            twoflash = system.pip_package_info(cfg.updates.python, "pibooth-twoflash")
            oled = system.pip_package_info(cfg.updates.python, cfg.updates.oled_package)
            template = system.pip_package_info(
                cfg.updates.python, cfg.updates.template_package
            )
            repo = expand_path(cfg.updates.oled_repo_dir)
            pibooth_repo = expand_path(cfg.updates.pibooth_repo_dir)
            return {
                "pibooth": pibooth,
                "twoflash": twoflash,
                "oled": oled,
                "template": template,
                "oled_repo": system.git_info(repo) if repo.exists() else {},
                "pibooth_repo": (
                    system.git_info(pibooth_repo)
                    if pibooth_repo.is_dir() and (pibooth_repo / ".git").exists()
                    else {}
                ),
                "apt": system.apt_upgradable(),
                "python": system.python_version(cfg.updates.python),
            }

        def done(data: dict[str, Any]) -> None:
            self._busy = False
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
            self.app.call_from_thread(self._error, exc)
            return
        self.app.call_from_thread(done, data)

    def _error(self, exc: Exception) -> None:
        self._busy = False
        self.query_one("#updates-summary", Static).update(f"[red]{exc}[/red]")

    def _render_data(self, data: dict[str, Any]) -> None:
        table = Table.grid(padding=(0, 2))
        table.add_column(style="bold cyan", no_wrap=True)
        table.add_column()
        table.add_row("Python", data["python"])
        table.add_row("pibooth", data["pibooth"].get("Version", "non installé"))
        if data["pibooth"].get("Editable project location"):
            table.add_row("  emplacement", data["pibooth"]["Editable project location"])
        pibooth_repo = data.get("pibooth_repo") or {}
        if pibooth_repo:
            table.add_row(
                "  dépôt pibooth",
                f"{pibooth_repo.get('commit', '?')} — {pibooth_repo.get('last', '')}",
            )
            if pibooth_repo.get("dirty") not in (None, "0"):
                table.add_row(
                    "  modifications",
                    f"[yellow]{pibooth_repo['dirty']} fichier(s) local(aux)[/yellow]",
                )
        table.add_row(
            "pibooth-twoflash", data["twoflash"].get("Version", "non installé")
        )
        table.add_row("plugin OLED", data["oled"].get("Version", "non installé"))
        table.add_row("plugin modèle", data["template"].get("Version", "non installé"))
        repo = data.get("oled_repo") or {}
        if repo:
            table.add_row(
                "  dépôt OLED",
                f"{repo.get('commit', '?')} — {repo.get('last', '')}",
            )
            if repo.get("dirty") not in (None, "0"):
                table.add_row(
                    "  modifications", f"[yellow]{repo['dirty']} fichier(s)[/yellow]"
                )
        apt = data["apt"]
        table.add_row(
            "Paquets système",
            f"{apt['count']} mise(s) à jour disponible(s)"
            if apt["count"]
            else "à jour (ou index non actualisé)",
        )
        if apt.get("error"):
            table.add_row("[red]apt[/red]", str(apt["error"])[:200])
        self.query_one("#updates-summary", Static).update(table)

    def _write_log(self, title: str, result) -> None:
        log = self.query_one("#updates-log", RichLog)
        log.write(f"{title} — {'OK' if result.ok else 'ÉCHEC'}")
        text = result.text
        if text:
            log.write(text)
        self.log_action(f"{title} : {'OK' if result.ok else 'ÉCHEC'}")
        if not result.ok:
            self.notify(f"{title} : échec (voir le journal de l'onglet).", "error")

    def _run(
        self, title: str, function: Callable[[], Any], confirm: bool = False
    ) -> None:
        if confirm:
            self.confirm(f"{title} ?", lambda: self._start(title, function))
        else:
            self._start(title, function)

    def _start(self, title: str, function: Callable[[], Any]) -> None:
        self.start_action(
            f"{title}…",
            function,
            lambda result: self._finish(title, result),
            notify_start=True,
        )

    def _finish(self, title: str, result) -> None:
        self._write_log(title, result)
        self.refresh_data()

    # ------------------------------------------------------------------ apt
    @on(Button.Pressed, "#updates-refresh")
    def _refresh_clicked(self) -> None:
        self.refresh_data()

    @on(Button.Pressed, "#updates-apt-update")
    def _apt_update_clicked(self) -> None:
        self._run("apt update", apt_update)

    @on(Button.Pressed, "#updates-apt-upgrade")
    def _apt_upgrade_clicked(self) -> None:
        self._run("apt upgrade", apt_upgrade, confirm=True)

    @on(Button.Pressed, "#updates-pibooth")
    def _pibooth_clicked(self) -> None:
        self._run(
            "Mise à jour de pibooth",
            lambda: upgrade_pibooth(self.config),
            confirm=True,
        )

    @on(Button.Pressed, "#updates-twoflash")
    def _twoflash_clicked(self) -> None:
        self._run(
            "Mise à jour de pibooth-twoflash",
            lambda: upgrade_twoflash(self.config),
            confirm=True,
        )

    @on(Button.Pressed, "#updates-oled")
    def _oled_clicked(self) -> None:
        self._run(
            "Mise à jour du plugin OLED (git pull)",
            lambda: update_oled_repo(self.config),
            confirm=True,
        )

    @on(Button.Pressed, "#updates-template")
    def _template_clicked(self) -> None:
        self._run(
            "Mise à jour de pibooth-picture-template",
            lambda: upgrade_template(self.config),
            confirm=True,
        )

    @on(Button.Pressed, "#updates-reboot")
    def _reboot_clicked(self) -> None:
        self.confirm(
            "Redémarrer le Raspberry Pi ?\n\nLa connexion SSH sera interrompue.",
            lambda: self._start("Redémarrage du Pi", reboot_pi),
            label="Redémarrer",
        )
