"""Every write to the log goes through here: one lock, one transaction per batch, a journal of what changed (the full
row before, so each change can be undone) and a backup of the log table before the first write of each day and
before every bigger change (auto fix, ADIF import, undo)."""
import datetime as dt
import decimal
import glob
import gzip
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time

import server as S
from lookup import STATE_DIR

import pymysql

LOCK = threading.Lock()
JOURNAL = os.path.join(STATE_DIR, "journal.jsonl")
BACKUPS = os.path.join(STATE_DIR, "backups")
KEEP_BACKUPS = 14
_state = {"backup_day": "", "last_backup": "", "seq": 0}


def _con():
    d = S.CONF["db"]
    return pymysql.connect(host=d["host"], port=d["port"], user=d["user"], password=d["password"],
                           database=d["database"], charset="utf8mb4", autocommit=False,
                           cursorclass=pymysql.cursors.DictCursor, connect_timeout=10, read_timeout=120)


def plain(v):
    if isinstance(v, dt.datetime):
        return v.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(v, decimal.Decimal):
        return str(v)
    return v


def plain_row(r):
    return {k: plain(v) for k, v in r.items()} if r else None


# ---------------------------------------------------------------- backups
def _has_table(gz):
    """The dump holds the log table (an empty log, too)."""
    try:
        with gzip.open(gz, "rt", encoding="utf-8", errors="replace") as f:
            return "CREATE TABLE `log`" in f.read(65536)
    except Exception:
        return False


def find_dumper():
    """mysqldump (or mariadb-dump): the settings' path, the PATH, then the usual Windows folders. None: dump in Python."""
    p = S.CONF.get("mysqldump") or shutil.which("mysqldump") or shutil.which("mariadb-dump")
    if not p and os.name == "nt":
        pf = [os.environ.get(k) for k in ("ProgramFiles", "ProgramFiles(x86)") if os.environ.get(k)]
        hits = []
        for root in pf:
            for pat in ("MariaDB*\\bin\\mysqldump.exe", "MariaDB*\\bin\\mariadb-dump.exe",
                        "MySQL\\MySQL Server*\\bin\\mysqldump.exe"):
                hits += glob.glob(os.path.join(root, pat))
        p = sorted(hits)[-1] if hits else None
    return p if p and os.path.exists(p) else None


