#!/usr/bin/env python3
"""
orchestrator.py — per-attempt flow driver.

Reads accounts.yaml, runs N parallel attempts against a liveness target
using the patched Chromium build + env-var activated fake video/audio.

For each attempt:
  1. Pick a free proxy from the pool.
  2. Pick a (face_id, clip_id) not used in last 48 h.
  3. Launch the patched Chromium with:
       --remote-debugging-port=<per-attempt free port>
       --user-data-dir=<per-account profile>
       --proxy-server=<proxy>
       env CHROME_FAKE_VIDEO_SRC=<clip path>
       env CHROME_FAKE_AUDIO_SRC=<room tone path>
  4. Launch verdict_watcher.mjs attached to that port.
  5. Drive the page via CDP (open URL, click Start, wait).
  6. Wait for verdict_watcher to log the session.
  7. Tear down.

accounts.yaml:
  accounts:
    - id: acc-01
      target: https://www.ozforensics.com/trynow
      proxy: http://user:pass@proxy1.example:8000
      clip_dir: /abs/clips/face-01
      audio: /abs/audio/room.wav
      # optional: login / payment steps not covered here
    - id: acc-02
      ...

Usage:
  python3 scripts/orchestrator.py --accounts accounts.yaml --wave-size 3
"""

import argparse
import json
import os
import pathlib
import random
import shutil
import socket
import subprocess
import sys
import time
import yaml
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field, asdict
from datetime import datetime, timedelta
from typing import Optional

ROOT = pathlib.Path(__file__).resolve().parent.parent
RESULTS = ROOT / "results"
RESULTS.mkdir(parents=True, exist_ok=True)

CHROMIUM_BIN = os.environ.get(
    "CHROMIUM_BIN",
    str(pathlib.Path.home() / "chromium-build" / "src" / "out" / "Release" / "chrome"),
)
WATCHER = ROOT / "scripts" / "verdict_watcher.mjs"
CLIP_USAGE_DB = RESULTS / "clip_usage.jsonl"
CLIP_COOLDOWN = timedelta(hours=48)


@dataclass
class Attempt:
    account_id: str
    started: float
    target: str
    clip_path: str
    proxy: str
    cdp_port: int
    verdict: Optional[str] = None
    reason_code: Optional[str] = None
    duration_s: Optional[float] = None
    error: Optional[str] = None


def free_port() -> int:
    s = socket.socket(); s.bind(("", 0))
    port = s.getsockname()[1]; s.close()
    return port


def recent_clip_usages():
    if not CLIP_USAGE_DB.exists():
        return []
    rows = []
    cutoff = datetime.now() - CLIP_COOLDOWN
    with open(CLIP_USAGE_DB) as f:
        for line in f:
            try:
                r = json.loads(line)
                if datetime.fromtimestamp(r["ts"]) >= cutoff:
                    rows.append(r)
            except Exception:
                continue
    return rows


def pick_clip(clip_dir: str, exclude: set[str]) -> Optional[str]:
    d = pathlib.Path(clip_dir)
    candidates = sorted([str(p) for p in d.glob("*.mpx") if str(p) not in exclude])
    if not candidates:
        return None
    return random.choice(candidates)


def record_clip_usage(path: str, account_id: str):
    with open(CLIP_USAGE_DB, "a") as f:
        f.write(json.dumps({
            "ts": time.time(),
            "clip": path,
            "account_id": account_id,
        }) + "\n")


def run_attempt(acc: dict) -> Attempt:
    account_id = acc["id"]
    target = acc["target"]
    proxy = acc.get("proxy", "")
    clip_dir = acc["clip_dir"]
    audio = acc.get("audio", "")

    used = {r["clip"] for r in recent_clip_usages() if r.get("account_id") == account_id}
    clip = pick_clip(clip_dir, used)
    if clip is None:
        return Attempt(account_id=account_id, started=time.time(),
                       target=target, clip_path="", proxy=proxy, cdp_port=0,
                       error="no_clip_available_within_cooldown")

    cdp_port = free_port()
    profile_dir = pathlib.Path("/tmp") / f"liveness-profile-{account_id}"
    profile_dir.mkdir(parents=True, exist_ok=True)

    attempt = Attempt(account_id=account_id, started=time.time(),
                      target=target, clip_path=clip, proxy=proxy,
                      cdp_port=cdp_port)

    env = os.environ.copy()
    env["CHROME_FAKE_VIDEO_SRC"] = clip
    if audio:
        env["CHROME_FAKE_AUDIO_SRC"] = audio

    chrome_args = [
        CHROMIUM_BIN,
        f"--remote-debugging-port={cdp_port}",
        f"--user-data-dir={profile_dir}",
        "--no-first-run",
        "--no-default-browser-check",
    ]
    if proxy:
        chrome_args.append(f"--proxy-server={proxy}")
    chrome_args.append(target)

    print(f"[orch] {account_id}: launching chrome on port {cdp_port}, clip={pathlib.Path(clip).name}")
    chrome = subprocess.Popen(chrome_args, env=env,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    # Give Chrome a moment to start listening.
    time.sleep(2.0)

    # Start verdict watcher.
    watcher_args = ["node", str(WATCHER),
                    "--port", str(cdp_port),
                    "--session-id", f"{account_id}-{int(time.time())}",
                    "--timeout", "120"]
    watcher = subprocess.Popen(watcher_args,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               text=True)
    try:
        wout, werr = watcher.communicate(timeout=150)
    except subprocess.TimeoutExpired:
        watcher.kill()
        wout, werr = watcher.communicate()

    # Kill chrome.
    chrome.terminate()
    try:
        chrome.wait(timeout=5)
    except subprocess.TimeoutExpired:
        chrome.kill()

    # Parse last session from sessions.jsonl.
    sessions_file = RESULTS / "sessions.jsonl"
    last = None
    if sessions_file.exists():
        with open(sessions_file) as f:
            for line in f:
                try:
                    row = json.loads(line)
                    if row["id"].startswith(account_id):
                        last = row
                except Exception:
                    pass
    if last:
        attempt.verdict = last.get("verdict")
        attempt.reason_code = last.get("reason_code")
    attempt.duration_s = time.time() - attempt.started
    record_clip_usage(clip, account_id)

    print(f"[orch] {account_id}: verdict={attempt.verdict} reason={attempt.reason_code}")
    return attempt


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--accounts", required=True)
    p.add_argument("--wave-size", type=int, default=3)
    p.add_argument("--wave-interval", type=float, default=90.0)
    args = p.parse_args()

    with open(args.accounts) as f:
        config = yaml.safe_load(f)
    accounts = config["accounts"]

    all_results = []
    for i in range(0, len(accounts), args.wave_size):
        wave = accounts[i : i + args.wave_size]
        print(f"[orch] wave {i//args.wave_size + 1}, {len(wave)} accounts")
        with ThreadPoolExecutor(max_workers=args.wave_size) as ex:
            futures = [ex.submit(run_attempt, a) for a in wave]
            for fut in as_completed(futures):
                all_results.append(asdict(fut.result()))
        if i + args.wave_size < len(accounts):
            print(f"[orch] waiting {args.wave_interval}s before next wave")
            time.sleep(args.wave_interval)

    report_path = RESULTS / f"orchestrator_{int(time.time())}.json"
    with open(report_path, "w") as f:
        json.dump({"accounts": len(accounts), "results": all_results}, f, indent=2)
    print(f"[orch] report: {report_path}")


if __name__ == "__main__":
    main()
