"""Accès système en lecture seule : commandes, matériel, imprimante, galerie, cadres."""

from __future__ import annotations

import hashlib
import os
import re
import shlex
import shutil
import struct
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .config import (
    SUDO_HELPER,
    Config,
    GalleryConfig,
    expand_path,
    parse_photo_sync_conf,
    split_remote,
)

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png"}


@dataclass
class Result:
    cmd: Sequence[str]
    returncode: int
    stdout: str = ""
    stderr: str = ""

    @property
    def ok(self) -> bool:
        return self.returncode == 0

    @property
    def text(self) -> str:
        return (
            self.stdout + ("\n" if self.stdout and self.stderr else "") + self.stderr
        ).strip()

    def __str__(self) -> str:  # pragma: no cover - confort d'affichage
        return self.text


def run(
    cmd: Sequence[str], timeout: float = 20, input_text: str | None = None
) -> Result:
    """Exécute une commande sans shell et capture sa sortie."""
    env = os.environ.copy()
    env["LC_ALL"] = "C"
    env["LANG"] = "C"
    try:
        proc = subprocess.run(
            list(cmd),
            check=False,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            input=input_text,
            env=env,
        )
        return Result(list(cmd), proc.returncode, proc.stdout or "", proc.stderr or "")
    except FileNotFoundError:
        return Result(list(cmd), 127, "", f"Commande introuvable : {cmd[0]}")
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout or ""
        if isinstance(out, bytes):
            out = out.decode("utf-8", "replace")
        return Result(list(cmd), 124, str(out), f"Timeout après {timeout:.0f}s")
    except OSError as exc:
        return Result(list(cmd), 126, "", str(exc))


def helper_available() -> bool:
    return Path(SUDO_HELPER).is_file()


def run_helper(action: str, *args: str, timeout: float = 120) -> Result:
    """Exécute une action privilégiée via le helper sudo whitelisté."""
    if not helper_available():
        return Result(
            ["sudo", SUDO_HELPER, action],
            127,
            "",
            f"Helper absent : {SUDO_HELPER}\nLance « sudo ./install.sh » depuis le projet pour l'installer.",
        )
    cmd = ["sudo", "-n", SUDO_HELPER, action, *args]
    result = run(cmd, timeout=timeout)
    if result.returncode != 0 and "password is required" in result.stderr.lower():
        return Result(
            cmd,
            1,
            result.stdout,
            "sudo demande un mot de passe : la règle sudoers n'est pas installée "
            "ou l'utilisateur courant n'est pas celui prévu.",
        )
    return result


# --------------------------------------------------------------------------- IO
def read_text(path: str | os.PathLike[str], default: str = "") -> str:
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return default


def human_size(size: float | None) -> str:
    if size is None:
        return "-"
    size = float(size)
    units = ["o", "Ko", "Mo", "Go", "To"]
    index = 0
    while size >= 1024 and index < len(units) - 1:
        size /= 1024
        index += 1
    if index == 0:
        return f"{int(size)} {units[index]}"
    return f"{size:.1f} {units[index]}"


def human_duration(seconds: float | None) -> str:
    if seconds is None:
        return "-"
    seconds = int(seconds)
    days, seconds = divmod(seconds, 86400)
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    parts = []
    if days:
        parts.append(f"{days}j")
    if hours:
        parts.append(f"{hours}h")
    if minutes:
        parts.append(f"{minutes}min")
    if not parts:
        parts.append(f"{seconds}s")
    return " ".join(parts)


def human_date(timestamp: float | None) -> str:
    if not timestamp:
        return "-"
    return datetime.fromtimestamp(timestamp).strftime("%d/%m/%Y %H:%M")


# ------------------------------------------------------------------- système
def _os_pretty_name() -> str:
    for line in read_text("/etc/os-release").splitlines():
        if line.startswith("PRETTY_NAME="):
            return line.split("=", 1)[1].strip().strip('"')
    return "Inconnu"


def _cpu_temp() -> float | None:
    for zone in sorted(Path("/sys/class/thermal").glob("thermal_zone*")):
        raw = read_text(zone / "temp").strip()
        if raw:
            try:
                value = float(raw) / 1000.0
            except ValueError:
                continue
            if -20 < value < 150:
                return value
    return None


def _memory() -> tuple[int, int]:
    values: dict[str, int] = {}
    for line in read_text("/proc/meminfo").splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            match = re.match(r"\s*(\d+)", value)
            if match:
                values[key] = int(match.group(1)) * 1024
    return values.get("MemTotal", 0), values.get("MemAvailable", 0)


