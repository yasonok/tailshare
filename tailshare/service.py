"""Shared service layer: devices, delivery and the push-to-device step."""
import logging
import os
import shutil
import time
from pathlib import Path

from . import devices as devmod
from .storage import (EventLog, Layout, now_iso, reserve_unique, safe_name,
                      sidecar_update)

log = logging.getLogger("tailshare.service")

SHARED_DEVICE = {"id": "shared", "name": "Shared", "kind": "shared",
                 "online": True, "is_self": False, "ips": [], "os": ""}


class Service:
    """Everything the web UI and the CLI need, without any transport details."""

    def __init__(self, cfg, status_fn=None, push_fn=None):
        self.cfg = cfg
        self.layout = Layout(cfg).ensure()
        self.events = EventLog(self.layout, int(cfg.get("event_log_max", 1000)))
        self.status_fn = status_fn
        self.push_fn = push_fn

    # ----------------------------------------------------------- devices
    def devices(self, include_shared=True):
        found = devmod.get_devices(self.cfg, status_fn=self.status_fn)
        out = [dict(d) for d in found]
        if include_shared:
            out.append(dict(SHARED_DEVICE))
        return out

    def self_device(self):
        for device in self.devices(include_shared=False):
            if device.get("is_self"):
                return device
        raise RuntimeError("no local device found")

    def find(self, device_id):
        for device in self.devices():
            if device["id"] == device_id:
                return device
        return None

    def folder_label(self, device):
        return str(self.layout.inbox_for(device))

    # ---------------------------------------------------------- delivery
    def deliver(self, src, filename, targets, sender, channel="web", move=False):
        """Store a file for every target device.

        ``src`` is a path on disk.  When ``move`` is true the file is moved
        instead of copied (used by the web upload path to save disk space).
        Returns one result dict per target.
        """
        filename = safe_name(filename)
        size = os.path.getsize(src)
        results = []
        moved = False
        for index, target in enumerate(targets):
            folder = self.layout.inbox_for(target)
            dst = reserve_unique(folder, filename)
            last = index == len(targets) - 1
            if move and last and not moved:
                os.replace(src, dst)
                moved = True
            else:
                shutil.copyfile(src, dst)
            record = {"from": sender["id"], "from_name": sender.get("name"),
                      "channel": channel, "at": now_iso(), "size": size}
            push_state = None
            if (target.get("kind") in ("phone", "computer")
                    and not target.get("is_self")
                    and target.get("id") != "shared"
                    and self.cfg.get("push_to_other_devices", True)):
                push_state = {"status": "not pushed", "at": now_iso()}
                if target.get("online"):
                    push_state = {"status": "queued", "at": now_iso()}
                else:
                    push_state["error"] = "device is offline, the file waits in the staging folder"
                record["push"] = push_state
            sidecar_update(folder, dst.name, **record)
            self.events.add(target=target["id"], target_name=target.get("name"),
                            sender=sender["id"], sender_name=sender.get("name"),
                            channel=channel, filename=dst.name, path=str(dst),
                            size=size, source="local")
            results.append({"target": target["id"], "target_name": target.get("name"),
                            "filename": filename, "saved_as": dst.name,
                            "path": str(dst), "ok": True,
                            "push_status": (push_state or {}).get("status"),
                            "push_error": (push_state or {}).get("error")})
        if move and not moved and os.path.exists(src):
            os.remove(src)
        return results

    # ------------------------------------------------------------- push
    def push(self, target, path, channel="web"):
        """Copy a file to a device using the private-network file transfer."""
        path = Path(path)
        address = (target.get("ips") or [None])[0]
        destination = f"{address or target['id']}:"
        started = time.time()
        runner = self.push_fn or (lambda exe, args: devmod.run_tailscale(exe, args, timeout=60))
        try:
            result = runner(self.cfg.get("tailscale_exe", "tailscale"),
                            ["file", "cp", str(path), destination])
            if getattr(result, "returncode", 1) == 0:
                state = {"status": "pushed", "at": now_iso(),
                         "seconds": round(time.time() - started, 2)}
            else:
                detail = (getattr(result, "stderr", b"") or b"").decode("utf-8", "replace").strip()
                state = {"status": "not pushed",
                         "error": detail or f"exit code {getattr(result, 'returncode', '?')}",
                         "at": now_iso()}
        except Exception as exc:  # pragma: no cover - depends on the environment
            state = {"status": "not pushed", "error": f"{type(exc).__name__}: {exc}",
                     "at": now_iso()}
        log.info("push %s -> %s: %s", path.name, destination, state.get("status"))
        sidecar_update(path.parent, path.name, push=state)
        return state
