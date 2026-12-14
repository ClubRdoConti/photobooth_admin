"""Chargement, détection et sauvegarde de la configuration."""

from __future__ import annotations

import configparser
import glob
import os
import re
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

try:
    import tomllib
except ModuleNotFoundError:  # Python < 3.11
    import tomli as tomllib  # type: ignore[no-redef]

import tomli_w

APP_NAME = "photobooth-admin"
DEFAULT_CONFIG = (
    Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    / APP_NAME
    / "config.toml"
)

SUDO_HELPER = "/usr/local/sbin/photobooth-admin-helper"


def expand_path(value: str | os.PathLike[str] | None) -> Path:
    """Développe ~ et les variables d'environnement, puis retourne un Path."""
    if value is None or str(value).strip() == "":
        return Path("")
    return Path(os.path.expandvars(os.path.expanduser(str(value).strip())))


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        return value[1:-1]
    return value


def first_path(value: str | None, base: Path | None = None) -> Path | None:
    """Extrait le premier chemin d'une valeur pibooth (tuple, liste ou scalaire)."""
    if not value:
        return None
    raw = value.strip()
    if raw.startswith("(") and raw.endswith(")"):
        raw = raw[1:-1]
    # Les chemins peuvent contenir des virgules : on privilégie les éléments quotés.
    candidates = re.findall(r"'([^']*)'|\"([^\"]*)\"|([^,]+)", raw)
    for single, double, plain in candidates:
        item = _unquote(single or double or plain)
        if item and item.lower() not in {"none", ""}:
            path = expand_path(item)
            if not path.is_absolute() and base is not None:
                path = base / path
            return path
    return None


def _read_pibooth_config(path: Path) -> configparser.RawConfigParser:
    parser = configparser.RawConfigParser(strict=False, interpolation=None)
    parser.optionxform = str  # type: ignore[assignment]
    try:
        parser.read(path, encoding="utf-8")
    except (OSError, configparser.Error):
        pass
    return parser


def parse_photo_sync_conf(path: Path) -> dict[str, str]:
    """Lit /etc/photo-sync.conf (format KEY="value")."""
    values: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return values
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = _unquote(value)
    return values


def split_remote(remote: str) -> tuple[str, str]:
    """Retourne (utilisateur, hôte) depuis user@host."""
    if "@" in remote:
        user, host = remote.rsplit("@", 1)
        return user, host
    return "", remote


@dataclass
class PathsConfig:
    photo_dir: str = ""
    frames_dir: str = ""
    templates_dir: str = ""
    archive_dir: str = ""
    pibooth_cfg: str = ""


@dataclass
class ServicesConfig:
    pibooth: str = ""
    photo_sync: str = "photo-sync"


@dataclass
class PrinterConfig:
    queue: str = ""


@dataclass
class GalleryConfig:
    conf: str = "/etc/photo-sync.conf"
    host: str = ""
    user: str = ""
    key: str = ""
    photos_dir: str = "/srv/galerie/photos"
    thumbs_dir: str = "/srv/galerie/thumbs"
    views_dir: str = "/srv/galerie/views"


@dataclass
class UpdatesConfig:
    python: str = "python3"
    pip_args: str = ""
    pibooth_package: str = "pibooth"
    pibooth_repo_dir: str = ""
    twoflash_git: str = "git+https://github.com/Nico31Fr/pibooth-twoflash.git"
    oled_repo_dir: str = ""
    oled_package: str = "pibooth-oled-display"
    template_package: str = "pibooth-picture-template"