def _throttled() -> str:
    result = run(["vcgencmd", "get_throttled"], timeout=3)
    if not result.ok:
        return ""
    match = re.search(r"0x([0-9a-fA-F]+)", result.stdout)
    if not match:
        return ""
    value = int(match.group(1), 16)
    if value == 0:
        return "aucun"
    labels = []
    if value & 0x1:
        labels.append("sous-tension")
    if value & 0x2:
        labels.append("fréquence bridée")
    if value & 0x4:
        labels.append("sous-tension (actuel)")
    if value & 0x8:
        labels.append("bridage (actuel)")
    if value & 0x10000:
        labels.append("sous-tension depuis le démarrage")
    if value & 0x20000:
        labels.append("bridage depuis le démarrage")
    return ", ".join(labels) or f"0x{value:x}"


def system_info(config: Config) -> dict[str, object]:
    uptime_raw = read_text("/proc/uptime").split()
    try:
        uptime = float(uptime_raw[0]) if uptime_raw else None
    except ValueError:
        uptime = None
    try:
        load = os.getloadavg()
    except OSError:
        load = (0.0, 0.0, 0.0)
    mem_total, mem_available = _memory()
    try:
        disk_root = shutil.disk_usage("/")
    except OSError:
        disk_root = None
    photo_dir = config.photography_dir()
    try:
        disk_photos = shutil.disk_usage(photo_dir) if photo_dir.exists() else None
    except OSError:
        disk_photos = None

    model = (
        read_text("/proc/device-tree/model").replace("\x00", "").strip() or "Inconnu"
    )
    kernel = read_text("/proc/sys/kernel/osrelease").strip() or os.uname().release
    return {
        "hostname": os.uname().nodename,
        "model": model,
        "os": _os_pretty_name(),
        "kernel": kernel,
        "uptime": uptime,
        "load": load,
        "cpu_temp": _cpu_temp(),
        "mem_total": mem_total,
        "mem_used": mem_total - mem_available if mem_total else 0,
        "disk_root": disk_root,
        "disk_photos": disk_photos,
        "photo_dir": photo_dir,
        "throttled": _throttled(),
    }


# -------------------------------------------------------------------- photos
@dataclass
class PhotoStats:
    directory: Path
    count: int = 0
    size: int = 0
    raw_count: int = 0
    raw_size: int = 0
    other_count: int = 0
    oldest: float | None = None
    newest: float | None = None
    error: str = ""


def photo_stats(directory: Path) -> PhotoStats:
    stats = PhotoStats(directory=directory)
    if not directory.is_dir():
        stats.error = f"Dossier introuvable : {directory}"
        return stats
    try:
        with os.scandir(directory) as entries:
            for entry in entries:
                if not entry.is_file(follow_symlinks=False):
                    continue
                ext = Path(entry.name).suffix.lower()
                if ext not in IMAGE_EXTENSIONS:
                    stats.other_count += 1
                    continue
                stat = entry.stat(follow_symlinks=False)
                stats.count += 1
                stats.size += stat.st_size
                if stats.oldest is None or stat.st_mtime < stats.oldest:
                    stats.oldest = stat.st_mtime
                if stats.newest is None or stat.st_mtime > stats.newest:
                    stats.newest = stat.st_mtime
        raw_dir = directory / "raw"
        if raw_dir.is_dir():
            for path in raw_dir.rglob("*"):
                if path.is_file() and not path.is_symlink():
                    stat = path.stat()
                    stats.raw_count += 1
                    stats.raw_size += stat.st_size
    except OSError as exc:
        stats.error = str(exc)
    return stats


def list_photo_files(directory: Path, limit: int = 30) -> list[dict[str, object]]:
    files: list[dict[str, object]] = []
    if not directory.is_dir():
        return files
    try:
        with os.scandir(directory) as entries:
            for entry in entries:
                if (
                    entry.is_file(follow_symlinks=False)
                    and Path(entry.name).suffix.lower() in IMAGE_EXTENSIONS
                ):
                    stat = entry.stat(follow_symlinks=False)
                    files.append(
                        {
                            "name": entry.name,
                            "size": stat.st_size,
                            "mtime": stat.st_mtime,
                        }
                    )
        raw_dir = directory / "raw"
        if raw_dir.is_dir():
            for path in raw_dir.rglob("*"):
                if (
                    path.is_file()
                    and not path.is_symlink()
                    and path.suffix.lower() in IMAGE_EXTENSIONS
                ):
                    stat = path.stat()
                    files.append(
                        {
                            "name": f"raw/{path.relative_to(raw_dir).as_posix()}",
                            "size": stat.st_size,
                            "mtime": stat.st_mtime,
                        }
                    )
    except OSError:
        return files
    files.sort(key=lambda item: float(item["mtime"]), reverse=True)
    return files[:limit]


