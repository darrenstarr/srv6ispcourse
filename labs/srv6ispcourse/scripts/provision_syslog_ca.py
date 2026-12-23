#!/usr/bin/env python3
"""Provision the Graylog lab CA certificate on all lab devices.

The startup configuration defines trustpoint GRAYLOG_CA on every XRd router
(crypto ca trustpoint) and on OSL-CORE1-SW (crypto pki trustpoint with the CA
SHA-1 fingerprint).  Both platforms require the CA certificate itself to be
imported and confirmed with an interactive exec command after boot:
  - XRd: `crypto ca authenticate GRAYLOG_CA`
  - IOL/IOS-XE: `crypto pki authenticate GRAYLOG_CA`

The 31 IOL L3 CE routers are intentionally excluded: IOS-XE 17.15.1 IOL L3
has no TLS syslog support (issue #2), so no trustpoint or syslog target is
configured on them.  The interactive flow MUST answer "yes" to the
"Do you accept this certificate? [yes/no]" prompt; without that the CA
appears in show output but is not trusted by the logging process.

This script is idempotent and can be run on bob after every lab deployment.
It reads the public CA certificate from /srv/lab/graylog-ca.crt (host-only
PKI; no private key is used or committed).

Usage (on bob):
  python3 /home/cave/.clab/srv6ispcourse/scripts/provision_syslog_ca.py
"""
from __future__ import annotations

import concurrent.futures
import os
import pathlib
import subprocess
import sys

PASS = os.environ.get("LAB_PASSWORD", "Minions12345")
CA = pathlib.Path(os.environ.get("GRAYLOG_CA", "/srv/lab/graylog-ca.crt"))
SSH_OPTS = [
    "-tt",
    "-o", "StrictHostKeyChecking=no",
    "-o", "UserKnownHostsFile=/dev/null",
    "-o", "ConnectTimeout=8",
    "-o", "LogLevel=ERROR",
]
XRDS = [f"172.20.32.{i}" for i in list(range(11, 23)) + list(range(31, 55)) + [61]]
# Only the IOL-L2 switch and the c8000v IOS-XE target support TLS syslog;
# the IOL L3 CE image does not (issue #2).
IOLS = ["172.20.32.251", "172.20.32.60"]
WORKERS = int(os.environ.get("WORKERS", "6"))


def ssh_run(ip: str, command: str, timeout: int = 20) -> str:
    cmd = ["timeout", str(timeout), "sshpass", "-p", PASS, "ssh", *SSH_OPTS,
           f"cave@{ip}", command]
    p = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                       timeout=timeout + 5)
    return p.stdout + p.stderr


def xrd_trusted(ip: str) -> bool:
    out = ssh_run(ip, "show crypto ca certificates", timeout=20)
    return "GRAYLOG_CA" in out and "CA certificate" in out and "Serial Number" in out


def iol_trusted(ip: str) -> bool:
    out = ssh_run(ip, "show crypto pki trustpoint GRAYLOG_CA", timeout=20)
    return "GRAYLOG_CA" in out and "Certificate configured" in out


def interactive_auth(ip: str, auth_cmd: str) -> str:
    ca_text = CA.read_text()
    # Pace responses for the interactive paste prompt; the CA cert is followed
    # by a blank line.  IOL closes the session abruptly after EOF (normal).
    script = (
        f'sleep 3; printf "{auth_cmd}\\n"; sleep 2; cat {CA}; printf "\\n"; '
        'sleep 4; printf "yes\\n"; sleep 4; printf "exit\\n"; sleep 1'
    )
    cmd = f"({script}) | timeout 55 sshpass -p '{PASS}' ssh " + " ".join(SSH_OPTS) + f" cave@{ip}"
    p = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, timeout=65)
    return p.stdout + p.stderr


def provision(kind: str, ip: str) -> tuple[str, str]:
    if not CA.is_file():
        return ip, f"missing CA certificate {CA}"
    try:
        if kind == "xrd":
            # Always re-authenticate: an earlier import that was not confirmed
            # with "yes" leaves the CA visible but not trusted by syslogd.
            out = interactive_auth(ip, "crypto ca authenticate GRAYLOG_CA")
            if xrd_trusted(ip):
                return ip, "xrd CA imported"
            tail = " | ".join(line.strip() for line in out.splitlines()[-3:] if line.strip())
            return ip, f"FAILED xrd: {tail[:200]}"
        else:
            if iol_trusted(ip):
                return ip, "iol CA already trusted (skipped)"
            out = interactive_auth(ip, "crypto pki authenticate GRAYLOG_CA")
            if iol_trusted(ip):
                return ip, "iol CA imported"
            tail = " | ".join(line.strip() for line in out.splitlines()[-3:] if line.strip())
            return ip, f"FAILED iol: {tail[:200]}"
    except Exception as exc:
        return ip, f"FAILED: {exc}"


def main() -> int:
    if not CA.is_file():
        print(f"ERROR: CA certificate not found at {CA}", file=sys.stderr)
        return 2
    jobs = [("xrd", ip) for ip in XRDS] + [("iol", ip) for ip in IOLS]
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as ex:
        futs = [ex.submit(provision, kind, ip) for kind, ip in jobs]
        for fut in concurrent.futures.as_completed(futs):
            ip, status = fut.result()
            results.append((ip, status))
            print(f"{ip}: {status}", flush=True)
    failed = [ip for ip, status in results if status.startswith("FAILED")]
    imported = sum(1 for _, s in results if s.endswith("imported"))
    skipped = sum(1 for _, s in results if "skipped" in s)
    print(f"SUMMARY total={len(results)} imported={imported} skipped={skipped} failed={len(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
