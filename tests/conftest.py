import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tailshare.service import Service  # noqa: E402

FAKE_STATUS = {
    "Self": {
        "UserID": 1,
        "DNSName": "desktop.example.net.",
        "HostName": "desktop",
        "OS": "windows",
        "Online": True,
        "TailscaleIPs": ["192.0.2.10"],
    },
    "Peer": {
        "peer1": {
            "UserID": 1,
            "DNSName": "phone.example.net.",
            "HostName": "phone",
            "OS": "ios",
            "Online": True,
            "TailscaleIPs": ["192.0.2.20"],
        },
        "peer2": {
            "UserID": 1,
            "DNSName": "laptop.example.net.",
            "HostName": "laptop",
            "OS": "linux",
            "Online": False,
            "TailscaleIPs": ["192.0.2.30"],
        },
    },
}


def make_config(tmp_path):
    return {
        "listen_host": "127.0.0.1",
        "listen_port": 0,
        "auth_token": "",
        "share_root": str(tmp_path / "files"),
        "received_folder_name": "received",
        "shared_folder_name": "shared",
        "staging_folder_name": "staging",
        "data_dir": str(tmp_path / "data"),
        "log_dir": str(tmp_path / "logs"),
        "device_names": {"phone": "My phone"},
        "push_to_other_devices": False,
        "tailscale_exe": "tailscale",
        "event_log_max": 100,
    }


@pytest.fixture
def config(tmp_path):
    return make_config(tmp_path)


@pytest.fixture
def service(config):
    return Service(config, status_fn=lambda cfg: FAKE_STATUS)


@pytest.fixture
def client(service):
    """A running HTTP server on 127.0.0.1 with a random port."""
    from tailshare.server import make_server
    import threading

    httpd = make_server(service.cfg, svc=service, host="127.0.0.1", port=0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        yield base
    finally:
        httpd.shutdown()
        httpd.server_close()


def multipart_body(fields, files):
    """Build a multipart/form-data body. ``files`` is a list of (name, filename, bytes)."""
    boundary = "----tailsharetest"
    parts = []
    for key, value in fields.items():
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"\r\n\r\n{value}\r\n"
            .encode("utf-8"))
    for name, filename, data in files:
        head = (f"--{boundary}\r\n"
                f"Content-Disposition: form-data; name=\"{name}\"; filename=\"{filename}\"\r\n"
                f"Content-Type: application/octet-stream\r\n\r\n").encode("utf-8")
        parts.append(head + data + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def load_json(url, **kwargs):
    import urllib.request
    with urllib.request.urlopen(url, **kwargs) as response:
        return json.loads(response.read().decode("utf-8"))