# ------------------------------------------------------------------ services
SERVICE_LABELS = {
    "active": "actif",
    "inactive": "arrêté",
    "failed": "échec",
    "activating": "démarrage",
    "deactivating": "arrêt",
    "reloading": "rechargement",
    "unknown": "inconnu",
}


def service_status(name: str) -> dict[str, str]:
    if not name:
        return {"name": "", "active": "non configuré", "enabled": "-", "raw": ""}
    active = run(["systemctl", "is-active", name], timeout=5)
    enabled = run(["systemctl", "is-enabled", name], timeout=5)
    raw = active.stdout.strip() or active.stderr.strip()
    return {
        "name": name,
        "active": SERVICE_LABELS.get(raw, raw or "inconnu"),
        "enabled": enabled.stdout.strip() or "-",
        "raw": raw,
    }


def process_matches(pattern: str) -> list[str]:
    result = run(["pgrep", "-af", pattern], timeout=5)
    if not result.ok:
        return []
    return [line for line in result.stdout.splitlines() if line.strip()]


# ----------------------------------------------------------------- imprimante
@dataclass
class PrintJob:
    job_id: str
    user: str
    size: str
    date: str


@dataclass
class PrinterStatus:
    queue: str
    state: str = "inconnu"
    enabled: bool = False
    default: str = ""
    jobs: list[PrintJob] = field(default_factory=list)
    error: str = ""


def printer_status(queue: str) -> PrinterStatus:
    status = PrinterStatus(queue=queue)
    if not queue:
        status.error = "Aucune file d'impression configurée"
        return status

    result = run(["lpstat", "-p", queue], timeout=10)
    if not result.ok and not result.stdout:
        status.error = result.text or "Imprimante introuvable"
        return status
    text = result.stdout + result.stderr
    lowered = text.lower()
    if "is idle" in lowered:
        status.state = "prête"
    elif "now printing" in lowered:
        status.state = "impression en cours"
    if "disabled" in lowered:
        status.state = "désactivée"
    elif "is stopped" in lowered:
        status.state = "arrêtée"
    status.enabled = "enabled" in lowered and "disabled" not in lowered

    default = run(["lpstat", "-d"], timeout=5)
    match = re.search(
        r"system default destination:\s*(\S+)", default.stdout, re.IGNORECASE
    )
    if match:
        status.default = match.group(1)

    jobs = run(["lpstat", "-o", queue], timeout=10)
    for line in jobs.stdout.splitlines():
        parts = line.split(None, 3)
        if len(parts) >= 3:
            status.jobs.append(
                PrintJob(
                    job_id=parts[0],
                    user=parts[1],
                    size=parts[2],
                    date=parts[3] if len(parts) > 3 else "",
                )
            )
    return status


# -------------------------------------------------------------------- galerie
@dataclass
class GalleryStatus:
    host: str = ""
    reachable: bool = False
    galerie: str = "-"
    nginx: str = "-"
    photo_count: int | None = None
    thumb_count: int | None = None
    size: str = "-"
    error: str = ""


def gallery_ssh(
    gallery: GalleryConfig, remote_command: str, timeout: float = 15
) -> Result:
    host = gallery.host.strip()
    if not host:
        return Result(["ssh"], 2, "", "Hôte de la galerie non configuré")
    target = f"{gallery.user}@{host}" if gallery.user else host
    cmd = [
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        f"ConnectTimeout={max(3, int(min(timeout, 10)))}",
        "-o",
        "StrictHostKeyChecking=accept-new",
    ]
    key = gallery.key.strip()
    if key:
        cmd += ["-i", str(expand_path(key))]
    cmd += [target, remote_command]
    return run(cmd, timeout=timeout)


