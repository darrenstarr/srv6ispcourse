#!/usr/bin/env bash
# Verify GitLab CE in namespace `gitlab` on bob.
# Run on bob with passwordless sudo: bash verify-gitlab.sh
set -u
FAIL=0
pass() { echo "PASS: $*"; }
fail() { echo "FAIL: $*"; FAIL=1; }

echo "Date: $(date -u '+%Y-%m-%d %H:%M:%S UTC')"
echo "=== namespace, pod, storage, service"
sudo kubectl -n gitlab get deploy,pod,pvc,svc -o wide
HELM_KUBECONFIG=/etc/rancher/k3s/k3s.yaml
sudo helm --kubeconfig "$HELM_KUBECONFIG" -n gitlab list -q | tr -d '\r' | grep -qx gitlab \
  && pass "Helm release gitlab deployed in namespace gitlab" || fail "Helm release gitlab missing"
[ "$(sudo kubectl -n gitlab get deploy gitlab -o jsonpath='{.metadata.labels.app\.kubernetes\.io/managed-by}')" = "Helm" ] \
  && pass "Deployment gitlab is Helm-managed" || fail "Deployment gitlab is not Helm-managed"
[ "$(sudo kubectl -n gitlab get pvc gitlab-data -o jsonpath='{.metadata.annotations.helm\.sh/resource-policy}')" = "keep" ] \
  && pass "PVC gitlab-data has helm.sh/resource-policy=keep" || fail "PVC gitlab-data missing keep annotation"
[ "$(sudo kubectl -n gitlab get deploy gitlab -o jsonpath='{.spec.template.spec.containers[0].image}')" = "gitlab/gitlab-ce:19.5.3-ce.0" ] \
  && pass "image matches production GitLab CE 19.5.3" || fail "unexpected GitLab image"
[ "$(sudo kubectl -n gitlab get deploy gitlab -o jsonpath='{.status.readyReplicas}')" = "1" ] \
  && pass "GitLab pod Ready (1/1)" || fail "GitLab pod not Ready"
for pvc in gitlab-config gitlab-data gitlab-logs; do
  [ "$(sudo kubectl -n gitlab get pvc "$pvc" -o jsonpath='{.status.phase}')" = "Bound" ] \
    && pass "PVC $pvc Bound" || fail "PVC $pvc not Bound"
done
[ "$(sudo kubectl -n gitlab get svc gitlab -o jsonpath='{.spec.type}')" = "ClusterIP" ] \
  && pass "Service gitlab is ClusterIP only" || fail "Service gitlab is not ClusterIP"
[ -z "$(sudo kubectl -n gitlab get deploy gitlab -o jsonpath='{.spec.template.spec.hostNetwork}')" ] \
  && pass "no hostNetwork" || fail "hostNetwork set"
[ -z "$(sudo kubectl -n gitlab get deploy gitlab -o jsonpath='{.spec.template.spec.containers[0].ports[?(@.hostPort)]}')" ] \
  && pass "no hostPort" || fail "hostPort set"
sudo kubectl -n gitlab get secret gitlab-tls >/dev/null && pass "Secret gitlab-tls present" || fail "Secret gitlab-tls missing"
sudo kubectl -n gitlab get secret gitlab-initial-root >/dev/null && pass "Secret gitlab-initial-root present" || fail "Secret gitlab-initial-root missing"
[ "$(sudo stat -c '%a' /home/cave/gitlab-root-password 2>/dev/null)" = "600" ] \
  && pass "host root password file mode 600" || fail "host root password file missing or wrong mode"

echo "=== GitLab version and edition inside the pod"
POD=$(sudo kubectl -n gitlab get pod -l app=gitlab -o jsonpath='{.items[0].metadata.name}')
VER=$(sudo kubectl -n gitlab exec "$POD" -c gitlab -- cat /opt/gitlab/embedded/service/gitlab-rails/VERSION 2>/dev/null | tr -d '\r\n')
EDITION=$(sudo kubectl -n gitlab exec "$POD" -c gitlab -- sh -c "grep -m1 -E '^gitlab-(ce|ee)' /opt/gitlab/version-manifest.txt | cut -d' ' -f1" 2>/dev/null | tr -d '\r\n')
echo "version=$VER edition=$EDITION"
[ "$VER" = "19.5.3" ] && pass "GitLab Rails VERSION 19.5.3" || fail "GitLab Rails VERSION=$VER"
[ "$EDITION" = "gitlab-ce" ] && pass "GitLab CE edition" || fail "GitLab edition=$EDITION"
sudo kubectl -n gitlab exec "$POD" -c gitlab -- test -s /etc/gitlab/gitlab-secrets.json \
  && pass "/etc/gitlab/gitlab-secrets.json persisted on PVC" || fail "gitlab-secrets.json missing"
sudo kubectl -n gitlab exec "$POD" -c gitlab -- grep -q "external_url 'https://127.0.0.1:8443'" /etc/gitlab/gitlab.rb \
  && pass "external_url is https://127.0.0.1:8443" || fail "external_url not configured as expected"

