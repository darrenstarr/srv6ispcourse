#!/usr/bin/env python3
"""Render snmp_exporter and Prometheus configuration from the host-only SNMP
credentials and the generated lab device inventory, then apply the resulting
Kubernetes Secret (snmp.yml, credentials stay in-cluster only) and ConfigMap
(prometheus.yml, no secrets).

Run on bob after `provision_snmpv3.py --init` and before applying the
monitoring manifests (or after a device/credential change + rollout restart):

  python3 render_monitoring_config.py \
    --secret-file /home/cave/.clab/srv6ispcourse-secrets/snmpv3.json \
    --devices /home/cave/.clab/srv6ispcourse/scripts/snmp_devices.json \
    --modules /home/cave/.clab/monitoring/snmp-exporter/modules.yml
"""
from __future__ import annotations

import argparse
import base64
import json
import pathlib
import re
import subprocess
import sys

import yaml

NAMESPACE = "monitoring"
MODULE_NAME = "lab_mib"

AUTH_PROTOCOL_MAP = {
    "sha-512": "SHA512",
    "sha": "SHA",
}

PRIV_PROTOCOL_MAP = {
    "aes-256": "AES256",
}


def auth_key(name: str) -> str:
    return "auth_" + re.sub(r"[^a-z0-9_]", "_", name.lower())


def build_snmp_config(secret: dict, devices: list[dict], modules: dict) -> tuple[dict, dict[str, str]]:
    username = secret["username"]
    auths = {}
    key_by_name = {}
    for d in devices:
        name = d["name"]
        creds = secret["devices"][name]
        key = auth_key(name)
        key_by_name[name] = key
        entry = {
            "username": username,
            "password": creds["auth_password"],
            "auth_protocol": AUTH_PROTOCOL_MAP[creds["auth_alg"]],
            "security_level": creds["security_level"],
            "version": 3,
        }
        if creds["security_level"] == "authPriv":
            entry["priv_protocol"] = PRIV_PROTOCOL_MAP[creds["priv_alg"]]
            entry["priv_password"] = creds["priv_password"]
        auths[key] = entry
    cfg = {
        "auths": auths,
        "modules": modules["modules"],
    }
    return cfg, key_by_name


def build_prometheus_config(devices: list[dict], key_by_name: dict[str, str]) -> dict:
    static_configs = []
    for d in devices:
        labels = {
            "device": d["name"],
            "platform": d["platform"],
            "role": d["role"],
            "site": d["site"],
            "snmp_auth": key_by_name[d["name"]],
        }
        if d.get("tenant"):
            labels["tenant"] = d["tenant"]
        static_configs.append({"targets": [d["ip"]], "labels": labels})

    scrape_tls = {
        "ca_file": "/etc/prometheus/tls/ca.crt",
        "cert_file": "/etc/prometheus/tls/prometheus.crt",
        "key_file": "/etc/prometheus/tls/prometheus.key",
        "server_name": "snmp-exporter.monitoring.svc.cluster.local",
    }
    relabel = [
        {"source_labels": ["__address__"], "target_label": "__param_target"},
        {"source_labels": ["__param_target"], "target_label": "instance"},
        {"source_labels": ["snmp_auth"], "target_label": "__param_auth"},
        {
            "target_label": "__address__",
            "replacement": "snmp-exporter.monitoring.svc.cluster.local:9116",
        },
    ]
    return {
        "global": {
            "scrape_interval": "60s",
            "scrape_timeout": "30s",
            "evaluation_interval": "60s",
        },
        "scrape_configs": [
            {
                "job_name": "prometheus",
                "scheme": "https",
                "tls_config": {
                    "ca_file": "/etc/prometheus/tls/ca.crt",
                    "cert_file": "/etc/prometheus/tls/prometheus.crt",
                    "key_file": "/etc/prometheus/tls/prometheus.key",
                },
                "static_configs": [{"targets": ["localhost:9090"]}],
            },
            {
                "job_name": "snmp",
                "scheme": "https",
                "metrics_path": "/snmp",
                "params": {"module": [MODULE_NAME]},
                "tls_config": scrape_tls,
                "static_configs": static_configs,
                "relabel_configs": relabel,
            },
        ],
    }


def kubectl_apply(obj: dict) -> None:
    proc = subprocess.run(
        ["kubectl", "apply", "-f", "-"],
        input=json.dumps(obj),
        text=True,
        capture_output=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"kubectl apply failed: {proc.stderr.strip() or proc.stdout.strip()}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--secret-file", type=pathlib.Path,
                    default=pathlib.Path("/home/cave/.clab/srv6ispcourse-secrets/snmpv3.json"))
    ap.add_argument("--devices", type=pathlib.Path,
                    default=pathlib.Path("/home/cave/.clab/srv6ispcourse/scripts/snmp_devices.json"))
    ap.add_argument("--modules", type=pathlib.Path,
                    default=pathlib.Path("/home/cave/.clab/monitoring/snmp-exporter/modules.yml"))
    ap.add_argument("--no-apply", action="store_true")
    args = ap.parse_args()

    secret = json.loads(args.secret_file.read_text(encoding="utf-8"))
    devices = json.loads(args.devices.read_text(encoding="utf-8"))
    modules = yaml.safe_load(args.modules.read_text(encoding="utf-8"))
    max_devices = len(secret["devices"])
    if len(devices) != max_devices:
        raise SystemExit(
            f"ERROR: devices inventory has {len(devices)} entries but credential file has {max_devices}"
        )
    missing = [d["name"] for d in devices if d["name"] not in secret["devices"]]
    if missing:
        raise SystemExit(f"ERROR: missing credentials for: {missing}")

    snmp_cfg, key_by_name = build_snmp_config(secret, devices, modules)
    prom_cfg = build_prometheus_config(devices, key_by_name)
    snmp_text = yaml.safe_dump(snmp_cfg, sort_keys=False, allow_unicode=True, width=1000)
    prom_text = yaml.safe_dump(prom_cfg, sort_keys=False, allow_unicode=True, width=1000)
    if args.no_apply:
        print(f"rendered snmp.yml ({len(snmp_text)} bytes, {len(snmp_cfg['auths'])} auths) and prometheus.yml ({len(prom_text)} bytes, {len(devices)} targets)")
        return 0
    secret_obj = {
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": {"name": "snmp-exporter-config", "namespace": NAMESPACE},
        "type": "Opaque",
        "data": {"snmp.yml": base64.b64encode(snmp_text.encode()).decode()},
    }
    cm_obj = {
        "apiVersion": "v1",
        "kind": "ConfigMap",
        "metadata": {"name": "prometheus-config", "namespace": NAMESPACE},
        "data": {"prometheus.yml": prom_text},
    }
    kubectl_apply(secret_obj)
    kubectl_apply(cm_obj)
    print(f"applied secret/snmp-exporter-config ({len(snmp_cfg['auths'])} auths) and configmap/prometheus-config ({len(devices)} SNMP targets)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