def _dump_tool(exe, d, out):
    fd, opt = tempfile.mkstemp(prefix="dump", suffix=".cnf")
    try:
        with os.fdopen(fd, "w") as f:
            pw = d["password"].replace("\\", "\\\\").replace('"', '\\"')
            f.write('[client]\nuser=%s\npassword="%s"\nhost=%s\nport=%d\n' % (d["user"], pw, d["host"], d["port"]))
        with tempfile.TemporaryFile() as err:
            p = subprocess.Popen([exe, "--defaults-extra-file=" + opt, "--single-transaction", "--skip-triggers",
                                  "--no-tablespaces", d["database"], "log"], stdout=subprocess.PIPE, stderr=err,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            shutil.copyfileobj(p.stdout, out, 1 << 20)
            rc = p.wait(timeout=900)
            if rc != 0:
                err.seek(0)
                raise RuntimeError("backup failed: " + (err.read().decode("utf-8", "replace").strip() or "mysqldump %d" % rc))
    finally:
        os.unlink(opt)


def _dump_python(d, out):
    """The log table as SQL (CREATE TABLE and INSERTs, as mysqldump writes), for machines without mysqldump."""
    con = pymysql.connect(host=d["host"], port=d["port"], user=d["user"], password=d["password"], database=d["database"],
                          charset="utf8mb4", cursorclass=pymysql.cursors.SSCursor, read_timeout=900)
    try:
        cur = con.cursor()
        cur.execute("SET SESSION TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        cur.execute("START TRANSACTION WITH CONSISTENT SNAPSHOT")
        cur.execute("SHOW CREATE TABLE log")
        create = cur.fetchall()[0][1]
        w = lambda t: out.write(t.encode("utf-8"))
        w("-- ShackLog backup of the log table (database %s), %s UTC\n" % (d["database"], time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime())))
        w("/*!40101 SET NAMES utf8mb4 */;\n/*!40103 SET TIME_ZONE='+00:00' */;\nDROP TABLE IF EXISTS `log`;\n%s;\n" % create)
        cur.execute("SELECT * FROM log")
        cols = [c[0] for c in cur.description]
        head = "INSERT INTO `log` (%s) VALUES " % ",".join("`%s`" % c for c in cols)
        while True:
            rows = cur.fetchmany(500)
            if not rows:
                break
            w(head + ",".join("(" + ",".join(con.escape(v) for v in r) + ")" for r in rows) + ";\n")
        con.rollback()
        w("-- Dump completed\n")
    finally:
        con.close()


def backup(why):
    """The log table, gzip, into the state folder (mysqldump when there is one); the newest KEEP_BACKUPS are kept."""
    os.makedirs(BACKUPS, exist_ok=True)
    d = S.CONF["db"]
    name = "log-%s-%s.sql.gz" % (time.strftime("%Y%m%d-%H%M%SZ", time.gmtime()), why)
    path = os.path.join(BACKUPS, name)
    t0 = time.time()
    exe = find_dumper()
    try:
        with gzip.open(path + ".part", "wb", compresslevel=6) as out:
            if exe:
                _dump_tool(exe, d, out)
            else:
                _dump_python(d, out)
        if not _has_table(path + ".part"):
            raise RuntimeError("backup failed: no log table in the dump")
        os.replace(path + ".part", path)
    finally:
        if os.path.exists(path + ".part"):
            os.unlink(path + ".part")
    for old in sorted(glob.glob(os.path.join(BACKUPS, "log-*.sql.gz")))[:-KEEP_BACKUPS]:
        os.unlink(old)
    _state["last_backup"] = name
    _state["backup_day"] = time.strftime("%Y%m%d", time.gmtime())
    S.event("info", "backup", "backup %s (%.1f MB, %.0f s, %s)" % (name, os.path.getsize(path) / 1e6, time.time() - t0,
                                                                os.path.basename(exe) if exe else "Python dump"))
    return name


def daily_backup():
    if _state["backup_day"] != time.strftime("%Y%m%d", time.gmtime()):
        existing = sorted(glob.glob(os.path.join(BACKUPS, "log-%s-*.sql.gz" % time.strftime("%Y%m%d", time.gmtime()))))
        if existing:
            _state["backup_day"] = time.strftime("%Y%m%d", time.gmtime())
            _state["last_backup"] = os.path.basename(existing[-1])
        else:
            backup("daily")


def backups():
    return [{"name": os.path.basename(p), "mb": round(os.path.getsize(p) / 1e6, 1)}
            for p in sorted(glob.glob(os.path.join(BACKUPS, "log-*.sql.gz")), reverse=True)]


# ---------------------------------------------------------------- journal
def _journal(entries):
    with open(JOURNAL, "a", encoding="utf-8") as f:
        for e in entries:
            f.write(json.dumps(e, default=str) + "\n")


def journal(n=300, batch=""):
    out = []
    if not os.path.exists(JOURNAL):
        return out
    with open(JOURNAL, encoding="utf-8") as f:
        for line in f:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if not batch or e.get("batch") == batch:
                out.append(e)
    return out[-n:] if not batch else out


def new_batch(by):
    _state["seq"] += 1
    return "%s-%s-%d" % (time.strftime("%Y%m%d%H%M%S", time.gmtime()), by, _state["seq"])


# ---------------------------------------------------------------- the writes
class Batch:
    """with Batch("autofix", "why") as b: b.insert(row) / b.update(qsoid, sets) / b.delete(qsoid). All or nothing."""

    def __init__(self, by, why, backup_first=False):
        self.by, self.why, self.backup_first = by, why, backup_first
        self.id = new_batch(by)
        self.entries = []

    def __enter__(self):
        LOCK.acquire()
        try:
            if self.backup_first:
                backup(self.by)
            else:
                daily_backup()
            self.con = _con()
            self.cur = self.con.cursor()
        except Exception:
            LOCK.release()
            raise
        return self

    def __exit__(self, et, ev, tb):
        try:
            if et is None:
                self.con.commit()
                _journal(self.entries)
                S.IDX.changed(self.entries)
            else:
                self.con.rollback()
                S.event("error", self.by, "%s: rolled back, nothing changed: %s" % (self.why, ev))
        finally:
            try:
                self.con.close()
            finally:
                LOCK.release()
        return False

    def _get(self, qsoid):
        self.cur.execute("SELECT * FROM log WHERE qsoid = %s FOR UPDATE", (qsoid,))
        return self.cur.fetchone()

    def _log(self, op, qsoid, before, after, note):
        self.entries.append({"t": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()), "batch": self.id, "by": self.by,
                             "why": note or self.why, "op": op, "qsoid": str(qsoid),
                             "before": plain_row(before), "after": plain_row(after)})

    def new_id(self, end):
        """Ids are the contact's end time with milliseconds (yyyyMMddHHmmssfff): one not used yet, asked on
        this batch's own connection (so its own inserts count), under the writer lock (so parallel sends cannot
        take the same one)."""
        base = int(end.strftime("%Y%m%d%H%M%S")) * 1000
        self.cur.execute("SELECT qsoid FROM log WHERE qsoid BETWEEN %s AND %s", (base + 1, base + 999))
        used = {int(r["qsoid"]) for r in self.cur.fetchall()}
        for ms in range(1, 1000):
            if base + ms not in used:
                return base + ms
        raise RuntimeError("no free id for " + str(end))

    def insert(self, row, note=""):
        cols = [c for c in row if row[c] is not None]
        self.cur.execute("INSERT INTO log (" + ", ".join("`%s`" % c for c in cols) + ") VALUES (" +
                         ", ".join(["%s"] * len(cols)) + ")", [row[c] for c in cols])
        self._log("insert", row["qsoid"], None, self._get(row["qsoid"]), note)

    def update(self, qsoid, sets, note=""):
        before = self._get(qsoid)
        if before is None:
            raise RuntimeError("contact %s is not in the log" % qsoid)
        sets = {k: v for k, v in sets.items() if plain(before.get(k)) != plain(v)}
        if not sets:
            return
        self.cur.execute("UPDATE log SET " + ", ".join("`%s` = %%s" % c for c in sets) + " WHERE qsoid = %s",
                         list(sets.values()) + [qsoid])
        self._log("update", qsoid, before, self._get(qsoid), note)

    def delete(self, qsoid, note=""):
        before = self._get(qsoid)
        if before is None:
            raise RuntimeError("contact %s is not in the log" % qsoid)
        self.cur.execute("DELETE FROM log WHERE qsoid = %s", (qsoid,))
        self._log("delete", qsoid, before, None, note)


def undo(batch_id):
    """Puts back what one batch changed, newest change first, as a new batch (which can be undone too)."""
    entries = journal(batch=batch_id)
    if not entries:
        raise RuntimeError("no such change")
    n = 0
    with Batch("undo", "undo of " + batch_id, backup_first=True) as b:
        for e in reversed(entries):
            q = int(e["qsoid"])
            if e["op"] == "insert":
                b.delete(q, "undo: remove the contact added")
            elif e["op"] == "delete":
                b.insert({k: v for k, v in e["before"].items()}, "undo: put the deleted contact back")
            elif e["op"] == "update":
                cur = b._get(q)
                if cur is None:
                    raise RuntimeError("contact %s is no longer in the log" % q)
                changed = {k: v for k, v in e["before"].items() if plain(e["after"].get(k)) != plain(v)}
                b.update(q, changed, "undo: old values back")
            n += 1
    return {"undone": n, "batch": b.id}
