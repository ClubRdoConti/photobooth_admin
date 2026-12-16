"""Actions de maintenance : archivage, cadres, imprimante, galerie, mises à jour."""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import shlex
import shutil
import signal
import stat
import tarfile
import tempfile
import time
import zipfile
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from .config import Config, GalleryConfig, expand_path, parse_photo_sync_conf
from .system import (
    IMAGE_EXTENSIONS,
    Result,
    image_size,
    list_frames,
    run,
    run_helper,
)

Progress = Callable[[str], None] | None


def _now_slug() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def _call(progress: Progress, message: str) -> None:
    if progress:
        progress(message)


def _inside(base: Path, candidate: Path) -> bool:
    try:
        base_resolved = base.resolve()
        candidate_resolved = candidate.resolve()
        return (
            candidate_resolved == base_resolved
            or base_resolved in candidate_resolved.parents
        )
    except OSError:
        return False


def _free_space(path: Path) -> int:
    target = path
    while not target.exists() and target != target.parent:
        target = target.parent
    try:
        return shutil.disk_usage(target).free
    except OSError:
        return 0


def _unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    for index in range(1, 1000):
        candidate = path.with_name(f"{path.stem}-{index}{path.suffix}")
        if not candidate.exists():
            return candidate
    raise RuntimeError(f"Impossible de trouver un nom libre pour {path}")


def _require_absolute(path: Path, label: str) -> Path:
    """Refuse les chemins vides/relatifs : évite de nettoyer le dossier courant."""
    if not path.is_absolute() or str(path) == "/":
        raise ValueError(
            f"{label} non configuré : un chemin absolu est requis (Réglages)."
        )
    return path


def _raw_files(photo_dir: Path) -> list[Path]:
    raw_dir = photo_dir / "raw"
    if not raw_dir.is_dir():
        return []
    return sorted(
        (
            path
            for path in raw_dir.rglob("*")
            if path.is_file() and not path.is_symlink()
        ),
        key=lambda path: path.as_posix().lower(),
    )


def _photo_session_key(path: Path) -> str:
    stem = path.stem
    for suffix in ("_pibooth", "_final"):
        if stem.lower().endswith(suffix):
            return stem[: -len(suffix)]
    return stem


def _upload_archive(path: Path, url: str, token: str) -> str:
    """Envoie une archive vers le récepteur local via le tunnel SSH."""
    parsed = urlparse(url)
    if parsed.scheme != "http" or not parsed.hostname:
        raise ValueError("Adresse de téléchargement locale invalide.")
    connection = http.client.HTTPConnection(
        parsed.hostname, parsed.port or 80, timeout=600
    )
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    sha256 = digest.hexdigest()
    request_path = parsed.path or "/"
    if parsed.query:
        request_path += f"?{parsed.query}"
    try:
        connection.putrequest("POST", request_path)
        connection.putheader("Content-Type", "application/gzip")
        connection.putheader("Content-Length", str(path.stat().st_size))
        connection.putheader("X-Archive-Name", path.name)
        connection.putheader("X-Archive-SHA256", sha256)
        connection.putheader("X-Archive-Token", token)
        connection.endheaders()
        with path.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                connection.send(chunk)
        response = connection.getresponse()
        payload = response.read()
        if response.status != 201:
            detail = payload.decode("utf-8", "replace")
            raise RuntimeError(
                f"Le PC a refusé le téléchargement ({response.status}) : {detail}"
            )
        try:
            confirmation = json.loads(payload)
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise RuntimeError("Réponse de téléchargement illisible.") from exc
        if confirmation.get("sha256") != sha256 or not confirmation.get("path"):
            raise RuntimeError("La vérification SHA-256 du téléchargement a échoué.")
        return str(confirmation["path"])
    except OSError as exc:
        raise RuntimeError(
            "Impossible de télécharger l'archive sur le PC. "
            "Relance la TUI avec « ./connect.sh pi »."
        ) from exc
    finally:
        connection.close()


