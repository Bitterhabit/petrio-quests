"""MCP tests. Start the server on port 8099 with keys adminkey/aikey/readkey first."""
import json, subprocess, sys, os, urllib.request
B = "http://127.0.0.1:8099"
def rpc(msg, key="aikey"):
    r = urllib.request.Request(B + "/mcp", method="POST", data=json.dumps(msg).encode(), headers={"Content-Type": "application/json", "Authorization": "Bearer " + key} if key else {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r) as x:
            raw = x.read()
            return x.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        return e.code, None
failed = []
def ok(c, m):
    print(("PASS " if c else "FAIL ") + m)
    if not c: failed.append(m)
call = lambda name, args, key="aikey", i=1: rpc({"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {"name": name, "arguments": args}}, key)
s, j = rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "0"}}})
ok(s == 200 and j["result"]["protocolVersion"] == "2025-06-18" and "tools" in j["result"]["capabilities"], "initialize")
s, j = rpc({"jsonrpc": "2.0", "method": "notifications/initialized"}); ok(s == 202, "notification gets 202")
s, j = rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}); names = [t["name"] for t in j["result"]["tools"]]
ok("create_quest" in names and "complete_quest" in names and all("inputSchema" in t for t in j["result"]["tools"]), "tools/list: %s" % names)
s, j = rpc({"jsonrpc": "2.0", "id": 3, "method": "tools/list"}, None); ok(s == 401, "no key is rejected")
s, j = call("create_quest", {"title": "MCP quest", "difficulty": "epic", "date": "2026-12-09"}); r = j["result"]
q = json.loads(r["content"][0]["text"]); ok(not r["isError"] and q["xp"] == 30 and q["source"] == "mcp", "create_quest")
s, j = call("create_quests", {"tasks": [{"title": "One"}, {"title": "Two", "difficulty": "normal"}]}); ok(json.loads(j["result"]["content"][0]["text"])["count"] == 2, "create_quests")
s, j = call("list_quests", {"date": "2026-12-09"}); ok(json.loads(j["result"]["content"][0]["text"])["count"] >= 1, "list_quests by date")
s, j = call("complete_quest", {"id": q["id"]}); ok(json.loads(j["result"]["content"][0]["text"])["done"] is True, "complete_quest")
s, j = call("update_quest", {"id": q["id"], "title": "Renamed"}); ok(json.loads(j["result"]["content"][0]["text"])["title"] == "Renamed", "update_quest")
s, j = call("get_progress", {}); ok(json.loads(j["result"]["content"][0]["text"])["xp"] >= 30, "get_progress")
s, j = call("create_quest", {"title": "nope"}, "readkey"); ok(j["result"]["isError"], "read key cannot create")
s, j = call("get_progress", {}, "readkey"); ok(not j["result"]["isError"], "read key can read")
s, j = call("create_quest", {"title": ""}); ok(j["result"]["isError"], "validation error is reported as a tool error")
s, j = call("delete_quest", {"id": q["id"]}); ok(not j["result"]["isError"], "delete_quest")
s, j = call("nope", {}); ok("error" in j and j["error"]["code"] == -32602, "unknown tool is a protocol error")
s, j = rpc({"jsonrpc": "2.0", "id": 9, "method": "weird"}); ok(j["error"]["code"] == -32601, "unknown method")
# stdio bridge
env = dict(os.environ, PQ_URL=B, PQ_KEY="aikey")
p = subprocess.run([sys.executable, os.path.join(os.path.dirname(__file__), "..", "mcp", "mcp_stdio.py")], input="\n".join([
    json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}}),
    json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
    json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})]) + "\n", capture_output=True, text=True, env=env, timeout=20)
lines = [json.loads(l) for l in p.stdout.strip().splitlines()]
ok(len(lines) == 2 and lines[0]["result"]["protocolVersion"] == "2024-11-05" and len(lines[1]["result"]["tools"]) == 7, "stdio bridge: 2 replies, notification silent")

if failed:
    print('FAILED:', len(failed), 'checks')
    sys.exit(1)
print('All MCP checks passed')
