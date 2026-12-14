"""Composants communs de l'interface Textual."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any, ClassVar

from textual import on
from textual.app import ComposeResult
from textual.containers import Container, Horizontal, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Static

from ..config import Config

logger = logging.getLogger(__name__)


class ConfirmScreen(ModalScreen[bool]):
    """Boîte de dialogue de confirmation simple (Oui / Annuler)."""

    BINDINGS: ClassVar[list[tuple[str, str, str]]] = [("escape", "cancel", "Annuler")]

    def __init__(self, message: str, confirm_label: str = "Confirmer") -> None:
        super().__init__()
        self.message = message
        self.confirm_label = confirm_label

    def compose(self) -> ComposeResult:
        with Container(id="confirm-dialog"):
            yield Static(self.message, id="confirm-message")
            with Horizontal(id="confirm-buttons"):
                yield Button("Annuler", id="confirm-cancel")
                yield Button(self.confirm_label, id="confirm-ok", variant="error")

    def on_mount(self) -> None:
        self.query_one("#confirm-ok", Button).focus()

    @on(Button.Pressed, "#confirm-cancel")
    def cancel(self) -> None:
        self.dismiss(False)

    @on(Button.Pressed, "#confirm-ok")
    def confirm(self) -> None:
        self.dismiss(True)

    def action_cancel(self) -> None:
        self.dismiss(False)


class BasePane(VerticalScroll):
    """Conteneur de base : workers, confirmations et notifications."""

    def __init__(self, config: Config, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.config = config
        self._busy = False

    def on_mount(self) -> None:
        # Le chargement est déclenché par l'activation de l'onglet (voir app.py),
        # pour éviter de lancer apt/pip/SSH sur tous les onglets au démarrage.
        pass

    def refresh_data(
        self, *args: Any, **kwargs: Any
    ) -> None:  # pragma: no cover - surchargé
        pass

    def notify(self, message: str, severity: str = "information") -> None:
        self.app.notify(message, severity=severity, timeout=6)

    def log_action(self, message: str) -> None:
        self.app.log_action(message)  # type: ignore[attr-defined]

    def confirm(
        self,
        message: str,
        callback: Callable[[], None],
        label: str = "Confirmer",
    ) -> None:
        self.app.push_screen(
            ConfirmScreen(message, label),
            lambda result: callback() if result else None,
        )

    def start_action(
        self,
        message: str,
        function: Callable[[], Any],
        on_success: Callable[[Any], None],
        on_error: Callable[[Exception], None] | None = None,
        *,
        notify_start: bool = True,
    ) -> None:
        """Lance une opération bloquante dans un thread, puis rend la main au TUI."""
        if self._busy:
            self.notify("Une opération est déjà en cours.", "warning")
            return
        self._busy = True
        if notify_start:
            self.notify(message)
        self.log_action(message)

        def worker() -> None:
            try:
                result = function()
            except Exception as exc:
                logger.exception("Action en échec : %s", message)
                self.app.call_from_thread(self._finish_error, exc, on_error)
            else:
                self.app.call_from_thread(self._finish_success, result, on_success)

        self.run_worker(worker, thread=True, exit_on_error=False)

    def _finish_success(self, result: Any, callback: Callable[[Any], None]) -> None:
        self._busy = False
        try:
            callback(result)
        except Exception:
            logger.exception("Erreur dans le callback de succès")
            self.notify(
                "Action terminée, mais l'affichage a échoué (voir le journal).", "error"
            )

    def _finish_error(
        self, exc: Exception, callback: Callable[[Exception], None] | None
    ) -> None:
        self._busy = False
        self.log_action(f"ERREUR : {exc}")
        if callback:
            callback(exc)
        else:
            self.notify(str(exc) or exc.__class__.__name__, "error")
