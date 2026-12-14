"""Réglages des chemins, services et intégrations."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from rich.table import Table
from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.widgets import Button, Input, Label, Static

from ..config import SUDO_HELPER, expand_path
from .common import BasePane

FIELDS = [
    ("paths", "photo_dir", "Dossier photos"),
    ("paths", "frames_dir", "Cadres actifs (Cadres/)"),
    ("paths", "templates_dir", "Modèles de cadres (Templates/)"),
    ("paths", "archive_dir", "Archives"),
    ("paths", "pibooth_cfg", "Configuration pibooth"),
    ("services", "pibooth", "Service systemd pibooth"),
    ("services", "photo_sync", "Service de synchronisation"),
    ("printer", "queue", "File CUPS"),
    ("gallery", "host", "Galerie : hôte"),
    ("gallery", "user", "Galerie : utilisateur SSH"),
    ("gallery", "key", "Galerie : clé SSH"),
    ("updates", "python", "Python pour pip"),
    ("updates", "pip_args", "Arguments pip"),
    ("updates", "oled_repo_dir", "Dépôt plugin OLED"),
]


class SettingsPane(BasePane):
    def compose(self) -> ComposeResult:
        yield Static(id="settings-status", classes="card")
        yield Static("Chemins et intégrations", classes="section-title")
        for section, name, label in FIELDS:
            with Horizontal(classes="form-row"):
                yield Label(label, classes="form-label")
                yield Input(
                    value=str(getattr(getattr(self.config, section), name)),
                    id=f"cfg-{section}-{name}",
                )
        with Horizontal(classes="actions"):
            yield Button("Enregistrer", id="settings-save", variant="primary")
            yield Button("Compléter l'auto-détection", id="settings-detect")
            yield Button("Vérifier", id="settings-check")
        yield Static(id="settings-check-result", classes="card")
        yield Static(
            "Le fichier de configuration est écrit en 0600. Les modifications sont prises "
            "en compte au prochain rafraîchissement des onglets ; un redémarrage du TUI n'est pas nécessaire.",
            classes="hint",
        )

    def refresh_data(self, *args: Any, **kwargs: Any) -> None:
        status = Table.grid(padding=(0, 2))
        status.add_column(style="bold cyan", no_wrap=True)
        status.add_column()
        status.add_row("Configuration", str(self.config.config_path))
        status.add_row(
            "Helper sudo",
            f"{SUDO_HELPER} {'(installé)' if Path(SUDO_HELPER).is_file() else '(absent — lance install.sh)'}",
        )
        status.add_row("Utilisateur", Path.home().name)
        self.query_one("#settings-status", Static).update(status)

    @on(Button.Pressed, "#settings-save")
    def _save(self) -> None:
        self._apply_inputs()
        try:
            self.config.save()
        except OSError as exc:
            self.notify(f"Écriture impossible : {exc}", "error")
            return
        self.notify(f"Configuration enregistrée dans {self.config.config_path}.")
        self.log_action("Configuration enregistrée")
        self.refresh_data()

    def _apply_inputs(self) -> None:
        for section, name, _label in FIELDS:
            widget = self.query_one(f"#cfg-{section}-{name}", Input)
            setattr(getattr(self.config, section), name, widget.value.strip())

    @on(Button.Pressed, "#settings-detect")
    def _detect(self) -> None:
        self.config.detect()
        self._fill_inputs()
        self.config.save()
        self.notify(
            "Auto-détection appliquée aux champs vides, puis configuration enregistrée."
        )
        self.refresh_data()

    def _fill_inputs(self) -> None:
        for section, name, _label in FIELDS:
            widget = self.query_one(f"#cfg-{section}-{name}", Input)
            widget.value = str(getattr(getattr(self.config, section), name))

    @on(Button.Pressed, "#settings-check")
    def _check(self) -> None:
        self._apply_inputs()
        table = Table.grid(padding=(0, 2))
        table.add_column(style="bold cyan", no_wrap=True)
        table.add_column()
        checks = [
            ("Dossier photos", self.config.paths.photo_dir),
            ("Cadres actifs", self.config.paths.frames_dir),
            ("Modèles", self.config.paths.templates_dir),
            ("Archives", self.config.paths.archive_dir),
            ("Config pibooth", self.config.paths.pibooth_cfg),
            ("Clé galerie", self.config.gallery.key),
            ("Dépôt OLED", self.config.updates.oled_repo_dir),
        ]
        for label, value in checks:
            if not value:
                table.add_row(label, "[yellow]non défini[/yellow]")
                continue
            path = expand_path(value)
            mark = "[green]ok[/green]" if path.exists() else "[red]absent[/red]"
            table.add_row(label, f"{mark}  {path}")
        self.query_one("#settings-check-result", Static).update(table)
