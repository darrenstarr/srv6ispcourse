#!/usr/bin/env python3
"""Provision hardened gNMI (mTLS, cert-only) on the dedicated IOS-XR target.

Target: OSL-CORE1-XR1 (XRd 27.1.1.20I, mgmt 172.20.32.61).

Security intent (AGENTS.md 4.1):
  * TLS-only gNMI on a named gRPC server (`grpc server GNMI`), port 57400,
    bound to the management IP only; TLS 1.2/1.3 with explicit ECDHE+AEAD
    TLS 1.2 ciphers and the default TLS 1.3 AEAD suites.
  * Server certificate: RSA 4096 key generated on the router (private key
    never leaves it), CSR generated on the router and signed by the lab CA
    with SAN DNS OSL-CORE1-XR1 / osl-core1-xr1.srv6ispcourse.local and IP
    172.20.32.61, EKU serverAuth. Trustpoint GNMI_TRUST.
  * Client authentication: mutual TLS with the lab CA, metadata (password)
    authentication disabled. IOS-XR maps the client certificate CN to a local
    username: the existing gateway cert CN is `gnmi-client`, so a local user
    `gnmi-client` (group root-lr, cisco-support; random unused secret stored
    host-only) is created. gNSI authorization default-policy is set to
    allow-all because IOS-XR 26.4.1+ otherwise denies all gRPC RPCs when no
    gNSI policy is installed.
  * Management ACL `GNMI-MGMT-IN` applied ingress on
    MgmtEth0/RP0/CPU0/0: only TCP 57400 (gNMI), TCP 6514 return (syslog-over-
    TLS from Graylog 172.20.32.1), SSH 22 and ICMP from the lab host
    172.20.32.1 are permitted; all other traffic is denied. IOS-XR filters
    locally destined management traffic with this interface ACL (verified:
    jump PC .250 is blocked; bob .1 is allowed).

The script is idempotent and runs as root on bob (needs the lab CA key):

  sudo python3 /home/cave/.clab/srv6ispcourse/scripts/provision_mdt_gnmi_xrd.py
"""
from __future__ import annotations

import os
import pathlib
import secrets
import string
import subprocess
import sys
import tempfile

import pexpect

PASS = os.environ.get("LAB_PASSWORD", "Minions12345")
XR_IP = os.environ.get("XR_IP", "172.20.32.61")
HOST = "OSL-CORE1-XR1"
TP = "GNMI_TRUST"
KEY = "GNMI_KEY"
CERT_USER = "gnmi-client"
PORT = "57400"
ALLOWED_HOST = os.environ.get("GNMI_ALLOWED_HOST", "172.20.32.1")
PKI_DIR = pathlib.Path(os.environ.get("LAB_PKI_DIR", "/srv/lab/graylog-pki"))
CA_CRT = PKI_DIR / "ca.crt"
CA_KEY = PKI_DIR / "ca.key"
CA_SRL = PKI_DIR / "ca.srl"
SRV_CSR = PKI_DIR / "gnmi-server-OSL-CORE1-XR1.csr"
SRV_CRT = PKI_DIR / "gnmi-server-OSL-CORE1-XR1.crt"
CHALLENGE_FILE = PKI_DIR / "gnmi-server-OSL-CORE1-XR1.challenge"
USER_SECRET = PKI_DIR / "gnmi-xr1-user.secret"
PROMPT = rf"RP/0/RP0/CPU0:{HOST}(?:\([^)]*\))?#"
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


def spawn() -> pexpect.spawn:
    return pexpect.spawn(
        "sshpass", ["-p", PASS, "ssh", *SSH_OPTS, f"cave@{XR_IP}"],
        encoding="utf-8", codec_errors="replace", timeout=60,
    )


def clean(text: str | None) -> str:
    if not text:
        return ""
    return text.replace("\r", "")


def login(child: pexpect.spawn) -> None:
    idx = child.expect([r"Press RETURN", PROMPT], timeout=90)
    if idx == 0:
        child.sendline("")
        child.expect(PROMPT, timeout=60)
    child.sendline("terminal length 0")
    child.expect(PROMPT, timeout=60)


