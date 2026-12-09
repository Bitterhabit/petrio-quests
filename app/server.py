#!/usr/bin/env python3
"""Petrio Quests server: SQLite + a small JSON API + the web app. Standard library only."""
import os, re, json, hmac, sqlite3, secrets, uuid, mimetypes
from datetime import datetime, timedelta
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs, unquote

try:
    from zoneinfo import ZoneInfo
    TZ = ZoneInfo(os.getenv("PQ_TZ", "Europe/London"))
except Exception:
    from datetime import timezone
    TZ = timezone.utc

DATA = os.getenv("PQ_DATA", "/data")
os.makedirs(DATA, exist_ok=True)
DB = os.path.join(DATA, "quests.db")
STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
PORT = int(os.getenv("PQ_PORT", "8000"))
CORS = os.getenv("PQ_CORS_ORIGIN", "*")
RANKS = ["Peasant", "Squire", "Knight", "Baron", "Lord"]
DIFF = {"easy": 10, "normal": 20, "epic": 30}
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


# ---------- keys ----------
def load_keys():
    admin = os.getenv("PQ_ADMIN_KEY", "").strip()
    if not admin:
        f = os.path.join(DATA, "admin_key.txt")
        if os.path.exists(f):
            admin = open(f).read().strip()
        else:
            admin = secrets.token_urlsafe(24)
            with open(f, "w") as fh:
                fh.write(admin)
            os.chmod(f, 0o600)
            print("No PQ_ADMIN_KEY set. Generated admin key:", admin, flush=True)
    keys = [(admin, {"read", "write", "sync"})]  # the web app uses this one
    for env, scopes in (("PQ_AI_KEY", {"read", "write"}), ("PQ_READ_KEY", {"read"})):
        v = os.getenv(env, "").strip()
        if v:
            keys.append((v, scopes))
    return keys


KEYS = load_keys()


# ---------- database ----------
def db():
    c = sqlite3.connect(DB, timeout=10)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    return c


