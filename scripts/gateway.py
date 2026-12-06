"""Authenticate and forward only OTLP ingestion and the Mimir query routes used by the pilot."""
import base64
import hmac
import http.client
import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

READ_PATH = re.compile(
    r"/prometheus/api/v1/(?:query|query_range|series|labels|metadata|"
    r"label/[a-zA-Z_][a-zA-Z_0-9]*/values|status/(?:buildinfo|flags))"
)
MAX_BODY = 32 * 1024 * 1024


class Gateway(BaseHTTPRequestHandler):
    def forward(self):
        path = self.path.partition("?")[0]
        supplied = self.headers.get_all("Authorization", [])
        identity = next(
            (identity for token, identity in self.server.credentials
             if len(supplied) == 1 and hmac.compare_digest(supplied[0].encode(), token)),
            None,
        )
        if identity is None:
            self.send_error(401)
            return
        tenant, role = identity
        if self.command == "POST" and path == "/otlp/v1/metrics":
            required_role = "write"
        elif self.command in ("GET", "POST") and READ_PATH.fullmatch(path):
            required_role = "read"
        else:
            self.send_error(404)
            return
        if role != required_role:
            self.send_error(403)
            return
        lengths = self.headers.get_all("Content-Length", [])
        if self.headers.get("Transfer-Encoding") or len(lengths) > 1:
            self.send_error(400)
            return
        if lengths and not re.fullmatch(r"[0-9]{1,10}", lengths[0]):
            self.send_error(400)
            return
        length = int(lengths[0]) if lengths else 0
        if length > MAX_BODY:
            self.send_error(413)
            return

        headers = {"X-Scope-OrgID": tenant}
        for name in ("Content-Type", "Content-Encoding"):
            if name in self.headers:
                headers[name] = self.headers[name]
        upstream = http.client.HTTPConnection("mimir", 9009, timeout=30)
        try:
            body = self.rfile.read(length) if length else None
            if length and len(body) != length:
                self.send_error(400)
                return
            upstream.request(self.command, self.path, body=body, headers=headers)
            response = upstream.getresponse()
            payload = response.read()
            self.send_response(response.status)
            for name in ("Content-Type", "Content-Encoding", "Retry-After"):
                if response.getheader(name):
                    self.send_header(name, response.getheader(name))
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
        except (OSError, http.client.HTTPException):
            self.send_error(502)
            return
        finally:
            upstream.close()
        self.wfile.write(payload)

    do_GET = forward
    do_POST = forward

    def setup(self):
        super().setup()
        self.connection.settimeout(30)

    def log_request(self, code="-", size="-"):
        pass


if __name__ == "__main__":
    credentials = json.loads(Path("/run/pilot/gateway.json").read_text())
    server = ThreadingHTTPServer(("", 8080), Gateway)
    server.credentials = [
        (b"Basic " + base64.b64encode(f"{tenant}-{role}:{password}".encode()), (tenant, role))
        for tenant, roles in credentials.items()
        for role, password in roles.items()
    ]
    server.serve_forever()