# ------------------------------------------------------------------- photos
def archive_and_clear(
    photo_dir: Path,
    archive_dir: Path,
    keep: int = 0,
    progress: Progress = None,
    *,
    download_url: str | None = None,
    download_token: str | None = None,
    require_download: bool = False,
) -> dict[str, object]:
    """Archive les photos (tar.gz) puis supprime les originaux.

    Les images à la racine et tous les fichiers de ``raw/`` sont inclus.
    ``keep`` conserve les N photos finales les plus récentes et leurs RAW.
    En mode téléchargement, les originaux ne sont supprimés qu'après réception
    et vérification de l'archive par le PC.
    """
    photo_dir = expand_path(photo_dir)
    archive_dir = expand_path(archive_dir)
    _require_absolute(photo_dir, "Dossier photos")
    _require_absolute(archive_dir, "Dossier d'archives")
    if not photo_dir.is_dir():
        raise FileNotFoundError(f"Dossier photos introuvable : {photo_dir}")
    if require_download and (not download_url or not download_token):
        raise RuntimeError(
            "Aucun PC de téléchargement connecté. Depuis le PC, lance "
            "« ./connect.sh pi » avant de nettoyer les photos."
        )

    photos: list[Path] = []
    with os.scandir(photo_dir) as entries:
        for entry in entries:
            if (
                entry.is_file(follow_symlinks=False)
                and Path(entry.name).suffix.lower() in IMAGE_EXTENSIONS
            ):
                photos.append(Path(entry.path))
    photos.sort(key=lambda path: path.stat().st_mtime, reverse=True)
    raw_files = _raw_files(photo_dir)
    keep = max(keep, 0)
    kept_photos = photos[:keep]
    to_delete_photos = photos[keep:]
    kept_sessions = {_photo_session_key(path) for path in kept_photos}
    to_delete_raw: list[Path] = []
    for raw_path in raw_files:
        relative = raw_path.relative_to(photo_dir / "raw")
        # Le dossier RAW porte le timestamp de la photo finale associée.
        if len(relative.parts) > 1 and relative.parts[0] in kept_sessions:
            continue
        to_delete_raw.append(raw_path)
    to_delete = [*to_delete_photos, *to_delete_raw]
    if not to_delete:
        return {
            "archive": None,
            "archived": 0,
            "raw_archived": 0,
            "kept": len(kept_photos),
            "bytes": 0,
            "errors": [],
        }

    total_size = sum(p.stat().st_size for p in to_delete)
    temporary_dir: Path | None = None
    if download_url:
        temporary_dir = Path(tempfile.mkdtemp(prefix="photobooth-admin-"))
        output_dir = temporary_dir
    else:
        archive_dir.mkdir(parents=True, exist_ok=True)
        output_dir = archive_dir
    if _free_space(output_dir) < total_size * 1.15 + 50 * 1024 * 1024:
        if temporary_dir:
            shutil.rmtree(temporary_dir, ignore_errors=True)
        raise RuntimeError(
            "Espace disque insuffisant pour créer l'archive "
            f"({total_size / 1024 / 1024:.0f} Mo à archiver)."
        )

    archive_path = _unique_path(output_dir / f"photos-{_now_slug()}.tar.gz")
    downloaded_to: str | None = None
    try:
        _call(progress, f"Création de l'archive {archive_path.name}…")
        with tarfile.open(archive_path, "w:gz") as archive:
            for index, path in enumerate(to_delete, start=1):
                archive.add(path, arcname=path.relative_to(photo_dir).as_posix())
                if index % 20 == 0:
                    _call(progress, f"Archivage : {index}/{len(to_delete)}")

        _call(progress, "Vérification de l'archive…")
        try:
            with tarfile.open(archive_path, "r:gz") as archive:
                names = sorted(member.name for member in archive.getmembers())
        except (tarfile.TarError, OSError) as exc:
            raise RuntimeError(
                f"Archive illisible, suppression annulée : {exc}"
            ) from exc
        expected_names = sorted(
            path.relative_to(photo_dir).as_posix() for path in to_delete
        )
        if names != expected_names:
            raise RuntimeError(
                f"Archive incomplète ({len(names)}/{len(to_delete)} fichiers), "
                "suppression annulée."
            )

        if download_url:
            _call(progress, "Téléchargement de l'archive sur le PC…")
            downloaded_to = _upload_archive(
                archive_path, download_url, download_token or ""
            )

        errors: list[str] = []
        _call(progress, "Suppression des photos et des RAW…")
        for index, path in enumerate(to_delete, start=1):
            try:
                path.unlink()
            except OSError as exc:
                errors.append(f"{path.relative_to(photo_dir)} : {exc}")
            if index % 50 == 0:
                _call(progress, f"Suppression : {index}/{len(to_delete)}")

        raw_dir = photo_dir / "raw"
        if raw_dir.is_dir():
            for directory in sorted(
                (path for path in raw_dir.rglob("*") if path.is_dir()),
                key=lambda path: len(path.parts),
                reverse=True,
            ):
                try:
                    directory.rmdir()
                except OSError:
                    pass

        return {
            "archive": downloaded_to or archive_path,
            "downloaded": downloaded_to,
            "archived": len(to_delete_photos),
            "raw_archived": len(to_delete_raw),
            "kept": len(kept_photos),
            "bytes": total_size,
            "errors": errors,
        }
    finally:
        if temporary_dir:
            shutil.rmtree(temporary_dir, ignore_errors=True)