echo "=== loopback tunnel"
systemctl is-active --quiet gitlab-tunnel.service && pass "gitlab-tunnel.service active" || fail "gitlab-tunnel.service inactive"
LISTEN=$(ss -lntH 'sport = :8443' | awk '{print $4}' | sort -u | tr '\n' ' ')
echo "port 8443 listeners: $LISTEN"
echo "$LISTEN" | grep -q '^127\.0\.0\.1:8443' && pass "tunnel bound to 127.0.0.1:8443" || fail "tunnel not listening on loopback"
if echo "$LISTEN" | grep -Eq '(^| )(0\.0\.0\.0|\*|\[::\]):8443'; then fail "non-loopback listener on 8443"; else pass "no non-loopback 8443 listener"; fi

echo "=== HTTPS health and pages through the tunnel (lab CA verified)"
for p in /-/health /-/readiness /-/liveness /users/sign_in; do
  CODE=$(curl -sS --max-time 10 --cacert /srv/lab/graylog-ca.crt -o /dev/null -w '%{http_code}' "https://127.0.0.1:8443$p" 2>/dev/null || true)
  [ "$CODE" = "200" ] && pass "$p -> HTTP 200" || fail "$p -> HTTP $CODE"
done
CODE=$(curl -sS --max-time 10 --cacert /srv/lab/graylog-ca.crt -o /dev/null -w '%{http_code}' https://127.0.0.1:8443/api/v4/version 2>/dev/null || true)
[ "$CODE" = "401" ] && pass "/api/v4/version requires authentication (HTTP 401)" || fail "/api/v4/version returned $CODE"
CODE=$(curl -sS --max-time 10 -o /dev/null -w '%{http_code}' http://127.0.0.1:8443/-/health 2>/dev/null || true)
[ "$CODE" = "400" ] && pass "plain HTTP on 8443 rejected (HTTP 400)" || fail "plain HTTP returned $CODE"

echo "=== TLS certificate and protocols on 127.0.0.1:8443"
CERT=$(echo | openssl s_client -connect 127.0.0.1:8443 -servername gitlab.gitlab.svc.cluster.local \
  -CAfile /srv/lab/graylog-ca.crt -verify_return_error 2>&1)
echo "$CERT" | grep -q 'Verify return code: 0 (ok)' && pass "server certificate verifies against lab CA" || fail "certificate verification failed"
echo "$CERT" | grep -q 'subject=CN *= *gitlab.gitlab.svc.cluster.local' && pass "certificate CN is gitlab.gitlab.svc.cluster.local" || fail "unexpected certificate subject"
echo | openssl s_client -connect 127.0.0.1:8443 -servername gitlab.gitlab.svc.cluster.local -CAfile /srv/lab/graylog-ca.crt -tls1_3 -verify_return_error 2>&1 | grep -q 'Verify return code: 0 (ok)' \
  && pass "TLS 1.3 accepted" || fail "TLS 1.3 failed"
echo | openssl s_client -connect 127.0.0.1:8443 -servername gitlab.gitlab.svc.cluster.local -CAfile /srv/lab/graylog-ca.crt -tls1_2 -cipher ECDHE-RSA-AES256-GCM-SHA384 -verify_return_error 2>&1 | grep -q 'Verify return code: 0 (ok)' \
  && pass "TLS 1.2 ECDHE-RSA-AES256-GCM-SHA384 accepted" || fail "TLS 1.2 GCM failed"
echo | openssl s_client -connect 127.0.0.1:8443 -servername gitlab.gitlab.svc.cluster.local -CAfile /srv/lab/graylog-ca.crt -tls1_2 -cipher ECDHE-RSA-AES128-SHA 2>&1 | grep -q 'Cipher is (NONE)' \
  && pass "TLS 1.2 CBC-SHA1 rejected" || fail "TLS 1.2 CBC-SHA1 not rejected"
echo | openssl s_client -connect 127.0.0.1:8443 -servername gitlab.gitlab.svc.cluster.local -CAfile /srv/lab/graylog-ca.crt -tls1_1 2>&1 | grep -q 'Cipher is (NONE)' \
  && pass "TLS 1.1 rejected" || fail "TLS 1.1 not rejected"

echo "=== other namespaces and lab unaffected"
for ns in logging monitoring telemetry; do
  NOTRUN=$(sudo kubectl -n "$ns" get pods --no-headers 2>/dev/null | awk '$3 != "Running" && $3 != "Completed" {print $1}' | tr '\n' ' ')
  [ -z "$NOTRUN" ] && pass "namespace $ns pods running" || fail "namespace $ns has non-running pods: $NOTRUN"
done
COUNT=$(sudo docker ps --format '{{.Names}}' | grep -c '^clab-srv6ispcourse-' || true)
[ "$COUNT" = "69" ] && pass "69 lab containers still running" || fail "lab container count $COUNT"

[ "$FAIL" -eq 0 ] && echo "RESULT: PASS" || echo "RESULT: FAIL"
exit "$FAIL"
