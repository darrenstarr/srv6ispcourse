#!/usr/bin/env bash
# Self-test for tools/provision_secrets.py against the lab CA, without touching
# Kubernetes or the real secret store. Exercises every requirement type,
# verifies generated certificates against the lab CA, checks host-file modes,
# bcrypt/template rendering and idempotence (second run keeps identical data).
# Run on bob (needs root to read /srv/lab/graylog-pki): sudo bash test_provision_secrets.sh
set -euo pipefail

DIR=$(cd "$(dirname "$0")" && pwd)
T=$(mktemp -d /tmp/provision-secrets-test.XXXXXX)
trap 'rm -rf "$T"' EXIT

mkdir -p "$T/chart/files" "$T/chart/templates"
: > "$T/chart/templates/.keep"
printf 'hello from generated file\n' > "$T/chart/files/sample.txt"
cat > "$T/chart/Chart.yaml" <<'EOF'
apiVersion: v2
name: testgen
version: 0.1.0
EOF
cat > "$T/chart/secret-requirements.yaml" <<EOF
hostFiles:
  - path: $T/admin-password
    bytes: 16
    encoding: hex
    mode: "0600"
secrets:
  - name: test-gen
    namespace: testgen
    entries:
      - key: ca.crt
        type: lab-ca-cert
      - key: server.crt
        type: lab-ca-leaf
        keyKey: server.key
        commonName: testgen.example
        sanDns: [testgen.example]
        sanIps: [127.0.0.1]
        extendedKeyUsage: [serverAuth, clientAuth]
      - key: client.crt
        type: lab-ca-leaf
        keyKey: client.key
        commonName: testgen-client
        sanDns: []
        sanIps: []
        extendedKeyUsage: [clientAuth]
      - key: combo.pem
        type: concat
        parts: [server.crt, server.key]
      - key: password
        type: random
        bytes: 24
        encoding: hex
      - key: admin-pw
        type: host-file
        path: $T/admin-password
      - key: admin-pw-sha
        type: sha256
        hostFile: $T/admin-password
      - key: users.yml
        type: template
        template: |
          user:
            hash: "\${hash}"
        variables:
          hash:
            bcrypt: password
      - key: fixed
        type: literal
        value: "constant"
      - key: sample.txt
        type: file
        path: files/sample.txt
EOF

python3 "$DIR/provision_secrets.py" --root "$T" --store "$T/.secrets" --no-apply
echo "--- first run checks"
python3 - "$T" <<'PY'
import base64, bcrypt, hashlib, json, pathlib, subprocess, sys, tempfile
t = pathlib.Path(sys.argv[1])
store = t / ".secrets" / "testgen" / "test-gen.json"
mode = store.stat().st_mode & 0o777
assert mode == 0o600, oct(mode)
obj = json.loads(store.read_text())
d = {k: base64.b64decode(v) for k, v in obj["data"].items()}
expected = {"ca.crt", "server.crt", "server.key", "client.crt", "client.key",
            "combo.pem", "password", "admin-pw", "admin-pw-sha", "users.yml",
            "fixed", "sample.txt"}
assert set(d) == expected, sorted(d)
with tempfile.TemporaryDirectory() as td:
    crt = pathlib.Path(td) / "server.crt"
    crt.write_bytes(d["server.crt"])
    r = subprocess.run(["openssl", "verify", "-CAfile", "/srv/lab/graylog-pki/ca.crt", str(crt)],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    san = subprocess.check_output(["openssl", "x509", "-in", str(crt), "-noout", "-ext", "subjectAltName"], text=True)
    assert "DNS:testgen.example" in san and "IP Address:127.0.0.1" in san, san
    info = subprocess.check_output(["openssl", "x509", "-in", str(crt), "-noout", "-subject", "-issuer"], text=True)
    assert "CN=testgen.example" in info and "srv6ispcourse Graylog Lab CA" in info, info
assert d["combo.pem"] == d["server.crt"] + d["server.key"]
assert len(d["password"].decode()) == 48 and all(c in "0123456789abcdef" for c in d["password"].decode())
admin = t / "admin-password"
assert (admin.stat().st_mode & 0o777) == 0o600
assert d["admin-pw"] == admin.read_bytes()
assert d["admin-pw-sha"].decode() == hashlib.sha256(admin.read_text().strip().encode()).hexdigest()
h = d["users.yml"].decode().split('"')[1]
assert h.startswith("$2y$") and bcrypt.checkpw(d["password"], h.encode())
assert d["fixed"] == b"constant"
assert d["sample.txt"] == b"hello from generated file\n"
print("PASS: all requirement types generated/rendered; certificate verified against lab CA; mode 600")
PY
BEFORE=$(sha256sum "$T/.secrets/testgen/test-gen.json" | awk '{print $1}')
python3 "$DIR/provision_secrets.py" --root "$T" --store "$T/.secrets" --no-apply >/dev/null
AFTER=$(sha256sum "$T/.secrets/testgen/test-gen.json" | awk '{print $1}')
[ "$BEFORE" = "$AFTER" ] && echo "PASS: second run is idempotent (no rotation)" || { echo "FAIL: second run changed secret store"; exit 1; }
echo "RESULT: PASS"
