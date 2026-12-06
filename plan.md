# Multi-tenant Grafana with Node Exporter, JMX Exporter, and OpenTelemetry

Run one Grafana instance at a shared URL and one organization per tenant. Mimir is the metrics database, with tenant isolation enabled and tenant federation disabled.

**Metrics flow:** Node Exporter (Alpha) and JMX Exporter (Bravo) → OpenTelemetry Collector → authenticated gateway → Mimir  
**Query flow:** Grafana → authenticated gateway → Mimir

## Docker Compose pilot

| Service | Role |
| --- | --- |
| Node Exporter | Run in a container and expose Linux host metrics on a private scrape network. |
| JMX Exporter | Expose heap usage from its own JVM on Bravo's private scrape network. |
| OpenTelemetry Collector | Scrape each exporter in its own pipeline and send OTLP over HTTP to the gateway using that tenant's write credential. |
| Metrics gateway | Discard client-supplied tenant headers and inject the tenant ID bound to the credential. Allow write credentials on the OTLP metrics route and read credentials on the Mimir query routes. |
| Grafana Mimir | Accept native OTLP metrics, store series per tenant in a persistent volume, and expose its query API to the gateway. |
| Grafana | Provision a Mimir data source and a dashboard in each organization. Each data source uses its own tenant read credential. |

The Collector uses its Prometheus receiver to read the exporters' exposition format. Grafana uses its Prometheus data source type to read Mimir's compatible query API. The stack runs without a Prometheus server.

Alpha owns the host metrics. Bravo owns the JVM metrics. Bind scrape targets to tenants in Collector configuration.

## Verify

- Check that only Grafana publishes a host port and that the Collector, Node Exporter, and Mimir are reachable only on their assigned networks.
- Query both metrics through each Grafana organization and verify that Alpha sees only host data and Bravo sees only JVM data.
- Reject invalid credentials, reject read credentials on OTLP ingestion, and confirm that a client-supplied tenant header cannot change which tenant is queried.
- Confirm that historical samples remain queryable after a restart.

## Production rollout

Use HTTPS, SSO, PostgreSQL for Grafana, and durable Mimir object storage. Use tenant-scoped secrets, enforce ingestion and query limits, and monitor scrape failures, Collector exporter retries, and Mimir errors. Verify backup and restore before onboarding tenants.

[Mimir OTLP ingestion](https://grafana.com/docs/mimir/latest/configure/configure-otel-collector/) · [Node Exporter container deployment](https://github.com/prometheus/node_exporter#docker)
