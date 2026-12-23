#!/usr/bin/env python3
"""Provision hardened gNMI (PKI + mTLS client auth) on OSL-CORE1-XE1 (c8000v).

Security intent (AGENTS.md 4.1):
  * gNMI is TLS-only; the insecure gNMI server is never enabled.
  * The server certificate (CN/SAN OSL-CORE1-XE1, SAN IP 172.20.32.60) is
    issued from the lab CA (/srv/lab/graylog-pki). Private keys stay host-only.
  * Client certificates are required and verified against the lab CA
    (`gnxi secure-client-auth`, `gnxi secure-trustpoint GNMI_TRUST`).
  * The management interface ACL (MGMT-IN) permits TCP/57400 only from the
    k3s node/lab gateway address 172.20.32.1 and denies everything else.
  * restconf/netconf/http servers are kept disabled; SCP server is disabled
    again after the PKCS#12 bundle has been imported.

The script is idempotent and runs as root on bob after the lab is deployed:

  sudo python3 /home/cave/.clab/srv6ispcourse/scripts/provision_mdt_gnmi.py
"""
from __future__ import annotations

import argparse
import os
import pathlib
import secrets
import subprocess
import sys
import tempfile

import pexpect

PASS = os.environ.get("LAB_PASSWORD", "Minions12345")
XE_IP = os.environ.get("XE_IP", "172.20.32.60")
HOST = "OSL-CORE1-XE1"
TRUSTPOINT = "GNMI_TRUST"
GNMI_PORT = "57400"
ALLOWED_HOST = os.environ.get("GNMI_ALLOWED_HOST", "172.20.32.1")
PKI_DIR = pathlib.Path(os.environ.get("LAB_PKI_DIR", "/srv/lab/graylog-pki"))
CA_CRT = PKI_DIR / "ca.crt"
CA_KEY = PKI_DIR / "ca.key"
CA_SRL = PKI_DIR / "ca.srl"
SRV_CRT = PKI_DIR / "gnmi-server-OSL-CORE1-XE1.crt"
SRV_KEY = PKI_DIR / "gnmi-server-OSL-CORE1-XE1.key"
PROMPT = rf"{HOST}[^\r\n]*#"
SSH_OPTS = [
    "-tt",
    "-o", "StrictHostKeyChecking=no",
    "-o", "UserKnownHostsFile=/dev/null",
    "-o", "ConnectTimeout=20",
    "-o", "LogLevel=ERROR",
]


def run(cmd: list[str], env: dict | None = None, input_text: str | None = None) -> subprocess.CompletedProcess:
    proc = subprocess.run(cmd, input=input_text, env=env, text=True, capture_output=True)
    if proc.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd[:3])} failed: {proc.stderr.strip() or proc.stdout.strip()}")
    return proc


def ensure_server_cert() -> str:
    if SRV_CRT.exists() and SRV_KEY.exists():
        check = subprocess.run(
            ["openssl", "verify", "-CAfile", str(CA_CRT), str(SRV_CRT)],
            capture_output=True, text=True,
        )
        if check.returncode == 0:
            return "existing"
        raise RuntimeError(f"existing server cert is not signed by the lab CA: {check.stdout.strip()} {check.stderr.strip()}")
    if not CA_CRT.exists() or not CA_KEY.exists():
        raise RuntimeError(f"lab CA is missing under {PKI_DIR}")
    SRV_KEY.touch(mode=0o600, exist_ok=False)
    os.chmod(SRV_KEY, 0o600)
    run(["openssl", "genrsa", "-out", str(SRV_KEY), "4096"])
    os.chmod(SRV_KEY, 0o600)
    with tempfile.TemporaryDirectory() as td:
        csr = pathlib.Path(td) / "req.csr"
        ext = pathlib.Path(td) / "ext.cnf"
        ext.write_text(
            "basicConstraints=CA:FALSE\n"
            "keyUsage=critical,digitalSignature,keyEncipherment\n"
            "extendedKeyUsage=serverAuth\n"
            f"subjectAltName=DNS:{HOST},DNS:{HOST.lower()},IP:{XE_IP}\n",
            encoding="utf-8",
        )
        run([
            "openssl", "req", "-new", "-key", str(SRV_KEY),
            "-subj", f"/CN={HOST}", "-out", str(csr),
        ])
        run([
            "openssl", "x509", "-req", "-in", str(csr),
            "-CA", str(CA_CRT), "-CAkey", str(CA_KEY),
            "-CAserial", str(CA_SRL), "-CAcreateserial",
            "-out", str(SRV_CRT), "-days", "825", "-sha384",
            "-extfile", str(ext),
        ])
        os.chmod(SRV_CRT, 0o644)
    return "generated"