def clear_photos(photo_dir: Path, progress: Progress = None) -> dict[str, object]:
    """Supprime les photos finales et tous les fichiers RAW sans créer d'archive."""
    photo_dir = expand_path(photo_dir)
    _require_absolute(photo_dir, "Dossier photos")
    if not photo_dir.is_dir():
        raise FileNotFoundError(f"Dossier photos introuvable : {photo_dir}")

    photos: list[Path] = []
    with os.scandir(photo_dir) as entries:
        for entry in entries:
            if (
                entry.is_file(follow_symlinks=False)
                and Path(entry.name).suffix.lower() in IMAGE_EXTENSIONS
            ):
                photos.append(Path(entry.path))
    raw_files = _raw_files(photo_dir)
    to_delete = [*photos, *raw_files]
    errors: list[str] = []
    for index, path in enumerate(to_delete, start=1):
        try:
            path.unlink()
        except OSError as exc:
            errors.append(f"{path.relative_to(photo_dir)} : {exc}")
        if index % 50 == 0:
            _call(progress, f"Suppression : {index}/{len(to_delete)}")

    raw_dir = photo_dir / "raw"
    if raw_dir.is_dir():
        for directory in sorted(
            (path for path in raw_dir.rglob("*") if path.is_dir()),
            key=lambda path: len(path.parts),
            reverse=True,
        ):
            try:
                directory.rmdir()
            except OSError:
                pass

    return {"deleted": len(to_delete) - len(errors), "errors": errors}


# ------------------------------------------------------------------- cadres
def _find_frame_set(templates_dir: Path, name: str):
    if name in {"", ".", ".."} or "/" in name or "\\" in name:
        raise ValueError("Nom de cadre invalide")
    for item in list_frames(templates_dir, Path()):
        if item.name == name:
            return item
    raise FileNotFoundError(f"Jeu de cadres introuvable : {name}")


def activate_frame_set(
    templates_dir: Path, frames_dir: Path, name: str, archive_dir: Path
) -> dict[str, object]:
    """Copie un jeu de cadres vers les fichiers actifs attendus par pibooth."""
    templates_dir = expand_path(templates_dir)
    frames_dir = expand_path(frames_dir)
    _require_absolute(templates_dir, "Dossier des modèles")
    _require_absolute(frames_dir, "Dossier des cadres actifs")
    _require_absolute(expand_path(archive_dir), "Dossier d'archives")
    item = _find_frame_set(templates_dir, name)
    if not item.file_1 or not item.file_4:
        raise ValueError(f"Jeu incomplet : {name} (fichiers _1.png et _4.png requis)")

    frames_dir.mkdir(parents=True, exist_ok=True)

    # Sauvegarde du cadre actif avant remplacement.
    backup: Path | None = None
    active_files = [
        frames_dir / "cadre_1.png",
        frames_dir / "cadre_4.png",
        frames_dir / "template.xml",
    ]
    if any(path.is_file() for path in active_files):
        backup = expand_path(archive_dir) / "cadres" / f"actif-{_now_slug()}"
        backup.mkdir(parents=True, exist_ok=True)
        for path in active_files:
            if path.is_file():
                shutil.copy2(path, backup / path.name)

    shutil.copy2(item.file_1, frames_dir / "cadre_1.png")
    shutil.copy2(item.file_4, frames_dir / "cadre_4.png")

    xml_source = item.xml
    if xml_source is None:
        for candidate in (
            templates_dir / "template_1.xml",
            templates_dir / "template.xml",
        ):
            if candidate.is_file():
                xml_source = candidate
                break
    if xml_source is not None:
        shutil.copy2(xml_source, frames_dir / "template.xml")

    return {
        "name": name,
        "frames_dir": frames_dir,
        "backup": backup,
        "xml": xml_source,
    }


