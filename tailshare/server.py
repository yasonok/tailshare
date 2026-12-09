"""The small web service (standard library only).

It listens on the loopback interface by default.  Put it behind whatever
you already use for private networking (a reverse proxy, a tunnel, a private
network proxy) - the service itself never exposes itself to the internet.
"""
import json
import logging
import mimetypes
import os
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .multipart import MultipartError, parse_multipart
from .service import Service
from .storage import is_visible, make_id, mtime_iso, parse_id, sidecar_read, sidecar_update

log = logging.getLogger("tailshare.server")

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
CHUNK = 1024 * 1024


def _disposition(name, inline=False):
    quoted = urllib.parse.quote(name)
    ascii_name = name.encode("ascii", "replace").decode().replace('"', "_").replace("?", "_")
    kind = "inline" if inline else "attachment"
    return f'{kind}; filename="{ascii_name}"; filename*=UTF-8\'\'{quoted}'


class TailShareHandler(BaseHTTPRequestHandler):
    """Request handler. One instance per request, so keep state on the app."""

    server_version = "TailShare"
    protocol_version = "HTTP/1.1"

    # ------------------------------------------------------------ helpers
    @property
    def svc(self):
        return self.server.svc

    def log_message(self, fmt, *args):  # noqa: A003 - stdlib hook
        log.info("%s %s", self.address_string(), fmt % args)

    def _json(self, payload, status=200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _error(self, status, message):
        self._json({"ok": False, "error": message}, status=status)

    def _authorized(self, query):
        expected = (self.svc.cfg.get("auth_token") or "").strip()
        if not expected:
            return True
        given = self.headers.get("X-Auth-Token") or (query.get("token", [None])[0] or "")
        return given == expected

    def _read_body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return b""
        chunks, remaining = [], length
        while remaining > 0:
            chunk = self.rfile.read(min(CHUNK, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)

    # --------------------------------------------------------------- GET
    def do_GET(self):  # noqa: N802 - stdlib hook
        parsed = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(parsed.query)
        path = parsed.path
        if not self._authorized(query):
            return self._error(403, "bad token")
        try:
            if path in ("/", "/index.html"):
                return self._static("index.html")
            if path.startswith("/static/"):
                return self._static(path[len("/static/"):])
            if path == "/api/health":
                return self._json({"ok": True, "pid": os.getpid()})
            if path == "/api/devices":
                return self._json({"devices": self.svc.devices()})
            if path == "/api/inbox":
                return self._inbox(query)
            if path == "/api/events":
                limit = min(int(query.get("limit", ["20"])[0]), 200)
                return self._json({"events": self.svc.events.recent(limit)})
            if path.startswith("/api/download/"):
                return self._download(path[len("/api/download/"):], query)
            return self._error(404, "not found")
        except Exception as exc:  # pragma: no cover - defensive
            log.exception("GET %s failed", path)
            return self._error(500, f"{type(exc).__name__}: {exc}")

    def _static(self, name):
        target = (WEB_DIR / name).resolve()
        if WEB_DIR.resolve() not in target.parents or not target.is_file():
            return self._error(404, "not found")
        data = target.read_bytes()
        ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", f"{ctype}; charset=utf-8" if ctype.startswith("text/")
                         else ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _inbox(self, query):
        device_id = query.get("device", [None])[0]
        devices = self.svc.devices()
        device = next((d for d in devices if d["id"] == device_id), None) if device_id else None
        if device is None:
            device = self.svc.self_device()
        folder = self.svc.layout.inbox_for(device)
        sidecar = sidecar_read(folder)
        files = []
        for entry in _list_folder(folder):
            record = sidecar.get(entry["name"]) or {}
            item = dict(entry)
            item["id"] = make_id(_source_for(self.svc, device),
                                 _relative_for(device, entry["name"]))
            item["download_url"] = f"/api/download/{item['id']}"
            item["mtime"] = mtime_iso(entry["mtime"])
            item.update(_status_fields(record, device))
            files.append(item)
        return self._json({"device": device["id"], "folder": str(folder), "files": files})

    def _download(self, file_id, query):
        try:
            source, parts = parse_id(urllib.parse.unquote(file_id))
        except Exception:
            return self._error(404, "unknown file id")
        folder = self._resolve_folder(source, parts)
        if folder is None:
            return self._error(404, "unknown file id")
        path = folder / parts[-1]
        try:
            path = path.resolve()
        except OSError:
            return self._error(404, "unknown file id")
        if not str(path).startswith(str(folder.resolve())) or not path.is_file():
            return self._error(404, "unknown file id")
        if not is_visible(path.name):
            return self._error(404, "unknown file id")
        data = path.read_bytes()
        inline = query.get("inline", ["0"])[0] == "1"
        self.send_response(200)
        self.send_header("Content-Type", mimetypes.guess_type(path.name)[0] or "application/octet-stream")
        self.send_header("Content-Disposition", _disposition(path.name, inline))
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)
        sidecar_update(folder, path.name,
                       add_download={"by": "web", "at": _now()})
        return None

    def _resolve_folder(self, source, parts):
        layout = self.svc.layout
        if source == "received":
            return layout.received
        if source == "shared":
            return layout.shared
        if source == "staging":
            return layout.staging / parts[0]
        return None

    # -------------------------------------------------------------- POST
    def do_POST(self):  # noqa: N802 - stdlib hook
        parsed = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(parsed.query)
        if not self._authorized(query):
            return self._error(403, "bad token")
        try:
            if parsed.path == "/api/upload":
                return self._upload()
            return self._error(404, "not found")
        except Exception as exc:  # pragma: no cover - defensive
            log.exception("POST %s failed", parsed.path)
            return self._error(500, f"{type(exc).__name__}: {exc}")

    def _upload(self):
        body = self._read_body()
        content_type = self.headers.get("Content-Type", "")
        try:
            fields, files = parse_multipart(body, content_type)
        except MultipartError as exc:
            return self._error(400, str(exc))
        if not files:
            return self._error(400, "no file in the request")
        targets = [t.strip() for t in (fields.get("targets") or "").split(",") if t.strip()]
        if not targets:
            return self._error(400, "no target device selected")
        devices = self.svc.devices()
        chosen = [d for d in devices if d["id"] in targets]
        if not chosen:
            return self._error(400, "unknown target device")
        me = self.svc.self_device()
        if any(d["id"] == me["id"] for d in chosen):
            return self._error(400, "cannot send to the local device")
        incoming = self.svc.layout.data / "incoming"
        incoming.mkdir(parents=True, exist_ok=True)
        results = []
        for item in files:
            tmp = incoming / (uuid.uuid4().hex + ".part")
            tmp.write_bytes(item["data"])
            try:
                results += self.svc.deliver(str(tmp), item["filename"], chosen, me,
                                            channel="web", move=True)
            finally:
                if tmp.exists():
                    tmp.unlink()
        return self._json({"ok": all(r.get("ok") for r in results), "results": results})


def _now():
    from .storage import now_iso
    return now_iso()


def _status_fields(record, device):
    from .storage import file_status
    status = file_status(record)
    status["downloaded"] = bool(status.get("downloaded"))
    return status


def _source_for(svc, device):
    if device.get("id") == "shared":
        return "shared"
    if device.get("is_self"):
        return "received"
    return "staging"


def _relative_for(device, name):
    if device.get("id") == "shared":
        return name
    if device.get("is_self"):
        return name
    return f"{device['id']}/{name}"


def _list_folder(folder):
    from .storage import list_files
    return list_files(folder)


def make_server(cfg, svc=None, host=None, port=None):
    """Create (but do not start) the HTTP server."""
    service = svc or Service(cfg)
    httpd = ThreadingHTTPServer((host or cfg.get("listen_host", "127.0.0.1"),
                                 int(port if port is not None else cfg.get("listen_port", 8080))),
                                TailShareHandler)
    httpd.svc = service
    httpd.daemon_threads = True
    return httpd


def serve(cfg, host=None, port=None):
    httpd = make_server(cfg, host=host, port=port)
    log.info("listening on %s:%s", httpd.server_address[0], httpd.server_address[1])
    try:
        httpd.serve_forever()
    finally:
        httpd.server_close()
    return httpd
