#!/usr/bin/env python3
"""Ensure the MongoDB `graylog` user exists for Graylog internal transport.

The `graylog-db-auth` Secret (OpenSearch/MongoDB passwords, bcrypt hash and
role mapping) is provisioned declaratively by `tools/provision_secrets.py`
from the graylog chart's `secret-requirements.yaml`; this script only reads
that existing Secret and creates/verifies the matching MongoDB users (using
the localhost exception on first start). Safe to re-run.

Run on bob as root (or via sudo) after the MongoDB pod is ready (chart
deployed from `/home/cave/.clab/k8s`):
  sudo python3 /home/cave/.clab/k8s/graylog/provision_internal_auth.py
"""
from __future__ import annotations

import argparse
import base64
import json
import subprocess
import sys

NAMESPACE = "logging"
SECRET_NAME = "graylog-db-auth"


def kubectl(args: list[str], input_text: str | None = None, check: bool = True) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        ["kubectl", "-n", NAMESPACE, *args],
        input=input_text,
        text=True,
        capture_output=True,
    )
    if check and proc.returncode != 0:
        raise RuntimeError(f"kubectl {' '.join(args)} failed: {proc.stderr.strip()[:1000]}")
    return proc


def get_secret_data(name: str) -> dict[str, str] | None:
    proc = kubectl(["get", "secret", name, "-o", "json"], check=False)
    if proc.returncode != 0:
        return None
    obj = json.loads(proc.stdout)
    return {
        key: base64.b64decode(value).decode()
        for key, value in obj.get("data", {}).items()
    }


def ensure_secret() -> dict[str, str]:
    existing = get_secret_data(SECRET_NAME) or {}
    required = (
        "mongodb-password", "mongodb-admin-password", "opensearch-password",
        "internal_users.yml", "roles_mapping.yml",
    )
    missing = [k for k in required if k not in existing]
    if missing:
        raise SystemExit(
            f"ERROR: Secret {SECRET_NAME} missing keys {missing}; run "
            "tools/provision_secrets.py from the graylog chart first"
        )
    print(f"secret: {SECRET_NAME} present (provisioned declaratively)")
    return existing


def ensure_mongo_user(data: dict[str, str]) -> None:
    mongo_pw = data["mongodb-password"]
    # 1. If the user already works, do nothing.
    check = kubectl(
        [
            "exec", "-i", "mongodb-0", "--", "mongosh", "--quiet",
            "--tls", "--tlsCAFile", "/etc/mongo/tls/ca.crt",
            "--host", "127.0.0.1", "--port", "27017",
            "--authenticationDatabase", "graylog",
            "--username", "graylog", "--password", mongo_pw,
            "--eval", "db.adminCommand({ping:1}).ok",
        ],
        check=False,
    )
    if check.returncode == 0 and "1" in check.stdout:
        print("mongo: graylog user exists (TLS + SCRAM auth works)")
        return

    # 2. First-run localhost exception: create the first (admin) user without
    # auth.  MongoDB only allows the first user to be created in the admin DB.
    admin_pw = data["mongodb-admin-password"]
    admin_js = (
        f'const pwd="{admin_pw}";'
        'try {'
        '  db.getSiblingDB("admin").createUser({user:"graylog-admin", pwd:pwd,'
        '    roles:[{role:"userAdminAnyDatabase", db:"admin"}, {role:"clusterMonitor", db:"admin"}]});'
        '  print("created");'
        '} catch (e) {'
        '  if (/already exists/i.test(e.message)) { print("exists"); } else { throw e; }'
        '}'
    )
    admin_created = kubectl(
        [
            "exec", "-i", "mongodb-0", "--", "mongosh", "--quiet",
            "--tls", "--tlsCAFile", "/etc/mongo/tls/ca.crt",
            "--host", "127.0.0.1", "--port", "27017",
            "--eval", admin_js,
        ],
        check=False,
    )
    if admin_created.returncode != 0:
        raise RuntimeError(
            f"could not create MongoDB admin user: {admin_created.stderr.strip() or admin_created.stdout.strip()}"
        )
    admin_out = admin_created.stdout.strip().splitlines()[-1] if admin_created.stdout.strip() else ""
    print(f"mongo: admin user ensured ({admin_out or 'ok'})")

    # 3. Create the least-privilege Graylog database user via the admin user.
    js = (
        'const d=db.getSiblingDB("graylog");'
        f'const pwd="{mongo_pw}";'
        'try {'
        '  d.createUser({user:"graylog", pwd:pwd, roles:[{role:"readWrite", db:"graylog"}]});'
        '  print("created");'
        '} catch (e) {'
        '  if (/already exists/i.test(e.message)) { print("exists"); } else { throw e; }'
        '}'
    )
    created = kubectl(
        [
            "exec", "-i", "mongodb-0", "--", "mongosh", "--quiet",
            "--tls", "--tlsCAFile", "/etc/mongo/tls/ca.crt",
            "--host", "127.0.0.1", "--port", "27017",
            "--authenticationDatabase", "admin",
            "--username", "graylog-admin", "--password", admin_pw,
            "--eval", js,
        ],
        check=False,
    )
    if created.returncode != 0:
        raise RuntimeError(
            f"could not create MongoDB graylog user: {created.stderr.strip() or created.stdout.strip()}"
        )
    out = created.stdout.strip().splitlines()[-1] if created.stdout.strip() else ""
    print(f"mongo: graylog user provisioned ({out or 'ok'})")

    # 3. Verify authenticated TLS ping again.
    verify = kubectl(
        [
            "exec", "-i", "mongodb-0", "--", "mongosh", "--quiet",
            "--tls", "--tlsCAFile", "/etc/mongo/tls/ca.crt",
            "--host", "127.0.0.1", "--port", "27017",
            "--authenticationDatabase", "graylog",
            "--username", "graylog", "--password", mongo_pw,
            "--eval", "db.adminCommand({ping:1}).ok",
        ],
        check=False,
    )
    if verify.returncode != 0 or "1" not in verify.stdout:
        raise RuntimeError(
            f"mongo user verification failed: {verify.stderr.strip() or verify.stdout.strip()}"
        )
    print("mongo: graylog user verified over TLS + SCRAM")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", choices=["secret", "mongo", "all"], default="mongo")
    args = ap.parse_args()
    try:
        data = ensure_secret()
        if args.stage in ("mongo", "all"):
            ensure_mongo_user(data)
        print("OK")
        return 0
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
