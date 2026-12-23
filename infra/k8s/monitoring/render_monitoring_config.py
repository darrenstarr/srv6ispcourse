#!/usr/bin/env python3
"""Render snmp_exporter and Prometheus configuration files for the monitoring
Helm chart from the host-only SNMP credentials and the generated lab device
inventory.

Writes two generated (git-ignored) files into the chart's `files/` directory:
  * `files/snmp.yml` - contains SNMPv3 credentials; provision_secrets.py loads
    it into the Kubernetes Secret `snmp-exporter-config` from the chart's
    secret-requirements.yaml.
  * `files/prometheus.yml` - no secrets; the chart renders it into the
    `prometheus-config` ConfigMap.

Run on bob after `provision_snmpv3.py --init`, before `provision_secrets.py`
and `helm upgrade --install` (and after a device/credential change, then
restart the snmp-exporter/Prometheus deployments):

  python3 render_monitoring_config.py \
    --secret-file /home/cave/.clab/srv6ispcourse-secrets/snmpv3.json \
    --devices /home/cave/.clab/srv6ispcourse/scripts/snmp_devices.json \
    --modules /home/cave/.clab/k8s/monitoring/snmp-exporter/modules.yml
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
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


def main() -> int:
    default_out = pathlib.Path(__file__).resolve().parent / "files"
    ap = argparse.ArgumentParser()
    ap.add_argument("--secret-file", type=pathlib.Path,
                    default=pathlib.Path("/home/cave/.clab/srv6ispcourse-secrets/snmpv3.json"))
    ap.add_argument("--devices", type=pathlib.Path,
                    default=pathlib.Path("/home/cave/.clab/srv6ispcourse/scripts/snmp_devices.json"))
    ap.add_argument("--modules", type=pathlib.Path,
                    default=pathlib.Path(__file__).resolve().parent / "snmp-exporter" / "modules.yml")
    ap.add_argument("--out-dir", type=pathlib.Path, default=default_out)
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
    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "snmp.yml").write_text(snmp_text, encoding="utf-8", newline="\n")
    (args.out_dir / "prometheus.yml").write_text(prom_text, encoding="utf-8", newline="\n")
    print(
        f"rendered {args.out_dir / 'snmp.yml'} ({len(snmp_text)} bytes, {len(snmp_cfg['auths'])} auths) "
        f"and {args.out_dir / 'prometheus.yml'} ({len(prom_text)} bytes, {len(devices)} SNMP targets); "
        "run tools/provision_secrets.py and helm upgrade to apply"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
