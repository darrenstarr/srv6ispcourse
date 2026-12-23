# Deployment and Operations

All deployment of the course lab happens on the lab host `cave@10.2.0.3` ("bob")
through the local clab-api at `https://127.0.0.1:8090`, so the lab appears in the
containerlab web UI. Do not use raw `containerlab` lifecycle commands for the
production/course lab except for read-only validation or emergency cleanup.

## 1. Build lab files locally

From the repo root on Windows (Python 3 with PyYAML):

```powershell
python tools/parse_sites.py
python tools/design_topology.py
python tools/build_lab.py
python tools/gen_docs.py
```

This regenerates all files under `data/`, `docs/topology.md`, `docs/addressing.md`,
`docs/management.md` and `labs/srv6ispcourse/`. Generated files are LF-normalized.

## 2. Sync lab directory to bob

Create a tarball of `labs/srv6ispcourse` and extract it to
`/home/cave/.clab/srv6ispcourse` on bob. Do not delete the directory while a lab is
running (containers may hold root-owned files there).

```powershell
tar -czf "$env:TEMP\srv6ispcourse-lab.tgz" -C labs\srv6ispcourse .
scp "$env:TEMP\srv6ispcourse-lab.tgz" cave@10.2.0.3:/tmp/
ssh cave@10.2.0.3 "tar -xzf /tmp/srv6ispcourse-lab.tgz -C /home/cave/.clab/srv6ispcourse && rm /tmp/srv6ispcourse-lab.tgz"
```

Host-only secrets directory (never in Git): `/home/cave/.clab/srv6ispcourse-secrets/`
owned by `cave` (uid 1001), mode 700, containing:

- `id_rsa` (mode 600) — private key matching `keys/darren-workvm_rsa.pub`
- `id_ed25519` (mode 600) — private key matching `keys/darren-erzascarlet_ed25519.pub`
- `authorized_keys` (mode 600) — public keys allowed to log into the jump PC

The lab YAML bind-mounts `../srv6ispcourse-secrets/id_rsa` and `id_ed25519` into the
jump PC at `/home/cave/.ssh/` read-only. It also bind-mounts the public lab CA
`/srv/lab/graylog-ca.crt` and the root-only client certificate/key
`/srv/lab/graylog-pki/client.crt` and `client.key` read-only into
`/etc/rsyslog.d/` for mTLS syslog forwarding. The lab CA and device/jump-PC
client certificate are bootstrapped on bob by
`infra/k8s/tools/bootstrap_lab_ca.sh`; Kubernetes Secrets and lab-CA leaf
certificates are provisioned from the Helm charts' `secret-requirements.yaml`
by `infra/k8s/tools/provision_secrets.py` (local git-ignored store under
`infra/k8s/.secrets/`) and never enter Git. The Graylog internal-auth and
SNMP/TLS secrets are provisioned the same way; the Graylog UI/API are HTTPS
with the lab CA certificate. See `docs/graylog.md`.

## 3. Build local images on bob

The lab uses locally built images (public base images are already present on bob):

```bash
# staggered XRd wrapper (adds XR_BOOT_DELAY before /usr/local/sbin/init)
cd /home/cave/.clab/srv6ispcourse/xrd-wrapper
docker build -t srv6ispcourse/xrd-cp:27.1.1.20I .

# Debian 12 jump PC
cd /home/cave/.clab/srv6ispcourse/jump-pc
docker build -t srv6ispcourse/jump-pc:debian12 .
```

`OSL-CORE1-XE1` uses the thin vrnetlab image `srv6ispcourse/c8000v:17.10.01a`
(base `ghcr.io/srl-labs/vrnetlab-base:0.3.0` + vrnetlab `cisco/c8000v`
`launch.py` and common scripts) and bind-mounts the base qcow2 read-only at
`/c8000v-17.10.01a.qcow2`. The host qcow2
`/srv/lab/images/c8000v-17.10.01a/virtioa.qcow2` was cleaned with a c8000v
`factory-reset all` (the pnetlab original had a saved `objstore:/iosxe_config`
that made CVAC ignore containerlab `startup-config`; original kept as
`virtioa.pnetlab-orig.qcow2`). See `docs/mdt-gateway.md` for the full story
and the IOS-XE gNMI image gap. The c8000v image can be rebuilt from the
minimal image + bind mount without re-baking the 2 GB qcow2.

