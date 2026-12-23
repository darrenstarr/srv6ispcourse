#!/usr/bin/env python3
"""Provision hardened gNMI (mTLS, cert-only) on the IOS-XR lab devices.

Targets: every XRd in `mdt_xrd_devices.json` (the 36 P/PE routers plus the
dedicated XRd OSL-CORE1-XR1; see build_lab.py).

Security intent (AGENTS.md 4.1):
  * TLS-only gNMI on a named gRPC server (`grpc server GNMI`), port 57400,
    bound to each device's management IP only; TLS 1.2/1.3 with explicit
    ECDHE+AEAD TLS 1.2 ciphers and the default TLS 1.3 AEAD suites.
  * Server certificate per device: RSA 4096 key generated on the router
    (private key never leaves it), CSR generated on the router and signed by
    the lab CA with SAN DNS <hostname> and IP <mgmt-ip>, EKU serverAuth.
    Trustpoint GNMI_TRUST.
  * Client authentication: mutual TLS with the lab CA, metadata (password)
    authentication disabled. IOS-XR maps the client certificate CN to a local
    username: the gateway cert CN `gnmi-client` maps to a local user
    `gnmi-client` (group root-lr, cisco-support; a random unused secret is
    stored host-only per device). gNSI authorization default-policy is set to
    allow-all because IOS-XR 26.4.1+ otherwise denies all RPCs when no gNSI
    policy is installed.
  * Management ACL `GNMI-MGMT-IN` applied ingress on MgmtEth0/RP0/CPU0/0:
    gNMI TCP/57400 only from the lab host 172.20.32.1; syslog-over-TLS return
    (source port 6514) from 172.20.32.1; SSH/ICMP from 172.20.32.1 and the
    jump PC 172.20.32.250 (keeps lab management verification working); SNMP
    UDP/161 from the monitoring sources; deny all else.

Usage (root on bob; idempotent, safe to re-run after every redeploy):

  sudo python3 /home/cave/.clab/srv6ispcourse/scripts/provision_mdt_gnmi_xrd.py
  sudo python3 .../provision_mdt_gnmi_xrd.py --only OSL-CORE1-P1 --only OSL-CORE1-XR1
  sudo python3 .../provision_mdt_gnmi_xrd.py --workers 6
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import pathlib
import re
import secrets
import string
import subprocess
import sys
import tempfile
import threading
import traceback

import pexpect

PASS = os.environ.get("LAB_PASSWORD", "Minions12345")
TP = "GNMI_TRUST"
KEY = "GNMI_KEY"
CERT_USER = "gnmi-client"
PORT = "57400"
ALLOWED_HOST = os.environ.get("GNMI_ALLOWED_HOST", "172.20.32.1")
ADMIN_HOST = os.environ.get("GNMI_ADMIN_HOST", "172.20.32.250")
PKI_DIR = pathlib.Path(os.environ.get("LAB_PKI_DIR", "/srv/lab/graylog-pki"))
CA_CRT = PKI_DIR / "ca.crt"
CA_KEY = PKI_DIR / "ca.key"
CA_SRL = PKI_DIR / "ca.srl"
SSH_OPTS = [
    "-tt",
    "-o", "StrictHostKeyChecking=no",
    "-o", "UserKnownHostsFile=/dev/null",
    "-o", "ConnectTimeout=20",
    "-o", "LogLevel=ERROR",
]
TLS_CIPHERS = (
    "ecdhe-rsa-chacha20-poly1305,ecdhe-ecdsa-chacha20-poly1305,"
    "ecdhe-rsa-aes256-gcm-sha384,ecdhe-ecdsa-aes256-gcm-sha384,"
    "ecdhe-rsa-aes128-gcm-sha256,ecdhe-ecdsa-aes128-gcm-sha256"
)

SIGN_LOCK = threading.Lock()


class Device:
    def __init__(self, name: str, ip: str, site: str = ""):
        self.name = name
        self.ip = ip
        self.site = site
        self.prompt = rf"RP/0/RP0/CPU0:{re.escape(name)}(?:\([^)]*\))?#"
        self.csr = PKI_DIR / f"gnmi-server-{name}.csr"
        self.crt = PKI_DIR / f"gnmi-server-{name}.crt"
        self.challenge_file = PKI_DIR / f"gnmi-server-{name}.challenge"
        self.user_secret = PKI_DIR / f"gnmi-xr-user-{name}.secret"


def spawn(dev: Device) -> pexpect.spawn:
    return pexpect.spawn(
        "sshpass", ["-p", PASS, "ssh", *SSH_OPTS, f"cave@{dev.ip}"],
        encoding="utf-8", codec_errors="replace", timeout=120,
    )


def clean(text: str | None) -> str:
    return (text or "").replace("\r", "")


def login(child: pexpect.spawn, dev: Device) -> None:
    idx = child.expect([r"Press RETURN", dev.prompt], timeout=90)
    if idx == 0:
        child.sendline("")
        child.expect(dev.prompt, timeout=60)
    child.sendline("terminal length 0")
    child.expect(dev.prompt, timeout=90)


def cmd(child: pexpect.spawn, dev: Device, command: str, timeout: int = 60) -> str:
    child.sendline(command)
    child.expect(dev.prompt, timeout=timeout)
    out = clean(child.before)
    lines = out.split("\n")
    if lines and command.strip() in lines[0]:
        lines = lines[1:]
    while lines and lines[-1].strip().endswith("#"):
        lines.pop()
    return "\n".join(lines)


def config_apply(child: pexpect.spawn, dev: Device, lines: list[str], timeout: int = 60) -> tuple[bool, str]:
    child.sendline("configure terminal")
    child.expect(dev.prompt, timeout=timeout)
    for line in lines:
        child.sendline(line)
        try:
            child.expect(dev.prompt, timeout=timeout)
        except pexpect.TIMEOUT:
            return False, f"timeout after command: {line}; tail={clean(child.before)[-300:]}"
        out = clean(child.before)
        if any(tok in out for tok in ("% Invalid input", "% Incomplete command", "% Ambiguous command")):
            return False, f"rejected: {line}: {out.strip()[-200:]}"
    child.sendline("commit")
    idx = child.expect(
        [r"Commit completed", r"Failed to commit", r"% Failed[^\r\n]*", r"\[yes/no\]", r"\[confirm\]", dev.prompt],
        timeout=180,
    )
    if idx in (1, 2):
        try:
            child.expect(dev.prompt, timeout=30)
        except pexpect.TIMEOUT:
            pass
        failed = cmd(child, dev, "show configuration failed", timeout=30)
        child.sendline("abort")
        try:
            child.expect(dev.prompt, timeout=20)
        except pexpect.TIMEOUT:
            pass
        return False, f"commit failed:\n{failed.strip()[-1500:]}"
    if idx in (3, 4):
        child.sendline("yes")
        child.expect(dev.prompt, timeout=120)
    else:
        if idx == 0:
            child.expect(dev.prompt, timeout=30)
    child.sendline("end")
    child.expect(dev.prompt, timeout=60)
    return True, ""


def interactive_ca_auth(child: pexpect.spawn, dev: Device) -> None:
    ca_pem = CA_CRT.read_text(encoding="utf-8")
    child.sendline(f"crypto ca authenticate {TP}")
    child.expect(r"Enter the base64/PEM encoded certificate", timeout=30)
    child.send(ca_pem)
    child.sendline("")
    idx = child.expect([r"Do you accept this certificate\? \[yes/no\]:", r"%[^\r\n]*", dev.prompt], timeout=60)
    if idx != 0:
        raise RuntimeError(f"CA authenticate failed: {clean(child.before)[-400:]}")
    child.sendline("yes")
    child.expect(dev.prompt, timeout=60)


def enroll_and_sign(child: pexpect.spawn, dev: Device) -> None:
    challenge = "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(28))
    child.sendline(f"crypto ca enroll {TP}")
    child.expect(r"Password:\s*", timeout=30)
    child.sendline(challenge)
    child.expect(r"Re-enter Password:\s*", timeout=30)
    child.sendline(challenge)

    csr = None
    while True:
        idx = child.expect([r"-----BEGIN CERTIFICATE REQUEST-----", r"\[yes/no\]:\s*", dev.prompt], timeout=60)
        if idx == 0:
            child.expect(r"-----END CERTIFICATE REQUEST-----", timeout=30)
            body = clean(child.before).lstrip("\n")
            csr = "-----BEGIN CERTIFICATE REQUEST-----\n" + body + "-----END CERTIFICATE REQUEST-----\n"
            idx2 = child.expect([r"\[yes/no\]:\s*", dev.prompt], timeout=30)
            if idx2 == 0:
                child.sendline("no")
                try:
                    child.expect(dev.prompt, timeout=20)
                except pexpect.TIMEOUT:
                    pass
            break
        if idx == 1:
            before = clean(child.before)
            child.sendline("yes" if "Display Certificate Request" in before else "no")
            continue
        raise RuntimeError(f"enrollment did not return a CSR: {clean(child.before)[-400:]}")
    if not csr:
        raise RuntimeError("empty CSR")
    dev.csr.write_text(csr, encoding="utf-8")
    os.chmod(dev.csr, 0o644)
    fd = os.open(str(dev.challenge_file), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(challenge + "\n")

    ext = (
        "basicConstraints=CA:FALSE\n"
        "keyUsage=critical,digitalSignature,keyEncipherment\n"
        "extendedKeyUsage=serverAuth\n"
        f"subjectAltName=DNS:{dev.name},IP:{dev.ip}\n"
    )
    with tempfile.NamedTemporaryFile("w", suffix=".cnf", delete=False) as tf:
        tf.write(ext)
        ext_path = tf.name
    try:
        with SIGN_LOCK:
            proc = subprocess.run(
                [
                    "openssl", "x509", "-req", "-in", str(dev.csr),
                    "-CA", str(CA_CRT), "-CAkey", str(CA_KEY),
                    "-CAserial", str(CA_SRL), "-CAcreateserial",
                    "-out", str(dev.crt), "-days", "825", "-sha384",
                    "-extfile", ext_path,
                ],
                capture_output=True, text=True,
            )
        if proc.returncode != 0:
            raise RuntimeError(f"openssl sign failed: {proc.stderr.strip()}")
        os.chmod(dev.crt, 0o644)
    finally:
        try:
            os.unlink(ext_path)
        except OSError:
            pass


def import_cert(child: pexpect.spawn, dev: Device) -> None:
    cert_pem = dev.crt.read_text(encoding="utf-8")
    child.sendline(f"crypto ca import {TP} certificate")
    child.expect(r"Enter the base64/PEM encoded certificate", timeout=30)
    child.send(cert_pem)
    child.sendline("")
    child.expect(dev.prompt, timeout=90)


def acl_lines(dev: Device) -> list[str]:
    return [
        "ipv4 access-list GNMI-MGMT-IN",
        f" 10 permit tcp {ALLOWED_HOST} 0.0.0.0 {dev.ip} 0.0.0.0 eq {PORT}",
        f" 15 permit tcp {ALLOWED_HOST} 0.0.0.0 eq 6514 {dev.ip} 0.0.0.0",
        f" 20 permit tcp {ALLOWED_HOST} 0.0.0.0 {dev.ip} 0.0.0.0 eq 22",
        f" 25 permit tcp {ADMIN_HOST} 0.0.0.0 {dev.ip} 0.0.0.0 eq 22",
        f" 30 permit icmp {ALLOWED_HOST} 0.0.0.0 {dev.ip} 0.0.0.0",
        f" 35 permit icmp {ADMIN_HOST} 0.0.0.0 {dev.ip} 0.0.0.0",
        f" 40 permit udp {ALLOWED_HOST} 0.0.0.0 {dev.ip} 0.0.0.0 eq 161",
        f" 45 permit udp 10.2.0.3 0.0.0.0 {dev.ip} 0.0.0.0 eq 161",
        f" 50 permit udp 10.42.0.0 0.0.255.255 {dev.ip} 0.0.0.0 eq 161",
        f" 55 permit udp 10.43.0.0 0.0.255.255 {dev.ip} 0.0.0.0 eq 161",
        " 60 deny ipv4 any any",
        " exit",
        "interface MgmtEth0/RP0/CPU0/0",
        " ipv4 access-group GNMI-MGMT-IN ingress",
        " exit",
    ]


def provision_device(dev: Device) -> tuple[str, str]:
    child = None
    try:
        child = spawn(dev)
        login(child, dev)

        # 1. Domain name (required by crypto ca enroll on IOS-XR).
        dom = cmd(child, dev, "show running-config domain name")
        if "srv6ispcourse.local" not in dom:
            ok, err = config_apply(child, dev, ["domain name srv6ispcourse.local"])
            if not ok:
                raise RuntimeError(err)

        # 2. RSA key pair (private key stays on the router).
        keys = cmd(child, dev, "show crypto key mypubkey rsa")
        if f"Key label: {KEY}" not in keys:
            child.sendline(f"crypto key generate rsa {KEY}")
            idx = child.expect(
                [r"How many bits in the modulus", r"You already have keys defined", dev.prompt],
                timeout=30,
            )
            if idx == 0:
                child.sendline("4096")
                child.expect(r"\[OK\]", timeout=150)
                child.expect(dev.prompt, timeout=60)
            elif idx == 1:
                child.sendline("no")
                child.expect(dev.prompt, timeout=30)
                raise RuntimeError(f"key {KEY} existed but was not visible")
            else:
                raise RuntimeError("unexpected key generation response")

        # 3. Trustpoint configuration.
        tp_cfg = cmd(child, dev, f"show running-config crypto ca trustpoint {TP}")
        if not (
            "crypto ca trustpoint" in tp_cfg
            and f"rsakeypair {KEY}" in tp_cfg
            and "enrollment url terminal" in tp_cfg
        ):
            ok, err = config_apply(child, dev, [
                f"crypto ca trustpoint {TP}",
                " enrollment terminal",
                f" subject-name CN={dev.name}",
                f" rsakeypair {KEY}",
                " crl optional",
                " exit",
            ])
            if not ok:
                raise RuntimeError(err)

        # 4. CA authenticate / CSR / import signed certificate.
        certs = cmd(child, dev, f"show crypto ca certificates {TP}")
        has_ca = "CA certificate" in certs and "Graylog Lab CA" in certs
        has_router_cert = (
            "Router certificate" in certs
            and f"CN={dev.name}" in certs
            and f"Associated Trustpoint: {TP}" in certs
        )
        if not has_ca:
            interactive_ca_auth(child, dev)
        if not has_router_cert:
            enroll_and_sign(child, dev)
            import_cert(child, dev)
            certs = cmd(child, dev, f"show crypto ca certificates {TP}")
            if "Router certificate" not in certs or f"CN={dev.name}" not in certs:
                raise RuntimeError(f"router certificate not installed: {certs[-300:]}")

        # 5. Local user matching the client certificate CN (cert-only gRPC auth).
        user_cfg = cmd(child, dev, f"show running-config username {CERT_USER}")
        if f"username {CERT_USER}" not in user_cfg:
            pw = "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(32))
            fd = os.open(str(dev.user_secret), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(pw + "\n")
            ok, err = config_apply(child, dev, [
                f"username {CERT_USER}",
                " group root-lr",
                " group cisco-support",
                f" secret {pw}",
                " exit",
            ])
            if not ok:
                raise RuntimeError(err)

        # 6. Named gRPC server with mTLS, GNMI only, explicit TLS policy.
        grpc_cfg = cmd(child, dev, "show running-config grpc")
        needs_grpc = not all(
            token in grpc_cfg
            for token in (
                "server GNMI",
                f"port {PORT}",
                f"listen-addresses {dev.ip}",
                "services GNMI",
                f"tls trustpoint {TP}",
                "tls mutual",
                "tls version min-version 1.2",
                "tls version max-version 1.3",
                "tls cipher default disable",
                "metadata-authentication disable",
                "gnsi service authz default-policy allow-all",
            )
        ) or TLS_CIPHERS not in grpc_cfg.replace("\n", "")
        if needs_grpc:
            ok, err = config_apply(child, dev, [
                "grpc",
                " gnsi service authz default-policy allow-all",
                " server GNMI",
                f"  port {PORT}",
                f"  listen-addresses {dev.ip}",
                "  services GNMI",
                "  vrf default",
                f"  tls trustpoint {TP}",
                "  tls mutual",
                "  tls version min-version 1.2",
                "  tls version max-version 1.3",
                "  tls cipher default disable",
                f"  tls cipher enable {TLS_CIPHERS}",
                "  metadata-authentication disable",
                "  exit",
                " exit",
            ])
            if not ok:
                raise RuntimeError(err)

        # 7. Management ACL (recreate when missing or when rules changed).
        iface_cfg = cmd(child, dev, "show running-config interface MgmtEth0/RP0/CPU0/0")
        acl_cfg = cmd(child, dev, "show running-config ipv4 access-list GNMI-MGMT-IN")
        acl_ok = (
            "ipv4 access-group GNMI-MGMT-IN ingress" in iface_cfg
            and "deny ipv4 any any" in acl_cfg
            and f"eq {PORT}" in acl_cfg
            and ADMIN_HOST in acl_cfg
            and "eq 161" in acl_cfg
        )
        if not acl_ok:
            # Unbind/remove then apply the complete ACL atomically so stale
            # rules from an older revision are replaced.
            ok, err = config_apply(child, dev, [
                "interface MgmtEth0/RP0/CPU0/0",
                " no ipv4 access-group GNMI-MGMT-IN ingress",
                " exit",
                "no ipv4 access-list GNMI-MGMT-IN",
                *acl_lines(dev),
            ])
            if not ok:
                raise RuntimeError(err)

        return dev.name, "ok"
    except Exception as exc:
        return dev.name, f"FAILED: {exc}\n{traceback.format_exc()[-1200:]}"
    finally:
        if child is not None:
            try:
                child.sendline("exit")
            except Exception:
                pass
            child.close(force=True)


def load_devices(inventory: pathlib.Path, only: list[str]) -> list[Device]:
    raw = json.loads(inventory.read_text(encoding="utf-8"))
    devs = [Device(x["name"], x["ip"], x.get("site", "")) for x in raw]
    if only:
        wanted = set(only)
        devs = [d for d in devs if d.name in wanted]
        missing = wanted - {d.name for d in devs}
        if missing:
            raise SystemExit(f"unknown device(s): {sorted(missing)}")
    return devs


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--inventory", default=str(pathlib.Path(__file__).with_name("mdt_xrd_devices.json")))
    ap.add_argument("--only", action="append", default=[], help="device name (repeatable); default all")
    ap.add_argument("--workers", type=int, default=6)
    args = ap.parse_args()

    if os.geteuid() != 0:
        print("ERROR: run as root on bob (needs lab CA key and SSH to the lab)", file=sys.stderr)
        return 2
    if not CA_CRT.exists() or not CA_KEY.exists():
        print(f"ERROR: lab CA missing under {PKI_DIR}", file=sys.stderr)
        return 2

    devices = load_devices(pathlib.Path(args.inventory), args.only)
    print(f"provisioning gNMI on {len(devices)} IOS-XR device(s)", flush=True)
    failed = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.workers)) as ex:
        futs = [ex.submit(provision_device, d) for d in devices]
        for fut in concurrent.futures.as_completed(futs):
            name, status = fut.result()
            first = status.splitlines()[0]
            print(f"{name}: {first}", flush=True)
            if not status.startswith("ok"):
                failed += 1
                print(f"--- {name} detail ---\n{status}", file=sys.stderr, flush=True)
    print(f"SUMMARY total={len(devices)} ok={len(devices)-failed} failed={failed}", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
