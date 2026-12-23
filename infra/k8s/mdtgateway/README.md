# mdtgateway chart (`telemetry` namespace)

Deploys `meridianciscomdt`, the gNMI dial-in to OTLP gateway, as a
single-replica Deployment. It has no Service: the only listener is the
loopback-only health endpoint (`127.0.0.1:8080`) probed with `-healthcheck`.

## Status

Not deployed yet: the only available IOS-XE images (c8000v 17.10.01a,
CSR1000v 17.03.02/17.3.5) lack the `gnxi`/`gnmib` gNMI implementation and the
lab's IOL images have no gNMI; a gNMI-capable IOS-XE image (c8000v 17.14+ or
Catalyst 9000v/C9300) is required. The gateway itself was verified against a
local mTLS gNMI test server and the real `otel-collector`; see
`srv6course/docs/mdt-gateway.md`. The `mdt-gateway-tls` Secret is provisioned
and the `meridianciscomdt:0.1.0` image is imported into k3s.

## Security model

- gNMI client certificate: `gnmi-client.crt/key` (lab CA, `clientAuth`) in
  Secret `mdt-gateway-tls`; target server verified with the lab CA
  (`ca.crt`) and hostname `OSL-CORE1-XE1`.
- OTLP client certificate: `otel-client.crt/key` (lab CA, `clientAuth`,
  CN `mdt-gateway-otel-client`) in the same Secret; the collector verifies
  it against the lab CA.
- Private keys come from the out-of-band Secret declared in
  `secret-requirements.yaml` and provisioned by
  `infra/k8s/tools/provision_secrets.py`; they are never rendered by Helm or
  committed to Git.
- Non-root (UID 65532), read-only root filesystem, all capabilities dropped,
  `RuntimeDefault` seccomp, resource requests/limits set.

## Deploy (once a gNMI-capable IOS-XE target exists)

```bash
# on bob after syncing infra/k8s and building/importing the image
sudo python3 /home/cave/.clab/k8s/tools/provision_secrets.py --chart mdtgateway
sudo python3 /home/cave/.clab/k8s/tools/deploy_charts.py --only mdtgateway
sudo kubectl -n telemetry get pods
```

The gateway config is `files/config.yaml` (rendered into ConfigMap
`mdt-gateway-config`). It points at the `OSL-CORE1-XE1` c8000v target and the
`otel-collector.telemetry.svc.cluster.local:4317` OTLP endpoint.
