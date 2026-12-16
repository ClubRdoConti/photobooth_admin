from __future__ import annotations

import base64
import hashlib
import http.server
import json
import os
import tarfile
import threading
import zipfile
from pathlib import Path

import pytest

from photobooth_admin.actions import (
    activate_frame_set,
    archive_and_clear,
    clear_photos,
    clear_print_queue,
    delete_frame_set,
    import_frame_set,
    shutdown_pi,
    stop_pibooth,
    upgrade_pibooth,
)
from photobooth_admin.config import Config, first_path, split_remote
from photobooth_admin.system import (
    Result,
    image_size,
    list_frames,
    list_photo_files,
    photo_stats,
)

PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAFgwJ/lK3r9wAAAABJRU5ErkJggg=="
)


def make_photo(path: Path, mtime: float | None = None) -> Path:
    path.write_bytes(b"photo" * 20)
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def make_set(templates: Path, name: str, xml: bool = True) -> Path:
    folder = templates / name
    folder.mkdir(parents=True)
    (folder / f"{name}_1.png").write_bytes(PNG_1X1)
    (folder / f"{name}_4.png").write_bytes(PNG_1X1)
    if xml:
        (folder / f"{name}.xml").write_text("<template/>", encoding="utf-8")
    return folder


def test_archive_and_clear(tmp_path: Path) -> None:
    photos = tmp_path / "photos"
    photos.mkdir()
    make_photo(photos / "image_1.jpg", 1000)
    make_photo(photos / "image_2.png", 2000)
    raw = photos / "raw" / "session-1"
    raw.mkdir(parents=True)
    make_photo(raw / "capture_1.jpg", 1500)
    (raw / "capture_1.xmp").write_text("metadata", encoding="utf-8")
    (photos / "note.txt").write_text("à conserver", encoding="utf-8")

    result = archive_and_clear(photos, tmp_path / "archives")

    assert result["archived"] == 2
    assert result["raw_archived"] == 2
    assert result["bytes"] > 0
    assert result["errors"] == []
    assert not (photos / "image_1.jpg").exists()
    assert not (photos / "image_2.png").exists()
    assert not (raw / "capture_1.jpg").exists()
    assert not (raw / "capture_1.xmp").exists()
    assert not raw.exists()
    assert (photos / "note.txt").exists()
    archive = Path(result["archive"])
    assert archive.is_file()
    with tarfile.open(archive, "r:gz") as tar:
        assert sorted(tar.getnames()) == [
            "image_1.jpg",
            "image_2.png",
            "raw/session-1/capture_1.jpg",
            "raw/session-1/capture_1.xmp",
        ]


def test_archive_keeps_newest(tmp_path: Path) -> None:
    photos = tmp_path / "photos"
    photos.mkdir()
    make_photo(photos / "old.jpg", 1000)
    make_photo(photos / "middle.jpg", 2000)
    make_photo(photos / "new.jpg", 3000)
    raw_old = photos / "raw" / "old"
    raw_new = photos / "raw" / "new"
    raw_old.mkdir(parents=True)
    raw_new.mkdir(parents=True)
    make_photo(raw_old / "capture.jpg", 1000)
    make_photo(raw_new / "capture.jpg", 3000)

    result = archive_and_clear(photos, tmp_path / "archives", keep=1)

    assert result["archived"] == 2
    assert result["kept"] == 1
    assert result["raw_archived"] == 1
    assert (photos / "new.jpg").exists()
    assert (raw_new / "capture.jpg").exists()
    assert not (photos / "old.jpg").exists()
    assert not (raw_old / "capture.jpg").exists()
    with tarfile.open(result["archive"], "r:gz") as tar:
        assert sorted(tar.getnames()) == [
            "middle.jpg",
            "old.jpg",
            "raw/old/capture.jpg",
        ]


def test_archive_empty(tmp_path: Path) -> None:
    photos = tmp_path / "photos"
    photos.mkdir()
    result = archive_and_clear(photos, tmp_path / "archives")
    assert result["archive"] is None
    assert result["archived"] == 0