def init_db():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY, title TEXT NOT NULL, date TEXT NOT NULL,
            xp INTEGER NOT NULL DEFAULT 10, done INTEGER NOT NULL DEFAULT 0, notes TEXT DEFAULT '',
            src TEXT DEFAULT 'app', u INTEGER NOT NULL, deleted INTEGER NOT NULL DEFAULT 0,
            created_at INTEGER NOT NULL DEFAULT 0, completed_at INTEGER,
            recurrence TEXT NOT NULL DEFAULT '', journal_ref TEXT NOT NULL DEFAULT '');
        CREATE TABLE IF NOT EXISTS awards(id TEXT PRIMARY KEY, xp INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT);
        CREATE TABLE IF NOT EXISTS task_events(
            id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL,
            event TEXT NOT NULL, at INTEGER NOT NULL, actor TEXT NOT NULL DEFAULT 'system',
            snapshot TEXT NOT NULL DEFAULT '{}');
        CREATE TABLE IF NOT EXISTS pq_sessions(token_hash TEXT PRIMARY KEY, username TEXT NOT NULL, expires INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS pq_login_attempts(ip TEXT PRIMARY KEY, failures INTEGER NOT NULL DEFAULT 0, window_start INTEGER NOT NULL, locked_until INTEGER NOT NULL DEFAULT 0);
        """)
        # Upgrade databases created by earlier Petrio Quests versions in place.
        cols = {r[1] for r in c.execute("PRAGMA table_info(tasks)")}
        additions = {
            "created_at": "INTEGER NOT NULL DEFAULT 0",
            "completed_at": "INTEGER",
            "recurrence": "TEXT NOT NULL DEFAULT ''",
            "journal_ref": "TEXT NOT NULL DEFAULT ''",
        }
        for name, definition in additions.items():
            if name not in cols:
                c.execute("ALTER TABLE tasks ADD COLUMN %s %s" % (name, definition))
        c.execute("UPDATE tasks SET created_at=u WHERE created_at=0")
        c.execute("UPDATE tasks SET completed_at=u WHERE done=1 AND completed_at IS NULL")


def backup_database(prefix="quests"):
    folder = os.getenv("PQ_BACKUP_DIR", "/backups")
    os.makedirs(folder, exist_ok=True)
    if not os.path.exists(DB):
        return None
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    target = os.path.join(folder, "%s-%s.sqlite3" % (prefix, stamp))
    src = sqlite3.connect(DB, timeout=10)
    dst = sqlite3.connect(target)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    # Keep one latest snapshot for each of the newest seven days, then four older weeks.
    import glob, re
    files = sorted((name for name in glob.glob(os.path.join(folder, "quests-*.sqlite3"))
                    if re.match(r"quests-\d{8}-", os.path.basename(name))), reverse=True)
    daily = {}
    parsed = {}
    for name in files:
        match = re.match(r"quests-(\d{8})-\d{6}(?:-\d+)?\.sqlite3$", os.path.basename(name))
        if not match:
            continue
        try:
            day = datetime.strptime(match.group(1), "%Y%m%d").date()
        except ValueError:
            continue
        parsed[name] = day
        daily.setdefault(day, name)
    keep_days = set(sorted(daily, reverse=True)[:7])
    keep = {daily[day] for day in keep_days}
    weekly = {}
    for name, day in parsed.items():
        if day not in keep_days:
            iso = day.isocalendar()
            weekly.setdefault((iso.year, iso.week), name)
    for key in sorted(weekly, reverse=True)[:4]:
        keep.add(weekly[key])
    for name in files:
        if name not in keep:
            try:
                os.remove(name)
            except OSError:
                pass
    # Keep the four most recent pre-migration snapshots separately.
    migrations = sorted(glob.glob(os.path.join(folder, "quests-pre-migration-*.sqlite3")), reverse=True)
    for name in migrations[4:]:
        try:
            os.remove(name)
        except OSError:
            pass
    return target


def backup_loop():
    import time
    while True:
        time.sleep(24 * 60 * 60)
        try:
            path = backup_database()
            if path:
                print("Daily backup created:", path, flush=True)
        except Exception as exc:
            print("Daily backup failed:", repr(exc), flush=True)


def now_ms():
    return int(datetime.now().timestamp() * 1000)


def today():
    return datetime.now(TZ).date().isoformat()


def task_out(r):
    return {"id": r["id"], "title": r["title"], "date": r["date"], "xp": r["xp"],
            "difficulty": {10: "easy", 20: "normal", 30: "epic"}.get(r["xp"], "custom"),
            "done": bool(r["done"]), "status": "completed" if r["done"] else "pending",
            "notes": r["notes"] or "", "source": r["src"], "updated": r["u"],
            "created_at": r["created_at"], "completed_at": r["completed_at"],
            "recurrence": r["recurrence"] or "", "journal_ref": r["journal_ref"] or ""}


def record_event(c, tid, event, actor, snapshot=None, at=None):
    c.execute("INSERT INTO task_events(task_id,event,at,actor,snapshot) VALUES(?,?,?,?,?)",
              (str(tid), event, at or now_ms(), str(actor or "system")[:40],
               json.dumps(snapshot or {}, separators=(",", ":"))))


def valid_date(value, field="date"):
    if not isinstance(value, str) or not DATE_RE.match(value):
        raise ApiError(400, "%s must be YYYY-MM-DD" % field)
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        raise ApiError(400, "%s must be a real calendar date" % field)
    return value


def kv_get(c, k, default=None):
    r = c.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
    return json.loads(r["v"]) if r else default


def kv_set(c, k, v):
    c.execute("INSERT INTO kv(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, json.dumps(v)))




# ---------- owner account and browser sessions ----------
SESSION_COOKIE = "pq_session"
SESSION_SECONDS = 30 * 24 * 60 * 60
PBKDF2_ITERATIONS = 310000


def owner_account(c):
    return kv_get(c, "owner_account")


def password_record(password):
    import base64, hashlib
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, PBKDF2_ITERATIONS)
    return {"salt": base64.b64encode(salt).decode(), "password_hash": base64.b64encode(digest).decode(),
            "iterations": PBKDF2_ITERATIONS}


def password_matches(password, account):
    import base64, hashlib
    try:
        salt = base64.b64decode(account["salt"])
        expected = base64.b64decode(account["password_hash"])
        actual = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, int(account.get("iterations", PBKDF2_ITERATIONS)))
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def issue_session(handler, username):
    import hashlib
    token = secrets.token_urlsafe(32)
    expiry = int(datetime.now().timestamp()) + SESSION_SECONDS
    digest = hashlib.sha256(token.encode()).hexdigest()
    with db() as c:
        c.execute("INSERT INTO pq_sessions(token_hash,username,expires) VALUES(?,?,?)", (digest, username, expiry))
    secure = "; Secure" if handler.headers.get("X-Forwarded-Proto", "").lower() == "https" or os.getenv("PQ_COOKIE_SECURE", "").lower() == "true" else ""
    handler._cookie_header = "%s=%s; HttpOnly; SameSite=Lax; Path=/; Max-Age=%s%s" % (SESSION_COOKIE, token, SESSION_SECONDS, secure)


def session_user(handler):
    import hashlib
    token = ""
    for part in handler.headers.get("Cookie", "").split(";"):
        name, sep, value = part.strip().partition("=")
        if name == SESSION_COOKIE and sep:
            token = value
            break
    if not token:
        return None
    digest = hashlib.sha256(token.encode()).hexdigest()
    with db() as c:
        row = c.execute("SELECT username,expires FROM pq_sessions WHERE token_hash=?", (digest,)).fetchone()
        if not row:
            return None
        if row["expires"] <= int(datetime.now().timestamp()):
            c.execute("DELETE FROM pq_sessions WHERE token_hash=?", (digest,))
            return None
        return row["username"]


def revoke_session(handler):
    import hashlib
    for part in handler.headers.get("Cookie", "").split(";"):
        name, sep, value = part.strip().partition("=")
        if name == SESSION_COOKIE and sep:
            digest = hashlib.sha256(value.encode()).hexdigest()
            with db() as c:
                c.execute("DELETE FROM pq_sessions WHERE token_hash=?", (digest,))
            break
    secure = "; Secure" if handler.headers.get("X-Forwarded-Proto", "").lower() == "https" or os.getenv("PQ_COOKIE_SECURE", "").lower() == "true" else ""
    handler._cookie_header = "%s=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0%s" % (SESSION_COOKIE, secure)


def login_locked(c, ip):
    row = c.execute("SELECT locked_until FROM pq_login_attempts WHERE ip=?", (ip,)).fetchone()
    return bool(row and row["locked_until"] > int(datetime.now().timestamp()))


def record_login_failure(c, ip):
    now = int(datetime.now().timestamp())
    row = c.execute("SELECT failures,window_start FROM pq_login_attempts WHERE ip=?", (ip,)).fetchone()
    failures, start = (1, now) if not row or now - row["window_start"] > 900 else (row["failures"] + 1, row["window_start"])
    locked = now + 900 if failures >= 5 else 0
    c.execute("INSERT INTO pq_login_attempts(ip,failures,window_start,locked_until) VALUES(?,?,?,?) "
              "ON CONFLICT(ip) DO UPDATE SET failures=excluded.failures,window_start=excluded.window_start,locked_until=excluded.locked_until",
              (ip, failures, start, locked))


def clear_login_failures(c, ip):
    c.execute("DELETE FROM pq_login_attempts WHERE ip=?", (ip,))


# ---------- daily quest templates ----------
def daily_templates(c):
    return kv_get(c, "daily_templates", []) or []


def generate_daily(c, start=None, days=31):
    start_date = datetime.strptime(start or today(), "%Y-%m-%d").date()
    made = 0
    for offset in range(max(1, min(int(days), 62))):
        day = start_date + timedelta(days=offset)
        for template in daily_templates(c):
            if not template.get("active", True) or day.weekday() not in template.get("weekdays", []):
                continue
            tid = "d-%s-%s" % (template["id"], day.isoformat())
            existing = c.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
            if existing:
                if existing["deleted"] and not existing["done"] and template.get("active", True):
                    last = c.execute("SELECT actor FROM task_events WHERE task_id=? ORDER BY id DESC LIMIT 1", (tid,)).fetchone()
                    if last and last["actor"] == "daily-template-pause":
                        stamp = now_ms()
                        c.execute("UPDATE tasks SET title=?,xp=?,notes=?,deleted=0,u=? WHERE id=?",
                                  (template["title"], int(template.get("xp", 10)), template.get("notes", ""), stamp, tid))
                        row = c.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
                        record_event(c, tid, "restored", "daily-template", task_out(row), stamp)
                continue
            stamp = now_ms()
            c.execute("""INSERT INTO tasks(id,title,date,xp,done,notes,src,u,created_at,completed_at,recurrence,journal_ref)
                         VALUES(?,?,?,?,0,?,?,?, ?,NULL,?,?)""",
                      (tid, template["title"], day.isoformat(), int(template.get("xp", 10)),
                       template.get("notes", ""), "daily-template", stamp, stamp,
                       "daily-template:" + template["id"], ""))
            row = c.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
            record_event(c, tid, "created", "daily-template", task_out(row), stamp)
            made += 1
    return made


def clean_template(body):
    if not isinstance(body, dict):
        raise ApiError(400, "Template must be a JSON object")
    title = str(body.get("title", "")).strip()
    if not title or len(title) > 120:
        raise ApiError(400, "Title is required (1-120 characters)")
    xp = body.get("xp", 10)
    if xp not in (10, 20, 30):
        raise ApiError(400, "XP must be 10, 20 or 30")
    weekdays = body.get("weekdays", list(range(7)))
    if not isinstance(weekdays, list) or not weekdays or any(type(x) is not int or x not in range(7) for x in weekdays):
        raise ApiError(400, "Choose at least one weekday (0=Monday through 6=Sunday)")
    return {"title": title, "notes": str(body.get("notes", ""))[:2000], "xp": xp,
            "weekdays": sorted(set(weekdays)), "active": bool(body.get("active", True))}


# ---------- progress maths (matches the web app) ----------
def total_xp(c):
    a = c.execute("SELECT COALESCE(SUM(xp),0) s FROM tasks WHERE done=1 AND deleted=0").fetchone()["s"]
    b = c.execute("SELECT COALESCE(SUM(xp),0) s FROM awards").fetchone()["s"]
    return a + b


def streak(c):
    days = {r["date"] for r in c.execute("SELECT DISTINCT date FROM tasks WHERE done=1 AND deleted=0")}
    k = datetime.now(TZ).date()
    if k.isoformat() not in days:
        k -= timedelta(days=1)
    n = 0
    while k.isoformat() in days:
        n += 1
        k -= timedelta(days=1)
    return n


def summary(c):
    xp = total_xp(c)
    level = xp // 100 + 1
    t = today()
    row = c.execute("SELECT COUNT(*) n, COALESCE(SUM(done),0) d, COALESCE(SUM(CASE WHEN done=1 THEN xp END),0) x FROM tasks WHERE date=? AND deleted=0", (t,)).fetchone()
    last14 = []
    for i in range(13, -1, -1):
        d = (datetime.now(TZ).date() - timedelta(days=i)).isoformat()
        r = c.execute("SELECT COUNT(*) n, COALESCE(SUM(done),0) d FROM tasks WHERE date=? AND deleted=0", (d,)).fetchone()
        last14.append({"date": d, "total": r["n"], "done": r["d"]})
    open_today = [task_out(r) for r in c.execute("SELECT * FROM tasks WHERE date=? AND done=0 AND deleted=0 ORDER BY rowid", (t,))]
    tot = c.execute("SELECT COALESCE(SUM(done),0) d, COALESCE(SUM(1-done),0) o FROM tasks WHERE deleted=0").fetchone()
    av = (kv_get(c, "avatar") or {}).get("state") or {}
    return {"level": level, "rank": RANKS[min(level - 1, 4)], "xp": xp, "xp_into_level": xp % 100, "xp_to_next": 100 - xp % 100,
            "gold": (av.get("player") or {}).get("gold", 0), "streak": streak(c),
            "today": {"date": t, "total": row["n"], "done": row["d"], "xp_earned": row["x"]},
            "last_14_days": last14, "open_today": open_today,
            "totals": {"quests_done": tot["d"], "quests_open": tot["o"]},
            "avatar": {"outfit": av.get("equippedOutfit"), "weapon": av.get("equippedWeapon"), "biome": av.get("equippedBiome")},
            "generated_at": datetime.now(TZ).isoformat(timespec="seconds")}


# ---------- validation ----------
class ApiError(Exception):
    def __init__(self, status, msg):
        self.status, self.msg = status, msg


def clean_task(b, partial=False):
    if not isinstance(b, dict):
        raise ApiError(400, "task must be a JSON object")
    out = {}
    if "title" in b or not partial:
        t = str(b.get("title", "")).strip()
        if not t or len(t) > 120:
            raise ApiError(400, "title is required (1-120 characters)")
        out["title"] = t
    if "date" in b or not partial:
        out["date"] = valid_date(b.get("date") or today())
    if "xp" in b or "difficulty" in b or not partial:
        xp = b["xp"] if b.get("xp") is not None else DIFF.get(str(b.get("difficulty", "easy")).lower())
        if xp not in (10, 20, 30):
            raise ApiError(400, "difficulty must be easy, normal or epic (or xp 10, 20, 30)")
        out["xp"] = xp
    if "notes" in b:
        out["notes"] = str(b["notes"])[:2000]
    if "done" in b:
        if not isinstance(b["done"], bool):
            raise ApiError(400, "done must be a boolean")
        out["done"] = 1 if b["done"] else 0
    if "recurrence" in b:
        recurrence = b["recurrence"]
        if recurrence is None:
            recurrence = ""
        if not isinstance(recurrence, str) or len(recurrence) > 500:
            raise ApiError(400, "recurrence must be a string up to 500 characters")
        out["recurrence"] = recurrence
    if "journal_ref" in b:
        journal_ref = b["journal_ref"]
        if journal_ref is None:
            journal_ref = ""
        if not isinstance(journal_ref, str) or len(journal_ref) > 500:
            raise ApiError(400, "journal_ref must be a string up to 500 characters")
        out["journal_ref"] = journal_ref
    return out


def create(c, b, src):
    f = clean_task(b)
    tid = uuid.uuid4().hex[:12]
    stamp = now_ms()
    done = f.get("done", 0)
    c.execute("""INSERT INTO tasks(id,title,date,xp,done,notes,src,u,created_at,completed_at,recurrence,journal_ref)
                 VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
              (tid, f["title"], f["date"], f["xp"], done, f.get("notes", ""),
               str(b.get("source") or src)[:40], stamp, stamp, stamp if done else None,
               f.get("recurrence", ""), f.get("journal_ref", "")))
    row = c.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
    record_event(c, tid, "created", src, task_out(row), stamp)
    if done:
        record_event(c, tid, "completed", src, task_out(row), stamp)
    return task_out(row)


