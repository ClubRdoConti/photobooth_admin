"""Point d'entrée : TUI, diagnostic ou détection."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .config import SUDO_HELPER, Config, load_config
from .system import (
    apt_upgradable,
    gallery_status,
    list_frames,
    photo_stats,
    pip_package_info,
    printer_status,
    service_status,
    system_info,
)


def _print_config(config: Config) -> None:
    print(f"Configuration : {config.config_path}")
    print()
    print("[Chemins]")
    for label, value in (
        ("Photos", config.paths.photo_dir),
        ("Cadres actifs", config.paths.frames_dir),
        ("Modèles", config.paths.templates_dir),
        ("Archives", config.paths.archive_dir),
        ("Config pibooth", config.paths.pibooth_cfg),
    ):
        print(f"  {label:16} {value or '(non défini)'}")
    print()
    print("[Services / matériel]")
    print(f"  Service pibooth  {config.services.pibooth or '(non détecté)'}")
    print(f"  Sync             {config.services.photo_sync}")
    print(f"  File CUPS        {config.printer.queue or '(non détectée)'}")
    if config.gallery.host:
        user = config.gallery.user
        target = f"{user}@{config.gallery.host}" if user else config.gallery.host
        print(f"  Galerie          {target}")
    else:
        print("  Galerie          (non configurée)")
    print(f"  Clé galerie      {config.gallery.key or '(non détectée)'}")
    print()
    print("[Mises à jour]")
    print(f"  Python pip       {config.updates.python} {config.updates.pip_args}")
    print(f"  Dépôt OLED       {config.updates.oled_repo_dir or '(non détecté)'}")
    print()


def _check(config: Config) -> int:
    _print_config(config)
    info = system_info(config)
    print("[Système]")
    print(f"  Hôte             {info['hostname']}")
    print(f"  Modèle           {info['model']}")
    print(f"  Système          {info['os']}")
    print(
        f"  Température      {info['cpu_temp']:.1f} °C"
        if info["cpu_temp"] is not None
        else "  Température      -"
    )
    print()

    stats = photo_stats(config.photography_dir())
    print("[Photos]")
    print(f"  Dossier          {stats.directory}")
    print(f"  Nombre           {stats.count}")
    print(f"  Taille           {stats.size} octets")
    if stats.error:
        print(f"  ERREUR           {stats.error}")
    print()

    frames = list_frames(config.templates_path(), config.frames_path())
    print("[Cadres]")
    print(f"  Modèles          {len(frames)}")
    for item in frames:
        print(
            f"    {'*' if item.active else ' '} {item.name:30} {item.file_1.name if item.file_1 else '-'}"
        )
    print()

    pibooth = service_status(config.services.pibooth)
    print("[Services]")
    print(
        f"  {pibooth['name'] or 'pibooth':17} {pibooth['active']} ({pibooth['enabled']})"
    )
    sync = service_status(config.services.photo_sync)
    print(f"  {sync['name']:17} {sync['active']} ({sync['enabled']})")
    print()

    printer = printer_status(config.printer.queue)
    print("[Imprimante]")
    print(f"  File             {printer.queue or '(non configurée)'}")
    print(f"  État             {printer.state}")
    print(f"  Travaux          {len(printer.jobs)}")
    if printer.error:
        print(f"  ERREUR           {printer.error}")
    print()

    print("[Galerie]")
    gallery = gallery_status(config.gallery)
    if gallery.error:
        print(f"  ERREUR           {gallery.error}")
    else:
        print(f"  Hôte             {gallery.host}")
        print(f"  Services         galerie={gallery.galerie} nginx={gallery.nginx}")
        print(f"  Photos           {gallery.photo_count} ({gallery.size})")
    print()

    print("[Versions]")
    for package in ("pibooth", "pibooth-twoflash", config.updates.oled_package):
        info = pip_package_info(config.updates.python, package)
        print(f"  {package:20} {info.get('Version', 'non installé')}")
    apt = apt_upgradable()
    print(f"  Mises à jour apt {apt['count']}")
    print()

    print(
        f"[Helper sudo] {SUDO_HELPER} {'installé' if Path(SUDO_HELPER).is_file() else 'ABSENT'}"
    )
    print()

    required = [config.photography_dir(), config.frames_path(), config.templates_path()]
    missing = [str(path) for path in required if not path.exists()]
    if missing:
        print("Chemins manquants : " + ", ".join(missing))
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="photobooth-admin",
        description="Interface terminal de maintenance du photobooth (pibooth + galerie).",
    )
    parser.add_argument("--config", help="Chemin du fichier de configuration TOML")
    parser.add_argument(
        "--check", action="store_true", help="Affiche un diagnostic et quitte"
    )
    parser.add_argument(
        "--detect",
        action="store_true",
        help="Détecte les chemins, écrit la config et quitte",
    )
    parser.add_argument(
        "--version", action="version", version=f"photobooth-admin {__version__}"
    )
    args = parser.parse_args(argv)

    try:
        config = load_config(args.config)
    except Exception as exc:  # noqa: BLE001
        print(f"Impossible de charger la configuration : {exc}", file=sys.stderr)
        return 2

    if args.detect:
        config.detect()
        config.save()
        _print_config(config)
        print(f"Configuration écrite dans {config.config_path}")
        return 0

    if args.check:
        return _check(config)

    from .app import run

    run(config)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