def test_clear_photos_without_archive(tmp_path: Path) -> None:
    photos = tmp_path / "photos"
    photos.mkdir()
    image = make_photo(photos / "image.jpg")
    raw = photos / "raw" / "session"
    raw.mkdir(parents=True)
    raw_file = make_photo(raw / "capture.dng")
    note = photos / "note.txt"
    note.write_text("à conserver", encoding="utf-8")

    result = clear_photos(photos)

    assert result == {"deleted": 2, "errors": []}
    assert not image.exists()
    assert not raw_file.exists()
    assert not raw.exists()
    assert note.exists()
    assert not (tmp_path / "archives").exists()


def test_raw_only_directory_is_archived_and_cleared(tmp_path: Path) -> None:
    photos = tmp_path / "photos"
    raw = photos / "raw" / "session"
    raw.mkdir(parents=True)
    make_photo(raw / "capture.dng")

    result = archive_and_clear(photos, tmp_path / "archives")

    assert result["archived"] == 0
    assert result["raw_archived"] == 1
    assert not (raw / "capture.dng").exists()
    with tarfile.open(result["archive"], "r:gz") as archive:
        assert archive.getnames() == ["raw/session/capture.dng"]


def test_photo_stats_and_inventory_include_raw(tmp_path: Path) -> None:
    photos = tmp_path / "photos"
    photos.mkdir()
    make_photo(photos / "final.jpg")
    raw = photos / "raw" / "session"
    raw.mkdir(parents=True)
    make_photo(raw / "capture.jpg")
    (raw / "capture.xmp").write_text("metadata", encoding="utf-8")

    stats = photo_stats(photos)
    files = list_photo_files(photos)

    assert stats.count == 1
    assert stats.raw_count == 2
    assert stats.raw_size == (raw / "capture.jpg").stat().st_size + len("metadata")
    assert {item["name"] for item in files} == {
        "final.jpg",
        "raw/session/capture.jpg",
    }


def test_archive_downloaded_before_source_deletion(tmp_path: Path) -> None:
    photos = tmp_path / "photos"
    photos.mkdir()
    make_photo(photos / "event_pibooth.jpg")
    raw = photos / "raw" / "event"
    raw.mkdir(parents=True)
    make_photo(raw / "capture.jpg")
    downloads = tmp_path / "pc-downloads"
    token = "test-secret"

    class Receiver(http.server.BaseHTTPRequestHandler):
        def log_message(self, _format, *_args):
            return

        def do_POST(self):
            if self.headers.get("X-Archive-Token") != token:
                self.send_error(403)
                return
            body = self.rfile.read(int(self.headers["Content-Length"]))
            digest = hashlib.sha256(body).hexdigest()
            name = self.headers["X-Archive-Name"]
            downloads.mkdir(parents=True, exist_ok=True)
            (downloads / name).write_bytes(body)
            response = json.dumps(
                {"path": str(downloads / name), "sha256": digest}
            ).encode()
            self.send_response(201)
            self.send_header("Content-Length", str(len(response)))
            self.end_headers()
            self.wfile.write(response)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Receiver)
    server_thread = threading.Thread(target=server.serve_forever)
    server_thread.start()
    try:
        result = archive_and_clear(
            photos,
            tmp_path / "pi-archives",
            download_url=f"http://127.0.0.1:{server.server_port}/archive",
            download_token=token,
            require_download=True,
        )
    finally:
        server.shutdown()
        server.server_close()
        server_thread.join()

    downloaded = Path(result["downloaded"])
    assert downloaded.is_file()
    assert downloaded.parent == downloads
    assert not (tmp_path / "pi-archives").exists()
    assert not (photos / "event_pibooth.jpg").exists()
    assert not (raw / "capture.jpg").exists()
    with tarfile.open(downloaded, "r:gz") as archive:
        assert sorted(archive.getnames()) == [
            "event_pibooth.jpg",
            "raw/event/capture.jpg",
        ]


def test_download_required_fails_before_deletion(tmp_path: Path) -> None:
    photos = tmp_path / "photos"
    photos.mkdir()
    image = make_photo(photos / "keep-me.jpg")

    with pytest.raises(RuntimeError, match="connect.sh"):
        archive_and_clear(
            photos,
            tmp_path / "archives",
            require_download=True,
        )

    assert image.is_file()
    assert not (tmp_path / "archives").exists()


