#!/usr/bin/env python3
"""Provision Kubernetes Secrets declared by the lab Helm charts.

Each chart contains `secret-requirements.yaml`. This script discovers those
files, loads the local git-ignored secret store (`infra/k8s/.secrets/`,
mode 700/600), imports existing Kubernetes Secrets and legacy lab-CA files
instead of rotating them, generates only missing material, and applies the
resulting Kubernetes Secrets.

Run on bob with root privileges (needed to read the root-only lab CA):

  sudo python3 /home/cave/.clab/k8s/tools/provision_secrets.py
  sudo python3 /home/cave/.clab/k8s/tools/provision_secrets.py --check
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import pathlib
import secrets
import shutil
import string
import subprocess
import sys
import tempfile

import yaml


class ProvisionError(RuntimeError):
    pass


def b64e(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def b64d(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"))


class SecretProvisioner:
    def __init__(
        self,
        root: pathlib.Path,
        store: pathlib.Path,
        pki_dir: pathlib.Path,
        kubectl: str,
        no_apply: bool = False,
    ) -> None:
        self.root = root.resolve()
        self.store = store.resolve()
        self.pki_dir = pki_dir
        self.kubectl_bin = kubectl
        self.no_apply = no_apply
        self.use_sudo = os.geteuid() != 0
        self.store.mkdir(parents=True, exist_ok=True)
        try:
            self.store.chmod(0o700)
        except OSError:
            pass

    # ------------------------------------------------------------------ k8s
    def kubectl(self, args: list[str], input_text: str | None = None, check: bool = True) -> subprocess.CompletedProcess:
        cmd = (["sudo"] if self.use_sudo else []) + [self.kubectl_bin, *args]
        proc = subprocess.run(cmd, input=input_text, text=True, capture_output=True)
        if check and proc.returncode != 0:
            raise ProvisionError(
                f"{' '.join(cmd)} failed: {proc.stderr.strip() or proc.stdout.strip()}"
            )
        return proc

    def fetch_cluster_secret(self, namespace: str, name: str) -> dict[str, bytes] | None:
        proc = self.kubectl(
            ["-n", namespace, "get", "secret", name, "-o", "json"], check=False
        )
        if proc.returncode != 0:
            if "NotFound" in proc.stderr or "not found" in proc.stderr.lower():
                return None
            raise ProvisionError(
                f"kubectl get secret {namespace}/{name} failed: {proc.stderr.strip()}"
            )
        obj = json.loads(proc.stdout)
        return {k: b64d(v) for k, v in obj.get("data", {}).items()}

    def apply_cluster_secret(self, namespace: str, name: str, data: dict[str, bytes]) -> bool:
        existing = self.fetch_cluster_secret(namespace, name)
        if existing == data:
            return False
        if self.no_apply:
            return False
        manifest = {
            "apiVersion": "v1",
            "kind": "Secret",
            "metadata": {"name": name, "namespace": namespace},
            "type": "Opaque",
            "data": {k: b64e(v) for k, v in sorted(data.items())},
        }
        self.kubectl(
            ["apply", "-f", "-"],
            input_text=json.dumps(manifest),
        )
        return True

    # ---------------------------------------------------------------- local
    def local_path(self, namespace: str, name: str) -> pathlib.Path:
        return self.store / namespace / f"{name}.json"

    def load_local(self, namespace: str, name: str) -> dict[str, bytes] | None:
        path = self.local_path(namespace, name)
        if not path.exists():
            return None
        obj = json.loads(path.read_text(encoding="utf-8"))
        return {k: b64d(v) for k, v in obj.get("data", {}).items()}

    def save_local(self, namespace: str, name: str, data: dict[str, bytes]) -> None:
        ns_dir = self.store / namespace
        ns_dir.mkdir(parents=True, exist_ok=True)
        try:
            ns_dir.chmod(0o700)
        except OSError:
            pass
        manifest = {
            "apiVersion": "v1",
            "kind": "Secret",
            "metadata": {"name": name, "namespace": namespace},
            "type": "Opaque",
            "data": {k: b64e(v) for k, v in sorted(data.items())},
        }
        path = self.local_path(namespace, name)
        tmp = path.with_suffix(".json.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(manifest, fh, sort_keys=True, indent=2)
            fh.write("\n")
        tmp.replace(path)
        path.chmod(0o600)

    # -------------------------------------------------------------- hosting
    @staticmethod
    def write_host_file(path: pathlib.Path, value: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(value)
        path.chmod(0o600)
        # When run under sudo, keep new host files owned by the invoking user.
        uid = os.environ.get("SUDO_UID")
        gid = os.environ.get("SUDO_GID")
        if uid and gid and os.geteuid() == 0:
            try:
                os.chown(path, int(uid), int(gid))
            except OSError:
                pass

    def ensure_host_files(self, requirements: dict, states: dict[tuple[str, str], dict[str, bytes]]) -> None:
        for hf in requirements.get("hostFiles", []):
            path = pathlib.Path(hf["path"])
            if path.exists() and path.stat().st_size > 0:
                continue
            # Recover the file from an existing/imported secret if one declares it.
            recovered: bytes | None = None
            for (ns, name), data in states.items():
                for secret in requirements.get("secrets", []):
                    if secret["name"] != name or secret["namespace"] != ns:
                        continue
                    for entry in secret.get("entries", []):
                        if entry.get("type") == "host-file" and entry.get("path") == str(path):
                            if entry["key"] in data:
                                recovered = data[entry["key"]]
                                break
                    if recovered:
                        break
                if recovered:
                    break
            if recovered is not None:
                self.write_host_file(path, recovered)
                print(f"  host file {path}: restored from existing Secret data")
                continue
            size = int(hf.get("bytes", 16))
            encoding = hf.get("encoding", "hex")
            value = self.random_value(size, encoding)
            self.write_host_file(path, (value + "\n").encode("utf-8"))
            print(f"  host file {path}: generated ({encoding}, {size} bytes, mode 600)")

    @staticmethod
    def random_value(size: int, encoding: str) -> str:
        if encoding == "hex":
            return secrets.token_hex(size)
        if encoding == "base64":
            return base64.b64encode(os.urandom(size)).decode("ascii")
        raise ProvisionError(f"unsupported encoding: {encoding}")

    # ------------------------------------------------------------- openssl
    def issue_leaf(self, entry: dict, ca_crt: pathlib.Path, ca_key: pathlib.Path) -> tuple[bytes, bytes]:
        cn = entry["commonName"]
        days = int(entry.get("days", 730))
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="srv6-leaf-"))
        try:
            os.chmod(tmp, 0o700)
            key = tmp / "key.pem"
            csr = tmp / "req.csr"
            crt = tmp / "crt.pem"
            ext = tmp / "ext.cnf"
            serial = tmp / "ca.srl"
            subprocess.run(
                ["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:4096", "-out", str(key)],
                check=True,
                capture_output=True,
            )
            subprocess.run(
                ["openssl", "req", "-new", "-key", str(key), "-sha384", "-subj", f"/CN={cn}", "-out", str(csr)],
                check=True,
                capture_output=True,
            )
            lines = [
                "basicConstraints=critical,CA:FALSE",
                "keyUsage=critical,digitalSignature,keyEncipherment",
            ]
            eku = entry.get("extendedKeyUsage") or []
            if eku:
                lines.append("extendedKeyUsage=" + ",".join(eku))
            san = []
            for dns in entry.get("sanDns") or []:
                san.append(f"DNS:{dns}")
            for ip in entry.get("sanIps") or []:
                san.append(f"IP:{ip}")
            if san:
                lines.append("subjectAltName=" + ",".join(san))
            ext.write_text("\n".join(lines) + "\n", encoding="utf-8")
            subprocess.run(
                [
                    "openssl", "x509", "-req", "-in", str(csr),
                    "-CA", str(ca_crt), "-CAkey", str(ca_key),
                    "-CAserial", str(serial), "-CAcreateserial",
                    "-out", str(crt), "-days", str(days), "-sha384",
                    "-extfile", str(ext),
                ],
                check=True,
                capture_output=True,
            )
            return crt.read_bytes(), key.read_bytes()
        except subprocess.CalledProcessError as exc:
            raise ProvisionError(
                f"openssl failed for {cn}: {exc.stderr.decode(errors='replace').strip()}"
            ) from exc
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def pki_file(self, name: str) -> pathlib.Path:
        return self.pki_dir / name

    # --------------------------------------------------------------- entries
    def ensure_entry(
        self,
        chart: pathlib.Path,
        entry: dict,
        data: dict[str, bytes],
        namespace: str,
        secret_name: str,
    ) -> str:
        key = entry["key"]
        kind = entry["type"]

        if kind == "lab-ca-cert":
            if key not in data:
                ca = self.pki_file("ca.crt")
                if not ca.exists():
                    raise ProvisionError(
                        f"lab CA missing at {ca}; run tools/bootstrap_lab_ca.sh first"
                    )
                data[key] = ca.read_bytes()
                return "generated from lab CA"
            return "present"

        if kind == "lab-ca-leaf":
            key_key = entry.get("keyKey")
            if not key_key:
                raise ProvisionError(f"{secret_name}/{key}: lab-ca-leaf needs keyKey")
            has_crt = key in data
            has_key = key_key in data
            if has_crt and has_key:
                return "present"
            if has_crt or has_key:
                raise ProvisionError(
                    f"{secret_name}: partial certificate pair ({key}/{key_key}); "
                    "refusing to rotate automatically"
                )
            legacy = entry.get("importPkiName")
            if legacy:
                crt = self.pki_file(f"{legacy}.crt")
                priv = self.pki_file(f"{legacy}.key")
                if crt.exists() and priv.exists():
                    data[key] = crt.read_bytes()
                    data[key_key] = priv.read_bytes()
                    return f"imported from legacy PKI {legacy}.crt/.key"
            ca_crt = self.pki_file("ca.crt")
            ca_key = self.pki_file("ca.key")
            if not ca_crt.exists() or not ca_key.exists():
                raise ProvisionError(
                    f"lab CA missing at {self.pki_dir}; run tools/bootstrap_lab_ca.sh first"
                )
            cert_bytes, key_bytes = self.issue_leaf(entry, ca_crt, ca_key)
            data[key] = cert_bytes
            data[key_key] = key_bytes
            return f"issued new lab-CA certificate for CN={entry['commonName']}"

        if kind == "concat":
            if key not in data:
                parts = entry.get("parts") or []
                missing = [p for p in parts if p not in data]
                if missing:
                    raise ProvisionError(
                        f"{secret_name}/{key}: missing concat parts {missing}"
                    )
                data[key] = b"".join(data[p] for p in parts)
                return "composed"
            return "present"

        if kind == "random":
            if key not in data:
                value = self.random_value(int(entry.get("bytes", 24)), entry.get("encoding", "hex"))
                data[key] = value.encode("utf-8")
                return f"generated random {entry.get('encoding', 'hex')}"
            return "present"

        if kind == "host-file":
            path = pathlib.Path(entry["path"])
            if not path.exists() or path.stat().st_size == 0:
                if key in data:
                    self.write_host_file(path, data[key])
                    return f"piece restored to {path}"
                gen = entry.get("generate") or {}
                value = self.random_value(int(gen.get("bytes", 16)), gen.get("encoding", "hex"))
                self.write_host_file(path, (value + "\n").encode("utf-8"))
                data[key] = path.read_bytes()
                return f"generated host file {path} and copied"
            value = path.read_bytes()
            if data.get(key) != value:
                data[key] = value
                return f"copied from host file {path}"
            return "present"

        if kind == "sha256":
            if key not in data:
                hf = entry.get("hostFile")
                if not hf:
                    raise ProvisionError(f"{secret_name}/{key}: sha256 needs hostFile")
                text = pathlib.Path(hf).read_text(encoding="utf-8").strip()
                data[key] = hashlib.sha256(text.encode("utf-8")).hexdigest().encode("utf-8")
                return f"derived SHA-256 of {hf}"
            return "present"

        if kind == "literal":
            if key not in data:
                data[key] = str(entry["value"]).encode("utf-8")
                return "set literal"
            return "present"

        if kind == "template":
            if key not in data:
                variables: dict[str, str] = {}
                for var_name, spec in (entry.get("variables") or {}).items():
                    if isinstance(spec, dict) and "bcrypt" in spec:
                        src = spec["bcrypt"]
                        if src not in data:
                            raise ProvisionError(
                                f"{secret_name}/{key}: template source {src} missing"
                            )
                        try:
                            import bcrypt  # type: ignore
                        except ImportError as exc:
                            raise ProvisionError(
                                "python3 bcrypt module is required for templated bcrypt entries"
                            ) from exc
                        hashed = bcrypt.hashpw(
                            data[src].decode("utf-8").encode("utf-8"),
                            bcrypt.gensalt(rounds=int(spec.get("rounds", 12))),
                        ).decode("ascii")
                        if not hashed.startswith("$2y$"):
                            hashed = "$2y$" + hashed[4:]
                        variables[var_name] = hashed
                    elif isinstance(spec, dict) and ("key" in spec or "sourceKey" in spec):
                        src = spec.get("key", spec.get("sourceKey"))
                        if src not in data:
                            raise ProvisionError(
                                f"{secret_name}/{key}: template source {src} missing"
                            )
                        variables[var_name] = data[src].decode("utf-8")
                    elif isinstance(spec, dict) and "literal" in spec:
                        variables[var_name] = str(spec["literal"])
                    else:
                        variables[var_name] = str(spec)
                rendered = string.Template(entry["template"]).safe_substitute(variables)
                data[key] = rendered.encode("utf-8")
                return "rendered template"
            return "present"

        if kind == "file":
            rel = entry["path"]
            source = chart / rel
            if source.exists():
                value = source.read_bytes()
                if data.get(key) != value:
                    data[key] = value
                    return f"loaded from {source}"
                return "present"
            if key in data:
                return f"present (chart file {rel} not generated yet)"
            raise ProvisionError(
                f"{secret_name}/{key}: missing generated file {source}; "
                "run the chart's generator first"
            )

        raise ProvisionError(f"{secret_name}/{key}: unknown requirement type {kind!r}")

    # --------------------------------------------------------------- charts
    def discover_charts(self, only: list[str] | None) -> list[pathlib.Path]:
        charts = []
        for child in sorted(self.root.iterdir()):
            if not child.is_dir():
                continue
            if not (child / "Chart.yaml").exists() or not (child / "secret-requirements.yaml").exists():
                continue
            if only and child.name not in only:
                continue
            charts.append(child)
        return charts

    def provision(self, charts: list[pathlib.Path]) -> int:
        for chart in charts:
            req = yaml.safe_load((chart / "secret-requirements.yaml").read_text(encoding="utf-8")) or {}
            print(f"Chart {chart.name}:")
            states: dict[tuple[str, str], dict[str, bytes]] = {}
            origin: dict[tuple[str, str], str] = {}
            for secret in req.get("secrets", []):
                ns, name = secret["namespace"], secret["name"]
                local = self.load_local(ns, name)
                if local is not None:
                    states[(ns, name)] = local
                    origin[(ns, name)] = "loaded local store"
                else:
                    cluster = self.fetch_cluster_secret(ns, name)
                    if cluster is not None:
                        states[(ns, name)] = cluster
                        origin[(ns, name)] = "imported existing Kubernetes Secret (no rotation)"
                    else:
                        states[(ns, name)] = {}
                        origin[(ns, name)] = "new"
            self.ensure_host_files(req, states)
            for secret in req.get("secrets", []):
                ns, name = secret["namespace"], secret["name"]
                data = states[(ns, name)]
                before = {k: v for k, v in data.items()}
                changes: list[str] = []
                for entry in secret.get("entries", []):
                    result = self.ensure_entry(chart, entry, data, ns, name)
                    if result not in ("present",):
                        changes.append(f"{entry['key']}: {result}")
                if data != before or origin[(ns, name)] != "loaded local store" or not self.local_path(ns, name).exists():
                    self.save_local(ns, name, data)
                applied = self.apply_cluster_secret(ns, name, data)
                if origin[(ns, name)] != "loaded local store":
                    print(f"  secret {ns}/{name}: {origin[(ns, name)]}")
                elif data != before:
                    print(f"  secret {ns}/{name}: updated local store from host/generated sources")
                for change in changes:
                    print(f"    {change}")
                if applied:
                    print(f"  secret {ns}/{name}: applied to Kubernetes")
                elif self.fetch_cluster_secret(ns, name) == data:
                    print(f"  secret {ns}/{name}: unchanged in Kubernetes")
                else:
                    print(f"  secret {ns}/{name}: would apply (--no-apply)")
        return 0

    def check(self, charts: list[pathlib.Path]) -> int:
        failures = 0
        for chart in charts:
            req = yaml.safe_load((chart / "secret-requirements.yaml").read_text(encoding="utf-8")) or {}
            print(f"Chart {chart.name}:")
            for secret in req.get("secrets", []):
                ns, name = secret["namespace"], secret["name"]
                local = self.load_local(ns, name)
                if local is None:
                    print(f"  FAIL secret {ns}/{name}: missing from local store {self.store}")
                    failures += 1
                    continue
                missing = [e["key"] for e in secret.get("entries", []) if e["key"] not in local]
                if missing:
                    print(f"  FAIL secret {ns}/{name}: local store missing keys {missing}")
                    failures += 1
                    continue
                cluster = self.fetch_cluster_secret(ns, name)
                if cluster is None:
                    print(f"  FAIL secret {ns}/{name}: missing from Kubernetes")
                    failures += 1
                    continue
                if cluster != local:
                    print(f"  FAIL secret {ns}/{name}: Kubernetes Secret differs from local store")
                    failures += 1
                    continue
                extra_problems = []
                for entry in secret.get("entries", []):
                    if entry["type"] == "host-file":
                        path = pathlib.Path(entry["path"])
                        if not path.exists():
                            extra_problems.append(f"host file {path} missing")
                        elif path.read_bytes() != local[entry["key"]]:
                            extra_problems.append(f"host file {path} differs from Secret")
                        elif (path.stat().st_mode & 0o777) != 0o600:
                            extra_problems.append(f"host file {path} mode is not 600")
                    if entry["type"] == "sha256":
                        hf = pathlib.Path(entry["hostFile"])
                        if not hf.exists():
                            extra_problems.append(f"host file {hf} missing")
                        else:
                            expected = hashlib.sha256(
                                hf.read_text(encoding="utf-8").strip().encode("utf-8")
                            ).hexdigest().encode("utf-8")
                            if local[entry["key"]] != expected:
                                extra_problems.append(f"sha256 for {hf} does not match Secret")
                if extra_problems:
                    for problem in extra_problems:
                        print(f"  FAIL secret {ns}/{name}: {problem}")
                    failures += 1
                else:
                    print(f"  PASS secret {ns}/{name}: {len(local)} keys, local store + Kubernetes in sync")
        # Check declared host files across charts too.
        checked_files: set[str] = set()
        for chart in charts:
            req = yaml.safe_load((chart / "secret-requirements.yaml").read_text(encoding="utf-8")) or {}
            for hf in req.get("hostFiles", []):
                path = pathlib.Path(hf["path"])
                if str(path) in checked_files:
                    continue
                checked_files.add(str(path))
                if not path.exists():
                    print(f"FAIL host file {path}: missing")
                    failures += 1
                elif (path.stat().st_mode & 0o777) != 0o600:
                    print(f"FAIL host file {path}: mode {oct(path.stat().st_mode & 0o777)} (want 600)")
                    failures += 1
                else:
                    print(f"PASS host file {path}: present, mode 600")
        print("RESULT: PASS" if failures == 0 else f"RESULT: FAIL ({failures} problems)")
        return 0 if failures == 0 else 1


def main() -> int:
    default_root = pathlib.Path(__file__).resolve().parent.parent
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", type=pathlib.Path, default=default_root, help="directory containing the charts")
    ap.add_argument("--store", type=pathlib.Path, default=None, help="local secret store (default: <root>/.secrets)")
    ap.add_argument("--pki-dir", type=pathlib.Path, default=pathlib.Path("/srv/lab/graylog-pki"))
    ap.add_argument("--kubectl", default=shutil.which("kubectl") or "/usr/local/bin/kubectl")
    ap.add_argument("--chart", action="append", help="only this chart directory name (repeatable)")
    ap.add_argument("--check", action="store_true", help="verify local store, Kubernetes and host files without changing anything")
    ap.add_argument("--no-apply", action="store_true", help="update the local store but do not apply to Kubernetes")
    args = ap.parse_args()

    store = args.store or (args.root / ".secrets")
    prov = SecretProvisioner(args.root, store, args.pki_dir, args.kubectl, no_apply=args.no_apply)
    charts = prov.discover_charts(args.chart)
    if not charts:
        print("ERROR: no charts with secret-requirements.yaml found", file=sys.stderr)
        return 1
    try:
        return prov.check(charts) if args.check else prov.provision(charts)
    except ProvisionError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
