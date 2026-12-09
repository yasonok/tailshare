# TailShare

Send files between your own devices over a private network. One small HTTP
service, one command line tool, one watcher. No accounts, no cloud, no
third-party packages at runtime.

It was built around Tailscale, but the only thing it really needs is a way to
reach the other device and a way to move a file there. The Tailscale specific
parts (`tailscale status --json`, `tailscale file cp`) sit behind two small
functions, so a different private network is a small patch, not a rewrite.

## Features

- Web UI on the loopback interface: pick a device, send files, download what
  the other side sent you.
- `tailshare send <file> <device>` from the terminal, folders are zipped on the
  fly.
- Never overwrites a file. A second file with the same name becomes
  `name (1).txt`.
- A watcher for the received folder, so files that arrive from a peer show up
  in the transfer log.
- Optional shared token for the API.
- Standard library only at runtime.

## Install

```bash
git clone https://github.com/yasonok/tailshare.git
cd tailshare
python -m venv .venv
.venv/Scripts/activate          # Windows
# source .venv/bin/activate     # macOS / Linux
pip install -r requirements.txt
```

Python 3.9 or newer. The only dependency is `pytest`, and that is only needed
to run the tests.

## Quick start

```bash
# start the web service on http://127.0.0.1:8080
python -m tailshare serve

# in another terminal
python -m tailshare list                 # what devices can I see?
python -m tailshare send report.pdf phone
python -m tailshare where                # what arrived recently
python -m tailshare watch                # log files that show up in the inbox
```

The service listens on `127.0.0.1` by default. Put it behind your own private
network (a reverse proxy, a tunnel, a network proxy) if you want to reach it
from another machine. Do not expose it to the public internet without the
token and a TLS terminator in front.

## Configuration

Settings come from a JSON file, then environment variables win. Copy
`config.example.json` to `config.json` and edit it, or export the variables
from `.env.example`.

| Key | Default | What it does |
|---|---|---|
| `listen_host` | `127.0.0.1` | interface to bind |
| `listen_port` | `8080` | port to bind |
| `auth_token` | `""` | shared token for the API, empty means no auth |
| `share_root` | `~/.tailshare/files` | where received, shared and staging folders live |
| `received_folder_name` | `received` | name of the inbox folder |
| `shared_folder_name` | `shared` | name of the shared folder |
| `staging_folder_name` | `staging` | name of the per-device staging folder |
| `data_dir` | `~/.tailshare/data` | event log and upload scratch space |
| `log_dir` | `~/.tailshare/logs` | log files |
| `device_names` | `{}` | rename devices, e.g. `{"phone": "My phone"}` |
| `push_to_other_devices` | `true` | push with `tailscale file cp` after storing |
| `tailscale_exe` | `tailscale` | path to the private network client |

Environment variables: `TAILSHARE_HOST`, `TAILSHARE_PORT`, `TAILSHARE_TOKEN`,
`TAILSHARE_ROOT`, `TAILSHARE_CONFIG`.

## HTTP API

| Method | Path | What it does |
|---|---|---|
| GET | `/api/health` | liveness check |
| GET | `/api/devices` | device list |
| GET | `/api/inbox?device=<id>` | files stored for one device |
| GET | `/api/events?limit=20` | recent transfers |
| GET | `/api/download/<id>` | download one file |
| POST | `/api/upload` | multipart upload, fields `targets` and `files` |

When `auth_token` is set, send it as the `X-Auth-Token` header or as a `token`
query parameter.

## Tests

```bash
python -m pytest -v
```

The suite runs entirely offline: the device list comes from a fake status
document, the HTTP server binds to `127.0.0.1` on a random port, and no
private network client is ever called.

## License

MIT, see [LICENSE](LICENSE).

---

## 繁體中文

TailShare 是用來在自己家裡的幾台裝置之間互傳檔案的小工具。

安裝：

```bash
git clone https://github.com/yasonok/tailshare.git
cd tailshare
python -m venv .venv
.venv/Scripts/activate
pip install -r requirements.txt
```

開始用：

```bash
python -m tailshare serve        # 開網頁服務，預設 http://127.0.0.1:8080
python -m tailshare list         # 看得到哪些裝置
python -m tailshare send a.pdf phone
python -m tailshare where        # 最近收到什麼
```

設定放在 `config.json`（可以從 `config.example.json` 複製出來改），也可以用
環境變數：`TAILSHARE_HOST`、`TAILSHARE_PORT`、`TAILSHARE_TOKEN`、
`TAILSHARE_ROOT`。檔案預設放在 `~/.tailshare/files` 底下。

測試：`python -m pytest -v`，全部在本機跑，不會連到外部網路。

授權：MIT。