## 4. Validate topology (optional, read-only)

```bash
cd /home/cave/.clab/srv6ispcourse
containerlab validate -t srv6ispcourse.clab.yml
# Topology is valid name=srv6ispcourse nodes=71 links=111
```

If run as `cave`, validation can stop at the jump-pc bind path with
`stat /srv/lab/graylog-pki/client.crt: permission denied` — the PKI directory is
root-only by design. Run the validation as root (or skip it; deployment through
clab-api runs as root and binds the files correctly).

## 5. Deploy via clab-api

```bash
T=$(curl -sk -X POST https://127.0.0.1:8090/login \
      -H "Content-Type: application/json" \
      --data-binary '{"username":"cave","password":"Minions12345"}' \
    | python3 -c 'import sys,json;print(json.load(sys.stdin)["token"])')

curl -sk -X POST \
  "https://127.0.0.1:8090/api/v1/labs/srv6ispcourse/deploy?path=srv6ispcourse%2Fsrv6ispcourse.clab.yml&includeLogs=true&timeout=5m" \
  -H "Authorization: Bearer $T" -H "Content-Type: application/json" \
  --data-binary '{}'
```

Because the XRd wrapper sleeps before starting XR, all 69 containers and 110 links
are created quickly (~20 s) without a CPU boot storm. The XRd nodes then start in
staggered order (`XR_BOOT_DELAY = 8 s × (router-id − 1)`, last starts ~280 s after
deploy). **Wait ~6 minutes** before expecting all P/PE management IPs and routing
to be up.

Check progress:

```bash
docker ps --filter label=containerlab=srv6ispcourse --format '{{.Names}} {{.Status}}' | grep -vc ' Up '
for ip in $(seq 11 22) $(seq 31 54); do ping -c1 -W1 172.20.32.$ip >/dev/null || echo "down: $ip"; done
```

`172.20.32.11` (OSL-CORE1-P1) is first to boot; `172.20.32.54` (TOS-PE1-2) last.

## 5a. Provision the Graylog CA on devices

