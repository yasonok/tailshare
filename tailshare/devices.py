"""Device list built from the status output of a private-network client.

The reference implementation talks to Tailscale (``tailscale status --json``).
Everything that touches the outside world goes through :func:`fetch_status`,
so tests can feed their own JSON in and never need the real client.
"""
import json
import os
import subprocess
import time

CREATE_NO_WINDOW = 0x08000000


def run_tailscale(exe, args, timeout=30):
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = CREATE_NO_WINDOW
    return subprocess.run([exe, *args], capture_output=True, timeout=timeout, **kwargs)


def fetch_status(exe="tailscale"):
    """Read the status document. Returns an empty dict when the client is
    not installed or not reachable."""
    try:
        result = run_tailscale(exe, ["status", "--json"])
        return json.loads(result.stdout.decode("utf-8", "replace"))
    except Exception:
        return {}


def _label(node):
    dns = (node.get("DNSName") or "").rstrip(".")
    if dns:
        return dns.split(".")[0].lower()
    return (node.get("HostName") or "unknown").lower()


def _kind(node, is_self):
    if is_self:
        return "computer"
    system = (node.get("OS") or "").lower()
    if system in ("ios", "android"):
        return "phone"
    return "computer"


def parse_devices(status, cfg=None):
    """Turn a status document into a list of device dicts.

    Only nodes owned by the same account as the local node are listed.
    """
    cfg = cfg or {}
    if not status:
        return []
    self_node = status.get("Self") or {}
    owner = self_node.get("UserID")
    names = {str(k).lower(): v for k, v in (cfg.get("device_names") or {}).items()}
    peers = list((status.get("Peer") or {}).values())
    out = []
    for node, is_self in [(self_node, True)] + [(p, False) for p in peers]:
        if owner is not None and node.get("UserID") != owner:
            continue
        if node.get("Tags"):
            continue
        label = _label(node)
        out.append({
            "id": label,
            "name": names.get(label) or (node.get("HostName") or label),
            "os": node.get("OS") or "",
            "kind": _kind(node, is_self),
            "online": bool(node.get("Online")) or is_self,
            "is_self": is_self,
            "ips": list(node.get("TailscaleIPs") or []),
        })
    out.sort(key=lambda d: (not d["is_self"], d["kind"] != "phone", not d["online"], d["id"]))
    return out


_CACHE = {"at": 0.0, "data": None}


def get_devices(cfg, max_age=10.0, status_fn=None):
    """Cached device list. ``status_fn`` bypasses the cache (used by tests)."""
    now = time.time()
    if status_fn is None and _CACHE["data"] is not None and now - _CACHE["at"] < max_age:
        return _CACHE["data"]
    status = (status_fn or (lambda cfg: fetch_status(cfg.get("tailscale_exe", "tailscale"))))(cfg)
    devices = parse_devices(status, cfg)
    if status_fn is None:
        _CACHE.update(at=now, data=devices)
    return devices


def device_by_ip(devices, ip):
    """Find the device that owns an address."""
    if not ip:
        return None
    ip = ip.strip().strip("[]")
    for device in devices:
        if ip in (device.get("ips") or []):
            return device
    return None
