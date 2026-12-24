#!/usr/bin/env python3
"""Verify LLDP is enabled on every lab node and report neighbours.

Read-only.  Runs on bob; reads the generated inventories in this directory and
uses SSH to query the 37 XRd routers (36 P/PE + OSL-CORE1-XR1), the 31 IOL CEs,
the IOL-L2 switch, the c8000v OSL-CORE1-XE1, and `lldpcli` inside the Debian
jump PC container (`OSL-CORE1-PC`).

Usage (on bob):
  sudo python3 /home/cave/.clab/srv6ispcourse/scripts/verify_lldp.py
"""
from __future__ import annotations

import concurrent.futures
import json
import os
import pathlib
import re
import subprocess
import sys
import time

import pexpect

PASS = os.environ.get("LAB_PASSWORD", "Minions12345")
HERE = pathlib.Path(__file__).resolve().parent
SSH = [
    "-tt",
    "-o", "StrictHostKeyChecking=no",
    "-o", "UserKnownHostsFile=/dev/null",
    "-o", "ConnectTimeout=10",
    "-o", "LogLevel=ERROR",
]
PC_CONTAINER = os.environ.get("JUMP_PC_CONTAINER", "clab-srv6ispcourse-OSL-CORE1-PC")
WORKERS = int(os.environ.get("WORKERS", "5"))


def load_inventories() -> tuple[list[dict], list[dict]]:
    xrds = json.loads((HERE / "mdt_xrd_devices.json").read_text(encoding="utf-8"))
    snmp = json.loads((HERE / "snmp_devices.json").read_text(encoding="utf-8"))
    ios = [
        {"name": d["name"], "ip": d["ip"], "kind": d["platform"]}
        for d in snmp
        if d["platform"] in ("iol-ce", "iol-switch")
    ]
    ios.append({"name": "OSL-CORE1-XE1", "ip": "172.20.32.60", "kind": "ios-xe"})
    return xrds, ios


def clean(text: str | None) -> str:
    return (text or "").replace("\r", "")


def ios_run(c: pexpect.spawn, prompt: str, command: str, timeout: int = 60) -> str:
    c.sendline(command)
    c.expect(prompt, timeout=timeout)
    return clean(c.before)


def parse_neighbors(out: str) -> list[tuple[str, str]]:
    """Parse Cisco-style `show lldp neighbors` output.

    Returns (device_id, local_interface) pairs.  Device IDs may be truncated
    to the column width by IOS/XR, which is fine for a verification summary.
    """
    neighbours: list[tuple[str, str]] = []
    lines = out.splitlines()
    in_table = False
    for line in lines:
        if line.startswith("Device ID"):
            in_table = True
            continue
        if not in_table:
            continue
        if not line.strip():
            if neighbours:
                break
            continue
        if line.startswith("Total entries displayed"):
            break
        if line.startswith("Capability codes") or line.startswith("\t("):
            continue
        parts = line.split()
        if len(parts) >= 2:
            neighbours.append((parts[0], parts[1]))
    return neighbours


def check_xrd(dev: dict) -> dict:
    name, ip = dev["name"], dev["ip"]
    prompt = r"RP/0/RP0/CPU0:" + re.escape(name) + r"(?:\([^)]*\))?#"
    result = {"name": name, "ip": ip, "platform": "xr", "enabled": False,
              "neighbors": [], "error": ""}
    c = pexpect.spawn("sshpass", ["-p", PASS, "ssh", *SSH, "cave@" + ip],
                      encoding="utf-8", codec_errors="replace", timeout=40)
    try:
        i = c.expect([r"Press RETURN", prompt], timeout=70)
        if i == 0:
            c.sendline("")
            c.expect(prompt, timeout=60)
        c.sendline("terminal length 0")
        c.expect(prompt, timeout=50)
        cfg = ios_run(c, prompt, "show running-config lldp")
        nl = ios_run(c, prompt, "show lldp neighbors")
        result["enabled"] = bool(re.search(r"(?m)^\s*lldp\s*$", cfg)) and "not enabled" not in nl
        result["neighbors"] = parse_neighbors(nl)
    except Exception as exc:  # noqa: BLE001
        result["error"] = str(exc)[:160]
    finally:
        try:
            c.sendline("exit")
        except Exception:  # noqa: BLE001
            pass
        c.close(force=True)
    return result