def test_activate_frame_set(tmp_path: Path) -> None:
    templates = tmp_path / "Templates"
    frames = tmp_path / "Cadres"
    frames.mkdir()
    make_set(templates, "mariage")
    (frames / "cadre_1.png").write_bytes(b"ancien")
    (frames / "cadre_4.png").write_bytes(b"ancien")
    (frames / "template.xml").write_text("ancien", encoding="utf-8")

    result = activate_frame_set(templates, frames, "mariage", tmp_path / "archives")

    assert (frames / "cadre_1.png").read_bytes() == PNG_1X1
    assert (frames / "cadre_4.png").read_bytes() == PNG_1X1
    assert (frames / "template.xml").read_text(encoding="utf-8") == "<template/>"
    backup = Path(result["backup"])
    assert (backup / "cadre_1.png").is_file()
    assert (backup / "cadre_1.png").read_bytes() == b"ancien"


def test_delete_frame_set(tmp_path: Path) -> None:
    templates = tmp_path / "Templates"
    folder = make_set(templates, "a-supprimer")
    result = delete_frame_set(templates, "a-supprimer", tmp_path / "archives")

    assert not folder.exists()
    archive = Path(result["archive"])
    with tarfile.open(archive, "r:gz") as tar:
        names = tar.getnames()
    assert any(name.startswith("a-supprimer/") for name in names)


def test_list_frames_ignores_incomplete(tmp_path: Path) -> None:
    templates = tmp_path / "Templates"
    frames = tmp_path / "Cadres"
    frames.mkdir()
    make_set(templates, "valide")
    (templates / "incomplet").mkdir()
    (templates / "incomplet" / "x_1.png").write_bytes(PNG_1X1)

    items = list_frames(templates, frames)
    assert [item.name for item in items] == ["valide"]
    assert items[0].size_1 == (1, 1)


def test_import_frame_set_from_zip(tmp_path: Path) -> None:
    source = tmp_path / "source" / "Nouveau"
    source.mkdir(parents=True)
    (source / "Nouveau_1.png").write_bytes(PNG_1X1)
    (source / "Nouveau_4.png").write_bytes(PNG_1X1)
    (source / "Nouveau.xml").write_text("<template/>", encoding="utf-8")
    zip_path = tmp_path / "nouveau.zip"
    with zipfile.ZipFile(zip_path, "w") as archive:
        for path in source.iterdir():
            archive.write(path, f"export/Nouveau/{path.name}")

    templates = tmp_path / "Templates"
    result = import_frame_set(zip_path, templates)

    assert result["name"] == "Nouveau"
    assert (templates / "Nouveau/Nouveau_1.png").read_bytes() == PNG_1X1
    assert (templates / "Nouveau/Nouveau_4.png").read_bytes() == PNG_1X1
    assert (templates / "Nouveau/Nouveau.xml").read_text(
        encoding="utf-8"
    ) == "<template/>"
    assert result["frame"].size_1 == (1, 1)


def test_import_frame_set_rejects_duplicate_and_zip_slip(tmp_path: Path) -> None:
    templates = tmp_path / "Templates"
    existing = make_set(templates, "Existant")
    zip_path = tmp_path / "existant.zip"
    with zipfile.ZipFile(zip_path, "w") as archive:
        archive.writestr("Existant/Existant_1.png", PNG_1X1)
        archive.writestr("Existant/Existant_4.png", PNG_1X1)
        archive.writestr("Existant/Existant.xml", "<template/>")
    with pytest.raises(FileExistsError, match="existe déjà"):
        import_frame_set(zip_path, templates)
    assert existing.is_dir()

    slip = tmp_path / "slip.zip"
    with zipfile.ZipFile(slip, "w") as archive:
        archive.writestr("../outside.txt", "nope")
        archive.writestr("Modele/Modele_1.png", PNG_1X1)
        archive.writestr("Modele/Modele_4.png", PNG_1X1)
    with pytest.raises(ValueError, match="Chemin non autorisé"):
        import_frame_set(slip, tmp_path / "OtherTemplates")
    assert not (tmp_path / "outside.txt").exists()