def query_tasks(c, g):
    sql, args = "SELECT * FROM tasks WHERE deleted=0", []
    for key, clause in (("date", "date=?"), ("from", "date>=?"), ("to", "date<=?")):
        v = g(key)
        if v:
            valid_date(v, key)
            sql += " AND " + clause
            args.append(v)
    if g("status") in ("open", "done"):
        sql += " AND done=?"
        args.append(1 if g("status") == "done" else 0)
    rows = [task_out(r) for r in c.execute(sql + " ORDER BY date, rowid LIMIT 1000", args)]
    return {"count": len(rows), "tasks": rows}


def update_task(c, tid, b, actor="api"):
    old = c.execute("SELECT * FROM tasks WHERE id=? AND deleted=0", (str(tid),)).fetchone()
    if not old:
        raise ApiError(404, "Quest not found")
    f = clean_task(b, partial=True)
    if not f:
        raise ApiError(400, "Nothing to update")
    stamp = now_ms()
    if "done" in f:
        f["completed_at"] = stamp if f["done"] else None
    sets = ", ".join("%s=?" % k for k in f)
    c.execute("UPDATE tasks SET %s, u=? WHERE id=?" % sets, list(f.values()) + [stamp, str(tid)])
    row = c.execute("SELECT * FROM tasks WHERE id=?", (str(tid),)).fetchone()
    if "done" in f and bool(old["done"]) != bool(f["done"]):
        event = "completed" if f["done"] else "reopened"
    else:
        event = "updated"
    record_event(c, tid, event, actor, task_out(row), stamp)
    return task_out(row)