def cmd(child: pexpect.spawn, command: str, timeout: int = 60) -> str:
    child.sendline(command)
    child.expect(PROMPT, timeout=timeout)
    out = clean(child.before)
    lines = out.split("\n")
    if lines and command.strip() in lines[0]:
        lines = lines[1:]
    while lines and lines[-1].strip().endswith("#"):
        lines.pop()
    return "\n".join(lines)


def config_apply(child: pexpect.spawn, lines: list[str], timeout: int = 30) -> tuple[bool, str]:
    child.sendline("configure terminal")
    child.expect(PROMPT, timeout=timeout)
    for line in lines:
        child.sendline(line)
        try:
            child.expect(PROMPT, timeout=timeout)
        except pexpect.TIMEOUT:
            return False, f"timeout after command: {line}; tail={clean(child.before)[-300:]}"
        out = clean(child.before)
        if any(tok in out for tok in ("% Invalid input", "% Incomplete command", "% Ambiguous command")):
            return False, f"rejected: {line}: {out.strip()[-200:]}"
    child.sendline("commit")
    idx = child.expect(
        [
            r"Commit completed",
            r"Failed to commit",
            r"% Failed[^\r\n]*",
            r"\[yes/no\]",
            r"\[confirm\]",
            PROMPT,
        ],
        timeout=120,
    )
    if idx in (1, 2):
        try:
            child.expect(PROMPT, timeout=30)
        except pexpect.TIMEOUT:
            pass
        failed = cmd(child, "show configuration failed", timeout=30)
        child.sendline("abort")
        try:
            child.expect(PROMPT, timeout=15)
        except pexpect.TIMEOUT:
            child.expect(PROMPT, timeout=15)
        return False, f"commit failed:\n{failed.strip()[-1500:]}"
    if idx in (3, 4):
        child.sendline("yes")
        child.expect(PROMPT, timeout=90)
    else:
        if idx == 0:
            child.expect(PROMPT, timeout=30)
    child.sendline("end")
    child.expect(PROMPT, timeout=30)
    return True, ""


def interactive_ca_auth(child: pexpect.spawn) -> None:
    ca_pem = CA_CRT.read_text(encoding="utf-8")
    child.sendline(f"crypto ca authenticate {TP}")
    child.expect(r"Enter the base64/PEM encoded certificate", timeout=20)
    child.send(ca_pem)
    child.sendline("")
    idx = child.expect(
        [r"Do you accept this certificate\? \[yes/no\]:", r"%[^\r\n]*", PROMPT],
        timeout=40,
    )
    if idx != 0:
        raise RuntimeError(f"CA authenticate failed: {clean(child.before)[-400:]}")
    child.sendline("yes")
    child.expect(PROMPT, timeout=30)


