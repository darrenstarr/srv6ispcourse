#!/usr/bin/env python3
"""Idempotent Graylog bootstrap for the srv6ispcourse lab.

Ensures:
  * the TLS syslog input "Syslog TLS - srv6ispcourse lab" exists on 0.0.0.0:6514
  * the dedicated index set "srv6ispcourse" exists (daily rotation, 30 indices
    deletion retention, 1 shard / 0 replicas for the single-node OpenSearch)
  * the stream "srv6ispcourse" exists, routes messages from that input into
    the dedicated index set and removes them from the Default Stream
  * the starter dashboard "srv6ispcourse - Device Logs" exists

Run on bob (the Graylog REST API is only on 127.0.0.1:9000 via the tunnel):

  python3 infra/k8s/graylog/bootstrap_graylog.py \
    --password-file /home/cave/graylog-admin-password

The admin password is read from the file at runtime and is never stored in Git.
"""
from __future__ import annotations

import argparse
import base64
import json
import pathlib
import ssl
import sys
import urllib.error
import urllib.request

INPUT_TITLE = "Syslog TLS - srv6ispcourse lab"
INPUT_TYPE = "org.graylog2.inputs.syslog.tcp.SyslogTCPInput"
INDEX_SET_TITLE = "srv6ispcourse"
INDEX_PREFIX = "srv6ispcourse"
STREAM_TITLE = "srv6ispcourse"
STREAM_DESCRIPTION = "srv6ispcourse lab device syslog (RFC 5425 TLS input)"
DASHBOARD_TITLE = "srv6ispcourse - Device Logs"


class Graylog:
    def __init__(self, url: str, username: str, password: str, ssl_context: ssl.SSLContext | None = None) -> None:
        self.url = url.rstrip("/")
        self.ssl_context = ssl_context
        self.auth = base64.b64encode(f"{username}:{password}".encode()).decode()

    def call(self, method: str, path: str, body: object | None = None) -> object:
        data = None
        headers = {
            "Authorization": f"Basic {self.auth}",
            "Accept": "application/json",
            "X-Requested-By": "srv6ispcourse-bootstrap",
        }
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.url + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=30, context=self.ssl_context) as resp:
                raw = resp.read().decode()
                return json.loads(raw) if raw.strip() else None
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode(errors="replace")
            raise RuntimeError(f"{method} {path} -> HTTP {exc.code}: {detail[:1500]}") from exc


def ensure_input(g: Graylog) -> dict:
    inputs = g.call("GET", "/api/system/inputs")["inputs"]
    for item in inputs:
        if item.get("title") == INPUT_TITLE:
            print(f"input: {INPUT_TITLE} exists ({item['id']})")
            return item
    body = {
        "title": INPUT_TITLE,
        "type": INPUT_TYPE,
        "global": True,
        "configuration": {
            "bind_address": "0.0.0.0",
            "port": 6514,
            "recv_buffer_size": 1048576,
            "tcp_keepalive": False,
            "use_null_delimiter": False,
            "max_message_size": 2097152,
            "number_worker_threads": 2,
            "force_rdns": False,
            "allow_override_date": True,
            "expand_structured_data": False,
            "store_full_message": True,
            "override_source": None,
            "tls_enable": True,
            "tls_cert_file": "/etc/graylog/tls/tls.crt",
            "tls_key_file": "/etc/graylog/tls/tls.key",
            "tls_key_password": "",
            "tls_client_auth": "optional",
            "tls_client_auth_cert_file": "/etc/graylog/tls/ca.crt",
        },
    }
    created = g.call("POST", "/api/system/inputs", body)
    print(f"input: created {INPUT_TITLE} ({created.get('id', '?')})")
    return g.call("GET", f"/api/system/inputs/{created['id']}")