def delete_frame_set(
    templates_dir: Path, name: str, archive_dir: Path
) -> dict[str, object]:
    """Archive puis supprime un jeu de cadres du dossier des modèles."""
    templates_dir = expand_path(templates_dir)
    _require_absolute(templates_dir, "Dossier des modèles")
    item = _find_frame_set(templates_dir, name)
    if not _inside(templates_dir, item.path):
        raise ValueError("Chemin de cadre hors du dossier des modèles")

    archive_dir = expand_path(archive_dir) / "cadres"
    archive_dir.mkdir(parents=True, exist_ok=True)
    archive_path = _unique_path(archive_dir / f"{name}-{_now_slug()}.tar.gz")

    if item.path.is_dir() and item.path != templates_dir:
        with tarfile.open(archive_path, "w:gz") as archive:
            archive.add(item.path, arcname=item.path.name)
        shutil.rmtree(item.path)
    else:
        paths = [
            p
            for p in (item.file_1, item.file_4, item.xml, item.json)
            if p and p.is_file()
        ]
        if not paths:
            raise FileNotFoundError(f"Aucun fichier à supprimer pour {name}")
        with tarfile.open(archive_path, "w:gz") as archive:
            for path in paths:
                if _inside(templates_dir, path):
                    archive.add(path, arcname=path.name)
        for path in paths:
            if _inside(templates_dir, path):
                path.unlink()

    return {"name": name, "archive": archive_path}


def import_frame_set(zip_path: Path, templates_dir: Path) -> dict[str, object]:
    """Importe un jeu ZIP valide dans Templates/<nom>/ sans écrasement."""
    zip_path = expand_path(zip_path)
    templates_dir = expand_path(templates_dir)
    _require_absolute(zip_path, "Archive ZIP")
    _require_absolute(templates_dir, "Dossier des modèles")
    if not zip_path.is_file() or zip_path.suffix.lower() != ".zip":
        raise ValueError(f"Fichier ZIP introuvable ou invalide : {zip_path}")

    max_files = 2000
    max_uncompressed = 2 * 1024**3
    with tempfile.TemporaryDirectory(prefix="photobooth-frame-import-") as temp:
        staging = Path(temp)
        try:
            with zipfile.ZipFile(zip_path) as archive:
                members = archive.infolist()
                if len(members) > max_files:
                    raise ValueError("L'archive contient trop de fichiers.")
                if sum(member.file_size for member in members) > max_uncompressed:
                    raise ValueError("L'archive dépasse la taille maximale de 2 Go.")

                for member in members:
                    parts = member.filename.replace("\\", "/").split("/")
                    mode = member.external_attr >> 16
                    if (
                        member.filename.startswith(("/", "\\"))
                        or any(part in {"", ".", ".."} for part in parts[:-1])
                        or (parts and parts[0].endswith(":"))
                        or stat.S_ISLNK(mode)
                    ):
                        raise ValueError(
                            f"Chemin non autorisé dans le ZIP : {member.filename}"
                        )
                archive.extractall(staging)
        except zipfile.BadZipFile as exc:
            raise ValueError("Le fichier sélectionné n'est pas un ZIP valide.") from exc

        candidates: dict[tuple[Path, str], tuple[Path, Path]] = {}
        for file_1 in staging.rglob("*_1.png"):
            if not file_1.is_file() or file_1.is_symlink():
                continue
            name = file_1.name[:-6]
            file_4 = file_1.with_name(f"{name}_4.png")
            if file_4.is_file() and not file_4.is_symlink():
                candidates[(file_1.parent, name)] = (file_1, file_4)
        if len(candidates) != 1:
            raise ValueError(
                "Le ZIP doit contenir exactement une paire <nom>_1.png / <nom>_4.png."
            )

        (source_dir, name), (file_1, file_4) = next(iter(candidates.items()))
        if name.startswith(".") or name in {"", ".", ".."}:
            raise ValueError("Le nom du modèle contenu dans le ZIP est invalide.")
        if image_size(file_1) is None or image_size(file_4) is None:
            raise ValueError("Les deux cadres doivent être des images PNG valides.")
        xml_files = sorted(
            (
                path
                for path in source_dir.iterdir()
                if path.is_file()
                and path.suffix.lower() == ".xml"
                and not path.is_symlink()
            ),
            key=lambda path: path.name.lower(),
        )
        if not xml_files:
            raise ValueError(
                f"Le ZIP doit obligatoirement contenir un fichier XML pour le cadre « {name} »."
            )
        xml_source = next(
            (path for path in xml_files if path.name.lower() == f"{name}.xml".lower()),
            xml_files[0],
        )

        templates_dir.mkdir(parents=True, exist_ok=True)
        destination = templates_dir / name
        if destination.exists():
            raise FileExistsError(f"Le modèle « {name} » existe déjà.")
        destination.mkdir()
        try:
            shutil.copy2(file_1, destination / file_1.name)
            shutil.copy2(file_4, destination / file_4.name)
            companions = sorted(
                (
                    path
                    for path in source_dir.iterdir()
                    if path.is_file()
                    and path not in {file_1, file_4, xml_source}
                    and path.suffix.lower() == ".json"
                    and not path.is_symlink()
                ),
                key=lambda path: path.name.lower(),
            )
            for companion in (xml_source, *companions):
                shutil.copy2(companion, destination / companion.name)
        except Exception:
            shutil.rmtree(destination, ignore_errors=True)
            raise

    frames = list_frames(templates_dir, Path())
    item = next((frame for frame in frames if frame.name == name), None)
    if item is None:
        shutil.rmtree(destination, ignore_errors=True)
        raise RuntimeError("Le modèle importé n'a pas pu être vérifié.")
    return {"name": name, "path": destination, "frame": item}