def gallery_status(gallery: GalleryConfig) -> GalleryStatus:
    status = GalleryStatus(host=gallery.host)
    if not gallery.host:
        status.error = "Galerie non configurée (hôte absent)"
        return status

    photos = shlex.quote(gallery.photos_dir)
    thumbs = shlex.quote(gallery.thumbs_dir)
    remote = (
        "printf 'galerie='; systemctl is-active galerie 2>/dev/null || true;"
        "printf 'nginx='; systemctl is-active nginx 2>/dev/null || true;"
        f"printf 'photos='; find {photos} -maxdepth 1 -type f 2>/dev/null | wc -l;"
        f"printf 'thumbs='; find {thumbs} -maxdepth 1 -type f 2>/dev/null | wc -l;"
        f"printf 'size='; du -sh {photos} 2>/dev/null | cut -f1;"
    )
    result = gallery_ssh(gallery, remote, timeout=15)
    if not result.ok:
        status.error = result.text or "Galerie injoignable"
        return status
    status.reachable = True
    for line in result.stdout.splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if key == "galerie":
            status.galerie = SERVICE_LABELS.get(value, value)
        elif key == "nginx":
            status.nginx = SERVICE_LABELS.get(value, value)
        elif key == "photos":
            try:
                status.photo_count = int(value)
            except ValueError:
                pass
        elif key == "thumbs":
            try:
                status.thumb_count = int(value)
            except ValueError:
                pass
        elif key == "size":
            status.size = value
    return status


def gallery_sync_info(config: Config) -> dict[str, str]:
    values = parse_photo_sync_conf(expand_path(config.gallery.conf))
    remote = values.get("REMOTE", "")
    user, host = split_remote(remote) if remote else ("", "")
    return {
        "remote": remote,
        "user": user,
        "host": host,
        "key": values.get("KEY", ""),
        "photo_dir": values.get("PHOTO_DIR", ""),
        "remote_dir": values.get("REMOTE_DIR", ""),
    }


# --------------------------------------------------------------------- cadres
@dataclass
class FrameSet:
    name: str
    path: Path
    file_1: Path | None = None
    file_4: Path | None = None
    xml: Path | None = None
    json: Path | None = None
    size_1: tuple[int, int] | None = None
    size_4: tuple[int, int] | None = None
    total_size: int = 0
    modified: float | None = None
    active: bool = False
    error: str = ""


def image_size(path: Path) -> tuple[int, int] | None:
    """Lit les dimensions d'un PNG ou JPEG sans dépendance externe."""
    try:
        with path.open("rb") as handle:
            head = handle.read(26)
            if head[:8] == b"\x89PNG\r\n\x1a\n" and len(head) >= 24:
                width, height = struct.unpack(">II", head[16:24])
                return int(width), int(height)
            if head[:2] == b"\xff\xd8":
                handle.seek(2)
                while True:
                    marker = handle.read(2)
                    if len(marker) < 2:
                        return None
                    if marker[0] != 0xFF:
                        return None
                    code = marker[1]
                    if code in (0xD8, 0xD9) or 0xD0 <= code <= 0xD7:
                        continue
                    length_raw = handle.read(2)
                    if len(length_raw) < 2:
                        return None
                    length = struct.unpack(">H", length_raw)[0]
                    if code in (
                        0xC0,
                        0xC1,
                        0xC2,
                        0xC3,
                        0xC5,
                        0xC6,
                        0xC7,
                        0xC9,
                        0xCA,
                        0xCB,
                        0xCD,
                        0xCE,
                        0xCF,
                    ):
                        data = handle.read(5)
                        if len(data) < 5:
                            return None
                        height, width = struct.unpack(">HH", data[1:5])
                        return int(width), int(height)
                    handle.seek(max(0, length - 2), os.SEEK_CUR)
    except OSError:
        return None
    return None


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError:
        return ""
    return digest.hexdigest()


def active_frame_hashes(frames_dir: Path) -> tuple[str, str]:
    file_1 = frames_dir / "cadre_1.png"
    file_4 = frames_dir / "cadre_4.png"
    return (
        _sha256(file_1) if file_1.is_file() else "",
        _sha256(file_4) if file_4.is_file() else "",
    )


