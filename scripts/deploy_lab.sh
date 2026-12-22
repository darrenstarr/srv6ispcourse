#!/usr/bin/env bash
# Deploy srv6ispcourse via the local clab-api (run on the lab host bob).
#
# Prerequisites:
#   - lab files extracted to /home/cave/.clab/srv6ispcourse
#   - host-only secrets in /home/cave/.clab/srv6ispcourse-secrets
#   - images srv6ispcourse/xrd-cp:27.1.1.20I and srv6ispcourse/jump-pc:debian12 built
set -euo pipefail

API=${CLAB_API:-https://127.0.0.1:8090}
USER=${CLAB_USER:-cave}
PASS=${CLAB_PASS:-Minions12345}
LAB=${LAB:-srv6ispcourse}
PATH_REL=${PATH_REL:-srv6ispcourse/srv6ispcourse.clab.yml}

TOKEN=$(curl -sk -X POST "$API/login" \
  -H "Content-Type: application/json" \
  --data-binary "{\"username\":\"$USER\",\"password\":\"$PASS\"}" \
  | python3 -c 'import sys,json; print(json.load(sys.stdin)["token"])')

echo "Deploying lab $LAB (wait ~20s for API return; XRd boot is staggered over ~5min)..."
curl -sk --max-time 280 -X POST \
  "$API/api/v1/labs/$LAB/deploy?path=${PATH_REL//\//%2F}&includeLogs=true&timeout=5m" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  --data-binary '{}' > /tmp/deploy_${LAB}.json

python3 - <<PY
import json
d = json.load(open("/tmp/deploy_${LAB}.json"))
if d.get("error"):
    print("ERROR:", d["error"])
    raise SystemExit(1)
print("deploy ok; log lines:", len(d.get("logs", [])))
PY

docker ps --filter "label=containerlab=$LAB" --format '{{.Names}}' | wc -l
