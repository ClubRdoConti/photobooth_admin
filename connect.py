#!/usr/bin/env python3
"""Lance la TUI distante avec un tunnel de retour pour télécharger les archives."""

from __future__ import annotations

import argparse
import hashlib
import hmac
import http.server
import json
import os
import re
import secrets
import shlex
import socket
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

MAX_ARCHIVE_SIZE = 100 * 1024**3


def downloads_directory() -> Path:
    try:
        result = subprocess.run(
            ["xdg-user-dir", "DOWNLOAD"],
            check=False,
            capture_output=True,
            text=True,
            timeout=3,
        )
        if result.returncode == 0 and result.stdout.strip():
            return Path(result.stdout.strip()).expanduser()
    except (OSError, subprocess.TimeoutExpired):
        pass
    for candidate in (Path.home() / "Téléchargements", Path.home() / "Downloads"):
        if candidate.is_dir():
            return candidate
    return Path.home() / "Downloads"


def _unique_destination(directory: Path, name: str) -> Path:
    destination = directory / name
    if not destination.exists():
        return destination
    stem = name[: -len(".tar.gz")]
    for index in range(1, 10000):
        candidate = directory / f"{stem}-{index}.tar.gz"
        if not candidate.exists():
            return candidate
    raise RuntimeError("Impossible de trouver un nom libre pour l'archive.")


class ArchiveHandler(http.server.BaseHTTPRequestHandler):
    server: http.server.ThreadingHTTPServer

    def log_message(self, _format: str, *_args: object) -> None:
        # Le serveur partage le terminal avec la TUI distante : ne rien afficher.
        return

    def _reply(self, status: int, message: str) -> None:
        payload = message.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self) -> None:
        if self.path != "/archive":
            self._reply(404, "Endpoint inconnu")
            return
        supplied_token = self.headers.get("X-Archive-Token", "")
        if not hmac.compare_digest(supplied_token, self.server.token):
            self._reply(403, "Jeton invalide")
            return

        name = self.headers.get("X-Archive-Name", "")
        if (
            Path(name).name != name
            or not name.startswith("photos-")
            or not name.endswith(".tar.gz")
            or not re.fullmatch(r"[A-Za-z0-9._-]+", name)
        ):
            self._reply(400, "Nom d'archive invalide")
            return
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            self._reply(411, "Content-Length requis")
            return
        if length <= 0 or length > MAX_ARCHIVE_SIZE:
            self._reply(413, "Taille d'archive invalide")
            return

        expected_digest = self.headers.get("X-Archive-SHA256", "").lower()
        if not re.fullmatch(r"[0-9a-f]{64}", expected_digest):
            self._reply(400, "SHA-256 invalide")
            return

        self.server.download_dir.mkdir(parents=True, exist_ok=True)
        temporary_path: Path | None = None
        digest = hashlib.sha256()
        remaining = length
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb",
                prefix=".photobooth-admin-",
                suffix=".part",
                dir=self.server.download_dir,
                delete=False,
            ) as output:
                temporary_path = Path(output.name)
                while remaining:
                    chunk = self.rfile.read(min(1024 * 1024, remaining))
                    if not chunk:
                        raise ConnectionError("Transfert interrompu.")
                    output.write(chunk)
                    digest.update(chunk)
                    remaining -= len(chunk)
                output.flush()
                os.fsync(output.fileno())

            actual_digest = digest.hexdigest()
            if not hmac.compare_digest(actual_digest, expected_digest):
                raise ValueError("La vérification SHA-256 a échoué.")
            destination = _unique_destination(self.server.download_dir, name)
            os.replace(temporary_path, destination)
            temporary_path = None
            self.server.saved_paths.append(destination)
            response = json.dumps(
                {"path": str(destination), "sha256": actual_digest}
            ).encode("utf-8")
            self.send_response(201)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(response)))
            self.end_headers()
            self.wfile.write(response)
        except (OSError, ConnectionError, ValueError) as exc:
            self._reply(500, str(exc))
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)


def _free_local_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Connexion au photobooth avec téléchargement des archives sur ce PC."
    )
    parser.add_argument("target", help="Cible SSH, par exemple pi ou rdo@192.168.0.120")
    parser.add_argument(
        "--download-dir",
        type=Path,
        default=downloads_directory() / "photobooth-admin",
        help="Dossier local des archives (défaut : dossier Téléchargements)",
    )
    args = parser.parse_args()
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        parser.error("Lance ce script depuis un terminal interactif.")

    download_dir = args.download_dir.expanduser().resolve()
    download_dir.mkdir(parents=True, exist_ok=True)
    token = secrets.token_urlsafe(32)
    port = _free_local_port()
    receiver = http.server.ThreadingHTTPServer(("127.0.0.1", port), ArchiveHandler)
    receiver.token = token
    receiver.download_dir = download_dir
    receiver.saved_paths = []
    receiver_thread = threading.Thread(target=receiver.serve_forever, daemon=True)
    receiver_thread.start()

    remote_environment = {
        "PHOTOBOOTH_ADMIN_ARCHIVE_URL": f"http://127.0.0.1:{port}/archive",
        "PHOTOBOOTH_ADMIN_ARCHIVE_TOKEN": token,
    }
    remote_command = (
        "env "
        + " ".join(
            f"{key}={shlex.quote(value)}" for key, value in remote_environment.items()
        )
        + " photobooth-admin"
    )
    command = [
        "ssh",
        "-t",
        "-o",
        "ExitOnForwardFailure=yes",
        "-o",
        "ServerAliveInterval=30",
        "-R",
        f"127.0.0.1:{port}:127.0.0.1:{port}",
        args.target,
        remote_command,
    ]
    try:
        result = subprocess.run(command, check=False)
    except OSError as exc:
        print(f"Impossible de lancer SSH : {exc}", file=sys.stderr)
        return 127
    finally:
        receiver.shutdown()
        receiver.server_close()
        receiver_thread.join(timeout=2)

    if receiver.saved_paths:
        print("\nArchive(s) téléchargée(s) sur ce PC :")
        for path in receiver.saved_paths:
            print(f"  {path}")
    if result.returncode:
        return result.returncode
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