def build_pfx() -> tuple[pathlib.Path, str, str]:
    pw = secrets.token_urlsafe(24)
    td = tempfile.mkdtemp(prefix="gnmi-pfx-")
    os.chmod(td, 0o700)
    pfx = pathlib.Path(td) / "gnmi.pfx"
    env = os.environ.copy()
    env["PFX_PASS"] = pw
    # IOS-XE 17.10 accepts only the legacy PKCS#12 PBE (3DES/SHA1) bundle;
    # the bundle is uploaded over SSH, imported once with a random one-time
    # password and deleted from bootflash immediately.
    run([
        "openssl", "pkcs12", "-export", "-legacy", "-out", str(pfx),
        "-inkey", str(SRV_KEY), "-in", str(SRV_CRT),
        "-certfile", str(CA_CRT), "-name", TRUSTPOINT,
        "-passout", "env:PFX_PASS",
    ], env=env)
    os.chmod(pfx, 0o600)
    return pfx, pw, td


def spawn() -> pexpect.spawn:
    return pexpect.spawn(
        "sshpass", ["-p", PASS, "ssh", *SSH_OPTS, f"cave@{XE_IP}"],
        encoding="utf-8", codec_errors="replace", timeout=60,
    )


def cli_login(child: pexpect.spawn) -> None:
    idx = child.expect([r"Press RETURN to get started", r"[A-Za-z0-9_.-]+[>#]"], timeout=90)
    if idx == 0:
        child.sendline("")
        child.expect(r"[A-Za-z0-9_.-]+[>#]", timeout=60)
    if child.after.strip().endswith(">"):
        child.sendline("enable")
        child.expect(PROMPT, timeout=30)
    child.sendline("terminal length 0")
    child.expect(PROMPT, timeout=20)
    child.sendline("terminal width 200")
    child.expect(PROMPT, timeout=20)


def cli_cmd(child: pexpect.spawn, command: str, timeout: int = 40) -> str:
    child.sendline(command)
    child.expect(PROMPT, timeout=timeout)
    out = child.before.replace("\r", "")
    lines = out.splitlines()
    if lines and command.strip() in lines[0]:
        lines = lines[1:]
    return "\n".join(lines)


def cli_config(child: pexpect.spawn, commands: list[str], timeout: int = 60) -> list[tuple[str, str]]:
    errors: list[tuple[str, str]] = []
    child.sendline("configure terminal")
    child.expect(PROMPT, timeout=30)
    for c in commands:
        child.sendline(c)
        try:
            child.expect(PROMPT, timeout=timeout)
        except pexpect.TIMEOUT:
            errors.append((c, "timeout waiting for prompt"))
            continue
        out = child.before.replace("\r", "")
        if any(tok in out for tok in ("% Invalid input", "% Incomplete command", "% Ambiguous command", "% Error")):
            errors.append((c, out.strip()[-200:]))
    child.sendline("end")
    child.expect(PROMPT, timeout=30)
    return errors


def save_config(child: pexpect.spawn) -> None:
    child.sendline("write memory")
    idx = child.expect(
        [r"\[OK\]", r"\[Failed\]", r"Destination filename", PROMPT], timeout=240
    )
    if idx == 1:
        raise RuntimeError("write memory failed")
    if idx == 2:
        child.sendline("")
        idx = child.expect([r"\[OK\]", r"\[Failed\]", PROMPT], timeout=240)
        if idx == 1:
            raise RuntimeError("write memory failed")
    # Consume the prompt after [OK] / the command.
    child.expect(PROMPT, timeout=60)


def upload_pfx(pfx: pathlib.Path) -> None:
    proc = subprocess.run(
        [
            "sshpass", "-p", PASS, "scp", "-O",
            "-o", "StrictHostKeyChecking=no",
            "-o", "UserKnownHostsFile=/dev/null",
            "-o", "LogLevel=ERROR",
            str(pfx), f"cave@{XE_IP}:bootflash:gnmi.pfx",
        ],
        capture_output=True, text=True, timeout=180,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"scp upload failed: {proc.stderr.strip() or proc.stdout.strip()}")


def import_pkcs12(child: pexpect.spawn, password: str) -> str:
    child.sendline(
        f"crypto pki import {TRUSTPOINT} pkcs12 bootflash:gnmi.pfx password {password}"
    )
    # The import command asks for "Source filename [gnmi.pfx]?" first.
    idx = child.expect(
        [
            r"Source filename \[gnmi\.pfx\]\?",
            r"Imported PKCS12 file successfully",
            r"Import PKCS12 operation completed successfully",
            r"% Error[^\r\n]*",
            r"%[^\r\n]*failed[^\r\n]*",
        ],
        timeout=120,
    )
    if idx == 0:
        child.sendline("")
        idx = child.expect(
            [
                r"Imported PKCS12 file successfully",
                r"Import PKCS12 operation completed successfully",
                r"% Error[^\r\n]*",
                r"%[^\r\n]*failed[^\r\n]*",
            ],
            timeout=120,
        )
    out = child.before.replace("\r", "")
    child.expect(PROMPT, timeout=60)
    if idx in (1, 2):
        return "ok"
    lines = [l.strip() for l in out.splitlines() if l.strip()]
    return "error: " + (lines[-1][:240] if lines else "unknown error")