def ensure_index_set(g: Graylog) -> str:
    sets = g.call("GET", "/api/system/indices/index_sets")["index_sets"]
    existing = next((s for s in sets if s.get("title") == INDEX_SET_TITLE), None)
    if existing is not None:
        if not existing.get("writable"):
            make_writable(g, existing)
        print(
            f"index_set: {INDEX_SET_TITLE} exists ({existing['id']}) "
            f"writable={existing.get('writable')} rotation={existing.get('rotation_strategy')} "
            f"retention={existing.get('retention_strategy')}"
        )
        return existing["id"]
    body = {
        "title": INDEX_SET_TITLE,
        "description": "srv6ispcourse lab syslog - daily rotation, 30-day retention",
        "index_prefix": INDEX_PREFIX,
        "shards": 1,
        "replicas": 0,
        "rotation_strategy_class": "org.graylog2.indexer.rotation.strategies.TimeBasedRotationStrategy",
        "rotation_strategy": {
            "type": "org.graylog2.indexer.rotation.strategies.TimeBasedRotationStrategyConfig",
            "rotation_period": "P1D",
        },
        "retention_strategy_class": "org.graylog2.indexer.retention.strategies.DeletionRetentionStrategy",
        "retention_strategy": {
            "type": "org.graylog2.indexer.retention.strategies.DeletionRetentionStrategyConfig",
            "max_number_of_indices": 30,
        },
        "index_analyzer": "standard",
        "index_optimization_max_num_segments": 1,
        "index_optimization_disabled": False,
        "field_type_refresh_interval": 5000,
        "use_legacy_rotation": True,
    }
    created = g.call("POST", "/api/system/indices/index_sets", body)
    if not created.get("writable"):
        make_writable(g, created)
    print(
        f"index_set: created {INDEX_SET_TITLE} ({created.get('id')}) "
        f"writable={created.get('writable')} rotation={created.get('rotation_strategy')} "
        f"retention={created.get('retention_strategy')}"
    )
    return created["id"]


def make_writable(g: Graylog, index_set: dict) -> None:
    """Activate a newly created index set as writable (Graylog starts them read-only)."""
    update = {
        "title": index_set["title"],
        "description": index_set.get("description", ""),
        "shards": index_set["shards"],
        "replicas": index_set["replicas"],
        "rotation_strategy_class": index_set["rotation_strategy_class"],
        "rotation_strategy": index_set["rotation_strategy"],
        "retention_strategy_class": index_set["retention_strategy_class"],
        "retention_strategy": index_set["retention_strategy"],
        "index_analyzer": index_set.get("index_analyzer", "standard"),
        "index_optimization_max_num_segments": index_set.get("index_optimization_max_num_segments", 1),
        "index_optimization_disabled": index_set.get("index_optimization_disabled", False),
        "field_type_refresh_interval": index_set.get("field_type_refresh_interval", 5000),
        "use_legacy_rotation": index_set.get("use_legacy_rotation", True),
        "writable": True,
    }
    g.call("PUT", f"/api/system/indices/index_sets/{index_set['id']}", update)
    fresh = g.call("GET", f"/api/system/indices/index_sets/{index_set['id']}")
    index_set["writable"] = fresh.get("writable", False)
    print(f"index_set: set writable={index_set['writable']} for {index_set['title']}")


def ensure_source_extractor(g: Graylog, input_id: str) -> None:
    """Strip the trailing ':' that IOS/IOL puts on the syslog hostname field."""
    extractors = g.call("GET", f"/api/system/inputs/{input_id}/extractors")
    items = extractors.get("extractors", extractors) if isinstance(extractors, dict) else extractors
    title = "strip trailing colon from IOL syslog source"
    if any(e.get("title") == title for e in items):
        print(f"extractor: {title!r} exists")
        return
    body = {
        "title": title,
        "extractor_type": "regex",
        "cursor_strategy": "copy",
        "source_field": "source",
        "target_field": "source",
        "extractor_config": {"regex_value": "^(.*):$"},
        "converters": [],
        "condition_type": "none",
        "condition_value": "",
        "order": 0,
    }
    created = g.call("POST", f"/api/system/inputs/{input_id}/extractors", body)
    print(f"extractor: created {title!r} ({created.get('id')})")


