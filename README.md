# BANDSCOPE — Real-Time Bandwidth & Protocol Dashboard

Two pieces:

- **`tshark_backend.py`** — runs `tshark` as a subprocess, aggregates bytes/sec,
  per-protocol breakdown, and top talkers every second, and streams the result
  over a WebSocket.
- **`dashboard.html`** — a single-file browser dashboard (no build step) that
  connects to that WebSocket and draws a live oscilloscope-style bandwidth
  trace, protocol mix bars, and a top-talkers table. Open it directly with
  `file://` or serve it — either works.

If you open `dashboard.html` before starting the backend, it automatically
renders **demo data** after a 3-second timeout so you can see the layout
immediately. Click **Connect** once the backend is running to switch to live
capture.

## 1. Install prerequisites

```bash
# Wireshark/tshark (pick your platform)
sudo apt install tshark          # Debian/Ubuntu
brew install wireshark           # macOS
# Windows: install Wireshark, which bundles tshark + Npcap

# Python dependency
pip install "websockets>=11"
```

## 2. Find your capture interface

```bash
tshark -D
```

This lists interfaces like `eth0`, `en0`, `Wi-Fi`, or `\Device\NPF_{...}`.

## 3. Run the backend

```bash
sudo python3 tshark_backend.py --interface eth0
```

Useful flags:

| Flag | Default | Purpose |
|---|---|---|
| `--interface, -i` | required | interface to capture on |
| `--port` | 8765 | WebSocket port |
| `--interval` | 1.0 | seconds between broadcast snapshots |
| `--filter` | none | BPF capture filter, e.g. `"tcp or udp"`, `"port 443"` |

The server logs to stderr, e.g.:

```
[tshark] launching: tshark -i eth0 -l -n -T fields ...
[server] WebSocket listening on ws://localhost:8765
[server] client connected (1 total)
```

## 4. Open the dashboard

Open `dashboard.html` in any browser, confirm the address field reads
`ws://localhost:8765` (matches `--port` above), and click **Connect**. The
LED turns green and the badge switches from `DEMO DATA` to `LIVE`.

## Permissions

Live packet capture normally requires elevated privileges:

- **Linux**: run with `sudo`, or avoid sudo entirely by granting your user
  capture capabilities once:
  `sudo setcap cap_net_raw,cap_net_admin=eip $(which dumpcap)` and add your
  user to the `wireshark` group.
- **macOS**: run with `sudo`, or install ChmodBPF (comes with Wireshark) to
  allow capture without sudo.
- **Windows**: run your terminal as Administrator; Npcap must be installed.

## How the data flows

1. `tshark -T fields ...` emits one tab-separated line per packet:
   frame length, resolved protocol name, and source address.
2. A background thread parses each line and updates in-memory counters
   behind a lock (bytes/protocol, bytes/talker, packet count).
3. Once per `--interval` seconds, the asyncio broadcaster snapshots and
   resets those counters, computes bits-per-second, and pushes a JSON
   message to every connected WebSocket client.
4. The browser keeps a rolling 90-second window of bandwidth samples,
   redraws the canvas trace, protocol bars, and talkers table on each
   message, and falls back to synthetic demo data if the socket drops.

## Customizing

- **Aggregate by src+dst pair instead of src only**: change the `record()`
  call in `tshark_backend.py` to key on `f"{src}->{dst}"` and add `-e ip.dst
  -e ipv6.dst` to the tshark field list.
- **Filter noisy protocols**: pass `--filter` to tshark (capture-time) or
  filter the `protocols` dict client-side in `renderProtocols()`.
- **Longer history / different refresh rate**: adjust `HISTORY_LEN` in
  `dashboard.html` and `--interval` on the backend — keep them roughly
  proportional so the scope always shows the same time span.
- **Multiple interfaces at once**: run one backend process per interface on
  different ports, and add a second `<input>`/connection in the dashboard,
  or extend the backend to accept a comma-separated `--interface` list and
  tag each snapshot with its source interface.

## Troubleshooting

- **"tshark: command not found"** — it's not on PATH; reinstall Wireshark
  or add its install directory to PATH.
- **No packets showing up** — check you picked the right interface (`tshark
  -D`), and that you have capture permissions (see above).
- **Dashboard stuck on "DEMO DATA"** — the WebSocket didn't connect within
  3 seconds. Check the backend is running, the port matches, and no
  firewall is blocking `localhost:8765`.
