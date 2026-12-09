"""Watch the received folder and record files that arrive from outside.

This is the piece that notices files dropped in by a peer (a file transfer
from another device, or a file the user copied there by hand).
"""
import logging
import os
import time

from .storage import is_visible, now_iso, sidecar_update

log = logging.getLogger("tailshare.receiver")


def scan_folder(folder, known_paths, events, sender_name="another device"):
    """Record every new file in ``folder``.

    Returns the list of newly recorded file names.
    """
    new_files = []
    if not os.path.isdir(folder):
        return new_files
    for entry in os.scandir(folder):
        if not entry.is_file() or not is_visible(entry.name):
            continue
        if entry.path in known_paths:
            continue
        stat = entry.stat()
        if time.time() - stat.st_mtime < 1:
            continue          # still being written
        known_paths.add(entry.path)
        events.add(target="self", target_name="this device", sender="external",
                   sender_name=sender_name, channel="folder", filename=entry.name,
                   path=entry.path, size=stat.st_size, source="local")
        sidecar_update(folder, entry.name, **{"from": "external", "from_name": sender_name,
                                              "channel": "folder", "at": now_iso(),
                                              "size": stat.st_size})
        log.info("new file: %s", entry.path)
        new_files.append(entry.name)
    return new_files


def watch(cfg, svc=None, interval=2.0, iterations=None):
    """Poll the received folder forever (or for ``iterations`` rounds)."""
    from .service import Service
    svc = svc or Service(cfg)
    folder = svc.layout.received
    known = {event.get("path") for event in svc.events.all()}
    count = 0
    while iterations is None or count < iterations:
        try:
            scan_folder(folder, known, svc.events)
        except Exception as exc:  # pragma: no cover - defensive
            log.warning("scan failed: %s", exc)
        count += 1
        if iterations is None or count < iterations:
            time.sleep(interval)
    return known


def main():  # pragma: no cover - entry point
    import logging as _logging
    from .config import load_config
    _logging.basicConfig(level=_logging.INFO,
                         format="%(asctime)s %(levelname)s %(name)s %(message)s")
    cfg = load_config()
    watch(cfg)


if __name__ == "__main__":  # pragma: no cover
    main()