def list_frames(templates_dir: Path, frames_dir: Path) -> list[FrameSet]:
    sets: list[FrameSet] = []
    if not templates_dir.is_dir():
        return sets

    active_1, active_4 = (
        active_frame_hashes(frames_dir) if frames_dir.is_dir() else ("", "")
    )

    def build(
        name: str, path: Path, file_1: Path | None, file_4: Path | None
    ) -> FrameSet:
        item = FrameSet(name=name, path=path, file_1=file_1, file_4=file_4)
        if file_1 and file_1.is_file():
            item.size_1 = image_size(file_1)
            item.total_size += file_1.stat().st_size
        if file_4 and file_4.is_file():
            item.size_4 = image_size(file_4)
            item.total_size += file_4.stat().st_size
        named_xml = (
            (path / f"{name}.xml") if path.is_dir() else (path.parent / f"{name}.xml")
        )
        if named_xml.is_file():
            item.xml = named_xml
        if path.is_dir() and path != templates_dir:
            for candidate in path.iterdir():
                if candidate.is_file() and candidate.suffix.lower() == ".xml":
                    item.xml = item.xml or candidate
                elif candidate.is_file() and candidate.suffix.lower() == ".json":
                    item.json = item.json or candidate
        elif path == templates_dir:
            named_json = templates_dir / f"{name}.json"
            if named_json.is_file():
                item.json = named_json
        if item.xml and item.xml.is_file():
            item.total_size += item.xml.stat().st_size
        stamps = [
            p.stat().st_mtime for p in (file_1, file_4, item.xml) if p and p.is_file()
        ]
        item.modified = max(stamps) if stamps else None
        if file_1 and file_4 and active_1 and active_4:
            item.active = _sha256(file_1) == active_1 and _sha256(file_4) == active_4
        if not file_1 or not file_4:
            item.error = "fichiers _1.png / _4.png incomplets"
        return item

    # Dossiers de modèles
    try:
        children = sorted(templates_dir.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return sets
    for child in children:
        if not child.is_dir() or child.name.startswith("."):
            continue
        file_1 = next(
            (p for p in child.iterdir() if p.is_file() and p.name.endswith("_1.png")),
            None,
        )
        file_4 = next(
            (p for p in child.iterdir() if p.is_file() and p.name.endswith("_4.png")),
            None,
        )
        if file_1 is None or file_4 is None:
            continue
        sets.append(build(child.name, child, file_1, file_4))

    # Jeux à plat : prefix_1.png / prefix_4.png
    flat: dict[str, Path] = {}
    for child in children:
        if child.is_file() and child.name.endswith("_1.png"):
            prefix = child.name[:-6]
            if (templates_dir / f"{prefix}_4.png").is_file():
                flat[prefix] = child
    for prefix in sorted(flat, key=str.lower):
        file_4 = templates_dir / f"{prefix}_4.png"
        sets.append(build(prefix, templates_dir, flat[prefix], file_4))
    return sets


def read_active_frame(frames_dir: Path) -> dict[str, object]:
    info: dict[str, object] = {"dir": frames_dir, "exists": frames_dir.is_dir()}
    for name in ("cadre_1.png", "cadre_4.png", "template.xml"):
        path = frames_dir / name
        info[name] = {
            "exists": path.is_file(),
            "size": path.stat().st_size if path.is_file() else 0,
            "mtime": path.stat().st_mtime if path.is_file() else None,
            "dimensions": image_size(path)
            if path.is_file() and name.endswith(".png")
            else None,
        }
    return info


# ------------------------------------------------------------------ versions
def pip_package_info(python: str, package: str) -> dict[str, str]:
    result = run([python, "-m", "pip", "show", package], timeout=20)
    info: dict[str, str] = {}
    for line in result.stdout.splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            info[key.strip()] = value.strip()
    return info


def python_version(python: str) -> str:
    result = run([python, "--version"], timeout=5)
    return result.stdout.strip() or result.stderr.strip() or "inconnu"


def git_info(repo: Path) -> dict[str, str]:
    if not repo.is_dir():
        return {}
    head = run(["git", "-C", str(repo), "rev-parse", "--short", "HEAD"], timeout=5)
    log = run(["git", "-C", str(repo), "log", "-1", "--format=%cs %s"], timeout=5)
    dirty = run(["git", "-C", str(repo), "status", "--porcelain"], timeout=5)
    return {
        "commit": head.stdout.strip(),
        "last": log.stdout.strip(),
        "dirty": str(len([line for line in dirty.stdout.splitlines() if line.strip()])),
    }


def apt_upgradable() -> dict[str, object]:
    result = run(["apt", "list", "--upgradable"], timeout=30)
    packages = [
        line.split("/", 1)[0]
        for line in result.stdout.splitlines()
        if "/" in line and not line.startswith("Listing")
    ]
    return {
        "count": len(packages),
        "packages": packages,
        "error": "" if result.ok else result.text,
    }