def clean_pfx(child: pexpect.spawn) -> None:
    child.sendline("delete /force bootflash:gnmi.pfx")
    child.expect(PROMPT, timeout=30)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="print gNMI state and exit")
    args = ap.parse_args()

    if args.check:
        child = spawn()
        try:
            cli_login(child)
            print(cli_cmd(child, "show gnxi state"))
            print(cli_cmd(child, f"show crypto pki trustpoint {TRUSTPOINT}"))
        finally:
            child.close(force=True)
        return 0

    if os.geteuid() != 0:
        print("ERROR: run as root on bob (needs lab CA key and SSH to the lab)", file=sys.stderr)
        return 2

    cert_status = ensure_server_cert()
    print(f"server certificate: {cert_status} ({SRV_CRT})")

    pfx, pw, td = build_pfx()
    child = spawn()
    try:
        cli_login(child)
        tp = cli_cmd(child, f"show crypto pki trustpoint {TRUSTPOINT}")
        gnxi = cli_cmd(child, "show gnxi state")
        print("gnxi state before:", " ".join(gnxi.split())[:300])

        need_import = "Certificate configured" not in tp and "General Purpose" not in tp and "RSA General Purpose" not in tp
        # A configured trustpoint shows certificate/key usage lines; presence of
        # an "Associated Trustpoints" style entry is handled by checking the
        # gnxi state below as well.  On a fresh router the trustpoint is absent.
        if TRUSTPOINT in tp and ("Key pair configured" in tp or "RSA Key pair" in tp or "Certificate configured" in tp):
            need_import = False

        config_errors: list[tuple[str, str]] = []
        if need_import:
            # Temporarily enable SCP for the upload, then disable it again.
            config_errors += cli_config(child, ["ip scp server enable"])
            save_config(child)
            upload_pfx(pfx)
            config_errors += cli_config(child, [
                f"crypto pki trustpoint {TRUSTPOINT}",
                " enrollment terminal",
                " revocation-check none",
                " exit",
            ])
            result = import_pkcs12(child, pw)
            if result != "ok":
                raise RuntimeError(f"pkcs12 import failed: {result}")
            clean_pfx(child)
            print("pkcs12 imported into trustpoint", TRUSTPOINT)

        # Harden and enable gNMI (secure server only, client cert auth).
        gnxi_cmds = [
            "gnxi",
            f"gnxi secure-trustpoint {TRUSTPOINT}",
            "gnxi secure-client-auth",
            f"gnxi secure-port {GNMI_PORT}",
            "gnxi secure-server",
            "no restconf",
            "no netconf-yang",
            "no ip http server",
            "no ip http secure-server",
            "no ip scp server enable",
        ]
        # Ensure the inbound mgmt ACL has the current gateway allow entry.
        gnxi_cmds += [
            "ip access-list extended MGMT-IN",
            f" permit tcp host {ALLOWED_HOST} host {XE_IP} eq {GNMI_PORT}",
            " exit",
        ]
        errors = cli_config(child, gnxi_cmds)
        rejected = {cmd for cmd, _ in errors}
        if "gnxi" in rejected or f"gnxi secure-trustpoint {TRUSTPOINT}" in rejected:
            print(
                "ERROR: this IOS-XE image does not support the 'gnxi' gNMI CLI "
                "(c8000v 17.10.01a lacks gnmib); PKI trustpoint/GNMI server not configured",
                file=sys.stderr,
            )
            # Still disable SCP/restconf/netconf and save the PKI import.
            cli_config(child, [
                "no restconf", "no netconf-yang", "no ip http server",
                "no ip http secure-server", "no ip scp server enable",
            ])
            save_config(child)
            return 3
        if errors:
            print("WARN: some config commands were rejected:", file=sys.stderr)
            for cmd, out in errors:
                print(f"  {cmd}: {out}", file=sys.stderr)
        save_config(child)

        state = cli_cmd(child, "show gnxi state")
        print("gnxi state after:")
        print(state)
        acl = cli_cmd(child, "show access-lists MGMT-IN")
        if f"eq {GNMI_PORT}" not in acl:
            print("ERROR: MGMT-IN ACL does not contain the gNMI port rule", file=sys.stderr)
            return 1
        if "secure server" not in state.lower() and "gnmi" not in state.lower():
            print("ERROR: gNMI secure server did not come up", file=sys.stderr)
            return 1
        return 0
    finally:
        child.close(force=True)
        try:
            for p in pathlib.Path(td).glob("*"):
                p.unlink()
            pathlib.Path(td).rmdir()
        except OSError:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