def test_import_frame_set_requires_xml(tmp_path: Path) -> None:
    zip_path = tmp_path / "sans-xml.zip"
    with zipfile.ZipFile(zip_path, "w") as archive:
        archive.writestr("SansXML/SansXML_1.png", PNG_1X1)
        archive.writestr("SansXML/SansXML_4.png", PNG_1X1)

    with pytest.raises(ValueError, match="obligatoirement.*XML"):
        import_frame_set(zip_path, tmp_path / "Templates")

    assert not (tmp_path / "Templates/SansXML").exists()


def test_image_size(tmp_path: Path) -> None:
    path = tmp_path / "pixel.png"
    path.write_bytes(PNG_1X1)
    assert image_size(path) == (1, 1)
    assert image_size(tmp_path / "absent.png") is None


def test_first_path_and_remote() -> None:
    assert first_path("('/tmp/a.png', '/tmp/b.png')") == Path("/tmp/a.png")
    assert first_path("'/home/pi/Cadres/cadre_1.png'") == Path(
        "/home/pi/Cadres/cadre_1.png"
    )
    assert split_remote("pi@192.168.50.1") == ("pi", "192.168.50.1")
    assert split_remote("192.168.50.1") == ("", "192.168.50.1")


def test_config_roundtrip(tmp_path: Path) -> None:
    cfg = Config(config_path=tmp_path / "config.toml")
    cfg.paths.photo_dir = "/tmp/photos"
    cfg.printer.queue = "DP_DS620"
    cfg.gallery.host = "192.168.50.1"
    cfg.save()

    data = Config.from_dict(cfg.to_dict(), cfg.config_path)
    assert data.paths.photo_dir == "/tmp/photos"
    assert data.printer.queue == "DP_DS620"
    assert data.gallery.host == "192.168.50.1"


def test_invalid_queue() -> None:
    result = clear_print_queue("DP_DS620; rm -rf /")
    assert not result.ok


def test_detect_pibooth_venv(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    venv_python = tmp_path / "pibooth/.venv/bin/python"
    venv_python.parent.mkdir(parents=True)
    venv_python.write_text("", encoding="utf-8")

    cfg = Config(config_path=tmp_path / "config.toml")
    cfg.detect()

    assert cfg.updates.python == str(venv_python)


def test_detect_pibooth_repo_and_oled_alias(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "pibooth/.git").mkdir(parents=True)

    cfg = Config(config_path=tmp_path / "config.toml")
    cfg.updates.oled_package = "pibooth-oled-display-dnp"
    cfg.detect()

    assert cfg.updates.pibooth_repo_dir == str(tmp_path / "pibooth")
    assert cfg.updates.oled_package == "pibooth-oled-display"


def test_upgrade_pibooth_uses_local_git_repo(tmp_path: Path, monkeypatch) -> None:
    repo = tmp_path / "pibooth"
    (repo / ".git").mkdir(parents=True)
    calls: list[list[str]] = []

    def fake_run(cmd, timeout=20, input_text=None):
        calls.append(list(cmd))
        return Result(list(cmd), 0, "ok")

    monkeypatch.setattr("photobooth_admin.actions.run", fake_run)
    cfg = Config(config_path=tmp_path / "config.toml")
    cfg.updates.pibooth_repo_dir = str(repo)
    cfg.updates.python = "python3"

    result = upgrade_pibooth(cfg)

    assert result.ok
    assert calls[0] == ["git", "-C", str(repo), "pull", "--ff-only"]
    assert calls[1] == ["python3", "-m", "pip", "install", "-e", str(repo)]


def test_pibooth_and_pi_power_actions_use_helper(monkeypatch) -> None:
    calls: list[tuple[str, tuple[str, ...]]] = []

    def fake_helper(action: str, *args: str, timeout: float = 120) -> Result:
        calls.append((action, args))
        return Result(["helper", action, *args], 0, "ok")

    monkeypatch.setattr("photobooth_admin.actions.run_helper", fake_helper)
    cfg = Config()
    cfg.services.pibooth = "pibooth.service"

    assert stop_pibooth(cfg).ok
    assert shutdown_pi().ok
    assert calls == [
        ("stop-service", ("pibooth.service",)),
        ("poweroff", ()),
    ]
