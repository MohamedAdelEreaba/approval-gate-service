#!/usr/bin/env python3
"""Fake Azure DevOps — receive the gate's completion callback.

Stands in for the receiving half of the Azure DevOps contract: it implements the
plan-events endpoint the real gate POSTs to when a run finishes, and prints each
event it receives. Point a run's `planUrl` at this server (via push_builds.py
--callback-url) to watch the full loop — intake → approvals → callback — with no
Azure DevOps present.

This lives OUTSIDE the service on purpose — the service ships no unauthenticated
callback sink.

Usage
-----
  python scripts/ado_callback_server.py                 # listens on :9000
  python scripts/ado_callback_server.py --port 9000 --log callbacks.jsonl

Then:
  python scripts/push_builds.py --token dev-intake-token \\
      --callback-url http://localhost:9000 --auth-token cb-secret

The gate calls:
  POST /{projectId}/_apis/distributedtask/hubs/{hub}/plans/{planId}/events
  { "name":"TaskCompleted", "result":"succeeded"|"failed", ... }

Zero third-party dependencies (stdlib only).
"""
import argparse
import json
import re
import sys
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:                                  # never crash on a legacy console codepage
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, ValueError):
    pass

EVENTS_PATH = re.compile(
    r"^/(?P<project>[^/]+)/_apis/distributedtask/hubs/(?P<hub>[^/]+)"
    r"/plans/(?P<plan>[^/]+)/events")

_log_path = None


class Handler(BaseHTTPRequestHandler):
    def _json(self, status, obj):
        payload = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self):
        m = EVENTS_PATH.match(self.path)
        if not m:
            return self._json(404, {"message": "not a plan-events path"})

        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw or b"{}")
        except json.JSONDecodeError:
            body = {"_unparsed": raw.decode("utf-8", "replace")}

        authorized = bool(self.headers.get("Authorization"))
        result = str(body.get("result", ""))
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        mark = {"succeeded": "[succeeded]", "failed": "[FAILED]"}.get(result, "[?]")

        print(f"{now}  plan={m['plan']:<16} event={body.get('name','?'):<14} "
              f"result={result:<9} auth={'yes' if authorized else 'no '}  {mark}",
              flush=True)

        if _log_path:
            with open(_log_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({
                    "received_at": now, "project": m["project"], "hub": m["hub"],
                    "plan": m["plan"], "authorized": authorized, "body": body}) + "\n")

        # The real endpoint returns 200 with no meaningful body.
        self._json(200, {"ok": True})

    def do_GET(self):
        self._json(200, {"status": "ok", "role": "fake-azure-devops"})

    def log_message(self, *_):        # silence the default access log line
        pass


def main():
    global _log_path
    p = argparse.ArgumentParser(description="Receive the gate's TaskCompleted callbacks.")
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=9000)
    p.add_argument("--log", default="", help="also append each event as JSONL to this file")
    args = p.parse_args()
    _log_path = args.log or None

    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"fake Azure DevOps listening on http://{args.host}:{args.port}")
    print("point the gate's callback here:  --callback-url http://localhost:%d" % args.port)
    if _log_path:
        print(f"appending events to {_log_path}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped.")


if __name__ == "__main__":
    main()