# --------------------------------------------------------------- imprimante
QUEUE_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


def clear_print_queue(queue: str) -> Result:
    if not QUEUE_RE.match(queue or ""):
        return Result(["cancel"], 2, "", "Nom de file invalide")
    result = run(["cancel", "-a", queue], timeout=20)
    if result.ok:
        return result
    # Certaines configurations CUPS exigent un compte admin.
    return run_helper("cups-cancel-all", queue, timeout=30)


def set_printer_enabled(queue: str, enabled: bool) -> Result:
    if not QUEUE_RE.match(queue or ""):
        return Result(["cupsenable"], 2, "", "Nom de file invalide")
    return run_helper("cups-enable" if enabled else "cups-disable", queue, timeout=20)


# ------------------------------------------------------------------- galerie
def _remote_dir(value: str) -> str:
    path = expand_path(value)
    if not path.is_absolute() or str(path) == "/":
        raise ValueError(f"Répertoire distant invalide : {value}")
    return shlex.quote(str(path))


def clear_gallery(gallery: GalleryConfig) -> Result:
    from .system import gallery_ssh

    dirs = [
        _remote_dir(gallery.photos_dir),
        _remote_dir(gallery.thumbs_dir),
        _remote_dir(gallery.views_dir),
    ]
    command = " && ".join(
        f"find {directory} -maxdepth 1 -type f -delete" for directory in dirs
    )
    return gallery_ssh(gallery, command, timeout=30)


def sync_gallery(config: Config, progress: Progress = None) -> Result:
    """Relance la synchronisation rsync une fois, sans passer par le service."""
    values = parse_photo_sync_conf(expand_path(config.gallery.conf))
    remote = values.get("REMOTE", "")
    source = expand_path(values.get("PHOTO_DIR", config.paths.photo_dir))
    destination = values.get("REMOTE_DIR", "")
    key = values.get("KEY", "")
    if not remote or not destination:
        return Result(
            ["rsync"],
            2,
            "",
            "Configuration de synchronisation introuvable (/etc/photo-sync.conf)",
        )
    if not source.is_absolute():
        return Result(
            ["rsync"], 2, "", "Chemin source non configuré (chemin absolu requis)"
        )
    if not source.is_dir():
        return Result(["rsync"], 2, "", f"Dossier source introuvable : {source}")

    ssh_cmd = "ssh -o BatchMode=yes -o ConnectTimeout=5"
    if key:
        ssh_cmd += f" -i {shlex.quote(key)}"
    command = [
        "rsync",
        "-td",
        "--include=*.[jJ][pP][gG]",
        "--include=*.[jJ][pP][eE][gG]",
        "--include=*.[pP][nN][gG]",
        "--exclude=*",
        "-e",
        ssh_cmd,
        f"{source}/",
        f"{remote}:{destination}",
    ]
    _call(progress, "Synchronisation rsync en cours…")
    return run(command, timeout=120)


