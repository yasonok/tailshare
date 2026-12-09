"""Tests for TailShare."""
import base64
import json
import urllib.error
import urllib.request

import pytest

from conftest import FAKE_STATUS, load_json, multipart_body
from tailshare import devices as devmod
from tailshare.cli import match_device
from tailshare.multipart import parse_multipart
from tailshare.receiver import scan_folder
from tailshare.storage import (make_id, parse_id, reserve_unique, safe_name,
                               sidecar_read, sidecar_update)


# ------------------------------------------------------------------ devices
def test_devices_are_parsed_from_the_status_document():
    parsed = devmod.parse_devices(FAKE_STATUS, {"device_names": {"phone": "My phone"}})
    ids = [d["id"] for d in parsed]
    assert ids == ["desktop", "phone", "laptop"]
    assert parsed[0]["is_self"] is True
    assert parsed[1]["kind"] == "phone"
    assert parsed[1]["name"] == "My phone"
    assert parsed[2]["online"] is False


def test_devices_of_other_accounts_are_ignored():
    status = json.loads(json.dumps(FAKE_STATUS))
    status["Peer"]["peer1"]["UserID"] = 99
    parsed = devmod.parse_devices(status)
    assert "phone" not in [d["id"] for d in parsed]


def test_device_by_ip_finds_the_owner():
    parsed = devmod.parse_devices(FAKE_STATUS)
    assert devmod.device_by_ip(parsed, "192.0.2.20")["id"] == "phone"
    assert devmod.device_by_ip(parsed, "192.0.2.99") is None


# --------------------------------------------------------------- file names
def test_safe_name_removes_directories_and_bad_characters():
    assert safe_name("../../etc/passwd") == "passwd"
    assert safe_name("re:port?.txt") == "re_port_.txt"
    assert safe_name("") == "file"


def test_reserve_unique_never_overwrites_an_existing_file(tmp_path):
    first = reserve_unique(tmp_path, "note.txt")
    second = reserve_unique(tmp_path, "note.txt")
    assert first.name == "note.txt"
    assert second.name == "note (1).txt"
    assert first.read_text(encoding="utf-8") == ""


def test_file_ids_round_trip_and_reject_traversal():
    file_id = make_id("staging", "phone/report.pdf")
    assert parse_id(file_id) == ("staging", ["phone", "report.pdf"])
    for bad in ("staging|../secret", "staging|phone/../../secret",
                "staging|", "other|x", "staging|a/b/c"):
        with pytest.raises(ValueError):
            parse_id(base64.urlsafe_b64encode(bad.encode()).decode().rstrip("="))


# ------------------------------------------------------------------ sidecar
def test_sidecar_keeps_other_records_intact(tmp_path):
    sidecar_update(tmp_path, "a.txt", channel="web")
    sidecar_update(tmp_path, "b.txt", channel="cli")
    sidecar_update(tmp_path, "a.txt", add_download={"by": "web", "at": "now"})
    data = sidecar_read(tmp_path)
    assert data["b.txt"]["channel"] == "cli"
    assert len(data["a.txt"]["downloads"]) == 1


# ------------------------------------------------------------- multipart
def test_multipart_parser_splits_fields_and_files():
    body, content_type = multipart_body({"targets": "phone"},
                                         [("files", "a.txt", b"hello")])
    fields, files = parse_multipart(body, content_type)
    assert fields["targets"] == "phone"
    assert files[0]["filename"] == "a.txt"
    assert files[0]["data"] == b"hello"


# -------------------------------------------------------------------- CLI
def test_match_device_finds_an_exact_id_and_reports_ambiguity(service):
    devs = service.devices()
    device, candidates = match_device(devs, "phone")
    assert device["id"] == "phone"
    assert candidates == []
    device, candidates = match_device(devs, "o")
    assert device is None
    assert len(candidates) >= 2


# ---------------------------------------------------------------- delivery
def test_deliver_puts_the_file_in_the_target_folder_and_records_it(service, tmp_path):
    source = tmp_path / "payload.txt"
    source.write_text("data", encoding="utf-8")
    me = service.self_device()
    results = service.deliver(str(source), "payload.txt", [service.find("phone")], me)
    assert results[0]["ok"] is True
    stored = tmp_path / "files" / "staging" / "phone" / "payload.txt"
    assert stored.read_text(encoding="utf-8") == "data"
    assert service.events.recent(1)[0]["filename"] == "payload.txt"