def ensure_stream(g: Graylog, index_set_id: str, input_id: str) -> str:
    streams = g.call("GET", "/api/streams")["streams"]
    stream = next((s for s in streams if s.get("title") == STREAM_TITLE), None)
    rule = {
        "field": "gl2_source_input",
        "type": 1,  # StreamRuleType.EXACT (API expects the integer enum)
        "value": input_id,
        "inverted": False,
    }
    if stream is None:
        body = {
            "title": STREAM_TITLE,
            "description": STREAM_DESCRIPTION,
            "matching_type": "AND",
            "remove_matches_from_default_stream": True,
            "index_set_id": index_set_id,
            "rules": [rule],
        }
        try:
            created = g.call("POST", "/api/streams", body)
            stream = created if isinstance(created, dict) and created.get("id") else g.call(
                "GET", "/api/streams"
            )["streams"]
            if isinstance(stream, list):
                stream = next(s for s in stream if s.get("title") == STREAM_TITLE)
            print(f"stream: created {STREAM_TITLE} ({stream.get('id')}) with rule")
            return stream["id"]
        except RuntimeError as exc:
            # Fall back to creating the stream without rules, then add the rule.
            print(f"stream: create with rules failed ({exc}); retrying without rules")
            body.pop("rules")
            g.call("POST", "/api/streams", body)
            streams = g.call("GET", "/api/streams")["streams"]
            stream = next(s for s in streams if s.get("title") == STREAM_TITLE)
    stream_id = stream["id"]
    # Ensure the stream is attached to the dedicated index set.
    if stream.get("index_set_id") != index_set_id:
        g.call("PUT", f"/api/streams/{stream_id}", {"index_set_id": index_set_id})
        print(f"stream: updated index_set_id of {STREAM_TITLE}")
    # Ensure our input rule exists.
    detail = g.call("GET", f"/api/streams/{stream_id}")
    rules = detail.get("rules", [])
    has_rule = any(
        r.get("field") == "gl2_source_input" and r.get("value") == input_id for r in rules
    )
    if not has_rule:
        g.call("POST", f"/api/streams/{stream_id}/rules", rule)
        print(f"stream: added gl2_source_input rule for input {input_id}")
    else:
        print(f"stream: {STREAM_TITLE} exists ({stream_id}) with input rule")
    detail = g.call("GET", f"/api/streams/{stream_id}")
    if detail.get("disabled"):
        g.call("POST", f"/api/streams/{stream_id}/resume")
        print(f"stream: resumed/enabled {STREAM_TITLE}")
    return stream_id


def ensure_dashboard(g: Graylog) -> None:
    views = g.call("GET", "/api/views")["views"]
    if any(v.get("title") == DASHBOARD_TITLE for v in views):
        print(f"dashboard: {DASHBOARD_TITLE} exists")
        return
    source = next((v for v in views if v.get("title") == "Sources"), None)
    if source is None:
        print("dashboard: template view 'Sources' not found; skipping")
        return
    template = g.call("GET", f"/api/views/{source['id']}")
    template.pop("id", None)
    template.pop("created_at", None)
    template.pop("last_updated_at", None)
    template.pop("owner", None)
    template["title"] = DASHBOARD_TITLE
    template["summary"] = "Starter dashboard: sources sending syslog to srv6ispcourse lab"
    template["description"] = (
        "Cloned from Graylog's built-in Sources dashboard; lists lab device "
        "sources and recent log volume. Narrow the timerange or query further."
    )
    try:
        created = g.call("POST", "/api/views", template)
        print(f"dashboard: created {DASHBOARD_TITLE} ({created.get('id')})")
    except RuntimeError as exc:
        print(f"dashboard: WARNING could not create starter dashboard: {exc}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="https://127.0.0.1:9000")
    ap.add_argument("--username", default="admin")
    ap.add_argument("--password-file", default="/home/cave/graylog-admin-password")
    ap.add_argument("--ca-file", default="/srv/lab/graylog-ca.crt")
    args = ap.parse_args()
    password = pathlib.Path(args.password_file).read_text().strip()
    context = ssl.create_default_context(cafile=args.ca_file)
    g = Graylog(args.url, args.username, password, ssl_context=context)
    try:
        inp = ensure_input(g)
        ensure_source_extractor(g, inp["id"])
        idx = ensure_index_set(g)
        stream_id = ensure_stream(g, idx, inp["id"])
        ensure_dashboard(g)
        print(f"OK input={inp['id']} index_set={idx} stream={stream_id}")
        return 0
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
