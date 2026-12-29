"""One-use test receiver, only inside a disposable CI container."""

import json
import ssl
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path


class Receiver(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if "CI-outage" not in str(body):
            self.send_error(400)
            return
        Path("/tmp/delivered").touch()
        with Path("/tmp/received.jsonl").open("a") as output:
            output.write(json.dumps(body) + "\n")
        self.send_response(204)
        self.end_headers()


ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
ctx.load_cert_chain("/tmp/test.pem", "/tmp/test.key")
with HTTPServer(("127.0.0.1", 9443), Receiver) as server:
    server.socket = ctx.wrap_socket(server.socket, server_side=True)
    Path("/tmp/ready").touch()
    server.serve_forever()
