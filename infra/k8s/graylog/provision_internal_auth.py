#!/usr/bin/env python3
"""Provision out-of-band credentials for Graylog internal transport (issue #6).

Creates the Kubernetes secret `graylog-db-auth` (never committed to Git) with:
  * random OpenSearch client password for the `graylog` user
  * random MongoDB password for the `graylog` user
  * OpenSearch `internal_users.yml` containing the bcrypt hash of that password
  * OpenSearch `roles_mapping.yml` mapping `graylog` to the `all_access` role

Then ensures the MongoDB `graylog` user exists in the `graylog` database using
the localhost exception on first start.  Safe to re-run: existing passwords and
hashes are preserved, and an existing MongoDB user is left in place.

Run on bob (kubeconfig for k3s, python3 with the `bcrypt` module):
  python3 provision_internal_auth.py --stage secret   # before applying MongoDB
  kubectl apply -f 10-mongodb.yaml
  python3 provision_internal_auth.py --stage mongo    # after MongoDB is running
  # then apply 20-opensearch.yaml and 30-graylog.yaml
"""
from __future__ import annotations

import argparse
import base64
import json
import secrets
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
    try:
        import bcrypt  # type: ignore
    except ImportError as exc:  # pragma: no cover
        raise SystemExit("ERROR: python3 bcrypt module is required (python3-bcrypt)") from exc

    existing = get_secret_data(SECRET_NAME) or {}
    required = (
        "mongodb-password", "mongodb-admin-password", "opensearch-password",
        "internal_users.yml", "roles_mapping.yml",
    )
    if all(k in existing for k in required):
        print(f"secret: {SECRET_NAME} exists (reusing stored credentials)")
        return existing

    mongo_pw = existing.get("mongodb-password") or secrets.token_hex(24)
    mongo_admin_pw = existing.get("mongodb-admin-password") or secrets.token_hex(24)
    os_pw = existing.get("opensearch-password") or secrets.token_hex(24)

    if "internal_users.yml" in existing and "roles_mapping.yml" in existing:
        internal_users = existing["internal_users.yml"]
        roles_mapping = existing["roles_mapping.yml"]
    else:
        salt = bcrypt.gensalt(rounds=12)
        hashed = bcrypt.hashpw(os_pw.encode(), salt).decode()
        if not hashed.startswith("$2y$"):
            hashed = "$2y$" + hashed[4:]
        internal_users = f"""---
_meta:
  type: "internalusers"
  config_version: 2

graylog:
  hash: "{hashed}"
  reserved: false
  hidden: false
  backend_roles: []
  opendistro_security_roles: []
  attributes: {{}}
  description: "Graylog search backend client (created out of band)"
"""
        roles_mapping = """---
_meta:
  type: "rolesmapping"
  config_version: 2

all_access:
  reserved: true
  hidden: false
  backend_roles: []
  hosts: []
  users:
    - graylog
"""
    data = {
        "mongodb-password": mongo_pw,
        "mongodb-admin-password": mongo_admin_pw,
        "opensearch-password": os_pw,
        "internal_users.yml": internal_users,
        "roles_mapping.yml": roles_mapping,
    }
    manifest = {
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": {"name": SECRET_NAME, "namespace": NAMESPACE},
        "type": "Opaque",
        "data": {
            key: base64.b64encode(value.encode()).decode()
            for key, value in data.items()
        },
    }
    kubectl(["apply", "-f", "-"], input_text=json.dumps(manifest))
    print(f"secret: {SECRET_NAME} created/updated (OpenSearch + MongoDB credentials)")
    return data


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
    ap.add_argument("--stage", choices=["secret", "mongo", "all"], default="all")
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