def delete_task(c, tid, actor="api"):
    if not c.execute("SELECT 1 FROM tasks WHERE id=? AND deleted=0", (str(tid),)).fetchone():
        raise ApiError(404, "Quest not found")
    stamp = now_ms()
    row = c.execute("SELECT * FROM tasks WHERE id=?", (str(tid),)).fetchone()
    record_event(c, tid, "archived", actor, task_out(row), stamp)
    c.execute("UPDATE tasks SET deleted=1,u=? WHERE id=?", (stamp, str(tid)))
    return {"ok": True, "deleted": str(tid), "retained": True}


def create_many(c, items, src):
    if not isinstance(items, list) or not items or len(items) > 50:
        raise ApiError(400, "tasks must be a list of 1-50 quests")
    for i in items:
        clean_task(i if isinstance(i, dict) else {})
    made = [create(c, i, src) for i in items]
    return {"count": len(made), "tasks": made}


# ---------- sync (used by the web app) ----------
def do_sync(c, b):
    if b.get("reset"):
        raise ApiError(409, "Full reset is disabled for shared data. Tasks and awards are retained; use an explicit recovery procedure.")
    tasks = b.get("tasks", [])
    deleted = b.get("deleted", [])
    awards_in = b.get("awards", [])
    if not isinstance(tasks, list) or len(tasks) > 2000:
        raise ApiError(400, "tasks must be a list of at most 2000 items")
    if not isinstance(deleted, list) or len(deleted) > 2000:
        raise ApiError(400, "deleted must be a list of at most 2000 ids")
    if not isinstance(awards_in, list) or len(awards_in) > 5000:
        raise ApiError(400, "awards must be a list of at most 5000 items")
    for t in tasks:
        f = clean_task(t)
        tid = str(t.get("id", ""))
        if not tid or len(tid) > 40:
            raise ApiError(400, "synced task id is required (1-40 characters)")
        u = int(t.get("u") or now_ms())
        ex = c.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
        if not ex:
            done = 1 if t.get("done") else 0
            created = int(t.get("created_at") or u)
            completed = int(t.get("completed_at") or u) if done else None
            c.execute("""INSERT INTO tasks(id,title,date,xp,done,notes,src,u,created_at,completed_at,recurrence,journal_ref)
                         VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                      (tid, f["title"], f["date"], f["xp"], done, f.get("notes", ""),
                       str(t.get("source") or "app")[:40], u, created, completed,
                       f.get("recurrence", ""), f.get("journal_ref", "")))
            row = c.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
            record_event(c, tid, "created", "app-sync", task_out(row), u)
            if done:
                record_event(c, tid, "completed", "app-sync", task_out(row), completed)
        elif ex["u"] < u and not ex["deleted"]:
            before_done = bool(ex["done"])
            done = 1 if t.get("done") else 0
            completed = (int(t.get("completed_at") or u) if done else None)
            c.execute("""UPDATE tasks SET title=?,date=?,xp=?,done=?,notes=?,u=?,completed_at=?,
                         recurrence=?,journal_ref=? WHERE id=?""",
                      (f["title"], f["date"], f["xp"], done, f.get("notes", ex["notes"] or ""),
                       u, completed, f.get("recurrence", ex["recurrence"] or ""),
                       f.get("journal_ref", ex["journal_ref"] or ""), tid))
            row = c.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
            event = "completed" if done and not before_done else "reopened" if before_done and not done else "updated"
            record_event(c, tid, event, "app-sync", task_out(row), u)
    for tid in deleted:
        tid = str(tid)[:40]
        row = c.execute("SELECT * FROM tasks WHERE id=? AND deleted=0", (tid,)).fetchone()
        if row:
            stamp = now_ms()
            record_event(c, tid, "archived", "app-sync", task_out(row), stamp)
            c.execute("UPDATE tasks SET deleted=1,u=? WHERE id=?", (stamp, tid))
    for a in awards_in:
        if isinstance(a, dict) and a.get("id"):
            c.execute("INSERT OR IGNORE INTO awards(id,xp) VALUES(?,?)", (str(a["id"])[:60], int(a.get("xp", 0))))
    if b.get("avatar") is not None:
        cur = kv_get(c, "avatar") or {"u": 0}
        if int(b.get("avatar_u", 0)) > cur.get("u", 0):
            kv_set(c, "avatar", {"state": b["avatar"], "u": int(b["avatar_u"])})
    rows = c.execute("SELECT * FROM tasks WHERE deleted=0 ORDER BY date, rowid").fetchall()
    out_tasks = []
    for r in rows:
        item = task_out(r)
        item["u"] = r["u"]
        out_tasks.append(item)
    awards = [{"id": r["id"], "xp": r["xp"]} for r in c.execute("SELECT * FROM awards")]
    return {"tasks": out_tasks, "awards": awards, "avatar": kv_get(c, "avatar"), "time": now_ms()}


def task_history(c, tid):
    if not c.execute("SELECT 1 FROM tasks WHERE id=?", (str(tid),)).fetchone():
        raise ApiError(404, "Quest not found")
    rows = c.execute("SELECT event,at,actor,snapshot FROM task_events WHERE task_id=? ORDER BY id", (str(tid),))
    return {"task_id": str(tid), "events": [{"event": r["event"], "at": r["at"], "actor": r["actor"],
            "task": json.loads(r["snapshot"])} for r in rows]}


# ---------- tool descriptions for your AI harness ----------
D = {"type": "string", "description": "YYYY-MM-DD, defaults to today"}
LEVEL = {"type": "string", "enum": ["easy", "normal", "epic"], "description": "easy=10 XP, normal=20 XP, epic=30 XP"}
TASK_PROPS = {"title": {"type": "string", "description": "Short quest name, max 120 characters"}, "date": D, "difficulty": LEVEL,
              "notes": {"type": "string", "description": "Description or extra detail"},
              "recurrence": {"type": "string", "description": "Optional recurrence rule, e.g. daily, weekly or weekdays"},
              "journal_ref": {"type": "string", "description": "Optional Atlas journal entry reference"}}
TOOLS = [
    {"name": "create_quest", "description": "Add one quest to the user's Petrio Quests task list.",
     "input_schema": {"type": "object", "properties": TASK_PROPS, "required": ["title"]}, "http": {"method": "POST", "path": "/api/tasks"}},
    {"name": "create_quests", "description": "Add several quests at once, for example to plan a whole day.",
     "input_schema": {"type": "object", "properties": {"tasks": {"type": "array", "maxItems": 50, "items": {"type": "object", "properties": TASK_PROPS, "required": ["title"]}}}, "required": ["tasks"]},
     "http": {"method": "POST", "path": "/api/tasks/bulk"}},
    {"name": "list_quests", "description": "List quests. Filter by date or a from/to range and by status.",
     "input_schema": {"type": "object", "properties": {"date": D, "from": D, "to": D, "status": {"type": "string", "enum": ["open", "done"]}}},
     "http": {"method": "GET", "path": "/api/tasks"}},
    {"name": "update_quest", "description": "Change a quest or mark it done. The id goes in the URL path.",
     "input_schema": {"type": "object", "properties": dict(TASK_PROPS, id={"type": "string"}, done={"type": "boolean"}), "required": ["id"]},
     "http": {"method": "PATCH", "path": "/api/tasks/{id}"}},
    {"name": "delete_quest", "description": "Delete a quest. The id goes in the URL path.",
     "input_schema": {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]},
     "http": {"method": "DELETE", "path": "/api/tasks/{id}"}},
    {"name": "get_progress", "description": "Level, XP, gold, streak, today's quests and the last 14 days.",
     "input_schema": {"type": "object", "properties": {}}, "http": {"method": "GET", "path": "/api/summary"}},
]


# ---------- MCP (Model Context Protocol) over HTTP ----------
SUPPORTED = ["2025-06-18", "2025-03-26", "2024-11-05"]
WRITE_TOOLS = {"create_quest", "create_quests", "update_quest", "complete_quest", "delete_quest"}
MCP_TOOLS = [{"name": x["name"], "description": x["description"], "inputSchema": x["input_schema"]} for x in TOOLS]
MCP_TOOLS.append({"name": "complete_quest", "description": "Mark a quest as done (or not done) by id.",
                  "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}, "done": {"type": "boolean", "description": "defaults to true"}}, "required": ["id"]}})
MCP_INSTRUCTIONS = ("Petrio Quests is the user's daily task manager. Quests have a title, a date (YYYY-MM-DD) and a difficulty: "
                    "easy (10 XP), normal (20 XP) or epic (30 XP). Use list_quests before editing so you have the quest id.")


def run_tool(name, a, scopes):
    if not isinstance(a, dict):
        a = {}
    if name in WRITE_TOOLS and "write" not in scopes:
        raise ApiError(403, "This key is read-only, it cannot change quests")
    with db() as c:
        if name == "create_quest":
            return create(c, a, "mcp")
        if name == "create_quests":
            return create_many(c, a.get("tasks"), "mcp")
        if name == "list_quests":
            return query_tasks(c, lambda k: a.get(k))
        if name == "update_quest":
            return update_task(c, a.get("id", ""), {k: v for k, v in a.items() if k != "id"}, "mcp")
        if name == "complete_quest":
            return update_task(c, a.get("id", ""), {"done": a.get("done", True)}, "mcp")
        if name == "delete_quest":
            return delete_task(c, a.get("id", ""), "mcp")
        if name == "get_progress":
            return summary(c)
    raise KeyError(name)


def rpc(msg, scopes):
    """Handle one JSON-RPC message. Returns a response dict, or None for notifications."""
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}}
    if "id" not in msg or msg.get("method") is None:
        return None
    mid, method, params = msg["id"], msg["method"], msg.get("params") or {}
    ok = lambda r: {"jsonrpc": "2.0", "id": mid, "result": r}
    err = lambda code, m: {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": m}}
    if method == "initialize":
        v = params.get("protocolVersion")
        return ok({"protocolVersion": v if v in SUPPORTED else SUPPORTED[0], "capabilities": {"tools": {"listChanged": False}},
                   "serverInfo": {"name": "petrio-quests", "version": "1.0.0"}, "instructions": MCP_INSTRUCTIONS})
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": MCP_TOOLS})
    if method == "tools/call":
        name = params.get("name")
        try:
            result = run_tool(name, params.get("arguments"), scopes)
        except KeyError:
            return err(-32602, "Unknown tool: %s" % name)
        except ApiError as e:
            return ok({"content": [{"type": "text", "text": e.msg}], "isError": True})
        return ok({"content": [{"type": "text", "text": json.dumps(result, indent=2)}], "isError": False})
    return err(-32601, "Method not found")


# ---------- HTTP ----------
class Handler(BaseHTTPRequestHandler):
    server_version = "PetrioQuests/1.0"

    def log_message(self, fmt, *args):
        pass

    def _send(self, status, obj=None, raw=None, ctype="application/json"):
        body = raw if raw is not None else json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        if status == 401:
            self.send_header("WWW-Authenticate", "Bearer")
        self.send_header("Access-Control-Allow-Origin", CORS)
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type, Mcp-Session-Id, MCP-Protocol-Version")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PATCH, DELETE, OPTIONS")
        self.send_header("Cache-Control", "no-store")
        if getattr(self, "_cookie_header", None):
            self.send_header("Set-Cookie", self._cookie_header)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _scopes(self):
        h = self.headers.get("Authorization", "")
        tok = h[7:].strip() if h.lower().startswith("bearer ") else ""
        if tok:
            for k, scopes in KEYS:
                if hmac.compare_digest(tok.encode(), k.encode()):
                    return scopes
        raise ApiError(401, "Missing or invalid API key. Send 'Authorization: Bearer <key>'")

    def _auth(self, scope):
        if scope not in self._scopes():
            raise ApiError(403, "This key cannot do that (needs '%s' access)" % scope)

    def _mcp(self, method):
        if method != "POST":
            self.send_response(405)
            self.send_header("Allow", "POST")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        origins = [o.strip() for o in os.getenv("PQ_MCP_ORIGINS", "").split(",") if o.strip()]
        origin = self.headers.get("Origin")
        if origins and origin and origin not in origins:
            raise ApiError(403, "Origin not allowed")
        scopes = self._scopes()
        n = int(self.headers.get("Content-Length") or 0)
        if n > 1_000_000:
            raise ApiError(413, "Body too large")
        try:
            body = json.loads(self.rfile.read(n) or b"null")
        except ValueError:
            return self._send(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
        out = [r for r in (rpc(m, scopes) for m in (body if isinstance(body, list) else [body])) if r is not None]
        if not out:
            return self._send(202, raw=b"", ctype="text/plain")
        self._send(200, out if isinstance(body, list) else out[0])

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 1_000_000:
            raise ApiError(413, "Body too large")
        if n == 0:
            return {}
        try:
            v = json.loads(self.rfile.read(n))
        except ValueError:
            raise ApiError(400, "Body must be JSON")
        if not isinstance(v, dict):
            raise ApiError(400, "Body must be a JSON object")
        return v

    def _api(self, method, path, q):
        if path == "/api/auth/status" and method == "GET":
            with db() as c:
                account = owner_account(c)
            user = session_user(self)
            return 200, {"setup_required": account is None, "authenticated": bool(user), "username": user or ""}
        if path == "/api/auth/setup" and method == "POST":
            b = self._body()
            username, password = str(b.get("username", "")).strip(), str(b.get("password", ""))
            if not re.match(r"^[A-Za-z0-9_.-]{3,32}$", username):
                raise ApiError(400, "Username must be 3-32 letters, numbers, dots, underscores or hyphens")
            if len(password) < 12 or len(password) > 256:
                raise ApiError(400, "Password must be 12-256 characters")
            with db() as c:
                if owner_account(c) is not None:
                    raise ApiError(409, "Owner account has already been created")
                record = password_record(password)
                record["username"] = username
                kv_set(c, "owner_account", record)
            issue_session(self, username)
            return 201, {"ok": True, "username": username}
        if path == "/api/auth/login" and method == "POST":
            b = self._body()
            username, password, ip = str(b.get("username", "")).strip(), str(b.get("password", "")), self.client_address[0]
            locked, valid = False, False
            with db() as c:
                locked = login_locked(c, ip)
                if not locked:
                    account = owner_account(c)
                    valid = bool(account and hmac.compare_digest(username.encode(), account["username"].encode()) and password_matches(password, account))
                    if valid:
                        clear_login_failures(c, ip)
                    else:
                        record_login_failure(c, ip)
            if locked:
                raise ApiError(429, "Too many attempts. Try again in 15 minutes.")
            if not valid:
                raise ApiError(401, "Username or password is incorrect")
            issue_session(self, username)
            return 200, {"ok": True, "username": username}
        if path == "/api/auth/logout" and method == "POST":
            revoke_session(self)
            return 200, {"ok": True}
        if path == "/api/daily-templates":
            if not session_user(self):
                raise ApiError(401, "Owner login required")
            if method == "GET":
                with db() as c:
                    return 200, {"templates": daily_templates(c)}
            if method == "POST":
                body = clean_template(self._body())
                body["id"] = uuid.uuid4().hex[:12]
                with db() as c:
                    items = daily_templates(c)
                    items.append(body)
                    kv_set(c, "daily_templates", items)
                    generate_daily(c)
                return 201, body
        tm = re.match(r"^/api/daily-templates/([A-Za-z0-9_-]{1,40})$", path)
        if tm and method in ("PATCH", "DELETE"):
            if not session_user(self):
                raise ApiError(401, "Owner login required")
            with db() as c:
                items = daily_templates(c)
                found = next((x for x in items if x["id"] == tm.group(1)), None)
                if not found:
                    raise ApiError(404, "Template not found")
                if method == "DELETE":
                    stamp = now_ms()
                    future = c.execute("SELECT * FROM tasks WHERE recurrence=? AND date>? AND done=0 AND deleted=0",
                                       ("daily-template:" + tm.group(1), today())).fetchall()
                    for task in future:
                        record_event(c, task["id"], "archived", "daily-template-pause", task_out(task), stamp)
                        c.execute("UPDATE tasks SET deleted=1,u=? WHERE id=?", (stamp, task["id"]))
                    kv_set(c, "daily_templates", [x for x in items if x["id"] != tm.group(1)])
                    return 200, {"ok": True, "archived": tm.group(1)}
                update = clean_template(dict(found, **self._body()))
                found.update(update)
                kv_set(c, "daily_templates", items)
                stamp = now_ms()
                future = c.execute("SELECT * FROM tasks WHERE recurrence=? AND date>? AND done=0 AND deleted=0",
                                   ("daily-template:" + found["id"], today())).fetchall()
                for task in future:
                    if not found["active"]:
                        record_event(c, task["id"], "archived", "daily-template-pause", task_out(task), stamp)
                        c.execute("UPDATE tasks SET deleted=1,u=? WHERE id=?", (stamp, task["id"]))
                    else:
                        c.execute("UPDATE tasks SET title=?,xp=?,notes=?,u=? WHERE id=?",
                                  (found["title"], found["xp"], found["notes"], stamp, task["id"]))
                        updated = c.execute("SELECT * FROM tasks WHERE id=?", (task["id"],)).fetchone()
                        record_event(c, task["id"], "updated", "daily-template", task_out(updated), stamp)
                generate_daily(c)
                return 200, found
        if path == "/api/health" and method == "GET":
            return 200, {"ok": True, "app": "petrio-quests", "time": datetime.now(TZ).isoformat(timespec="seconds")}
        if path == "/api/summary" and method == "GET":
            self._auth("read")
            with db() as c:
                generate_daily(c)
                return 200, summary(c)
        if path == "/api/ai/tools" and method == "GET":
            self._auth("read")
            return 200, {"tools": TOOLS}
        if path == "/api/tasks" and method == "GET":
            self._auth("read")
            with db() as c:
                start = (q.get("from") or q.get("date") or [today()])[0]
                generate_daily(c, start, 31)
                return 200, query_tasks(c, lambda k: (q.get(k) or [None])[0])
        if path == "/api/tasks" and method == "POST":
            self._auth("write")
            b = self._body()
            with db() as c:
                return 201, create(c, b, "api")
        if path == "/api/tasks/bulk" and method == "POST":
            self._auth("write")
            b = self._body()
            with db() as c:
                return 201, create_many(c, b.get("tasks"), "api")
        hm = re.match(r"^/api/tasks/([A-Za-z0-9_-]{1,40})/history$", path)
        if hm and method == "GET":
            self._auth("read")
            with db() as c:
                return 200, task_history(c, hm.group(1))
        m = re.match(r"^/api/tasks/([A-Za-z0-9_-]{1,40})$", path)
        if m and method in ("PATCH", "DELETE"):
            self._auth("write")
            with db() as c:
                if method == "DELETE":
                    return 200, delete_task(c, m.group(1))
                return 200, update_task(c, m.group(1), self._body(), "api")
        if path == "/api/sync" and method == "POST":
            try:
                self._auth("sync")
            except ApiError as error:
                if error.status != 401 or not session_user(self):
                    raise
            b = self._body()
            with db() as c:
                generate_daily(c)
                return 200, do_sync(c, b)
        raise ApiError(404, "No such endpoint")

    def _handle(self, method):
        u = urlparse(self.path)
        try:
            if u.path.rstrip("/") == "/mcp":
                return self._mcp(method)
            if u.path.startswith("/api/"):
                st, obj = self._api(method, u.path.rstrip("/") or "/", parse_qs(u.query))
                return self._send(st, obj)
            if method not in ("GET", "HEAD"):
                raise ApiError(405, "Method not allowed")
            rel = unquote(u.path).lstrip("/") or "index.html"
            if rel == "index.html" and not session_user(self):
                rel = "login.html"
            fp = os.path.realpath(os.path.join(STATIC, rel))
            if not fp.startswith(os.path.realpath(STATIC) + os.sep) or not os.path.isfile(fp):
                raise ApiError(404, "Not found")
            ctype = mimetypes.guess_type(fp)[0] or "application/octet-stream"
            with open(fp, "rb") as fh:
                self._send(200, raw=fh.read(), ctype=ctype + ("; charset=utf-8" if ctype.startswith("text/") or ctype.endswith("javascript") else ""))
        except ApiError as e:
            self._send(e.status, {"ok": False, "error": e.msg})
        except Exception as e:  # keep the server alive
            print("error:", repr(e), flush=True)
            self._send(500, {"ok": False, "error": "Server error"})

    def do_GET(self): self._handle("GET")
    def do_HEAD(self): self._handle("HEAD")
    def do_POST(self): self._handle("POST")
    def do_PATCH(self): self._handle("PATCH")
    def do_DELETE(self): self._handle("DELETE")

    def do_OPTIONS(self):
        self._send(204, raw=b"", ctype="text/plain")


if __name__ == "__main__":
    # Snapshot the pre-upgrade database before schema migration, then initialise safely.
    if os.path.exists(DB):
        try:
            print("Pre-migration backup:", backup_database("quests-pre-migration"), flush=True)
        except Exception as exc:
            print("Pre-start backup failed:", repr(exc), flush=True)
    init_db()
    try:
        print("Startup backup:", backup_database(), flush=True)
    except Exception as exc:
        print("Startup backup failed:", repr(exc), flush=True)
    import threading
    threading.Thread(target=backup_loop, daemon=True).start()
    print("Petrio Quests listening on port %d (data in %s)" % (PORT, DATA), flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
