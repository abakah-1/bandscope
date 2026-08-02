#!/usr/bin/env python3
"""
tshark_backend.py — Captures live traffic with tshark and streams
bandwidth / protocol / top-talker stats to WebSocket clients once
per second (configurable) so a browser dashboard can visualize it
in real time.

Requires:
    - tshark installed and on PATH (part of the Wireshark install)
    - Python 3.9+
    - pip install "websockets>=11"
    - Permission to capture on the chosen interface (root / sudo on
      Linux and macOS, "Npcap" + admin on Windows, or add your user
      to the `wireshark`/`pcap` group so you don't need sudo)

Usage:
    sudo python3 tshark_backend.py --interface eth0
    sudo python3 tshark_backend.py --interface en0 --port 8765 --interval 1
    sudo python3 tshark_backend.py --interface eth0 --filter "tcp or udp"

Then open dashboard.html in a browser and point it at
ws://localhost:8765 (this is the default).
"""

import argparse
import asyncio
import json
import subprocess
import sys
import threading
import time
from collections import deque, defaultdict

import websockets


class Aggregator:
    """Thread-safe bucket for the current interval's traffic stats."""

    def __init__(self, history_len=300):
        self.lock = threading.Lock()
        self.bytes_this_interval = 0
        self.packets_this_interval = 0
        self.protocol_bytes = defaultdict(int)
        self.talker_bytes = defaultdict(int)
        self.history = deque(maxlen=history_len)

    def record(self, length, protocol, src):
        with self.lock:
            self.bytes_this_interval += length
            self.packets_this_interval += 1
            self.protocol_bytes[protocol] += length
            if src:
                self.talker_bytes[src] += length

    def snapshot_and_reset(self):
        with self.lock:
            snap = {
                "bytes": self.bytes_this_interval,
                "packets": self.packets_this_interval,
                "protocols": dict(self.protocol_bytes),
                "talkers": dict(self.talker_bytes),
            }
            self.bytes_this_interval = 0
            self.packets_this_interval = 0
            self.protocol_bytes.clear()
            self.talker_bytes.clear()
        self.history.append(snap)
        return snap


def tshark_reader(interface, agg: Aggregator, bpf_filter=None):
    """Runs tshark as a subprocess forever, feeding each packet into agg.
    Meant to run in a background thread."""
    cmd = [
        "tshark", "-i", interface, "-l", "-n",
        "-T", "fields",
        "-e", "frame.len",
        "-e", "_ws.col.Protocol",
        "-e", "ip.src",
        "-e", "ipv6.src",
        "-E", "separator=\t",
        "-E", "occurrence=f",
    ]
    if bpf_filter:
        cmd += ["-f", bpf_filter]

    print(f"[tshark] launching: {' '.join(cmd)}", file=sys.stderr)
    try:
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, bufsize=1,
        )
    except FileNotFoundError:
        print("[tshark] ERROR: 'tshark' not found on PATH. Install Wireshark/tshark first.", file=sys.stderr)
        return

    for line in proc.stdout:
        parts = line.rstrip("\n").split("\t")
        if len(parts) < 3:
            continue
        try:
            length = int(parts[0]) if parts[0] else 0
        except ValueError:
            continue
        protocol = parts[1] or "UNKNOWN"
        # parts[2] = ip.src, parts[3] = ipv6.src (whichever is present)
        src = parts[2] or (parts[3] if len(parts) > 3 else "")
        agg.record(length, protocol, src)

    err = proc.stderr.read()
    if err:
        print(f"[tshark] stderr: {err}", file=sys.stderr)
    print("[tshark] process ended", file=sys.stderr)


CLIENTS = set()


async def handle_client(websocket):
    CLIENTS.add(websocket)
    print(f"[server] client connected ({len(CLIENTS)} total)", file=sys.stderr)
    try:
        await websocket.wait_closed()
    finally:
        CLIENTS.discard(websocket)
        print(f"[server] client disconnected ({len(CLIENTS)} total)", file=sys.stderr)


async def broadcaster(agg: Aggregator, interval: float):
    while True:
        await asyncio.sleep(interval)
        snap = agg.snapshot_and_reset()
        payload = json.dumps({
            "timestamp": time.time(),
            "interval": interval,
            "bandwidth_bps": snap["bytes"] * 8 / interval,
            "bytes": snap["bytes"],
            "packets": snap["packets"],
            "protocols": snap["protocols"],
            "top_talkers": sorted(
                snap["talkers"].items(), key=lambda kv: -kv[1]
            )[:6],
        })
        if not CLIENTS:
            continue
        stale = []
        for ws in list(CLIENTS):
            try:
                await ws.send(payload)
            except websockets.ConnectionClosed:
                stale.append(ws)
        for ws in stale:
            CLIENTS.discard(ws)


async def main_async(args):
    agg = Aggregator()
    reader_thread = threading.Thread(
        target=tshark_reader, args=(args.interface, agg, args.filter), daemon=True
    )
    reader_thread.start()

    async with websockets.serve(handle_client, "localhost", args.port):
        print(f"[server] WebSocket listening on ws://localhost:{args.port}", file=sys.stderr)
        await broadcaster(agg, args.interval)


def main():
    parser = argparse.ArgumentParser(description="Live bandwidth/protocol dashboard backend (tshark -> WebSocket)")
    parser.add_argument("--interface", "-i", required=True, help="Capture interface, e.g. eth0, en0, 'Ethernet'")
    parser.add_argument("--port", type=int, default=8765, help="WebSocket port (default 8765)")
    parser.add_argument("--interval", type=float, default=1.0, help="Aggregation/broadcast interval in seconds (default 1.0)")
    parser.add_argument("--filter", default=None, help="Optional BPF capture filter, e.g. 'tcp or udp'")
    args = parser.parse_args()

    try:
        asyncio.run(main_async(args))
    except KeyboardInterrupt:
        print("\n[server] shutting down", file=sys.stderr)


if __name__ == "__main__":
    main()