After the XRd routers have booted, import and confirm the lab CA trustpoint on
all 36 XRd routers, `OSL-CORE1-SW` and `OSL-CORE1-XE1` (the 31 IOL L3 CEs do
not support TLS syslog and are excluded; see issue #2). The script is
idempotent; re-run it if a router logs `Failed to find the issuer CA
certificate`. Use `WORKERS=2` if many XRd logins fail with the XRd SSH rate
limit:

```bash
WORKERS=2 python3 /home/cave/.clab/srv6ispcourse/scripts/provision_syslog_ca.py
# SUMMARY total=39 imported=... skipped=... failed=0
```

The script answers the interactive `Do you accept this certificate? [yes/no]`
prompt with `yes`; that confirmation is required or the logging process will
not trust the server certificate. The jump PC (mTLS) needs no manual step.

If Graylog is being rebuilt, run its bootstrap after the stack is up (see
`docs/graylog.md`): `python3 infra/k8s/graylog/bootstrap_graylog.py
--password-file /home/cave/graylog-admin-password --ca-file /srv/lab/graylog-ca.crt`.

## 6. Destroy / redeploy

Always destroy and deploy cleanly; avoid `reconfigure=true` on a large lab (it
removes containers and can fail on Docker IPAM reservations).

```bash
curl -sk -X DELETE "https://127.0.0.1:8090/api/v1/labs/srv6ispcourse?cleanup=true" \
  -H "Authorization: Bearer $T" --max-time 350
```

Destroy takes ~45 s. Sometimes cleanup verification reports containers left in
`Created` state; in that case:

```bash
docker rm -f $(docker ps -aq --filter label=containerlab=srv6ispcourse)
docker network rm clab-srv6ispcourse 2>/dev/null || true
sudo rm -rf /home/cave/.clab/srv6ispcourse/clab-srv6ispcourse
```

Then redeploy as in step 5.

## 6a. Deploy Prometheus and SNMP exporter monitoring

Monitoring runs beside Graylog in the k3s cluster on bob (`monitoring`
namespace). After a fresh lab deployment, wait for XRd boot and provision SNMPv3
on all 68 network devices (host-only credentials; see `docs/monitoring.md`):

```bash
# sync labs/srv6ispcourse first (includes scripts/snmp_devices.json and
# scripts/provision_snmpv3.py), then sync infra/k8s to /home/cave/.clab/k8s
python3 /home/cave/.clab/srv6ispcourse/scripts/provision_snmpv3.py --init
python3 /home/cave/.clab/srv6ispcourse/scripts/provision_snmpv3.py --workers 5

cd /home/cave/.clab/k8s
sudo kubectl apply -f namespaces.yaml
sudo python3 monitoring/render_monitoring_config.py
sudo python3 tools/provision_secrets.py
sudo python3 tools/deploy_charts.py --only monitoring
sudo kubectl -n monitoring rollout status deploy/snmp-exporter --timeout=120s
sudo kubectl -n monitoring rollout status deploy/prometheus --timeout=120s

sudo cp /home/cave/.clab/k8s/monitoring/prometheus-tunnel.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now prometheus-tunnel.service
```

The same pattern deploys all four lab k3s stacks (`graylog`, `monitoring`,
`otel-collector`, `gitlab`): `tools/deploy_charts.py` with no `--only` runs
`helm upgrade --install --take-ownership` for every chart. Secrets are declared
per chart in `secret-requirements.yaml` and applied by
`tools/provision_secrets.py`; see `infra/k8s/README.md`.

The Prometheus UI is then available via `ssh -L 9090:127.0.0.1:9090
cave@10.2.0.3` at `https://127.0.0.1:9090/` (lab CA certificate). Full security
model, SNMPv3 algorithms, the IOL-L2 switch platform gap, credential rotation and
verification commands are in `docs/monitoring.md` and `docs/verification.md`.

## 7. Verification

From the jump PC (runs as `cave`, uses mounted private key):

```bash
docker exec -i -u cave clab-srv6ispcourse-OSL-CORE1-PC bash -s \
  < /home/cave/.clab/srv6ispcourse/scripts/verify_management.sh
```

Expect `RESULT pass=72 fail=0`.

Basic network checks:

```bash
bash /home/cave/.clab/srv6ispcourse/scripts/verify_network.sh
```

or targeted CLI checks (XRd SSH user `cave` password `Minions12345`):

```bash
sshpass -p Minions12345 ssh -tt -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null \
  cave@172.20.32.11 'show isis neighbors'
sshpass -p Minions12345 ssh -tt -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null \
  cave@172.20.32.11 'show bgp vpnv4 unicast summary'
```

CE SSH commands: keep stdin open for full output, e.g.
`{ sleep 12; } | sshpass -p Minions12345 ssh -tt ... cave@172.20.32.119 "ping 10.10.0.8 repeat 3"`.

Graylog syslog-over-TLS checks (all 36 XRd routers, `OSL-CORE1-SW`,
`OSL-CORE1-PC`), TLS negotiation tests and stream/dashboard checks are in
`docs/graylog.md` and `docs/verification.md`. Prometheus/SNMP exporter checks
(all 68 SNMP devices, mTLS and SNMPv3 evidence) are in `docs/monitoring.md` and
`docs/verification.md`.

## 8. Troubleshooting notes

- **clab-api login hangs** while a deploy is running: the server can be blocked by
  a long deploy. Wait, or restart container `clab-api` (running lab containers are
  unaffected). If a deploy curl times out, the request context cancels and leaves a
  partial lab — clean up (step 6) and redeploy.
- **XRd crash loops / `emsd` errors**: make sure `configs/common/calvados_bootstrap.cfg`
  is bound (`XR_RLIMIT=4096`), and never add a `grpc` config block.
- **Jump PC SSH says `Bad owner or permissions on /etc/ssh/ssh_config.d/20-srv6lab.conf`**:
  file must be root-owned mode 644 (Dockerfile sets this; rebuild jump-pc image if
  the file was changed).
- **IOL SSH session closes immediately**: IOL closes when stdin hits EOF; keep input
  open or use `-o` options and a `sleep` pipe. IOL self-restarts once ~20 s after first
  boot; wait before testing.
- **`docker logs clab-api`** shows containerlab deploy output; `docker logs
  clab-srv6ispcourse-<node>` shows XR/IOL console logs.
- **Host sysctls** on bob: `/etc/sysctl.d/99-clab-xrd.conf`,
  `/etc/sysctl.d/99-clab-inotify.conf` are needed for XRd; keep them on any host
  that runs this lab.

