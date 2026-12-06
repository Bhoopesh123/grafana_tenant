"""Generate local credentials and provision the two Grafana pilot organizations."""
import base64
import json
import os
from pathlib import Path
import secrets
import sys
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

TENANTS = ("alpha", "bravo")
GRAFANA = os.environ.get("GRAFANA_URL", f"http://127.0.0.1:{os.environ.get('GRAFANA_PORT', '3000')}")
GATEWAY = "http://gateway:8080"
PROXY = "/api/datasources/proxy/uid/pilot-mimir"
TENANT_METRICS = {
    "alpha": ("node_exporter_build_info", "node-exporter-alpha"),
    "bravo": ("jvm_heap_used_bytes", "jvm-exporter-bravo"),
}
CPU_QUERY = '100 * (1 - avg by (instance) (rate(node_cpu_seconds_total{mode="idle"}[5m])))'


def write_json(target, data, mode=0o600):
    pending = target.with_suffix(".tmp")
    pending.write_text(json.dumps(data, indent=2) + "\n")
    pending.chmod(mode)
    pending.replace(target)


def initialize(root):
    root.mkdir(mode=0o700, exist_ok=True)
    root.chmod(0o700)
    provisioning = root / "provisioning"
    provisioning.mkdir(exist_ok=True)
    provisioning.chmod(0o755)
    for folder in ("datasources", "dashboards", "alerting", "plugins", "dashboard-json"):
        path = provisioning / folder
        path.mkdir(exist_ok=True)
        path.chmod(0o755)

    for name in ("grafana-admin", *TENANTS, *(f"{t}-write" for t in TENANTS),
                 *(f"{t}-read" for t in TENANTS)):
        path = root / name
        try:
            with path.open("x") as secret:
                secret.write(secrets.token_urlsafe(32))
        except FileExistsError:
            pass
        # Bind mounts are opened by different container UIDs. The host parent is private.
        path.chmod(0o644 if name == "grafana-admin" else 0o600)

    write_json(root / "gateway.json", {
        tenant: {role: (root / f"{tenant}-{role}").read_text() for role in ("read", "write")}
        for tenant in TENANTS
    })
    write_json(root / "collector-auth.yaml", {"extensions": {
        f"basicauth/{tenant}": {"client_auth": {
            "password": (root / f"{tenant}-write").read_text(),
        }}
        for tenant in TENANTS
    }}, 0o644)
    print("Pilot credentials are ready in .pilot/")


def request(base, path, credential=None, method="GET", data=None, headers=None, expected=200):
    headers = dict(headers or {})
    if credential:
        token = base64.b64encode(":".join(credential).encode()).decode()
        headers["Authorization"] = f"Basic {token}"
    if data is not None:
        data = json.dumps(data).encode()
        headers["Content-Type"] = "application/json"
    try:
        response = urlopen(Request(base + path, data, headers, method=method), timeout=10)
    except HTTPError as error:
        response = error
    with response:
        body = response.read()
        allowed = expected if isinstance(expected, tuple) else (expected,)
        if response.status not in allowed:
            raise RuntimeError(f"{method} {path} returned HTTP {response.status}, expected {expected}")
        if body and "json" in response.headers.get("Content-Type", ""):
            return json.loads(body)


def wait_for(check, timeout=120):
    deadline = time.monotonic() + timeout
    while True:
        try:
            return check()
        except (OSError, RuntimeError) as error:
            if time.monotonic() >= deadline:
                raise RuntimeError(f"Timed out: {error}") from error
            time.sleep(3)


