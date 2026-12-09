"""Configuration loading.

Values come from (in increasing priority): built-in defaults, a JSON config
file, then environment variables.  Nothing here is machine specific, every
default is safe to run as-is.
"""
import json
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

DEFAULTS = {
    # Web service
    "listen_host": "127.0.0.1",
    "listen_port": 8080,
    # Shared token for the HTTP API. Empty means "no auth" (fine for localhost).
    "auth_token": "",
    # Folders. Relative paths are resolved against the home directory.
    "share_root": "~/.tailshare/files",
    "received_folder_name": "received",
    "shared_folder_name": "shared",
    "staging_folder_name": "staging",
    "data_dir": "~/.tailshare/data",
    "log_dir": "~/.tailshare/logs",
    # Device display names: {"<tailscale-host>": "My phone"}
    "device_names": {},
    # Push received files to the target device with "tailscale file cp".
    "push_to_other_devices": True,
    "tailscale_exe": "tailscale",
    # How many entries the local event log keeps.
    "event_log_max": 1000,
}


def _expand(value):
    p = Path(os.path.expandvars(str(value)))
    return p.expanduser()


def _merge(base, over):
    out = dict(base)
    for key, val in (over or {}).items():
        if isinstance(val, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], val)
        else:
            out[key] = val
    return out


def load_config(path=None):
    """Return the effective configuration as a plain dict."""
    path = path or os.environ.get("TAILSHARE_CONFIG") or (BASE_DIR / "config.json")
    data = {}
    p = Path(path)
    if p.is_file():
        with open(p, encoding="utf-8") as fh:
            data = json.load(fh)
    cfg = _merge(DEFAULTS, data)

    if os.environ.get("TAILSHARE_HOST"):
        cfg["listen_host"] = os.environ["TAILSHARE_HOST"]
    if os.environ.get("TAILSHARE_PORT"):
        cfg["listen_port"] = int(os.environ["TAILSHARE_PORT"])
    if os.environ.get("TAILSHARE_TOKEN") is not None:
        cfg["auth_token"] = os.environ["TAILSHARE_TOKEN"]
    if os.environ.get("TAILSHARE_ROOT"):
        cfg["share_root"] = os.environ["TAILSHARE_ROOT"]

    cfg["share_root"] = str(_expand(cfg["share_root"]))
    cfg["data_dir"] = str(_expand(cfg["data_dir"]))
    cfg["log_dir"] = str(_expand(cfg["log_dir"]))
    return cfg
