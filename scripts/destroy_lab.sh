#!/usr/bin/env bash
# Destroy srv6ispcourse via clab-api (run on the lab host bob).
set -euo pipefail

API=${CLAB_API:-https://127.0.0.1:8090}
USER=${CLAB_USER:-cave}
PASS=${CLAB_PASS:-Minions12345}
LAB=${LAB:-srv6ispcourse}

TOKEN=$(curl -sk -X POST "$API/login" \
  -H "Content-Type: application/json" \
  --data-binary "{\"username\":\"$USER\",\"password\":\"$PASS\"}" \
  | python3 -c 'import sys,json; print(json.load(sys.stdin)["token"])')

curl -sk --max-time 350 -X DELETE "$API/api/v1/labs/$LAB?cleanup=true" \
  -H "Authorization: Bearer $TOKEN" | head -c 300; echo

# Fallback cleanup for containers left in Created state by an interrupted deploy.
left=$(docker ps -aq --filter "label=containerlab=$LAB" | wc -l)
if [ "$left" -gt 0 ]; then
  echo "Removing $left leftover containers and lab network"
  docker rm -f $(docker ps -aq --filter "label=containerlab=$LAB") >/dev/null 2>&1 || true
  docker network rm "clab-$LAB" >/dev/null 2>&1 || true
  sudo rm -rf "/home/cave/.clab/$LAB/clab-$LAB"
fi