def check_ios(dev: dict) -> dict:
    name, ip = dev["name"], dev["ip"]
    prompt = re.escape(name) + r"(?:\([^)]*\))?#"
    result = {"name": name, "ip": ip, "platform": dev.get("kind", "ios"),
              "enabled": False, "neighbors": [], "error": ""}
    c = pexpect.spawn("sshpass", ["-p", PASS, "ssh", *SSH, "cave@" + ip],
                      encoding="utf-8", codec_errors="replace", timeout=40)
    try:
        i = c.expect([r"Press RETURN", prompt], timeout=80)
        if i == 0:
            c.sendline("")
            c.expect(prompt, timeout=60)
        c.sendline("terminal length 0")
        c.expect(prompt, timeout=50)
        cfg = ios_run(c, prompt, "show running-config | include lldp")
        status = ios_run(c, prompt, "show lldp")
        nl = ios_run(c, prompt, "show lldp neighbors")
        result["enabled"] = ("lldp run" in cfg) and ("Status: ACTIVE" in status)
        result["neighbors"] = parse_neighbors(nl)
    except Exception as exc:  # noqa: BLE001
        result["error"] = str(exc)[:160]
    finally:
        try:
            c.sendline("exit")
        except Exception:  # noqa: BLE001
            pass
        c.close(force=True)
    return result


def check_pc() -> dict:
    result = {"name": "OSL-CORE1-PC", "ip": "172.20.32.250", "platform": "linux",
              "enabled": False, "neighbors": [], "error": ""}
    docker = ["docker"] if os.geteuid() == 0 else ["sudo", "docker"]
    try:
        p = subprocess.run(
            docker + ["exec", PC_CONTAINER, "/usr/sbin/lldpcli", "show", "neighbors"],
            capture_output=True, text=True, timeout=20,
        )
        out = p.stdout + p.stderr
        if p.returncode != 0:
            result["error"] = out.strip()[-160:]
            return result
        pairs: list[tuple[str, str]] = []
        current = None
        for line in out.splitlines():
            m = re.match(r"^Interface:\s+([^,\s]+)", line)
            if m:
                current = m.group(1)
                continue
            m = re.match(r"^\s+SysName:\s+(\S+)", line)
            if m and current:
                pairs.append((m.group(1), current))
                current = None
        result["enabled"] = "LLDP neighbors:" in out and "LLDP is not enabled" not in out
        result["neighbors"] = pairs
    except Exception as exc:  # noqa: BLE001
        result["error"] = str(exc)[:160]
    return result


def one(kind: str, dev: dict) -> dict:
    time.sleep(0.3)
    if kind == "xrd":
        return check_xrd(dev)
    return check_ios(dev)


def main() -> int:
    xrds, ios = load_inventories()
    jobs = [("xrd", d) for d in xrds] + [("ios", d) for d in ios]
    results: list[dict] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as ex:
        futs = [ex.submit(one, k, d) for k, d in jobs]
        for fut in concurrent.futures.as_completed(futs):
            results.append(fut.result())
    results.sort(key=lambda r: (r["platform"], r["name"]))
    results.append(check_pc())
    for r in results:
        nbrs = ", ".join(f"{n}@{i}" for n, i in r["neighbors"][:4])
        if len(r["neighbors"]) > 4:
            nbrs += f", +{len(r['neighbors']) - 4} more"
        extra = f" [{nbrs}]" if nbrs else ""
        if r["error"]:
            status = "ERROR " + r["error"]
        elif not r["enabled"]:
            status = "DISABLED"
        else:
            status = "enabled neighbors=" + str(len(r["neighbors"]))
        print(f"{r['name']:16} {r['ip']:15} {r['platform']:10} {status}{extra}", flush=True)
    failed = [r["name"] for r in results if r["error"] or not r["enabled"]]
    disabled = [r["name"] for r in results if not r["enabled"]]
    print(f"SUMMARY total={len(results)} enabled={len(results) - len(disabled)} "
          f"failed={len(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
