"""Folder layout, safe file names, the per-folder sidecar and the event log."""
import base64
import json
import os
import re
import time
import uuid
from datetime import datetime
from pathlib import Path

SIDECAR = ".tailshare.json"
HIDDEN_PREFIXES = (".", "~$")
HIDDEN_NAMES = {"desktop.ini", "thumbs.db", "#recycle", "@eadir"}

_BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def now_iso():
    return datetime.now().astimezone().isoformat(timespec="seconds")


# ---------------------------------------------------------------- file names
def safe_name(name):
    """Turn an arbitrary (possibly hostile) name into a plain file name."""
    name = os.path.basename(str(name).replace("\\", "/"))
    name = _BAD_CHARS.sub("_", name).strip().rstrip(". ")
    if not name or name in (".", ".."):
        name = "file"
    if name.lower() in HIDDEN_NAMES or name.startswith(HIDDEN_PREFIXES):
        name = "_" + name.lstrip(".")
    return name[:200]


def is_visible(name):
    """True for files we are willing to show or serve."""
    low = name.lower()
    return not (name.startswith(HIDDEN_PREFIXES)
                or low in HIDDEN_NAMES
                or low.endswith((".part", ".lock", ".tmp")))


def candidate_names(name):
    stem, ext = os.path.splitext(name)
    yield name
    i = 1
    while True:
        yield f"{stem} ({i}){ext}"
        i += 1


def reserve_unique(folder, name):
    """Create an empty file with a free name. Existing files are never overwritten."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    for cand in candidate_names(safe_name(name)):
        path = folder / cand
        try:
            fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.close(fd)
            return path
        except FileExistsError:
            continue
    raise RuntimeError(f"cannot find a free name for {name!r}")


def list_files(folder):
    """Visible files in a folder, newest first."""
    folder = Path(folder)
    if not folder.is_dir():
        return []
    out = []
    for entry in os.scandir(folder):
        if entry.is_file() and is_visible(entry.name):
            st = entry.stat()
            out.append({"name": entry.name, "size": st.st_size, "mtime": st.st_mtime})
    out.sort(key=lambda item: item["mtime"], reverse=True)
    return out


# ------------------------------------------------------------------- layout
class Layout:
    """Where files live on disk."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.root = Path(cfg["share_root"])
        self.received = self.root / cfg["received_folder_name"]
        self.shared = self.root / cfg["shared_folder_name"]
        self.staging = self.root / cfg["staging_folder_name"]
        self.data = Path(cfg["data_dir"])

    def ensure(self):
        for path in (self.received, self.shared, self.staging, self.data):
            path.mkdir(parents=True, exist_ok=True)
        return self

    def inbox_for(self, device):
        """Local folder that collects files for the given device.

        ``device`` is either a device dict or the special id ``"shared"``.
        """
        if device == "shared" or (isinstance(device, dict) and device.get("id") == "shared"):
            return self.shared
        if isinstance(device, dict) and device.get("is_self"):
            return self.received
        return self.staging / safe_name(device["id"])

    def allowed_roots(self):
        return [self.received, self.shared, self.staging]


# ------------------------------------------------------------------ sidecar
def sidecar_path(folder):
    return Path(folder) / SIDECAR


def sidecar_read(folder):
    path = sidecar_path(folder)
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, ValueError):
        return {}


def sidecar_update(folder, filename, **fields):
    """Merge fields into the record of one file. Never touches other records."""
    path = sidecar_path(folder)
    data = sidecar_read(folder)
    record = dict(data.get(filename) or {})
    for key, value in fields.items():
        if key == "add_download":
            record.setdefault("downloads", []).append(value)
        else:
            record[key] = value
    data[filename] = record
    tmp = path.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)
    return record


def file_status(record):
    record = record or {}
    push = record.get("push") or {}
    downloads = record.get("downloads") or []
    return {
        "push_status": push.get("status"),
        "push_error": push.get("error"),
        "downloaded": bool(downloads),
        "downloaded_at": (downloads[-1].get("at") if downloads else None),
        "from": record.get("from"),
        "from_name": record.get("from_name"),
        "channel": record.get("channel"),
        "received_at": record.get("at"),
    }


# --------------------------------------------------------------------- ids
def make_id(source, relative):
    """Opaque id for a file inside one of the known folders."""
    raw = f"{source}|{relative}".encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def parse_id(file_id):
    """Inverse of :func:`make_id`.

    Raises ``ValueError`` for anything that tries to escape the allowed
    folders (``..``, absolute paths, empty parts, too many parts).
    """
    padding = "=" * (-len(file_id) % 4)
    raw = base64.urlsafe_b64decode(file_id + padding).decode("utf-8")
    source, relative = raw.split("|", 1)
    relative = relative.replace("\\", "/")
    parts = relative.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ValueError("bad file id")
    if len(parts) > 2 or source not in ("received", "shared", "staging"):
        raise ValueError("bad file id")
    return source, parts


# --------------------------------------------------------------- event log
class EventLog:
    """Small append-only log of what happened (upload, push, download)."""

    def __init__(self, layout, max_items=1000):
        self.path = layout.data / "events.json"
        self.max_items = max_items

    def _read(self):
        try:
            with open(self.path, encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, list) else []
        except (FileNotFoundError, ValueError):
            return []

    def add(self, **record):
        record.setdefault("id", uuid.uuid4().hex[:12])
        record.setdefault("at", now_iso())
        items = self._read()
        items.append(record)
        items = items[-self.max_items:]
        tmp = self.path.with_suffix(".json.tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(items, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)
        return record

    def all(self):
        return self._read()

    def recent(self, limit=20, target=None):
        items = self._read()
        if target:
            items = [i for i in items if i.get("target") == target]
        return list(reversed(items))[:limit]

    def get(self, record_id):
        for item in self._read():
            if item.get("id") == record_id:
                return item
        return None


def mtime_iso(stamp):
    return time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(stamp))
