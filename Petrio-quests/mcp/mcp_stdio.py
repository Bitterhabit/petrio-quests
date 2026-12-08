#!/usr/bin/env python3
"""stdio bridge for Petrio Quests MCP.

Lets any MCP client that launches local commands (Claude Desktop, many harnesses) talk to your
server. It reads JSON-RPC lines on stdin, forwards them to <PQ_URL>/mcp and prints the replies.

Environment:  PQ_URL  (default http://127.0.0.1:8090)   PQ_KEY  (your AI key)
"""
import os, sys, json, urllib.request, urllib.error

URL = os.getenv("PQ_URL", "http://127.0.0.1:8090").rstrip("/") + "/mcp"
KEY = os.getenv("PQ_KEY", "")


def forward(line):
    req = urllib.request.Request(URL, data=line.encode(), method="POST",
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer " + KEY,
                                          "Accept": "application/json, text/event-stream"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.read().decode() if r.status == 200 else ""
    except urllib.error.HTTPError as e:
        if e.code == 400:
            return e.read().decode()
        raise


for raw in sys.stdin:
    raw = raw.strip()
    if not raw:
        continue
    try:
        out = forward(raw)
    except Exception as e:  # report the problem to the client if it was a request
        print("petrio-quests bridge error:", e, file=sys.stderr, flush=True)
        try:
            mid = json.loads(raw).get("id")
        except Exception:
            mid = None
        if mid is not None:
            out = json.dumps({"jsonrpc": "2.0", "id": mid, "error": {"code": -32000, "message": "Cannot reach Petrio Quests: %s" % e}})
        else:
            out = ""
    if out:
        sys.stdout.write(out.replace("\n", "") + "\n")
        sys.stdout.flush()