def enroll_and_sign(child: pexpect.spawn) -> None:
    challenge = "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(28))
    child.sendline(f"crypto ca enroll {TP}")
    child.expect(r"Password:\s*", timeout=20)
    child.sendline(challenge)
    child.expect(r"Re-enter Password:\s*", timeout=20)
    child.sendline(challenge)

    csr = None
    while True:
        idx = child.expect(
            [r"-----BEGIN CERTIFICATE REQUEST-----", r"\[yes/no\]:\s*", PROMPT],
            timeout=40,
        )
        if idx == 0:
            child.expect(r"-----END CERTIFICATE REQUEST-----", timeout=20)
            body = clean(child.before).lstrip("\n")
            csr = "-----BEGIN CERTIFICATE REQUEST-----\n" + body + "-----END CERTIFICATE REQUEST-----\n"
            idx2 = child.expect([r"\[yes/no\]:\s*", PROMPT], timeout=20)
            if idx2 == 0:
                child.sendline("no")
                try:
                    child.expect(PROMPT, timeout=15)
                except pexpect.TIMEOUT:
                    pass
            break
        if idx == 1:
            before = clean(child.before)
            if "Display Certificate Request" in before:
                child.sendline("yes")
            else:
                child.sendline("no")
            continue
        raise RuntimeError(f"enrollment did not return a CSR: {clean(child.before)[-400:]}")
    if not csr:
        raise RuntimeError("empty CSR")
    SRV_CSR.write_text(csr, encoding="utf-8")
    os.chmod(SRV_CSR, 0o644)
    # Save the revocation challenge host-only.
    fd = os.open(str(CHALLENGE_FILE), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(challenge + "\n")

    ext = (
        "basicConstraints=CA:FALSE\n"
        "keyUsage=critical,digitalSignature,keyEncipherment\n"
        "extendedKeyUsage=serverAuth\n"
        "subjectAltName=DNS:OSL-CORE1-XR1,DNS:osl-core1-xr1.srv6ispcourse.local,IP:172.20.32.61\n"
    )
    with tempfile.NamedTemporaryFile("w", suffix=".cnf", delete=False) as tf:
        tf.write(ext)
        ext_path = tf.name
    try:
        proc = subprocess.run(
            [
                "openssl", "x509", "-req", "-in", str(SRV_CSR),
                "-CA", str(CA_CRT), "-CAkey", str(CA_KEY),
                "-CAserial", str(CA_SRL), "-CAcreateserial",
                "-out", str(SRV_CRT), "-days", "825", "-sha384",
                "-extfile", ext_path,
            ],
            capture_output=True, text=True,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"openssl sign failed: {proc.stderr.strip()}")
        os.chmod(SRV_CRT, 0o644)
    finally:
        try:
            os.unlink(ext_path)
        except OSError:
            pass


def import_cert(child: pexpect.spawn) -> None:
    cert_pem = SRV_CRT.read_text(encoding="utf-8")
    child.sendline(f"crypto ca import {TP} certificate")
    child.expect(r"Enter the base64/PEM encoded certificate", timeout=20)
    child.send(cert_pem)
    child.sendline("")
    child.expect(PROMPT, timeout=60)


def main() -> int:
    if os.geteuid() != 0:
        print("ERROR: run as root on bob (needs lab CA key and SSH to the lab)", file=sys.stderr)
        return 2
    if not CA_CRT.exists() or not CA_KEY.exists():
        print(f"ERROR: lab CA missing under {PKI_DIR}", file=sys.stderr)
        return 2

    child = spawn()
    try:
        login(child)
        print(f"target {HOST} ({XR_IP})")

        # 1. Domain name (required by crypto ca enroll on IOS-XR).
        dom = cmd(child, "show running-config domain name")
        if "srv6ispcourse.local" not in dom:
            ok, err = config_apply(child, ["domain name srv6ispcourse.local"])
            if not ok:
                raise RuntimeError(err)
            print("domain name: configured")

        # 2. RSA key pair (private key stays on the router).
        keys = cmd(child, "show crypto key mypubkey rsa")
        if f"Key label: {KEY}" not in keys:
            child.sendline(f"crypto key generate rsa {KEY}")
            idx = child.expect(
                [r"How many bits in the modulus", r"You already have keys defined", PROMPT],
                timeout=30,
            )
            if idx == 0:
                child.sendline("4096")
                child.expect(r"\[OK\]", timeout=120)
                child.expect(PROMPT, timeout=30)
            elif idx == 1:
                child.sendline("no")
                child.expect(PROMPT, timeout=30)
                raise RuntimeError(f"key {KEY} already existed but was not visible")
            print(f"RSA key: generated {KEY} (4096)")
        else:
            print(f"RSA key: {KEY} present")

        # 3. Trustpoint configuration.
        tp_cfg = cmd(child, f"show running-config crypto ca trustpoint {TP}")
        if not (
            "crypto ca trustpoint" in tp_cfg
            and f"rsakeypair {KEY}" in tp_cfg
            and "enrollment url terminal" in tp_cfg
        ):
            ok, err = config_apply(child, [
                f"crypto ca trustpoint {TP}",
                " enrollment terminal",
                f" subject-name CN={HOST}",
                f" rsakeypair {KEY}",
                " crl optional",
                " exit",
            ])
            if not ok:
                raise RuntimeError(err)
            print(f"trustpoint: configured {TP}")

        # 4. CA authenticate / CSR / import signed certificate.
        certs = cmd(child, f"show crypto ca certificates {TP}")
        has_ca = "CA certificate" in certs and "Graylog Lab CA" in certs
        has_router_cert = (
            "Router certificate" in certs
            and f"CN={HOST}" in certs
            and f"Associated Trustpoint: {TP}" in certs
        )
        if not has_ca:
            interactive_ca_auth(child)
            print("CA: authenticated lab CA in", TP)
        else:
            print("CA: already authenticated in", TP)
        if not has_router_cert:
            enroll_and_sign(child)
            import_cert(child)
            certs = cmd(child, f"show crypto ca certificates {TP}")
            if "Router certificate" not in certs or f"CN={HOST}" not in certs:
                raise RuntimeError(f"router certificate not installed: {certs[-400:]}")
            print(f"router certificate: enrolled, signed by lab CA and imported ({SRV_CRT.name})")
        else:
            print("router certificate: already installed")

        # 5. Local user matching the client certificate CN (cert-only gRPC auth).
        user_cfg = cmd(child, f"show running-config username {CERT_USER}")
        if f"username {CERT_USER}" not in user_cfg:
            pw = "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(32))
            fd = os.open(str(USER_SECRET), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(pw + "\n")
            ok, err = config_apply(child, [
                f"username {CERT_USER}",
                " group root-lr",
                " group cisco-support",
                f" secret {pw}",
                " exit",
            ])
            if not ok:
                raise RuntimeError(err)
            print(f"gRPC user: created {CERT_USER} (cert-CN mapped; secret host-only)")
        else:
            print(f"gRPC user: {CERT_USER} present")

        # 6. Named gRPC server with mTLS, GNMI only, explicit TLS policy.
        grpc_cfg = cmd(child, "show running-config grpc")
        needs_grpc = not all(
            token in grpc_cfg
            for token in (
                "server GNMI",
                f"port {PORT}",
                f"listen-addresses {XR_IP}",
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
            ok, err = config_apply(child, [
                "grpc",
                " gnsi service authz default-policy allow-all",
                " server GNMI",
                f"  port {PORT}",
                f"  listen-addresses {XR_IP}",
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
            print("gRPC server: configured GNMI (mTLS, port 57400, TLS 1.2/1.3 AEAD)")
        else:
            print("gRPC server: already configured")

        # 7. Management ACL (applied last; keep .1 SSH allowed for reprovision).
        iface_cfg = cmd(child, "show running-config interface MgmtEth0/RP0/CPU0/0")
        acl_cfg = cmd(child, "show running-config ipv4 access-list GNMI-MGMT-IN")
        if "ipv4 access-group GNMI-MGMT-IN ingress" not in iface_cfg or "deny ipv4 any any" not in acl_cfg:
            ok, err = config_apply(child, [
                "ipv4 access-list GNMI-MGMT-IN",
                f" 10 permit tcp {ALLOWED_HOST} 0.0.0.0 {XR_IP} 0.0.0.0 eq {PORT}",
                f" 20 permit tcp {ALLOWED_HOST} 0.0.0.0 eq 6514 {XR_IP} 0.0.0.0",
                f" 30 permit tcp {ALLOWED_HOST} 0.0.0.0 {XR_IP} 0.0.0.0 eq 22",
                f" 40 permit icmp {ALLOWED_HOST} 0.0.0.0 {XR_IP} 0.0.0.0",
                " 50 deny ipv4 any any",
                " exit",
                "interface MgmtEth0/RP0/CPU0/0",
                " ipv4 access-group GNMI-MGMT-IN ingress",
                " exit",
            ])
            if not ok:
                raise RuntimeError(err)
            print("ACL: GNMI-MGMT-IN applied on MgmtEth0/RP0/CPU0/0")
        else:
            print("ACL: GNMI-MGMT-IN already applied")

        # Summary state
        grpc_cfg = cmd(child, "show running-config grpc")
        acl_show = cmd(child, "show running-config ipv4 access-list GNMI-MGMT-IN")
        print("--- grpc ---")
        print(grpc_cfg.strip())
        print("--- acl ---")
        print(acl_show.strip())
        return 0
    finally:
        try:
            child.sendline("exit")
        except Exception:
            pass
        child.close(force=True)


if __name__ == "__main__":
    raise SystemExit(main())
