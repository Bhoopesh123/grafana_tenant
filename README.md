# Grafana multi-tenancy pilot

Run two Grafana organizations on one Grafana instance and store their metrics in separate tenants on one Grafana Mimir instance.

| Grafana organization | Viewer | Mimir tenant | Metrics source | Dashboard panel |
| --- | --- | --- | --- | --- |
| Pilot Alpha | `alpha` | `alpha` | Node Exporter, job `node-exporter-alpha` | CPU utilization (%) |
| Pilot Bravo | `bravo` | `bravo` | JMX Exporter, job `jvm-exporter-bravo` | JVM heap used (bytes) |

## How tenant isolation works

![Metrics and query flow for the Alpha and Bravo tenants](docs/tenant-flow.svg)

1. The OpenTelemetry Collector scrapes the exporters every 15 seconds over separate Docker networks. Each collector pipeline sends OTLP metrics to the gateway using its own write credential.
2. The gateway maps Basic Auth credentials to a tenant and a read or write role. It sets Mimir’s `X-Scope-OrgID` from the authenticated identity and forwards only the routes allowed for that role. Mimir is reachable on a private storage network.
3. The provisioner gives each viewer membership in only their own organization and creates an organization-scoped dashboard and data source. The data source uses Grafana’s Prometheus plugin with Mimir as the backend and sends queries to `http://gateway:8080/prometheus` using the tenant’s read credential.

Grafana is the only service with a published port and binds to loopback by default. Node Exporter reads the Linux host through a read-only filesystem mount. Bravo’s heap metrics come from the JMX Exporter’s own JVM.

## Start the pilot

Run from the repository root on a Linux host with Docker Engine, Docker Compose v2, and Python 3.

```sh
python3 scripts/pilot.py init
docker compose up -d --build --remove-orphans
python3 scripts/pilot.py provision
```

Initialization generates credentials and configuration under `.pilot/`. Provisioning creates both organizations, viewers, data sources, and dashboards. On an upgrade from an older pilot, it also removes retired pilot alerting resources.

Open [Grafana](http://127.0.0.1:3000) and sign in with a viewer account. Retrieve the matching password locally.

```sh
cat .pilot/alpha
cat .pilot/bravo
```

Open **Dashboards → Pilot dashboards**, then select the matching dashboard. The platform admin login is `admin`, with its password stored in `.pilot/grafana-admin`. Keep `.pilot/` with the deployment and out of version control.

## Verify isolation and persistence

```sh
python3 scripts/pilot.py verify
```

The verifier checks that each viewer belongs only to their own organization, can open their own dashboard, receives HTTP 404 for the other dashboard, and sees only the expected metric and job when querying both pilot metrics through Grafana.

In each organization, you can also use **Explore → Mimir** to count visible series by scrape job.

```promql
count by (job) ({__name__=~".+"})
```

After verification passes, capture a timestamp and verify the same samples after restarting Grafana and the metrics services.

```sh
sample_time="$(date +%s)"
docker compose restart grafana mimir gateway otel-collector
python3 scripts/pilot.py verify "$sample_time"
```

## Inspect or stop the stack

```sh
docker compose ps
docker compose logs --tail=100 grafana gateway mimir otel-collector
docker compose down
```

Compose retains the Grafana and Mimir named volumes on shutdown. Start the pilot again with the commands above.

See [plan.md](plan.md) for the pilot design.
