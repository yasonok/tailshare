"""Command line interface: send files, list devices, show the event log."""
import argparse
import os
import sys
import tempfile
import zipfile
from pathlib import Path

from .config import load_config
from .service import Service


def normalize(text):
    return (str(text).lower().replace(" ", "").replace("-", "")
            .replace("_", "").replace("'", ""))


def match_device(devices, query):
    """Find one device by id or display name.

    Returns ``(device, candidates)``.  ``device`` is ``None`` when the query
    is empty or ambiguous.
    """
    needle = normalize(query)
    if not needle:
        return None, []
    exact = [d for d in devices if needle in (normalize(d["id"]), normalize(d["name"]))]
    if len(exact) == 1:
        return exact[0], []
    partial = [d for d in devices
               if needle in normalize(d["id"]) or needle in normalize(d["name"])]
    if len(partial) == 1:
        return partial[0], []
    return None, partial


def zip_folder(folder, tmpdir):
    folder = Path(folder)
    target = Path(tmpdir) / (folder.name + ".zip")
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
        for root, _, files in os.walk(folder):
            for name in files:
                full = Path(root) / name
                archive.write(full, full.relative_to(folder.parent))
    return target


def cmd_list(svc):
    devices = svc.devices()
    print(f"{'NAME':<24}{'ID':<28}{'STATE':<10}FOLDER")
    for device in devices:
        mark = " (this one)" if device.get("is_self") else ""
        state = "online" if device.get("online") else "offline"
        print(f"{str(device['name']) + mark:<24}{device['id']:<28}{state:<10}"
              f"{svc.folder_label(device)}")
    return 0


def cmd_where(svc, limit=20):
    events = svc.events.recent(limit)
    if not events:
        print("nothing received yet.")
        return 0
    for event in events:
        when = str(event.get("at", ""))[:19].replace("T", " ")
        print(f"{when}  [{event.get('channel')}] {event.get('sender_name')} -> "
              f"{event.get('target_name')}  {event.get('path')}")
    return 0


def cmd_send(svc, items, query):
    devices = svc.devices()
    target, candidates = match_device(devices, query)
    if target is None:
        if candidates:
            print("more than one device matches, be more specific:", file=sys.stderr)
            for device in candidates:
                print(f"  {device['name']} ({device['id']})", file=sys.stderr)
        else:
            print(f"no device called '{query}'. Try 'list' to see them.", file=sys.stderr)
        return 3
    me = svc.self_device()
    if target["id"] == me["id"]:
        print("cannot send to the local device.", file=sys.stderr)
        return 3
    failures = 0
    lines = []
    with tempfile.TemporaryDirectory(dir=str(svc.layout.data)) as tmp:
        for item in items:
            source = Path(item)
            if not source.exists():
                lines.append(f"[failed] {item}: no such file")
                failures += 1
                continue
            zipped = source.is_dir()
            payload = zip_folder(source, tmp) if zipped else source
            try:
                results = svc.deliver(str(payload), payload.name, [target], me,
                                      channel="cli", move=False)
            except Exception as exc:
                lines.append(f"[failed] {source.name}: {type(exc).__name__}: {exc}")
                failures += 1
                continue
            for result in results:
                if not result.get("ok"):
                    lines.append(f"[failed] {source.name} -> {target['name']}: "
                                 f"{result.get('error')}")
                    failures += 1
                    continue
                extra = ""
                if target.get("online") and svc.cfg.get("push_to_other_devices", True):
                    state = svc.push(target, result["path"], channel="cli")
                    extra = (", pushed" if state.get("status") == "pushed"
                             else f", not pushed: {state.get('error')}")
                    if state.get("status") != "pushed":
                        failures += 1
                note = " (zipped)" if zipped else ""
                lines.append(f"[ok] {source.name}{note} -> {target['name']}: "
                             f"{result['path']}{extra}")
    print("\n".join(lines))
    return 1 if failures else 0


def build_parser():
    parser = argparse.ArgumentParser(
        prog="tailshare",
        description="Share files with your own devices over a private network.")
    parser.add_argument("--config", help="path to the JSON config file")
    sub = parser.add_subparsers(dest="command")

    serve = sub.add_parser("serve", help="run the web service")
    serve.add_argument("--host", help="interface to bind (default from config)")
    serve.add_argument("--port", type=int, help="port to bind (default from config)")

    send = sub.add_parser("send", help="send files to a device")
    send.add_argument("items", nargs="+", help="files to send, the last one is the device")

    sub.add_parser("list", help="list the devices")
    sub.add_parser("where", help="show recent transfers")
    sub.add_parser("watch", help="watch the received folder and log new files")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    cfg = load_config(getattr(args, "config", None))
    svc = Service(cfg)
    try:
        if args.command == "serve":
            from .server import serve
            serve(cfg, host=args.host, port=args.port)
            return 0
        if args.command == "list":
            return cmd_list(svc)
        if args.command == "where":
            return cmd_where(svc)
        if args.command == "watch":
            from .receiver import watch
            watch(cfg, svc)
            return 0
        if args.command == "send":
            items = list(args.items)
            if len(items) < 2:
                parser.print_usage()
                print("give the files and the device, for example: "
                      "tailshare send report.pdf phone")
                return 2
            query = items.pop()
            return cmd_send(svc, items, query)
    except Exception as exc:
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