@dataclass
class Config:
    paths: PathsConfig = field(default_factory=PathsConfig)
    services: ServicesConfig = field(default_factory=ServicesConfig)
    printer: PrinterConfig = field(default_factory=PrinterConfig)
    gallery: GalleryConfig = field(default_factory=GalleryConfig)
    updates: UpdatesConfig = field(default_factory=UpdatesConfig)
    config_path: Path = field(default_factory=lambda: DEFAULT_CONFIG)

    # ------------------------------------------------------------------ load
    @classmethod
    def from_dict(cls, data: dict[str, Any], config_path: Path) -> Config:
        cfg = cls(config_path=config_path)
        for section_name in ("paths", "services", "printer", "gallery", "updates"):
            section = getattr(cfg, section_name)
            raw = data.get(section_name, {})
            if not isinstance(raw, dict):
                continue
            for f in fields(section):
                if f.name in raw and raw[f.name] is not None:
                    setattr(section, f.name, str(raw[f.name]))
        return cfg

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for section_name in ("paths", "services", "printer", "gallery", "updates"):
            section = getattr(self, section_name)
            result[section_name] = {
                f.name: getattr(section, f.name) for f in fields(section)
            }
        return result

    def save(self) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        content = tomli_w.dumps(self.to_dict())
        temporary = self.config_path.with_name(self.config_path.name + ".tmp")
        temporary.write_text(content, encoding="utf-8")
        try:
            temporary.chmod(0o600)
        except OSError:
            pass
        temporary.replace(self.config_path)

    # -------------------------------------------------------------- helpers
    def photography_dir(self) -> Path:
        return expand_path(self.paths.photo_dir)

    def frames_path(self) -> Path:
        return expand_path(self.paths.frames_dir)

    def templates_path(self) -> Path:
        return expand_path(self.paths.templates_dir)

    def archive_path(self) -> Path:
        return expand_path(self.paths.archive_dir)

    def pibooth_cfg_path(self) -> Path:
        return expand_path(self.paths.pibooth_cfg)

    def gallery_key_path(self) -> Path:
        return expand_path(self.gallery.key)

    # ------------------------------------------------------------- detection
    def detect(self) -> None:
        """Remplit les champs vides à partir de l'environnement du Pi."""
        home = Path.home()

        # --- configuration pibooth -------------------------------------
        if not self.paths.pibooth_cfg:
            for candidate in (
                home / ".config/pibooth/pibooth.cfg",
                home / "pibooth.cfg",
                Path("/etc/pibooth/pibooth.cfg"),
            ):
                if candidate.is_file():
                    self.paths.pibooth_cfg = str(candidate)
                    break

        cfg_path = expand_path(self.paths.pibooth_cfg)
        parser = (
            _read_pibooth_config(cfg_path)
            if cfg_path.is_file()
            else configparser.RawConfigParser()
        )
        cfg_base = cfg_path.parent if cfg_path.is_file() else home

        if not self.paths.photo_dir:
            value = None
            if parser.has_option("GENERAL", "directory"):
                value = parser.get("GENERAL", "directory")
            path = first_path(value, cfg_base)
            if path is None or not path.exists():
                candidates = [
                    home / "Pictures/pibooth",
                    home / "Pictures/Photobooth",
                    home / "photos",
                ]
                candidates += [Path(p) for p in glob.glob("/media/*/Photos")]
                candidates += [Path(p) for p in glob.glob("/media/*/*/Photos")]
                path = next(
                    (p for p in candidates if p.is_dir()), home / "Pictures/pibooth"
                )
            self.paths.photo_dir = str(path)

        # --- cadres -----------------------------------------------------
        overlay_paths: list[Path] = []
        for section, option in (("PICTURE", "overlays"), ("PICTURE", "backgrounds")):
            if parser.has_option(section, option):
                raw = parser.get(section, option)
                matches = [
                    _unquote(match.group(1) or match.group(2))
                    for match in re.finditer(r"'([^']*)'|\"([^\"]*)\"", raw)
                ]
                if not matches:
                    single = first_path(raw, cfg_base)
                    if single is not None:
                        overlay_paths.append(single)
                    continue
                for item in matches:
                    if item:
                        p = expand_path(item)
                        if not p.is_absolute():
                            p = cfg_base / p
                        overlay_paths.append(p)

        if not self.paths.frames_dir:
            frame_dir: Path | None = None
            for p in overlay_paths:
                if p.parent.name.lower() == "cadres" or p.name.startswith("cadre_"):
                    frame_dir = p.parent
                    break
            if frame_dir is None:
                candidates = [
                    home / "Cadres",
                    home / "PIBOOTHUSB/Cadres",
                    home / "Photobooth/Cadres",
                    home / "pibooth/Cadres",
                ]
                candidates += [Path(p) for p in glob.glob("/media/*/Cadres")]
                candidates += [Path(p) for p in glob.glob("/media/*/*/Cadres")]
                frame_dir = next((p for p in candidates if p.is_dir()), None)
            if frame_dir is not None:
                self.paths.frames_dir = str(frame_dir)

        if not self.paths.templates_dir:
            template_candidates: list[Path] = []
            if self.paths.frames_dir:
                frames = expand_path(self.paths.frames_dir)
                template_candidates += [
                    frames.parent / "Templates",
                    frames / "Templates",
                ]
            template_candidates += [
                home / "Templates",
                home / "PIBOOTHUSB/Templates",
                home / "Photobooth/Templates",
            ]
            template_candidates += [Path(p) for p in glob.glob("/media/*/Templates")]
            template_candidates += [Path(p) for p in glob.glob("/media/*/*/Templates")]
            for candidate in template_candidates:
                if candidate.is_dir():
                    self.paths.templates_dir = str(candidate)
                    break

        if not self.paths.archive_dir:
            self.paths.archive_dir = str(home / "archives-photobooth")

        # --- services ---------------------------------------------------
        if not self.services.pibooth:
            self.services.pibooth = detect_pibooth_service()

        # --- imprimante -------------------------------------------------
        if not self.printer.queue:
            self.printer.queue = detect_printer_queue()
        if not self.printer.queue and parser.has_option("PRINTER", "printer_name"):
            name = _unquote(parser.get("PRINTER", "printer_name"))
            if name and name != "default":
                self.printer.queue = name

        # --- galerie ----------------------------------------------------
        sync_conf = expand_path(self.gallery.conf)
        sync_values = parse_photo_sync_conf(sync_conf)
        remote = sync_values.get("REMOTE", "")
        if remote:
            user, host = split_remote(remote)
            self.gallery.user = self.gallery.user or user
            self.gallery.host = self.gallery.host or host
        if not self.gallery.key:
            key = sync_values.get("KEY", "")
            if key and expand_path(key).exists():
                self.gallery.key = key
            elif (home / ".ssh/id_galerie").exists():
                self.gallery.key = str(home / ".ssh/id_galerie")

        # --- mises à jour ----------------------------------------------
        # pibooth est souvent lancé depuis un venv dédié : utilise son Python
        # pour que « pip install » mette à jour le bon environnement.
        if self.updates.python in ("", "python", "python3"):
            for candidate in (
                home / "pibooth/.venv/bin/python",
                home / "pibooth/venv/bin/python",
                home / "venv/bin/python",
                Path("/opt/pibooth/venv/bin/python"),
            ):
                if candidate.is_file():
                    self.updates.python = str(candidate)
                    break

        # Ancien nom (nom du dépôt au lieu du paquet PyPI) : corrige les
        # configurations déjà écrites par une version précédente.
        if self.updates.oled_package in ("", "pibooth-oled-display-dnp"):
            self.updates.oled_package = "pibooth-oled-display"

        if not self.updates.pibooth_repo_dir:
            for candidate in (home / "pibooth", Path("/opt/pibooth")):
                if (candidate / ".git").is_dir():
                    self.updates.pibooth_repo_dir = str(candidate)
                    break

        if not self.updates.oled_repo_dir:
            for candidate in (
                home / "pibooth-oled-display-DNP",
                home / "pibooth-oled-display-dnp",
                Path("/opt/pibooth-oled-display-DNP"),
            ):
                if candidate.is_dir():
                    self.updates.oled_repo_dir = str(candidate)
                    break

    def missing(self) -> list[str]:
        """Liste les chemins obligatoires absents."""
        required = {
            "Dossier photos": self.paths.photo_dir,
            "Dossier des cadres actifs": self.paths.frames_dir,
            "Dossier des modèles de cadres": self.paths.templates_dir,
        }
        return [
            f"{label} : {value or '(non défini)'}"
            for label, value in required.items()
            if not value or not expand_path(value).exists()
        ]


