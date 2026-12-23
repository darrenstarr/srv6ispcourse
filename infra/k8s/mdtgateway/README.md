# mdtgateway chart (`telemetry` namespace)

Deploys `meridianciscomdt`, the gNMI dial-in to OTLP gateway, as a
single-replica Deployment. It has no Service: the only listener is the
loopback-only health endpoint (`127.0.0.1:8080`) probed with `-healthcheck`.

## Status

Deployed (release `mdt-gateway`, revision 1) and live: `files/config.yaml`
targets the dedicated IOS-XR node `OSL-CORE1-XR1` (`172.20.32.61:57400`,
mTLS cert-only, `gnmi-client` cert CN mapped to the local XR user) and streams
five OpenConfig state paths to `otel-collector.telemetry.svc.cluster.local:4317`
over mTLS. See `srv6course/docs/mdt-gateway.md` and
`docs/evidence/mdt-gateway-xr-verification.out`.

The original IOS-XE target remains blocked: c8000v 17.10.01a, CSR1000v
17.03.02/17.3.5 and IOL images lack the `gnxi`/`gnmib` gNMI implementation
and no cat9kv/c9300 image is available; `OSL-CORE1-XE1` is kept gNMI-ready
for a c8000v 17.14+ or Catalyst 9000v image. The `mdt-gateway-tls` Secret is
provisioned and `meridianciscomdt:0.1.0` is imported into k3s.

## Security model

- gNMI client certificate: `gnmi-client.crt/key` (lab CA, `clientAuth`, CN
  `gnmi-client`) in Secret `mdt-gateway-tls`; target server verified with the
  lab CA (`ca.crt`) and hostname `OSL-CORE1-XR1` (no username/password:
  IOS-XR maps the client cert CN to the local user `gnmi-client`).
- OTLP client certificate: `otel-client.crt/key` (lab CA, `clientAuth`,
  CN `mdt-gateway-otel-client`) in the same Secret; the collector verifies
  it against the lab CA.
- Private keys come from the out-of-band Secret declared in
  `secret-requirements.yaml` and provisioned by
  `infra/k8s/tools/provision_secrets.py`; they are never rendered by Helm or
  committed to Git.
- Non-root (UID 65532), read-only root filesystem, all capabilities dropped,
  `RuntimeDefault` seccomp, resource requests/limits set.

## Deploy / redeploy

```bash
# on bob after syncing infra/k8s and building/importing the image
sudo python3 /home/cave/.clab/k8s/tools/provision_secrets.py --chart mdtgateway
sudo python3 /home/cave/.clab/k8s/tools/deploy_charts.py --only mdtgateway
sudo kubectl -n telemetry get pods
```

The gateway config is `files/config.yaml` (rendered into ConfigMap
`mdt-gateway-config`). It points at the `OSL-CORE1-XR1` XRd target and the
`otel-collector.telemetry.svc.cluster.local:4317` OTLP endpoint.
