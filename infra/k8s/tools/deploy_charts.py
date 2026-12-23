#!/usr/bin/env python3
"""Upgrade/install the lab Helm charts on bob.

Run on bob after `tools/provision_secrets.py` (and the monitoring render step
on a fresh deployment):

  sudo python3 /home/cave/.clab/k8s/tools/deploy_charts.py [--only NAME ...]

Uses `helm upgrade --install --take-ownership` so existing kubectl-managed
resources are adopted into a Helm release without recreating PVCs or pods.
The chart directories live alongside this script under `infra/k8s/`.
"""
from __future__ import annotations

import argparse
import os
import pathlib
import shutil
import subprocess
import sys

# chart directory -> (Helm release, namespace)
CHARTS = {
    "graylog": ("graylog", "logging"),
    "monitoring": ("monitoring", "monitoring"),
    "otel": ("otel-collector", "telemetry"),
    "mdtgateway": ("mdt-gateway", "telemetry"),
    "gitlab": ("gitlab", "gitlab"),
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--only",
        action="append",
        choices=sorted(CHARTS),
        help="deploy only the named chart (repeatable; default all)",
    )
    ap.add_argument("--helm", default=shutil.which("helm") or "/usr/local/bin/helm")
    ap.add_argument("--kubectl", default=shutil.which("kubectl") or "/usr/local/bin/kubectl")
    ap.add_argument(
        "--kubeconfig",
        default=os.environ.get("KUBECONFIG", "/etc/rancher/k3s/k3s.yaml"),
        help="kubeconfig handed to helm when run as root",
    )
    args = ap.parse_args()

    root = pathlib.Path(__file__).resolve().parent.parent
    charts = list(CHARTS) if not args.only else args.only
    prefix: list[str] = [] if os.geteuid() == 0 else ["sudo"]

    # Namespaces must exist before Helm creates the release Secret.
    ns_file = root / "namespaces.yaml"
    if ns_file.exists():
        subprocess.run(
            [*prefix, args.kubectl, "apply", "-f", str(ns_file)],
            check=True,
        )

    for name in charts:
        release, namespace = CHARTS[name]
        chart_dir = root / name
        if not (chart_dir / "Chart.yaml").exists():
            print(f"ERROR: not a chart: {chart_dir}", file=sys.stderr)
            return 1
        cmd = [
            *prefix,
            args.helm,
            "upgrade",
            "--install",
            "--take-ownership",
            "--kubeconfig",
            args.kubeconfig,
            "--namespace",
            namespace,
            release,
            str(chart_dir),
        ]
        print("+", " ".join(cmd), flush=True)
        subprocess.run(cmd, check=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
