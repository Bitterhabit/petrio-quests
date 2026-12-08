#!/usr/bin/env python3
"""Start an isolated test server, migrate an old database, and run API + MCP tests."""
import os, pathlib, sqlite3, subprocess, sys, tempfile, time, urllib.request
ROOT = pathlib.Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory(prefix="petrio-quests-test-") as data:
    db = sqlite3.connect(pathlib.Path(data) / "quests.db")
    # Simulate the original released schema so startup must perform an in-place migration.
    db.executescript("""
      CREATE TABLE tasks(id TEXT PRIMARY KEY, title TEXT NOT NULL, date TEXT NOT NULL,
        xp INTEGER NOT NULL DEFAULT 10, done INTEGER NOT NULL DEFAULT 0, notes TEXT DEFAULT '',
        src TEXT DEFAULT 'app', u INTEGER NOT NULL, deleted INTEGER NOT NULL DEFAULT 0);
      CREATE TABLE awards(id TEXT PRIMARY KEY, xp INTEGER NOT NULL);
      CREATE TABLE kv(k TEXT PRIMARY KEY, v TEXT);
      INSERT INTO tasks(id,title,date,xp,done,notes,src,u,deleted)
        VALUES('legacy1','Legacy quest','2026-12-01',10,0,'','app',1000,0);
    """)
    db.commit(); db.close()
    env = dict(os.environ, PQ_DATA=data, PQ_BACKUP_DIR=str(pathlib.Path(data)/"backups"),
               PQ_PORT="8099", PQ_ADMIN_KEY="adminkey", PQ_AI_KEY="aikey", PQ_READ_KEY="readkey",
               PQ_TZ="Europe/London")
    server = subprocess.Popen([sys.executable, str(ROOT/"app"/"server.py")], cwd=ROOT, env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        ready = False
        for _ in range(80):
            if server.poll() is not None:
                print(server.stdout.read()); raise SystemExit("Test server exited early")
            try:
                with urllib.request.urlopen("http://127.0.0.1:8099/api/health", timeout=1) as r:
                    ready = r.status == 200
                if ready: break
            except Exception: time.sleep(0.25)
        if not ready: raise SystemExit("Test server did not become healthy")
        for script in ("test_api.py", "test_mcp.py"):
            result = subprocess.run([sys.executable, str(ROOT/"tests"/script)], cwd=ROOT, env=env)
            if result.returncode:
                raise SystemExit("%s failed" % script)
        # Verify startup backup exists and contains the migrated database.
        backup_dir=pathlib.Path(data)/"backups"
        backups = sorted(backup_dir.glob("quests-*.sqlite3"))
        pre = sorted(backup_dir.glob("quests-pre-migration-*.sqlite3"))
        if not backups or not pre: raise SystemExit("Expected pre-migration and post-migration backups")
        def columns(path):
            check=sqlite3.connect(path); names={row[1] for row in check.execute("PRAGMA table_info(tasks)")}; check.close(); return names
        required={"recurrence", "journal_ref", "completed_at", "created_at"}
        if not any(required.issubset(columns(path)) for path in backups):
            raise SystemExit("No backup contains migrated schema")
        if any(required.intersection(columns(path)) for path in pre):
            raise SystemExit("Pre-migration database snapshot was not preserved")
        print("PASS isolated migration + pre/post-migration backups")
        print("ALL TEST SUITES PASSED")
    finally:
        server.terminate()
        try: server.wait(timeout=5)
        except subprocess.TimeoutExpired: server.kill()