# ---------------------------------------------------------------- detectors
def detect_pibooth_service() -> str:
    """Cherche un service systemd pibooth (sans sudo)."""
    try:
        import subprocess

        result = subprocess.run(
            [
                "systemctl",
                "list-unit-files",
                "--type=service",
                "--no-legend",
                "--no-pager",
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
        for line in result.stdout.splitlines():
            name = line.split()[0] if line.split() else ""
            if "pibooth" in name.lower():
                return name
    except (OSError, subprocess.SubprocessError):
        pass
    return ""


def detect_printer_queue() -> str:
    """Détecte la file CUPS, en privilégiant l'imprimante DNP."""
    try:
        import subprocess

        result = subprocess.run(
            ["lpstat", "-v"], check=False, capture_output=True, text=True, timeout=5
        )
        queues = re.findall(r"device for (.+?):", result.stdout)
        if not queues:
            return ""
        for queue in queues:
            if "dnp" in queue.lower() or "ds620" in queue.lower():
                return queue
        return queues[0]
    except (OSError, subprocess.SubprocessError):
        return ""


def load_config(
    path: str | os.PathLike[str] | None = None, *, create: bool = True
) -> Config:
    """Charge la config ; la crée et la détecte si elle n'existe pas."""
    config_path = (
        expand_path(path)
        if path
        else Path(os.environ.get("PHOTOBOOTH_ADMIN_CONFIG", DEFAULT_CONFIG))
    )
    if config_path.is_file():
        try:
            data = tomllib.loads(config_path.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError):
            data = {}
        cfg = Config.from_dict(data, config_path)
        # Complète les champs ajoutés par une nouvelle version.
        cfg.detect()
        return cfg

    cfg = Config(config_path=config_path)
    cfg.detect()
    if create:
        try:
            cfg.save()
        except OSError:
            pass
    return cfg