# ----------------------------------------------------------------- server
def test_server_lists_devices(client):
    data = load_json(f"{client}/api/devices")
    ids = [d["id"] for d in data["devices"]]
    assert "phone" in ids and "shared" in ids


def test_upload_then_download_round_trip(client, tmp_path):
    body, content_type = multipart_body({"targets": "phone"},
                                         [("files", "report.txt", b"hello tailshare")])
    request = urllib.request.Request(f"{client}/api/upload", data=body,
                                     headers={"Content-Type": content_type})
    with urllib.request.urlopen(request, timeout=10) as response:
        result = json.loads(response.read().decode("utf-8"))
    assert result["ok"] is True
    file_id = load_json(f"{client}/api/inbox?device=phone")["files"][0]["id"]
    downloaded = urllib.request.urlopen(f"{client}/api/download/{file_id}", timeout=10)
    assert downloaded.read() == b"hello tailshare"


def test_upload_without_a_target_is_rejected(client):
    body, content_type = multipart_body({}, [("files", "report.txt", b"x")])
    request = urllib.request.Request(f"{client}/api/upload", data=body,
                                     headers={"Content-Type": content_type})
    with pytest.raises(urllib.error.HTTPError) as excinfo:
        urllib.request.urlopen(request, timeout=10)
    assert excinfo.value.code == 400


def test_download_rejects_a_path_traversal_id(client):
    evil = base64.urlsafe_b64encode(b"staging|../../secret.txt").decode().rstrip("=")
    with pytest.raises(urllib.error.HTTPError) as excinfo:
        urllib.request.urlopen(f"{client}/api/download/{evil}", timeout=10)
    assert excinfo.value.code == 404


def test_download_of_an_unknown_id_is_404(client):
    with pytest.raises(urllib.error.HTTPError) as excinfo:
        urllib.request.urlopen(f"{client}/api/download/not-an-id", timeout=10)
    assert excinfo.value.code == 404


def test_health_endpoint(client):
    assert load_json(f"{client}/api/health")["ok"] is True


# --------------------------------------------------------------- receiver
def test_receiver_records_new_files_in_the_received_folder(service, tmp_path):
    folder = service.layout.received
    folder.mkdir(parents=True, exist_ok=True)
    known = set()
    dropped = folder / "dropped.txt"
    dropped.write_text("hello", encoding="utf-8")
    # pretend the file was finished a while ago, so it is not "still being written"
    import os
    import time
    old = time.time() - 30
    os.utime(dropped, (old, old))
    new_files = scan_folder(folder, known, service.events)
    assert new_files == ["dropped.txt"]
    assert service.events.recent(1)[0]["filename"] == "dropped.txt"
    # a second scan does not report the same file twice
    assert scan_folder(folder, known, service.events) == []


# ------------------------------------------------------------ edge cases
def _status(client, path, headers=None):
    request = urllib.request.Request(f"{client}{path}", headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def test_an_empty_status_document_gives_no_devices():
    assert devmod.parse_devices({}) == []
    assert devmod.parse_devices(None) == []


def test_safe_name_handles_dots_hidden_and_very_long_names():
    assert safe_name("..") == "file"
    assert safe_name("   ") == "file"
    assert safe_name(".hidden") == "_hidden"
    long_name = safe_name("a" * 300 + ".txt")
    assert len(long_name) <= 200


def test_multipart_without_a_boundary_is_rejected():
    from tailshare.multipart import MultipartError
    with pytest.raises(MultipartError):
        parse_multipart(b"whatever", "text/plain")
    with pytest.raises(MultipartError):
        parse_multipart(b"", "")


def test_multipart_with_an_empty_body_has_no_parts():
    fields, files = parse_multipart(b"", "multipart/form-data; boundary=xyz")
    assert fields == {} and files == []


def test_a_corrupt_sidecar_reads_as_empty(tmp_path):
    from tailshare.storage import sidecar_path
    sidecar_path(tmp_path).write_text("{not json", encoding="utf-8")
    assert sidecar_read(tmp_path) == {}
    sidecar_path(tmp_path).write_text("[1, 2]", encoding="utf-8")
    assert sidecar_read(tmp_path) == {}


def test_a_missing_config_file_falls_back_to_the_defaults(tmp_path, monkeypatch):
    from tailshare.config import load_config
    for name in ("TAILSHARE_CONFIG", "TAILSHARE_HOST", "TAILSHARE_PORT",
                 "TAILSHARE_TOKEN", "TAILSHARE_ROOT"):
        monkeypatch.delenv(name, raising=False)
    cfg = load_config(tmp_path / "does-not-exist.json")
    assert cfg["listen_host"] == "127.0.0.1"
    assert cfg["listen_port"] == 8080
    assert cfg["auth_token"] == ""


def test_environment_variables_override_the_config_file(tmp_path, monkeypatch):
    from tailshare.config import load_config
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"listen_port": 9000, "listen_host": "127.0.0.2"}),
                    encoding="utf-8")
    monkeypatch.setenv("TAILSHARE_PORT", "9100")
    cfg = load_config(path)
    assert cfg["listen_port"] == 9100
    assert cfg["listen_host"] == "127.0.0.2"


