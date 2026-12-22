#!/usr/bin/env python3
"""Parse norwegian-isp-lab-sites.md into data/sites.yaml.

The markdown file is the human-authored source of truth for site names,
router pairs, addresses and coordinates.  This script turns the tables into
structured data used by the topology designer and the lab builder.

Usage: python tools/parse_sites.py
"""
from __future__ import annotations

import pathlib
import re

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
MD = ROOT / "norwegian-isp-lab-sites.md"
OUT = ROOT / "data" / "sites.yaml"


def clean(cell: str) -> str:
    cell = cell.strip()
    cell = cell.replace("`", "")
    return cell.strip()


def split_cells(line: str) -> list[str]:
    return [clean(c) for c in line.strip().strip("|").split("|")]


def parse_section(lines: list[str], start: int, end: int) -> list[list[str]]:
    rows = []
    for line in lines[start:end]:
        s = line.strip()
        if not s.startswith("|"):
            continue
        cells = split_cells(s)
        if not cells or cells[0] in ("", "---") or set(cells[0]) <= {"-", ":", " "}:
            continue
        rows.append(cells)
    if not rows:
        return []
    # drop the header row
    return rows[1:]


def main() -> None:
    lines = MD.read_text(encoding="utf-8").splitlines()
    headings = [(i, l) for i, l in enumerate(lines) if l.startswith("## ")]

    def section_range(prefix: str) -> tuple[int, int]:
        for idx, (line_no, heading) in enumerate(headings):
            if prefix in heading:
                end = headings[idx + 1][0] if idx + 1 < len(headings) else len(lines)
                return line_no + 1, end
        raise SystemExit(f"section not found: {prefix}")

    backbone: list[dict] = []
    # Tier 1: Core P
    s, e = section_range("## 1. Tier 1")
    for r in parse_section(lines, s, e):
        code, pair, role, building, address, lat, lon = r[:7]
        backbone.append(
            {
                "code": code,
                "tier": "core",
                "routers": [x.strip() for x in pair.split(",")],
                "role": role,
                "region": "",
                "building": building,
                "address": address,
                "latitude": float(lat),
                "longitude": float(lon),
            }
        )
    # Tier 2: Regional PE
    s, e = section_range("## 2. Tier 2")
    for r in parse_section(lines, s, e):
        code, pair, region, building, address, lat, lon = r[:7]
        backbone.append(
            {
                "code": code,
                "tier": "pe",
                "routers": [x.strip() for x in pair.split(",")],
                "role": f"Regional PE aggregation ({region})",
                "region": region,
                "building": building,
                "address": address,
                "latitude": float(lat),
                "longitude": float(lon),
            }
        )

    ce_rows: list[dict] = []
    # Flavor A: campuses & hospitals (dual-homed pairs)
    s, e = section_range("## 3. Customer Edge")
    for r in parse_section(lines, s, e):
        customer, pair, homing, address, lat, lon, primary, secondary = r[:8]
        nodes = [x.strip() for x in pair.split(",")]
        ce_rows.append(
            {
                "flavor": "A",
                "customer": customer,
                "customer_slug": re.sub(r"[^A-Za-z0-9]+", "-", customer).strip("-"),
                "nodes": nodes,
                "homing": "dual",
                "homing_model": homing,
                "primary": primary.strip(),
                "secondary": secondary.strip(),
                "upstreams": [primary.strip(), secondary.strip()],
                "address": address,
                "latitude": float(lat),
                "longitude": float(lon),
            }
        )
    # Flavor B: utility corporate VPN
    s, e = section_range("## 4. Customer Edge")
    for r in parse_section(lines, s, e):
        office, nodes_cell, homing, address, lat, lon, upstream_cell = r[:7]
        nodes = [x.strip() for x in nodes_cell.split(",") if x.strip()]
        upstreams = [x.strip() for x in upstream_cell.split(",") if x.strip()]
        ce_rows.append(
            {
                "flavor": "B",
                "customer": office,
                "customer_slug": re.sub(r"[^A-Za-z0-9]+", "-", office).strip("-"),
                "tenant": "CORP-IT",
                "nodes": nodes,
                "homing": "dual" if len(upstreams) >= 2 else "single",
                "homing_model": homing,
                "primary": upstreams[0],
                "secondary": upstreams[1] if len(upstreams) > 1 else "",
                "upstreams": upstreams,
                "address": address,
                "latitude": float(lat),
                "longitude": float(lon),
            }
        )
    # Flavor C: hydropower OT / SCADA
    s, e = section_range("## 5. Customer Edge")
    for r in parse_section(lines, s, e):
        plant, capacity, node, homing, region, lat, lon, upstream = r[:8]
        ce_rows.append(
            {
                "flavor": "C",
                "customer": plant,
                "customer_slug": re.sub(r"[^A-Za-z0-9]+", "-", plant).strip("-"),
                "tenant": "OT-SCADA",
                "nodes": [node.strip()],
                "homing": "single",
                "homing_model": homing,
                "capacity_mw": capacity,
                "region": region,
                "primary": upstream.strip(),
                "secondary": "",
                "upstreams": [upstream.strip()],
                "address": region,
                "latitude": float(lat),
                "longitude": float(lon),
            }
        )

    data = {
        "source": MD.name,
        "backbone_sites": backbone,
        "ce_sites": ce_rows,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(
        "# Generated by tools/parse_sites.py from norwegian-isp-lab-sites.md\n"
        + yaml.safe_dump(data, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
        newline="\n",
    )
    print(
        f"wrote {OUT}: {len(backbone)} backbone sites "
        f"({sum(len(s['routers']) for s in backbone)} routers), "
        f"{len(ce_rows)} CE sites ({sum(len(s['nodes']) for s in ce_rows)} routers)"
    )


if __name__ == "__main__":
    main()
