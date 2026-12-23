#!/usr/bin/env bash
# Verify the four lab Helm releases, Helm ownership, PVC retention policy,
# secret-store/Kubernetes sync, Service exposure and lab/namespace health.
# Run on bob with passwordless sudo: bash verify_charts.sh
set -u
FAIL=0
pass() { echo "PASS: $*"; }
fail() { echo "FAIL: $*"; FAIL=1; }

DIR=$(cd "$(dirname "$0")" && pwd)
K8S_ROOT=$(cd "$DIR/.." && pwd)
HELM_KUBECONFIG=${KUBECONFIG:-/etc/rancher/k3s/k3s.yaml}

echo "Date: $(date -u '+%Y-%m-%d %H:%M:%S UTC')"
echo "=== Helm releases"
for pair in "graylog:logging" "monitoring:monitoring" "otel-collector:telemetry" "mdt-gateway:telemetry" "gitlab:gitlab"; do
  release=${pair%%:*}; ns=${pair##*:}
  echo "--- $ns/$release"
  sudo helm --kubeconfig "$HELM_KUBECONFIG" -n "$ns" list
  status=$(sudo helm --kubeconfig "$HELM_KUBECONFIG" -n "$ns" list -q --filter "^${release}$" | tr -d '\r')
  [ "$status" = "$release" ] && pass "Helm release $ns/$release present" || fail "Helm release $ns/$release missing"
done

echo "=== Helm ownership of chart resources"
for pair in "logging:graylog" "monitoring:monitoring" "telemetry:otel-collector" "telemetry:mdt-gateway" "gitlab:gitlab"; do
  ns=${pair%%:*}; release=${pair##*:}
  RES=$(sudo kubectl -n "$ns" get deploy,statefulset,svc,cm,pvc -l app.kubernetes.io/managed-by=Helm \
    -o jsonpath='{range .items[*]}{.kind}/{.metadata.name} {.metadata.annotations.meta\.helm\.sh/release-name}{"\n"}{end}' \
    | awk -v r="$release" '$2 == r' | wc -l)
  [ "$RES" -ge 2 ] && pass "release $ns/$release owns $RES Helm-managed resources" || fail "release $ns/$release owns only $RES Helm-managed resources"
done
for pair in "logging:graylog" "monitoring:monitoring" "telemetry:otel-collector mdt-gateway" "gitlab:gitlab"; do
  ns=${pair%%:*}; allowed=${pair##*:}
  BAD=$(sudo kubectl -n "$ns" get deploy,statefulset,svc,cm,pvc -l app.kubernetes.io/managed-by=Helm \
    -o jsonpath='{range .items[*]}{.kind}/{.metadata.name} {.metadata.annotations.meta\.helm\.sh/release-name}{"\n"}{end}' \
    | awk -v a="$allowed" 'BEGIN{n=split(a,x," "); for(i=1;i<=n;i++) ok[x[i]]=1} !($2 in ok) {print $1 ":" $2}')
  [ -z "$BAD" ] && pass "all Helm-managed resources in $ns belong to expected releases ($allowed)" || fail "foreign Helm ownership in $ns: $BAD"
done

echo "=== chart PVCs retain data across helm uninstall"
for pair in "logging:graylog-data" "monitoring:prometheus-data" "gitlab:gitlab-config" "gitlab:gitlab-data" "gitlab:gitlab-logs"; do
  ns=${pair%%:*}; pvc=${pair##*:}
  [ "$(sudo kubectl -n "$ns" get pvc "$pvc" -o jsonpath='{.metadata.annotations.helm\.sh/resource-policy}')" = "keep" ] \
    && pass "PVC $ns/$pvc has helm.sh/resource-policy=keep" || fail "PVC $ns/$pvc missing keep annotation"
done

echo "=== secret requirements (local store + Kubernetes sync)"
sudo python3 "$K8S_ROOT/tools/provision_secrets.py" --check || FAIL=1

echo "=== workloads and PVCs"
sudo kubectl get pods -A -o wide | grep -E '^(NAMESPACE|logging|monitoring|telemetry|gitlab) '
sudo kubectl get pvc -A -o wide | grep -E '^(NAMESPACE|logging|monitoring|telemetry|gitlab) '
for ns in logging monitoring telemetry gitlab; do
  NOTREADY=$(sudo kubectl -n "$ns" get pods --no-headers 2>/dev/null | awk '$3 != "Running" && $3 != "Completed" {print $1}' | tr '\n' ' ')
  [ -z "$NOTREADY" ] && pass "namespace $ns pods Running" || fail "namespace $ns non-running pods: $NOTREADY"
done

echo "=== Service exposure invariants"
for pair in "logging:graylog" "logging:opensearch" "logging:mongodb" "monitoring:prometheus" "monitoring:snmp-exporter" "telemetry:otel-collector" "gitlab:gitlab"; do
  ns=${pair%%:*}; svc=${pair##*:}
  TYPE=$(sudo kubectl -n "$ns" get svc "$svc" -o jsonpath='{.spec.type}')
  [ "$TYPE" = "ClusterIP" ] && pass "Service $ns/$svc is ClusterIP" || fail "Service $ns/$svc type $TYPE (want ClusterIP)"
done
[ "$(sudo kubectl -n logging get svc graylog-syslog -o jsonpath='{.spec.externalIPs[0]}')" = "172.20.32.1" ] \
  && pass "Syslog Service externalIP is 172.20.32.1 only" || fail "unexpected syslog externalIP"
for ns in logging monitoring telemetry gitlab; do
  NP=$(sudo kubectl -n "$ns" get svc -o jsonpath='{range .items[*]}{.spec.type}{"\n"}{end}' | grep -Ec 'NodePort|LoadBalancer' || true)
  [ "$NP" = "0" ] && pass "no NodePort/LoadBalancer in $ns" || fail "NodePort/LoadBalancer found in $ns"
done

echo "=== loopback tunnels"
for unit in graylog-tunnel.service prometheus-tunnel.service gitlab-tunnel.service; do
  systemctl is-active --quiet "$unit" && pass "$unit active" || fail "$unit inactive"
done
TUNNEL_LISTEN=$(ss -lntH | awk '{print $4}' | grep -E ':(9000|9090|8443)$' | sort -u | tr '\n' ' ')
echo "listeners: $TUNNEL_LISTEN"
ALL_LOOPBACK=1
for addr in 127.0.0.1:9000 127.0.0.1:9090 127.0.0.1:8443; do
  case " $TUNNEL_LISTEN " in *" $addr "*) ;; *) ALL_LOOPBACK=0 ;; esac
done
[ "$ALL_LOOPBACK" = "1" ] && pass "all tunnel ports bound on 127.0.0.1" || fail "a tunnel port is not bound on loopback"
if echo "$TUNNEL_LISTEN" | grep -Eq '(^| )(0\.0\.0\.0|\*|\[::\]):(9000|9090|8443)'; then fail "non-loopback tunnel listener"; else pass "no non-loopback 9000/9090/8443 listener"; fi

echo "=== lab containers"
COUNT=$(sudo docker ps --format '{{.Names}}' | grep -c '^clab-srv6ispcourse-' || true)
[ "$COUNT" = "71" ] && pass "71 lab containers still running" || fail "lab container count $COUNT"
EFAIL=$(sudo docker ps --filter label=containerlab=srv6ispcourse --format '{{.Status}}' | grep -vc '^Up ' || true)
[ "$EFAIL" = "0" ] && pass "all lab containers Up" || fail "$EFAIL lab containers not Up"

echo "=== ZFS pre-migration snapshot"
sudo zfs list -t snapshot -o name | grep -qx 'vmpool/lab@srv6-k8s-pre-helm-20261223' \
  && pass "snapshot vmpool/lab@srv6-k8s-pre-helm-20261223 present" || fail "pre-migration snapshot missing"
sudo test -s /srv/lab/backups/k8s-pre-helm-20261223/resources.yaml \
  && pass "pre-migration resources export present" || fail "pre-migration resources export missing"

[ "$FAIL" -eq 0 ] && echo "RESULT: PASS" || echo "RESULT: FAIL"
exit "$FAIL"