def provision(root):
    admin = ("admin", (root / "grafana-admin").read_text())
    old_alerts = root / "provisioning" / "alerting" / "pilot.yaml"
    retired_alerts = root / "retired-alerting.json"
    if old_alerts.exists():
        old_alerts.replace(retired_alerts)

    def api(path, **kwargs):
        return request(GRAFANA, path, admin, **kwargs)

    wait_for(lambda: api("/api/health"))
    organizations = {org["name"]: org["id"] for org in api("/api/orgs")}
    datasources, providers = [], []
    tenant_orgs = {}
    for tenant in TENANTS:
        name = f"Pilot {tenant.title()}"
        org_id = organizations.get(name)
        if org_id is None:
            org_id = api("/api/orgs", method="POST", data={"name": name})["orgId"]
        tenant_orgs[tenant] = org_id
        user = next((user for user in api("/api/users") if user["login"] == tenant), None)
        if user is None:
            user = api("/api/admin/users", method="POST", data={
                "name": name, "login": tenant, "email": f"{tenant}@pilot.invalid",
                "password": (root / tenant).read_text(), "OrgId": org_id,
            })
        user_id = user["id"]
        members = {member["login"]: member for member in api(f"/api/orgs/{org_id}/users")}
        if tenant not in members:
            api(f"/api/orgs/{org_id}/users", method="POST",
                data={"loginOrEmail": tenant, "role": "Viewer"})
        elif members[tenant]["role"] != "Viewer":
            api(f"/api/orgs/{org_id}/users/{user_id}", method="PATCH", data={"role": "Viewer"})
        viewer = (tenant, (root / tenant).read_text())
        for other in request(GRAFANA, "/api/user/orgs", viewer):
            if other["orgId"] != org_id:
                api(f"/api/orgs/{other['orgId']}/users/{user_id}", method="DELETE")
        request(GRAFANA, f"/api/user/using/{org_id}", viewer, method="POST")

        datasources.append({
            "orgId": org_id, "name": "Mimir", "uid": "pilot-mimir", "type": "prometheus",
            "access": "proxy", "url": f"{GATEWAY}/prometheus", "isDefault": True,
            "editable": False, "basicAuth": True, "basicAuthUser": f"{tenant}-read",
            "jsonData": {"prometheusType": "Mimir", "timeInterval": "15s",
                         "manageAlerts": False},
            "secureJsonData": {"basicAuthPassword": (root / f"{tenant}-read").read_text()},
        })
        providers.append({
            "name": f"pilot-{tenant}", "orgId": org_id, "folder": "Pilot dashboards",
            "type": "file", "options": {"path": f"/etc/grafana/provisioning/dashboard-json/{tenant}"},
        })
        directory = root / "provisioning" / "dashboard-json" / tenant
        directory.mkdir(mode=0o755, exist_ok=True)
        write_json(directory / "pilot.json", {
            "uid": f"pilot-{tenant}", "title": f"Pilot {tenant.title()}", "schemaVersion": 39,
            "panels": [{
                "id": 1, "type": "timeseries", "title": "CPU utilization (%)" if tenant == "alpha" else "JVM heap used (bytes)",
                "gridPos": {"x": 0, "y": 0, "w": 24, "h": 8},
                "datasource": {"type": "prometheus", "uid": "pilot-mimir"},
                "targets": [{"refId": "A", "expr": CPU_QUERY if tenant == "alpha" else TENANT_METRICS[tenant][0]}],
            }],
        }, 0o644)

    configs = {
        "datasources": {"datasources": datasources},
        "dashboards": {"providers": providers},
    }
    for kind, config in configs.items():
        write_json(root / "provisioning" / kind / "pilot.yaml", {"apiVersion": 1, **config}, 0o644)
        api(f"/api/admin/provisioning/{kind}/reload", method="POST")
    if retired_alerts.exists():
        for tenant, org_id in tenant_orgs.items():
            headers = {"X-Grafana-Org-Id": str(org_id)}
            prefix = "/api/v1/provisioning"
            api(f"{prefix}/alert-rules/pilot-{tenant}", method="DELETE",
                headers=headers, expected=(204, 404))
            policy = api(f"{prefix}/policies", headers=headers)
            if policy.get("receiver") == f"Pilot {tenant}" and not policy.get("routes"):
                api(f"{prefix}/policies", method="DELETE", headers=headers, expected=(202, 204))
            api(f"{prefix}/contact-points/webhook-{tenant}", method="DELETE",
                headers=headers, expected=(204, 404))
        retired_alerts.unlink()
    print("Provisioned both Grafana organizations")


def verify(root, at=None):
    query = "/api/v1/query?" + urlencode({
        "query": " or ".join(metric for metric, _ in TENANT_METRICS.values()),
        **({"time": at} if at else {}),
    })

    def check_series(result, tenant):
        metric, job = TENANT_METRICS[tenant]
        series = result["data"]["result"]
        if not series or any(
            sample["metric"].get("__name__") != metric or sample["metric"].get("job") != job
            for sample in series
        ):
            raise RuntimeError(f"Expected only {metric} from {job}, got {series}")

    wait_for(lambda: request(GRAFANA, "/api/health"))
    for tenant in TENANTS:
        other = next(t for t in TENANTS if t != tenant)
        viewer = (tenant, (root / tenant).read_text())
        orgs = request(GRAFANA, "/api/user/orgs", viewer)
        if [org["name"] for org in orgs] != [f"Pilot {tenant.title()}"]:
            raise RuntimeError(f"Unexpected organizations for {tenant}: {orgs}")
        request(GRAFANA, f"/api/dashboards/uid/pilot-{tenant}", viewer)
        request(GRAFANA, f"/api/dashboards/uid/pilot-{other}", viewer, expected=404)
        wait_for(lambda: check_series(request(GRAFANA, PROXY + query, viewer), tenant))
        print(f"{tenant}: organization, dashboard and metric isolation passed")


if __name__ == "__main__":
    command = sys.argv[1]
    if command == "init":
        os.umask(0o077)
        initialize(Path(".pilot"))
    elif command == "provision":
        provision(Path(".pilot"))
    elif command == "verify":
        verify(Path(".pilot"), sys.argv[2] if len(sys.argv) > 2 else None)
    else:
        raise SystemExit(f"Unknown command: {command}")
