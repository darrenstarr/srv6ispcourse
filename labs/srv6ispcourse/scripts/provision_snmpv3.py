#!/usr/bin/env python3
"""Provision SNMPv3 authPriv monitoring credentials and ACLs on all lab devices.

Security intent (AGENTS.md 4.1):
  * XRd P/PE and IOL L3 CE routers: SNMPv3 authPriv with HMAC-SHA-512 auth and
    AES-256 privacy (the strongest algorithms supported by those platforms).
  * OSL-CORE1-SW (IOL-L2 image): platform gap — this image rejects SHA-2
    auth passwords and does not offer privacy/priv groups; the highest
    supported configuration is SNMPv3 authNoPriv with HMAC-SHA (SHA-1) auth,
    restricted to the cluster/node ACL and an explicit read view.
  * No SNMPv1/v2c communities are configured. SNMP UDP/161 is restricted by a
    device ACL to the k3s pod/service networks and the lab host only.

Credentials are never stored in Git.  `--init` writes a host-only JSON secret
to /home/cave/.clab/srv6ispcourse-secrets/snmpv3.json (mode 600) with a unique
random auth/priv password per device and an XRd type-6 master key.
`provision_snmpv3.py` (default action) pushes the config over SSH (as cave)
from bob.  Re-run after every lab redeploy.

Usage (on bob, requires python3-pexpect):
  python3 /home/cave/.clab/srv6ispcourse/scripts/provision_snmpv3.py --init
  python3 /home/cave/.clab/srv6ispcourse/scripts/provision_snmpv3.py
  python3 .../provision_snmpv3.py --only OSL-CORE1-P1
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import pathlib
import re
import secrets
import sys
import time

import pexpect

PASS = os.environ.get("LAB_PASSWORD", "Minions12345")
SECRET_DEFAULT = pathlib.Path("/home/cave/.clab/srv6ispcourse-secrets/snmpv3.json")
DEVICES_DEFAULT = pathlib.Path("/home/cave/.clab/srv6ispcourse/scripts/snmp_devices.json")
SSH_OPTS = [
    "-tt",
    "-o", "StrictHostKeyChecking=no",
    "-o", "UserKnownHostsFile=/dev/null",
    "-o", "ConnectTimeout=8",
    "-o", "LogLevel=ERROR",
]
USERNAME = "snmpmon"
GROUP = "LAB-MON"
VIEW = "LAB-READ"
ACL = "SNMP-ALLOW"
XR_PROMPT = r"RP/0/RP0/CPU0:[^\r\n#]*#"
IOL_PROMPT = r"#"
HEX_RE = re.compile(r"[0-9a-fA-F]{24,}")


def sanitize(text: str) -> str:
    return HEX_RE.sub("<redacted>", text)


def init_secret(secret_path: pathlib.Path, devices_path: pathlib.Path) -> int:
    if secret_path.is_file():
        print(f"secret: {secret_path} already exists (leaving credentials unchanged)")
        return 0
    devices = json.loads(devices_path.read_text(encoding="utf-8"))
    data = {
        "username": USERNAME,
        "master_key": secrets.token_hex(24),
        "devices": {},
    }
    for d in devices:
        authpriv = d["security_level"] == "authPriv"
        data["devices"][d["name"]] = {
            "ip": d["ip"],
            "platform": d["platform"],
            "security_level": d["security_level"],
            "auth_alg": d["auth_alg"],
            "priv_alg": d["priv_alg"],
            "auth_password": secrets.token_hex(24),
            "priv_password": secrets.token_hex(24) if authpriv else None,
        }
    secret_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(secret_path.parent, 0o700)
    except OSError:
        pass
    fd = os.open(secret_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
        fh.write("\n")
    print(f"secret: created {secret_path} (mode 600) for {len(data['devices'])} devices")
    return 0


def spawn(ip: str, timeout: int = 25) -> pexpect.spawn:
    return pexpect.spawn(
        "sshpass", ["-p", PASS, "ssh", *SSH_OPTS, f"cave@{ip}"],
        encoding="utf-8", codec_errors="replace", timeout=timeout,
    )


def xr_cmd(child: pexpect.spawn, cmd: str, timeout: int = 30) -> str:
    child.sendline(cmd)
    child.expect(XR_PROMPT, timeout=timeout)
    return child.before


def xr_config_cmd(child: pexpect.spawn, cmd: str, timeout: int = 30) -> str:
    child.sendline(cmd)
    child.expect(XR_PROMPT, timeout=timeout)
    return child.before


def xr_base_config_lines() -> list[str]:
    return [
        "password6 encryption aes",
        f"ipv4 access-list {ACL}",
        " 10 permit udp 172.20.32.1 0.0.0.0 any eq 161",
        " 20 permit udp 10.2.0.3 0.0.0.0 any eq 161",
        " 30 permit udp 10.42.0.0 0.0.255.255 any eq 161",
        " 40 permit udp 10.43.0.0 0.0.255.255 any eq 161",
        " 50 deny ipv4 any any",
        " exit",
        f"snmp-server view {VIEW} 1.3.6.1.2.1.1 included",
        f"snmp-server view {VIEW} 1.3.6.1.2.1.2 included",
        f"snmp-server view {VIEW} 1.3.6.1.2.1.31 included",
        f"snmp-server group {GROUP} secure-v3 read {VIEW} IPv4 {ACL}",
    ]


def xr_user_config_line(creds: dict) -> str:
    return (
        f"snmp-server user {USERNAME} {GROUP} secure-v3 auth sha-512 "
        f"clear encryption-aes {creds['auth_password']} priv aes 256 "
        f"clear encryption-aes {creds['priv_password']}"
    )


def xr_commit(child: pexpect.spawn) -> tuple[bool, str]:
    child.sendline("commit")
    idx = child.expect(
        [r"Commit completed", r"% Failed[^\r\n]*", r"Failed to commit[^\r\n]*", XR_PROMPT],
        timeout=180,
    )
    if idx in (1, 2):
        return False, sanitize(child.before[-300:])
    if idx == 0:
        child.expect(XR_PROMPT, timeout=30)
    return True, ""


def apply_xr(name: str, creds: dict, secret: dict) -> tuple[str, str]:
    child: pexpect.spawn | None = None
    try:
        child = spawn(creds["ip"], timeout=30)
        child.expect(XR_PROMPT, timeout=30)
        existing = xr_cmd(child, "show running-config snmp-server", timeout=30)
        type6 = xr_cmd(child, "show type6 server", timeout=30)
        key_ready = (
            "Masterkey config State" in type6
            and "Enabled" in type6
            and "Master key Inprogress" in type6
            and "No" in type6.split("Master key Inprogress", 1)[1].splitlines()[0]
        )
        cleanup: list[str] = []
        if f"snmp-server user {USERNAME} {GROUP}" in existing:
            cleanup.append(f"no snmp-server user {USERNAME} {GROUP} secure-v3")
        if f"snmp-server group {GROUP}" in existing:
            cleanup.append(f"no snmp-server group {GROUP} secure-v3")
        if f"ipv4 access-list {ACL}" in existing:
            cleanup.append(f"no ipv4 access-list {ACL}")

        if not key_ready:
            child.sendline("key config-key password-encryption")
            child.expect("Enter new key", timeout=20)
            child.sendline(secret["master_key"])
            child.expect("Enter confirm key", timeout=20)
            child.sendline(secret["master_key"])
            child.expect(XR_PROMPT, timeout=40)
        # Wait for the asynchronous type6 master-key operation to finish and
        # report enabled before installing the encrypted SNMPv3 user.
        for _ in range(45):
            type6 = xr_cmd(child, "show type6 server", timeout=30)
            if (
                "Masterkey config State" in type6
                and "Enabled" in type6
                and "Master key Inprogress" in type6
                and "No" in type6.split("Master key Inprogress", 1)[1].splitlines()[0]
            ):
                break
            time.sleep(2)
        else:
            return name, "FAILED xr: type6 master key did not become ready"

        child.sendline("configure terminal")
        child.expect(XR_PROMPT, timeout=20)
        for cmd in cleanup:
            out = xr_config_cmd(child, cmd, timeout=25)
            if "% Invalid input" in out and cmd.startswith("no "):
                continue
        for cmd in xr_base_config_lines():
            out = xr_config_cmd(child, cmd, timeout=60)
            if "% Invalid input" in out or "% Incomplete command" in out:
                return name, f"FAILED xr config: {sanitize(cmd.split(' ')[0] + ' ...').strip()} rejected"
        ok, detail = xr_commit(child)
        if not ok:
            return name, f"FAILED xr base commit: {detail.strip()[:260]}"

        # Enable type6 AES storage is committed first, then install the
        # encrypted SNMPv3 user in a second commit.
        out = xr_config_cmd(child, xr_user_config_line(creds), timeout=60)
        if "% Invalid input" in out or "% Incomplete command" in out:
            return name, "FAILED xr user config rejected"
        ok, detail = xr_commit(child)
        if not ok:
            return name, f"FAILED xr user commit: {detail.strip()[:260]}"

        xr_cmd(child, "end", timeout=20)
        user_out = xr_cmd(child, "show snmp user", timeout=30)
        group_out = xr_cmd(child, "show snmp group", timeout=30)
        if f"User Name: {USERNAME}" not in user_out:
            return name, "FAILED xr: user not present after commit"
        if GROUP not in group_out or VIEW not in group_out:
            return name, "FAILED xr: group/view not present after commit"
        return name, "xr SNMPv3 authPriv SHA-512 AES-256 applied"
    except pexpect.TIMEOUT:
        tail = san_tail = ""
        if child is not None:
            tail = sanitize((child.before or "")[-240:]).replace("\r", " ").replace("\n", " | ")
        return name, f"FAILED xr: timeout: {tail[:260]}"
    except Exception as exc:
        first = str(exc).splitlines()[0] if str(exc) else ""
        return name, f"FAILED xr: {type(exc).__name__}: {sanitize(first)[:200]}"
    finally:
        if child is not None:
            try:
                child.close(force=True)
            except Exception:
                pass


def iol_cmd(child: pexpect.spawn, cmd: str, timeout: int = 25) -> str:
    child.sendline(cmd)
    child.expect(IOL_PROMPT, timeout=timeout)
    return child.before


def iol_config_lines(creds: dict, switch: bool) -> list[str]:
    auth = creds["auth_password"]
    lines = [
        f"ip access-list standard {ACL}",
        " no 10",
        " no 20",
        " no 30",
        " no 40",
        " no 50",
        " 10 permit 172.20.32.1 0.0.0.0",
        " 20 permit 10.2.0.3 0.0.0.0",
        " 30 permit 10.42.0.0 0.0.255.255",
        " 40 permit 10.43.0.0 0.0.255.255",
        " 50 deny any",
        " exit",
        f"snmp-server view {VIEW} 1.3.6.1.2.1.1 included",
        f"snmp-server view {VIEW} 1.3.6.1.2.1.2 included",
        f"snmp-server view {VIEW} 1.3.6.1.2.1.31 included",
    ]
    if switch:
        # IOL-L2 image: no SHA-2 auth implementation and no privacy/priv groups.
        lines += [
            f"snmp-server group {GROUP} v3 auth read {VIEW} access {ACL}",
            f"snmp-server user {USERNAME} {GROUP} v3 auth sha {auth}",
        ]
    else:
        priv = creds["priv_password"]
        lines += [
            f"snmp-server group {GROUP} v3 priv read {VIEW} access {ACL}",
            f"snmp-server user {USERNAME} {GROUP} v3 auth sha-2 512 {auth} "
            f"priv aes 256 {priv}",
        ]
    return lines


def apply_iol(name: str, creds: dict) -> tuple[str, str]:
    child: pexpect.spawn | None = None
    switch = creds["platform"] == "iol-switch"
    try:
        child = spawn(creds["ip"], timeout=30)
        child.expect(IOL_PROMPT, timeout=30)
        iol_cmd(child, "terminal width 300", timeout=20)
        iol_cmd(child, "configure terminal", timeout=20)
        for cmd in iol_config_lines(creds, switch):
            iol_cmd(child, cmd, timeout=25)
        iol_cmd(child, "end", timeout=20)
        out = iol_cmd(child, "show snmp user", timeout=25)
        if f"User name: {USERNAME}" not in out:
            return name, "FAILED: user not present after config"
        if switch:
            if "Authentication Protocol: SHA" not in out:
                return name, "FAILED iol-switch: SHA auth not present"
            return name, "iol-switch SNMPv3 authNoPriv SHA applied (platform max; no privacy/SHA-2)"
        if "Authentication Protocol: SHA512" not in out or "Privacy Protocol: AES256" not in out:
            return name, "FAILED iol-ce: SHA512/AES256 not present"
        return name, "iol-ce SNMPv3 authPriv SHA-512 AES-256 applied"
    except Exception as exc:
        return name, f"FAILED {creds['platform']}: {type(exc).__name__}: {sanitize(str(exc))[:200]}"
    finally:
        if child is not None:
            try:
                child.close(force=True)
            except Exception:
                pass


def apply_acl_only_xr(name: str, creds: dict) -> tuple[str, str]:
    child: pexpect.spawn | None = None
    try:
        child = spawn(creds["ip"], timeout=30)
        child.expect(XR_PROMPT, timeout=30)
        existing = xr_cmd(child, "show running-config ipv4 access-list SNMP-ALLOW", timeout=30)
        if "172.20.32.1" in existing:
            return name, "xr ACL already permits 172.20.32.1"
        child.sendline("configure terminal")
        child.expect(XR_PROMPT, timeout=20)
        for cmd in ["ipv4 access-list SNMP-ALLOW",
                    " 5 permit udp host 172.20.32.1 any eq snmp",
                    " exit"]:
            out = xr_config_cmd(child, cmd, timeout=30)
            if "% Invalid input" in out:
                return name, f"FAILED xr acl: rejected {cmd.strip()}"
        ok, detail = xr_commit(child)
        if not ok:
            return name, f"FAILED xr acl commit: {detail.strip()[:200]}"
        xr_cmd(child, "end", timeout=20)
        check = xr_cmd(child, "show running-config ipv4 access-list SNMP-ALLOW", timeout=30)
        if "172.20.32.1" not in check:
            return name, "FAILED xr acl: entry not present after commit"
        return name, "xr ACL updated (172.20.32.1 permitted)"
    except Exception as exc:
        first = str(exc).splitlines()[0] if str(exc) else ""
        return name, f"FAILED xr acl: {type(exc).__name__}: {sanitize(first)[:180]}"
    finally:
        if child is not None:
            try:
                child.close(force=True)
            except Exception:
                pass


def apply_acl_only_iol(name: str, creds: dict) -> tuple[str, str]:
    child: pexpect.spawn | None = None
    try:
        child = spawn(creds["ip"], timeout=30)
        child.expect(IOL_PROMPT, timeout=30)
        iol_cmd(child, "terminal width 300", timeout=20)
        iol_cmd(child, "configure terminal", timeout=20)
        cmds = [
            f"ip access-list standard {ACL}",
            " no 10", " no 20", " no 30", " no 40", " no 50",
            " 10 permit 172.20.32.1 0.0.0.0",
            " 20 permit 10.2.0.3 0.0.0.0",
            " 30 permit 10.42.0.0 0.0.255.255",
            " 40 permit 10.43.0.0 0.0.255.255",
            " 50 deny any",
            " exit",
        ]
        for cmd in cmds:
            iol_cmd(child, cmd, timeout=25)
        iol_cmd(child, "end", timeout=20)
        out = iol_cmd(child, "show access-lists SNMP-ALLOW", timeout=25)
        if "172.20.32.1" not in out or "deny" not in out:
            return name, "FAILED iol acl: verification failed"
        return name, "iol ACL updated (172.20.32.1 permitted)"
    except Exception as exc:
        first = str(exc).splitlines()[0] if str(exc) else ""
        return name, f"FAILED iol acl: {type(exc).__name__}: {sanitize(first)[:180]}"
    finally:
        if child is not None:
            try:
                child.close(force=True)
            except Exception:
                pass


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--init", action="store_true")
    ap.add_argument("--secret-file", type=pathlib.Path, default=SECRET_DEFAULT)
    ap.add_argument("--devices", type=pathlib.Path, default=DEVICES_DEFAULT)
    ap.add_argument("--only", action="append", default=[])
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--acl-only", action="store_true")
    args = ap.parse_args()

    if args.init:
        return init_secret(args.secret_file, args.devices)
    if not args.secret_file.is_file():
        print(f"ERROR: credentials file missing: {args.secret_file} (run --init)", file=sys.stderr)
        return 2
    data = json.loads(args.secret_file.read_text(encoding="utf-8"))
    names = args.only or list(data["devices"].keys())
    unknown = [n for n in names if n not in data["devices"]]
    if unknown:
        print(f"ERROR: unknown devices: {unknown}", file=sys.stderr)
        return 2

    results: list[tuple[str, str]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = []
        for n in names:
            creds = data["devices"][n]
            if args.acl_only:
                fn = apply_acl_only_xr if creds["platform"] == "xr" else apply_acl_only_iol
                futs.append(ex.submit(fn, n, creds))
            elif creds["platform"] == "xr":
                futs.append(ex.submit(apply_xr, n, creds, data))
            else:
                futs.append(ex.submit(apply_iol, n, creds))
        for fut in concurrent.futures.as_completed(futs):
            name, status = fut.result()
            print(f"{name}: {status}", flush=True)
            results.append((name, status))
    failed = [n for n, st in results if st.startswith("FAILED")]
    print(f"SUMMARY total={len(results)} ok={len(results)-len(failed)} failed={len(failed)}")
    if failed:
        print("FAILED:", ", ".join(sorted(failed)))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
