"""Mock Datadog LLM Observability intake for verifying the RC1-714
emission END TO END locally.

THIS IS A MOCK, and every verification run against it must be labeled as
such: it proves the Worker's emission mechanics (the ctx.waitUntil POST
after a real Workers AI call, the DD-API-KEY header, the exact payload the
allowlist passed, and that an intake failure never fails the chat turn) -
it does NOT prove Datadog accepted or indexed anything. That half is the
live check against the real intake with a real DD_API_KEY.

Surface:

  POST /spans        - returns 202 and appends {"headers": {...subset...},
                       "payload": <body>} as one JSON line to --capture
  POST /spans?fail=1 - same capture, returns 500 (failure-isolation runs)
  GET  /captured     - the capture file's lines as a JSON array

Run:  uv run python scripts/mock_dd_intake.py [--port 9790] --capture <file>
Then point .dev.vars at it:
  DD_API_KEY=mock-dd-key
  DD_INTAKE_URL=http://localhost:9790/spans      (or /spans?fail=1)
"""

import argparse
import json
from http.server import BaseHTTPRequestHandler, HTTPServer

CAPTURE_PATH = None


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if not self.path.startswith("/spans"):
            self.send_error(404)
            return
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length).decode("utf-8", errors="replace")
        try:
            payload = json.loads(body)
        except json.JSONDecodeError:
            payload = {"unparsed": body}
        record = {
            "headers": {
                "dd-api-key": self.headers.get("DD-API-KEY"),
                "content-type": self.headers.get("Content-Type"),
            },
            "payload": payload,
        }
        with open(CAPTURE_PATH, "a") as fh:
            fh.write(json.dumps(record) + "\n")
        status = 500 if "fail=1" in self.path else 202
        self._json(status, {"mock": True, "status": status})

    def do_GET(self):
        if self.path != "/captured":
            self.send_error(404)
            return
        try:
            with open(CAPTURE_PATH) as fh:
                records = [json.loads(line) for line in fh if line.strip()]
        except FileNotFoundError:
            records = []
        self._json(200, records)

    def _json(self, status, payload):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):  # quiet
        pass


def main():
    global CAPTURE_PATH
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=9790)
    parser.add_argument("--capture", required=True)
    args = parser.parse_args()
    CAPTURE_PATH = args.capture
    print(f"mock DD intake (LABELED MOCK) on http://localhost:{args.port}")
    HTTPServer(("127.0.0.1", args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