# ---------------------------------------------------------------- mises à jour
def restart_service(name: str) -> Result:
    return run_helper("restart-service", name, timeout=60)


def stop_pibooth(config: Config) -> Result:
    """Arrête pibooth, soit via son service systemd, soit par SIGTERM utilisateur."""
    if config.services.pibooth:
        return run_helper("stop-service", config.services.pibooth, timeout=60)

    pids: list[int] = []
    proc_root = Path("/proc")
    try:
        entries = list(proc_root.iterdir())
    except OSError as exc:
        return Result(["stop-pibooth"], 1, "", str(exc))

    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            argv = [
                value.decode("utf-8", "replace")
                for value in (entry / "cmdline").read_bytes().split(b"\0")
                if value
            ]
        except OSError:
            continue
        executable_names = {Path(value).name for value in argv}
        if "pibooth" in executable_names or (
            "-m" in argv
            and argv[argv.index("-m") + 1 : argv.index("-m") + 2] == ["pibooth"]
        ):
            pids.append(int(entry.name))

    if not pids:
        return Result(["stop-pibooth"], 1, "", "Aucun processus pibooth en cours.")

    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        except OSError as exc:
            return Result(["kill", "-TERM", *map(str, pids)], 1, "", str(exc))

    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        remaining = [pid for pid in pids if (proc_root / str(pid)).exists()]
        if not remaining:
            return Result(
                ["kill", "-TERM", *map(str, pids)],
                0,
                "pibooth arrêté proprement.",
            )
        time.sleep(0.2)
    return Result(
        ["kill", "-TERM", *map(str, pids)],
        1,
        "",
        "pibooth ne s'est pas arrêté après SIGTERM ; aucun arrêt forcé n'a été effectué.",
    )


def reboot_pi() -> Result:
    return run_helper("reboot", timeout=15)


def shutdown_pi() -> Result:
    return run_helper("poweroff", timeout=15)


def apt_update() -> Result:
    return run_helper("apt-update", timeout=300)


def apt_upgrade() -> Result:
    return run_helper("apt-upgrade", timeout=1800)


def _pip_command(config: Config, *args: str) -> list[str]:
    command = [config.updates.python, "-m", "pip", "install", *args]
    if config.updates.pip_args.strip():
        command += shlex.split(config.updates.pip_args)
    return command


def upgrade_pibooth(config: Config) -> Result:
    """Met à jour pibooth sans écraser une installation éditable locale.

    Si pibooth vient d'un dépôt git (cas des Pi avec correctifs maison), on
    fait ``git pull --ff-only`` puis on réinstalle en éditable : un simple
    ``pip install --upgrade pibooth`` remplacerait le code local par la version
    PyPI et perdrait les correctifs.
    """
    repo = expand_path(config.updates.pibooth_repo_dir)
    if repo.is_dir() and (repo / ".git").exists():
        pull = run(["git", "-C", str(repo), "pull", "--ff-only"], timeout=300)
        if not pull.ok:
            return pull
        install = run(_pip_command(config, "-e", str(repo)), timeout=900)
        return Result(
            install.cmd,
            install.returncode,
            "\n".join(part for part in (pull.text, install.text) if part),
        )
    return run(
        _pip_command(config, "--upgrade", config.updates.pibooth_package), timeout=900
    )


def upgrade_template(config: Config) -> Result:
    return run(
        _pip_command(config, "--upgrade", config.updates.template_package),
        timeout=900,
    )


def upgrade_twoflash(config: Config) -> Result:
    return run(
        _pip_command(
            config,
            "--upgrade",
            "--force-reinstall",
            "--no-deps",
            config.updates.twoflash_git,
        ),
        timeout=900,
    )


def update_oled_repo(config: Config) -> Result:
    repo = expand_path(config.updates.oled_repo_dir)
    if not repo.is_dir():
        return Result(
            ["git"], 2, "", "Dossier du plugin OLED non configuré ou introuvable"
        )
    return run(["git", "-C", str(repo), "pull", "--ff-only"], timeout=180)