def test_match_device_with_an_empty_query_matches_nothing(service):
    assert match_device(service.devices(), "") == (None, [])
    assert match_device(service.devices(), "   ") == (None, [])
    device, candidates = match_device(service.devices(), "no-such-device")
    assert device is None and candidates == []


def test_cli_send_reports_a_missing_file(service, tmp_path, capsys):
    from tailshare.cli import cmd_send
    code = cmd_send(service, [str(tmp_path / "missing.txt")], "phone")
    assert code == 1
    assert "no such file" in capsys.readouterr().out


def test_cli_send_to_an_unknown_device_fails(service, tmp_path, capsys):
    from tailshare.cli import cmd_send
    source = tmp_path / "a.txt"
    source.write_text("x", encoding="utf-8")
    assert cmd_send(service, [str(source)], "no-such-device") == 3
    assert "no device called" in capsys.readouterr().err


def test_upload_without_a_file_is_rejected(client):
    body, content_type = multipart_body({"targets": "phone"}, [])
    request = urllib.request.Request(f"{client}/api/upload", data=body,
                                     headers={"Content-Type": content_type})
    with pytest.raises(urllib.error.HTTPError) as excinfo:
        urllib.request.urlopen(request, timeout=10)
    assert excinfo.value.code == 400


def test_upload_that_is_not_multipart_is_rejected(client):
    request = urllib.request.Request(f"{client}/api/upload", data=b"plain",
                                     headers={"Content-Type": "text/plain"})
    with pytest.raises(urllib.error.HTTPError) as excinfo:
        urllib.request.urlopen(request, timeout=10)
    assert excinfo.value.code == 400


def test_upload_to_an_unknown_device_is_rejected(client):
    body, content_type = multipart_body({"targets": "no-such-device"},
                                         [("files", "a.txt", b"x")])
    request = urllib.request.Request(f"{client}/api/upload", data=body,
                                     headers={"Content-Type": content_type})
    with pytest.raises(urllib.error.HTTPError) as excinfo:
        urllib.request.urlopen(request, timeout=10)
    assert excinfo.value.code == 400


def test_an_unknown_route_is_404(client):
    assert _status(client, "/api/nope")[0] == 404


def test_static_files_cannot_escape_the_web_folder(client):
    assert _status(client, "/static/../tailshare/config.py")[0] == 404
    assert _status(client, "/static/%2e%2e/tailshare/config.py")[0] == 404


@pytest.fixture
def token_client(config):
    from tailshare.server import make_server
    from tailshare.service import Service
    import threading

    cfg = dict(config, auth_token="test-token")
    svc = Service(cfg, status_fn=lambda c: FAKE_STATUS)
    httpd = make_server(cfg, svc=svc, host="127.0.0.1", port=0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}"
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_a_configured_token_is_required(token_client):
    assert _status(token_client, "/api/devices")[0] == 403
    assert _status(token_client, "/api/devices", {"X-Auth-Token": "wrong"})[0] == 403
    assert _status(token_client, "/api/devices", {"X-Auth-Token": "test-token"})[0] == 200
    assert _status(token_client, "/api/devices?token=test-token")[0] == 200


def test_receiver_ignores_a_missing_folder(service, tmp_path):
    assert scan_folder(tmp_path / "missing", set(), service.events) == []


def test_receiver_waits_for_a_file_that_is_still_being_written(service):
    folder = service.layout.received
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "fresh.txt").write_text("half", encoding="utf-8")
    known = set()
    assert scan_folder(folder, known, service.events) == []
    assert known == set()
