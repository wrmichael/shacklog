#!/usr/bin/env python3
"""ShackLog: a web logger on a MariaDB / MySQL database.

Reading (connections opened READ ONLY, so MariaDB itself refuses writes on them): recent contacts and search,
worked-before, one contact's details, stats, the RigDeck check, the audit.
Writing (0.2; writer.py, one lock, a journal of every change with undo, a backup of the log table before the first
write of each day and before every bigger change): contacts from RigDecks over UDP / TCP ADIF (intake.py), the form,
ADIF files, and the auto fix (autofix.py). New contacts are filled in (record.py, lookup.py) and
uploaded to the QRZ.com logbook (qrzlog.py).

Settings: /etc/shacklog/shacklog.ini (see config.example.ini), database login in the file it names (MySQL option
file, [client] user / password / host / port / database).
"""
import calendar
import collections
import configparser
import datetime as dt
import json
import os
import re
import sys
import threading
import time
import traceback
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))  # PyMySQL kept here
import pymysql  # noqa: E402

if __name__ == "__main__":                 # the other modules "import server": the same module, not a second copy
    sys.modules.setdefault("server", sys.modules["__main__"])

VERSION = "0.5.1"
HERE = os.path.dirname(os.path.abspath(__file__))
if os.name == "nt":                     # Windows: settings and state under ProgramData
    _BASE = os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "ShackLog")
    _DEF_CONF, _DEF_STATE, _DEF_DBCNF = (os.path.join(_BASE, "shacklog.ini"), os.path.join(_BASE, "state"),
                                         os.path.join(_BASE, "db.cnf"))
else:
    _DEF_CONF, _DEF_STATE, _DEF_DBCNF = "/etc/shacklog/shacklog.ini", "/var/lib/shacklog", "/etc/shacklog/db.cnf"
CONF_PATH = os.environ.get("SHACKLOG_CONF", _DEF_CONF)
STATE_DIR = os.environ.get("SHACKLOG_STATE", _DEF_STATE)
# what the Settings page saves: read over CONF_PATH (the Linux service cannot write /etc)
PAGE_CONF = os.path.join(STATE_DIR, "settings.ini")


# ---------------------------------------------------------------- settings
def load_conf():
    c = configparser.ConfigParser(interpolation=None)
    c.optionxform = str                   # keep the RigDecks' names as written
    c.read(CONF_PATH)
    pg = configparser.ConfigParser(interpolation=None)
    pg.optionxform = str
    pg.read(PAGE_CONF)
    for sec in pg.sections():
        if sec == "rigdeck" and c.has_section("rigdeck"):   # the page's list replaces the whole list
            c.remove_section("rigdeck")
        if not c.has_section(sec):
            c.add_section(sec)
        for k, v in pg.items(sec):
            c.set(sec, k, v)
    db = configparser.ConfigParser(interpolation=None)
    db.read(c.get("db", "option_file", fallback=_DEF_DBCNF))
    cl = db["client"] if db.has_section("client") else {}
    boards = []
    if c.has_section("rigdeck"):
        for name, addr in c.items("rigdeck"):
            boards.append({"name": name, "addr": addr.strip()})
    return {
        "db": {
            "host": c.get("db", "host", fallback=cl.get("host", "localhost")),
            "port": int(c.get("db", "port", fallback=cl.get("port", "3306"))),
            "user": c.get("db", "user", fallback=cl.get("user", "shacklog")),
            "password": c.get("db", "password", fallback=cl.get("password", "")),
            "database": c.get("db", "database", fallback=cl.get("database", "shacklog")),
        },
        "mysqldump": c.get("db", "mysqldump", fallback=""),
        "bind": c.get("web", "bind", fallback="0.0.0.0"),
        "port": c.getint("web", "port", fallback=7373),
        "boards": boards,
        "match_min": c.getint("check", "minutes", fallback=10),
        "qrz_api_key": c.get("qrz", "api_key", fallback=""),
        "qrz_user": c.get("qrz", "user", fallback=""),
        "qrz_password": c.get("qrz", "password", fallback=""),
        "receive_port": c.getint("receive", "port", fallback=0),
        "station": {k: v for k, v in c.items("station")} if c.has_section("station") else {},
        "publish_repo": c.get("publish", "repo", fallback=""),
        "publish_token": c.get("publish", "token", fallback=""),
        "publish_every": c.getint("publish", "minutes", fallback=15),
        "publish_title": c.get("publish", "title", fallback=""),
    }


CONF = load_conf()
EVENTS_PATH = os.path.join(STATE_DIR, "events.jsonl")
EVENTS = collections.deque(maxlen=3000)
_elock = threading.Lock()


def event(level, source, msg):
    """Logs page: errors, warnings and what happened (received, added, uploaded, backups)."""
    e = {"t": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()), "level": level, "src": source, "msg": msg}
    print("%s %s %s: %s" % (e["t"], level, source, msg), flush=True)
    with _elock:
        EVENTS.append(e)
        try:
            if os.path.exists(EVENTS_PATH) and os.path.getsize(EVENTS_PATH) > 5 << 20:
                os.replace(EVENTS_PATH, EVENTS_PATH + ".1")
            with open(EVENTS_PATH, "a", encoding="utf-8") as f:
                f.write(json.dumps(e) + "\n")
        except OSError:
            pass


def events_load():
    for p in (EVENTS_PATH + ".1", EVENTS_PATH):
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                for line in f:
                    try:
                        EVENTS.append(json.loads(line))
                    except ValueError:
                        pass


# ---------------------------------------------------------------- database (read only)
_local = threading.local()


def db():
    """A connection per thread, READ ONLY: MariaDB refuses writes on it (error 1792)."""
    con = getattr(_local, "con", None)
    if con is not None:
        try:
            con.ping(reconnect=False)
            return con
        except Exception:
            try:
                con.close()
            except Exception:
                pass
    d = CONF["db"]
    con = pymysql.connect(host=d["host"], port=d["port"], user=d["user"], password=d["password"],
                          database=d["database"], charset="utf8mb4", autocommit=True,
                          cursorclass=pymysql.cursors.DictCursor, connect_timeout=10, read_timeout=60)
    with con.cursor() as cur:
        cur.execute("SET SESSION TRANSACTION READ ONLY")
    _local.con = con
    return con


def query(sql, args=None):
    with db().cursor() as cur:
        cur.execute(sql, args)
        return cur.fetchall()


def epoch(t):
    return calendar.timegm(t.timetuple()) if t else 0


def iso(t):
    return t.strftime("%Y-%m-%d %H:%M:%S") if t else ""


def norm_mode(m):
    m = (m or "").upper()
    return {"MFSK": "FT4", "USB": "SSB", "LSB": "SSB", "JT65A": "JT65", "PSK": "PSK31"}.get(m, m)


# ---------------------------------------------------------------- in-memory index (the table has no callsign index)
class Index:
    """call, band, mode, time and id of every contact; new rows every 30 s, all again every 10 min."""

    def __init__(self):
        self.lock = threading.Lock()
        self.rows = []          # (qsoid, CALL, band, MODE, epoch)
        self.by_call = {}       # CALL -> [row index]
        self.max_id = 0
        self.loaded = 0.0
        self.error = ""

    def _build(self, rows):
        by = {}
        for i, r in enumerate(rows):
            by.setdefault(r[1], []).append(i)
        return by

    def full(self):
        t0 = time.time()
        rows = []
        with db().cursor(pymysql.cursors.SSCursor) as cur:
            cur.execute("SELECT qsoid, callsign, band, mode, qsodate FROM log")
            for qid, call, band, mode, when in cur:
                rows.append((int(qid), (call or "").upper(), (band or "").lower(), (mode or "").upper(), epoch(when)))
        rows.sort(key=lambda r: r[4])
        by = self._build(rows)
        with self.lock:
            self.rows, self.by_call = rows, by
            self.max_id = max((r[0] for r in rows), default=0)
            self.loaded = time.time()
            self.error = ""
        print("index: %d contacts in %.1f s" % (len(rows), time.time() - t0), flush=True)

    def new(self):
        got = query("SELECT qsoid, callsign, band, mode, qsodate FROM log WHERE qsoid > %s ORDER BY qsoid",
                    (self.max_id,))
        if not got:
            return
        with self.lock:
            have = {x[0] for x in self.rows}                # ShackLog's own writes are in already (changed())
            for g in got:
                r = (int(g["qsoid"]), (g["callsign"] or "").upper(), (g["band"] or "").lower(),
                     (g["mode"] or "").upper(), epoch(g["qsodate"]))
                if r[0] in have:
                    self.max_id = max(self.max_id, r[0])
                    continue
                self.by_call.setdefault(r[1], []).append(len(self.rows))
                self.rows.append(r)
                self.max_id = max(self.max_id, r[0])

    def loop(self):
        last_full = self.loaded          # main() has just loaded everything
        while True:
            try:
                if time.time() - last_full > 600:
                    self.full()
                    last_full = time.time()
                else:
                    self.new()
            except Exception as e:
                self.error = str(e)
                print("index:", e, flush=True)
            time.sleep(30)

    def changed(self, entries):
        """The writer's journal entries of one batch: the index follows at once."""
        final = {}
        for e in entries:                                # the last state of each contact touched
            final[int(e["qsoid"])] = e.get("after")
        add = []
        for qid, a in final.items():
            if a:
                t = dt.datetime.strptime(a["qsodate"], "%Y-%m-%d %H:%M:%S")
                add.append((qid, (a["callsign"] or "").upper(), (a["band"] or "").lower(), (a["mode"] or "").upper(), epoch(t)))
        with self.lock:
            rows = [r for r in self.rows if r[0] not in final] + add
            rows.sort(key=lambda r: r[4])
            self.rows, self.by_call = rows, self._build(rows)   # max_id stays: other programs' new rows are read by id

    def for_call(self, call):
        with self.lock:
            return [self.rows[i] for i in self.by_call.get(call.upper(), [])]


IDX = Index()


# ---------------------------------------------------------------- ADIF (RigDeck logs)
_adif_tag = re.compile(r"<([A-Za-z0-9_]+)(?::(\d+)(?::[A-Za-z])?)?>")


def adif_records(text):
    """[(fields dict, raw text)] of each record; the header is skipped."""
    out, rec, start, pos = [], {}, None, 0
    eoh = re.search(r"<eoh>", text, re.I)
    if eoh:
        pos = eoh.end()
    elif not text.lstrip().startswith("<"):
        pos = len(text)          # a header with no <EOH>: nothing to read
    while True:
        m = _adif_tag.search(text, pos)
        if not m:
            break
        name = m.group(1).upper()
        if start is None:
            start = m.start()
        if name == "EOR":
            out.append((rec, text[start:m.end()]))
            rec, start = {}, None
            pos = m.end()
            continue
        n = int(m.group(2) or 0)
        rec[name] = text[m.end():m.end() + n]
        pos = m.end() + n
    return out


def adif_time(r):
    d, t = r.get("QSO_DATE", ""), (r.get("TIME_ON", "") + "00")[:6]
    try:
        return calendar.timegm(dt.datetime.strptime(d + t, "%Y%m%d%H%M%S").timetuple())
    except ValueError:
        return 0


def fetch_adif(addr, path, timeout):
    with urllib.request.urlopen("http://%s%s" % (addr, path), timeout=timeout) as f:
        return f.read().decode("latin-1")     # one char per byte: ADIF lengths count bytes


def check_board(b):
    """The board's current log and its archive (every contact it has logged, cleared logs too) against the index:
    a contact is found when call and band match within the window. One in both files counts once."""
    res = {"name": b["name"], "addr": b["addr"], "ok": False, "err": "", "total": 0, "found": 0, "missing": [],
           "inLog": 0, "inArchive": 0, "archiveErr": ""}
    try:
        cur = fetch_adif(b["addr"], "/log.adi", 25)
    except Exception as e:
        res["err"] = "not answering (%s)" % e
        return res
    try:
        arch = fetch_adif(b["addr"], "/archive.adi", 120)
    except Exception as e:
        arch, res["archiveErr"] = "", "archive not read (%s)" % e
    win = CONF["match_min"] * 60
    u8 = lambda v: v.encode("latin-1").decode("utf-8", "replace")
    seen = {}
    for where, text in (("log", cur), ("archive", arch)):
        for rec, raw in adif_records(text):
            rec, raw = {k: u8(v) for k, v in rec.items()}, u8(raw)
            call = rec.get("CALL", "").upper()
            if not call:
                continue
            res["inLog" if where == "log" else "inArchive"] += 1
            key = (call, rec.get("QSO_DATE", ""), rec.get("TIME_ON", "")[:4], rec.get("BAND", "").lower())
            if key in seen:
                if where == "log":
                    continue
                seen[key]["where"] = "both"
                continue
            band, t = rec.get("BAND", "").lower(), adif_time(rec)
            hit = any(r[2] == band and abs(r[4] - t) <= win for r in IDX.for_call(call))
            res["total"] += 1
            if hit:
                res["found"] += 1
                seen[key] = {"where": where}
            else:
                m = {"call": call, "time": time.strftime("%Y-%m-%d %H:%M", time.gmtime(t)) if t else "",
                     "band": band, "mode": rec.get("SUBMODE") or rec.get("MODE", ""), "freq": rec.get("FREQ", ""),
                     "grid": rec.get("GRIDSQUARE", ""), "where": where, "raw": raw}
                res["missing"].append(m)
                seen[key] = m
    res["missing"].sort(key=lambda m: m["time"], reverse=True)
    res["ok"] = True
    return res


# ---------------------------------------------------------------- answers
LIST_COLS = ("qsoid, callsign, qsodate, band, mode, freq, rstsent, rstrcvd, name, qth, state, country, "
             "gridsquare, comment, qsoconfirmations")


def qsl_short(js):
    """{service: 'S/R'} from qsoconfirmations."""
    out = {}
    try:
        for c in json.loads(js or "[]"):
            out[c.get("CT", "?")] = {"s": c.get("S", ""), "r": c.get("R", "")}
    except ValueError:
        pass
    return out


def row_out(r):
    o = {k: (iso(v) if isinstance(v, dt.datetime) else (float(v) if hasattr(v, "as_tuple") else v))
         for k, v in r.items() if k != "qsoconfirmations"}
    o["qsoid"] = str(r["qsoid"])
    if "qsoconfirmations" in r:
        o["qsl"] = qsl_short(r["qsoconfirmations"])
    return o


def api_recent(q):
    n = min(int(q.get("n", "100")), 1000)
    return {"rows": [row_out(r) for r in query("SELECT " + LIST_COLS + " FROM log ORDER BY qsodate DESC LIMIT %s",
                                               (n,))]}


def api_search(q):
    call = q.get("call", "").strip().upper()
    band = q.get("band", "").strip().lower()
    mode = q.get("mode", "").strip().upper()
    since, until = q.get("from", ""), q.get("to", "")
    t0 = epoch(dt.datetime.strptime(since, "%Y-%m-%d")) if since else 0
    t1 = epoch(dt.datetime.strptime(until, "%Y-%m-%d")) + 86400 if until else 1 << 40
    pat = None
    if call:                              # AC9 = calls starting AC9; * anywhere = any letters (*/P, K*HP)
        pat = re.compile("^" + ".*".join(re.escape(p) for p in call.split("*")))
    with IDX.lock:
        cand = IDX.rows
        hits = [r for r in cand
                if (not pat or pat.match(r[1])) and (not band or r[2] == band)
                and (not mode or norm_mode(r[3]) == norm_mode(mode)) and t0 <= r[4] < t1]
    total = len(hits)
    hits = sorted(hits, key=lambda r: -r[4])[:500]
    rows = []
    if hits:
        ids = [h[0] for h in hits]
        got = query("SELECT " + LIST_COLS + " FROM log WHERE qsoid IN (" + ",".join(["%s"] * len(ids)) + ")", ids)
        got.sort(key=lambda r: r["qsodate"], reverse=True)
        rows = [row_out(r) for r in got]
    return {"total": total, "shown": len(rows), "rows": rows}


def api_worked(q):
    call = q.get("call", "").strip().upper()
    rows = IDX.for_call(call)
    grid, bands, modes = {}, set(), set()
    for r in rows:
        m = norm_mode(r[3])
        bands.add(r[2])
        modes.add(m)
        g = grid.setdefault(r[2] + "|" + m, {"n": 0, "last": 0})
        g["n"] += 1
        g["last"] = max(g["last"], r[4])
    border = ["160m", "80m", "60m", "40m", "30m", "20m", "17m", "15m", "12m", "10m", "6m", "4m", "2m", "1.25m",
              "70cm", "33cm", "23cm"]
    out = {"call": call, "count": len(rows),
           "first": time.strftime("%Y-%m-%d", time.gmtime(min(r[4] for r in rows))) if rows else "",
           "last": time.strftime("%Y-%m-%d", time.gmtime(max(r[4] for r in rows))) if rows else "",
           "bands": sorted(bands, key=lambda b: border.index(b) if b in border else 99),
           "modes": sorted(modes),
           "grid": {k: {"n": v["n"], "last": time.strftime("%Y-%m-%d", time.gmtime(v["last"]))}
                    for k, v in grid.items()}}
    if rows:
        last = max(rows, key=lambda r: r[4])
        d = query("SELECT name, qth, state, country, gridsquare FROM log WHERE qsoid = %s", (last[0],))
        if d:
            out["who"] = d[0]
    return out


def api_qso(q):
    got = query("SELECT * FROM log WHERE qsoid = %s", (int(q.get("id", "0")),))
    if not got:
        return {"err": "not found"}
    r = got[0]
    o = {}
    for k, v in r.items():
        if v is None or v == "":
            continue
        if isinstance(v, dt.datetime):
            v = iso(v)
        elif hasattr(v, "as_tuple"):
            v = float(v)
        elif k in ("qsoconfirmations", "contactreferences", "myreferences"):
            try:
                v = json.loads(v)
            except ValueError:
                pass
        o[k] = v
    o["qsoid"] = str(r["qsoid"])
    return {"qso": o}


def api_stats(q):
    with IDX.lock:
        rows = list(IDX.rows)
    years, bands, modes = {}, {}, {}
    for r in rows:
        y = time.gmtime(r[4]).tm_year
        years[y] = years.get(y, 0) + 1
        bands[r[2]] = bands.get(r[2], 0) + 1
        m = norm_mode(r[3])
        modes[m] = modes.get(m, 0) + 1
    return {"total": len(rows), "calls": len(IDX.by_call),
            "first": time.strftime("%Y-%m-%d", time.gmtime(rows[0][4])) if rows else "",
            "last": time.strftime("%Y-%m-%d %H:%M", time.gmtime(rows[-1][4])) if rows else "",
            "years": sorted(years.items()), "bands": sorted(bands.items(), key=lambda kv: -kv[1]),
            "modes": sorted(modes.items(), key=lambda kv: -kv[1])}


def api_check(q):
    boards = CONF["boards"]
    want = q.get("board", "")
    if want:
        boards = [b for b in boards if b["name"] == want]
    out = [None] * len(boards)

    def one(i, b):
        out[i] = check_board(b)

    th = [threading.Thread(target=one, args=(i, b)) for i, b in enumerate(boards)]
    for t in th:
        t.start()
    for t in th:
        t.join()
    return {"window_min": CONF["match_min"], "boards": out}


# ---------------------------------------------------------------- audit: common log problems (read only)
BAND_KHZ = {"2190m": (135.7, 137.8), "630m": (472, 479), "160m": (1800, 2000), "80m": (3500, 4000),
            "60m": (5250, 5450), "40m": (7000, 7300), "30m": (10100, 10150), "20m": (14000, 14350),
            "17m": (18068, 18168), "15m": (21000, 21450), "12m": (24890, 24990), "10m": (28000, 29700),
            "8m": (40000, 45000), "6m": (50000, 54000), "5m": (54000, 69900), "4m": (70000, 71000),
            "2m": (144000, 148000), "1.25m": (222000, 225000), "70cm": (420000, 450000), "33cm": (902000, 928000),
            "23cm": (1240000, 1300000), "13cm": (2300000, 2450000), "9cm": (3300000, 3500000),
            "6cm": (5650000, 5925000), "3cm": (10000000, 10500000), "1.25cm": (24000000, 24250000),
            "6mm": (47000000, 47200000), "4mm": (75500000, 81000000), "2.5mm": (119980000, 123000000),
            "2mm": (134000000, 149000000), "1mm": (241000000, 250000000)}
MOBILE_RE = re.compile(r"/(MM|AM)(/|$)")     # maritime / aeronautical mobile: no DXCC entity
CALL_RE = re.compile(r"^(?:[A-Z0-9]{1,4}/)?(?=[A-Z0-9]*[0-9])(?=[A-Z0-9]*[A-Z])[A-Z0-9]{3,14}(?:/[A-Z0-9]{1,6}){0,2}$")
GRID_RE = re.compile(r"^[A-R]{2}(?:[0-9]{2}(?:[A-X]{2}(?:[0-9]{2})?)?)?$", re.I)
DIGI = {"FT8", "FT4", "JT65", "JT9", "MFSK", "Q65", "MSK144", "FST4", "JT65A"}
AUDIT = {"at": 0, "out": None, "busy": False}
AUDIT_LOCK = threading.Lock()


def band_of(khz):
    for b, (lo, hi) in BAND_KHZ.items():
        if lo <= khz <= hi:
            return b
    return ""


def run_audit(window_min):
    t0 = time.time()
    now = time.time()
    cats = {}

    def add(key, r, why):
        cats.setdefault(key, []).append({"qsoid": str(r["qsoid"]), "callsign": r["callsign"], "qsodate": iso(r["qsodate"]),
                                         "band": r["band"], "mode": r["mode"],
                                         "freq": float(r["freq"] or 0), "why": why})

    rows = []
    with db().cursor(pymysql.cursors.SSDictCursor) as cur:
        cur.execute("SELECT qsoid, callsign, band, mode, qsodate, qsoenddate, freq, gridsquare, rstsent, rstrcvd, dxcc,"
                    " stationcallsign, ownercallsign FROM log")
        for r in cur:
            rows.append(r)
    owners = {}
    for r in rows:
        call = (r["callsign"] or "")
        cu = call.strip().upper()
        band = (r["band"] or "").strip()
        mode = (r["mode"] or "").upper()
        khz = float(r["freq"] or 0)
        when = epoch(r["qsodate"])
        # the call
        if call != call.strip() or " " in call:
            add("call", r, "spaces in the call")
        elif call != cu:
            add("call", r, "lower case letters")
        elif not CALL_RE.match(cu):
            if re.search(r"SWL|^[A-Z0-9]{1,4}-[A-Z0-9-]*[0-9]|^[A-Z][0-9]?/[0-9]{3,}", cu):
                add("swl", r, "a listener's (SWL) number")
            else:
                add("call", r, "does not look like a callsign")
        st = (r["stationcallsign"] or "").upper()
        if st and cu == st:
            add("self", r, "the station's own call")
        owners[st or "(none)"] = owners.get(st or "(none)", 0) + 1
        # band and frequency
        if band not in BAND_KHZ:
            add("band", r, "band '%s' is not an ADIF band" % band)
        if khz <= 0:
            add("freq0", r, "no frequency")
        elif band in BAND_KHZ:
            lo, hi = BAND_KHZ[band]
            if not lo <= khz <= hi:
                fb = band_of(khz)
                add("freqband", r, "%.3f kHz is %s, logged as %s" % (khz, fb or "outside every band", band))
        # time
        if when > now + 86400:
            add("time", r, "in the future")
        elif r["qsodate"] and r["qsodate"].year < 1950:
            add("time", r, "before 1950")
        end = r["qsoenddate"]
        if end and r["qsodate"] and end.year > 1900:
            d = epoch(end) - when
            if d < -60:
                add("time", r, "ends %d min before it starts" % (-d // 60))
            elif d > 6 * 3600:
                add("time", r, "lasts %d h" % (d // 3600))
        # grid, reports, country
        g = (r["gridsquare"] or "").strip()
        if g and not GRID_RE.match(g):
            add("grid", r, "grid '%s' is not a Maidenhead locator" % g)
        if not r["dxcc"]:
            if MOBILE_RE.search(cu):
                add("mm", r, "maritime / aeronautical mobile")
            else:
                add("dxcc", r, "no DXCC entity")
        if mode in DIGI:
            for k in ("rstsent", "rstrcvd"):
                v = (r[k] or "").strip()
                if v and not re.match(r"^[+-]?\d{1,2}$", v):
                    add("rst", r, "%s '%s' is not a dB report for %s" % ("sent" if k == "rstsent" else "received", v, mode))
                    break
        if not (r["rstsent"] or "").strip() and not (r["rstrcvd"] or "").strip():
            add("norst", r, "no reports")
    # duplicates: same call, band and mode within the window
    win = window_min * 60
    keyed = sorted(rows, key=lambda r: ((r["callsign"] or "").upper(), (r["band"] or "").lower(),
                                        norm_mode(r["mode"]), epoch(r["qsodate"])))
    for a_, b_ in zip(keyed, keyed[1:]):
        if ((a_["callsign"] or "").upper(), (a_["band"] or "").lower(), norm_mode(a_["mode"])) == \
           ((b_["callsign"] or "").upper(), (b_["band"] or "").lower(), norm_mode(b_["mode"])):
            d = epoch(b_["qsodate"]) - epoch(a_["qsodate"])
            if d <= win:
                key = "dupe" if d <= 120 else "again"
                gap = "%d s" % d if d < 120 else "%d min" % (d // 60)
                fa, fb = float(a_["freq"] or 0), float(b_["freq"] or 0)
                note = lambda me, other: (" (this one has no frequency)" if not me and other else "")
                add(key, a_, "first of two, %s apart%s" % (gap, note(fa, fb)))
                add(key, b_, "second of two, %s apart%s" % (gap, note(fb, fa)))
    info = {
        "dupe": ("Logged twice", "Same call, band and mode at most 2 minutes apart: one contact in the log twice, often "
                 "once in full and once from an imported file (no frequency)."),
        "again": ("Worked again soon", "Same call, band and mode 2 to %d minutes apart: a second contact, or one logged "
                  "twice with different times." % window_min),
        "call": ("Bad calls", "Calls with spaces, lower case letters, no digit or no letter, or an odd shape."),
        "swl": ("Listener reports", "SWL numbers (R6H-212, F-10828, DL-SWL/...): reports from listeners, not contacts."),
        "self": ("Own call worked", "The call worked is the station's own call."),
        "band": ("Unknown bands", "The band is not one of ADIF's band names (160m, 70cm ...)."),
        "freqband": ("Frequency not in the band", "The frequency is outside the logged band."),
        "freq0": ("No frequency", "Only the band is known."),
        "time": ("Odd times", "In the future, before 1950, ending before it starts, or longer than 6 hours."),
        "grid": ("Bad grid squares", "Not a Maidenhead locator (AA00, AA00aa, AA00aa00)."),
        "rst": ("Bad digital reports", "FT8 / FT4 / JT reports that are not a number of dB (-24, +05)."),
        "dxcc": ("No country", "No DXCC entity, so the contact counts for no award."),
        "mm": ("Maritime mobile", "/MM and /AM stations are in no DXCC entity (ADIF: DXCC 0), so these are right as "
               "they are; listed here only so they can be seen."),
        "norst": ("No reports", "Neither report sent nor received."),
    }
    order = ["dupe", "again", "call", "swl", "self", "band", "freqband", "freq0", "time", "grid", "rst", "dxcc", "mm", "norst"]
    out = []
    for k in order:
        lst = cats.get(k, [])
        lst.sort(key=lambda x: x["qsodate"], reverse=True)
        out.append({"key": k, "title": info[k][0], "explain": info[k][1], "count": len(lst), "rows": lst[:1000]})
    return {"window_min": window_min, "contacts": len(rows), "seconds": round(time.time() - t0, 1),
            "at": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()), "stations": sorted(owners.items(), key=lambda kv: -kv[1]),
            "checks": out}


def api_audit(q):
    win = max(1, min(int(q.get("window", "10")), 1440))
    with AUDIT_LOCK:
        c = AUDIT
        if c["out"] is None or q.get("fresh") or time.time() - c["at"] > 600 or c["out"]["window_min"] != win:
            c["out"] = run_audit(win)
            c["at"] = time.time()
        return c["out"]


def api_status(q):
    import qrzlog, lookup, writer
    errs = sum(1 for e in list(EVENTS)[-500:] if e["level"] == "error")
    return {"version": VERSION, "contacts": len(IDX.rows), "loaded": iso(dt.datetime.utcfromtimestamp(IDX.loaded))
            if IDX.loaded else "", "error": IDX.error, "readonly": False,
            "boards": [b["name"] for b in CONF["boards"]], "receive_port": CONF["receive_port"],
            "qrz_upload": bool(CONF["qrz_api_key"]), "qrz_lookup": bool(CONF["qrz_user"]),
            "qrz_lookup_err": lookup.QRZX.err, "qrz_stats": qrzlog.STATS, "recent_errors": errs,
            "last_backup": writer._state["last_backup"]}


# ---------------------------------------------------------------- background jobs (slow writes, the auto fix plan)
JOBS = {}


def job(name, fn, *a):
    jid = "%s-%d" % (name, int(time.time() * 1000))
    JOBS[jid] = {"id": jid, "name": name, "state": "running", "result": None, "err": "", "t": time.time()}

    def run():
        try:
            JOBS[jid]["result"] = fn(*a)
            JOBS[jid]["state"] = "done"
        except Exception as e:
            JOBS[jid]["state"], JOBS[jid]["err"] = "failed", str(e)
            event("error", name, "%s failed: %s\n%s" % (name, e, traceback.format_exc(limit=6)))
    threading.Thread(target=run, daemon=True).start()
    for k in [k for k, v in JOBS.items() if time.time() - v["t"] > 6 * 3600]:
        JOBS.pop(k, None)
    return {"job": jid}


def api_job(q):
    j = JOBS.get(q.get("id", ""))
    if not j:
        return {"err": "no such job"}
    return j


# ---------------------------------------------------------------- writing: form, ADIF import, auto fix, undo
FORM_ADIF = {"call": "CALL", "band": "BAND", "mode": "MODE", "submode": "SUBMODE", "rst_sent": "RST_SENT",
             "rst_rcvd": "RST_RCVD", "grid": "GRIDSQUARE", "name": "NAME", "qth": "QTH", "state": "STATE",
             "comment": "COMMENT", "notes": "NOTES", "power": "TX_PWR", "station": "STATION_CALLSIGN",
             "my_grid": "MY_GRIDSQUARE", "sig": "SIG", "sig_info": "SIG_INFO", "my_sig": "MY_SIG",
             "my_sig_info": "MY_SIG_INFO", "contest": "CONTEST_ID"}


def post_add(body):
    import intake
    f = json.loads(body or "{}")
    rec = {a: str(f[k]).strip() for k, a in FORM_ADIF.items() if str(f.get(k, "")).strip()}
    rec["CALL"] = rec.get("CALL", "").upper()
    d = (f.get("date") or "").replace("-", "")
    t = (f.get("time") or "").replace(":", "")
    rec["QSO_DATE"], rec["TIME_ON"] = d, t
    if f.get("time_off"):
        rec["QSO_DATE_OFF"], rec["TIME_OFF"] = d, f["time_off"].replace(":", "")
    if f.get("freq"):
        rec["FREQ"] = "%.6f" % (float(f["freq"]) / 1000)        # the form takes kHz
    if f.get("dry"):
        import record
        row, notes = record.build(rec, "form")
        return {"row": {k: (iso(v) if isinstance(v, dt.datetime) else (float(v) if hasattr(v, "as_tuple") else v))
                        for k, v in row.items()}, "notes": notes, "dupe": str(intake.find_dupe(row) or "")}
    res, qid, notes = intake.log_one(rec, "form", upload=bool(f.get("qrz", True)), why="added on the page")
    event("info" if res == "added" else "warn", "form", "%s: %s %s" % (rec["CALL"], res, "; ".join(notes)))
    return {"result": res, "qsoid": qid, "notes": notes}


def import_check(text):
    """Each record of the file: new, already in the log, a repeat within the file, or not loggable."""
    import intake, record
    out, keys = [], set()
    for rec, raw in adif_records(text):
        rec = {k: v.encode("latin-1", "replace").decode("utf-8", "replace") for k, v in rec.items()}
        e = {"call": rec.get("CALL", ""), "date": rec.get("QSO_DATE", ""), "time": rec.get("TIME_ON", ""),
             "band": rec.get("BAND", ""), "mode": record.adif_mode(rec), "freq": rec.get("FREQ", "")}
        try:
            mode, start = record.adif_mode(rec), record.adif_dt(rec.get("QSO_DATE"), rec.get("TIME_ON"))
            band = (rec.get("BAND") or "").lower() or band_of((record.num(rec.get("FREQ")) or 0) * 1000)
            if not (rec.get("CALL") and start and band and mode):
                raise ValueError("needs CALL, QSO_DATE, TIME_ON, BAND or FREQ, MODE")
            probe = {"callsign": rec["CALL"].upper(), "band": band, "mode": mode, "qsodate": start}
            d = intake.find_dupe(probe)
            k = (probe["callsign"], band, norm_mode(mode), epoch(start) // 120)
            if d:
                e["status"], e["qsoid"] = "in the log", str(d)
            elif k in keys:
                e["status"] = "twice in the file"
            else:
                e["status"] = "new"
                keys.add(k)
        except ValueError as x:
            e["status"] = "error: %s" % x
        e["_rec"] = rec
        out.append(e)
    return out


def import_apply(text, upload):
    import intake, writer
    recs = import_check(text)
    new = [e for e in recs if e["status"] == "new"]
    added, errors = 0, []
    if new:
        writer.backup("import")
        with writer.Batch("import", "ADIF import (%d contacts)" % len(new)) as b:
            for e in new:
                try:
                    res, qid, notes = intake.log_one(e["_rec"], "import", upload=upload, batch=b,
                                                     why="ADIF import")
                    if res == "added":
                        added += 1
                    else:
                        errors.append("%s %s: %s" % (e["call"], e["date"], res))
                except Exception as x:
                    raise RuntimeError("%s %s: %s" % (e["call"], e["date"], x))
            bid = b.id
    else:
        bid = ""
    event("info", "import", "ADIF import: %d added, %d already in the log, batch %s" % (
        added, sum(1 for e in recs if e["status"] == "in the log"), bid))
    return {"added": added, "errors": errors, "batch": bid,
            "counts": dict(collections.Counter(e["status"].split(":")[0] for e in recs))}


def post_import(body, q):
    text = body.decode("latin-1") if isinstance(body, bytes) else body
    if q.get("apply"):
        return job("import", import_apply, text, q.get("qrz", "1") == "1")
    recs = import_check(text)
    return {"records": [{k: v for k, v in e.items() if k != "_rec"} for e in recs[:5000]],
            "counts": dict(collections.Counter(e["status"].split(":")[0] for e in recs))}


def api_autofix(q):
    import autofix
    if q.get("fresh"):
        return job("autofix-plan", autofix.build_plan)
    return autofix.plan_out()


def post_autofix(body):
    import autofix
    f = json.loads(body or "{}")
    return job("autofix", autofix.apply, f.get("picks", []), f.get("plan", ""))


# ---------------------------------------------------------------- the Settings page
# field: (section, key, kind, applies now). Secrets are never sent back to the page, only whether they are set.
SETTINGS = {"qrz_api_key": ("qrz", "api_key", "secret", True), "qrz_user": ("qrz", "user", "str", True),
            "qrz_password": ("qrz", "password", "secret", True), "match_min": ("check", "minutes", "int", True),
            "receive_port": ("receive", "port", "int", False), "port": ("web", "port", "int", False),
            "db_host": ("db", "host", "str", False), "db_port": ("db", "port", "int", False),
            "db_user": ("db", "user", "str", False), "db_password": ("db", "password", "secret", False),
            "db_database": ("db", "database", "name", False),
            "publish_repo": ("publish", "repo", "repo", True), "publish_token": ("publish", "token", "secret", True),
            "publish_every": ("publish", "minutes", "int", True), "publish_title": ("publish", "title", "str", True)}
# our own station, for a log with no contacts from another program to copy it from (those come first)
STATION = ("stationcallsign", "mygridsquare", "myname", "mystreet", "mycity", "mystate", "mycnty", "mypostalcode",
           "mycountry", "mydxcc", "mycqzone", "myituZone", "mylat", "mylon", "myrig", "txpwr")


def conf_get(name):
    if name.startswith("db_"):
        return CONF["db"][name[3:]]
    return CONF[name]


def conf_set(name, v):
    if name.startswith("db_"):
        CONF["db"][name[3:]] = v
    else:
        CONF[name] = v


def api_settings(q):
    out = {}
    for f, (sec, key, kind, now) in SETTINGS.items():
        out[f] = {"set": bool(conf_get(f))} if kind == "secret" else conf_get(f)
    out["boards"] = CONF["boards"]
    out["station"] = {k: CONF["station"].get(k, "") for k in STATION}
    out["conf_path"], out["page_conf"] = CONF_PATH, PAGE_CONF
    return out


def _page_conf():
    pg = configparser.ConfigParser(interpolation=None)
    pg.optionxform = str
    pg.read(PAGE_CONF)
    return pg


def _page_save(pg):
    tmp = PAGE_CONF + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write("; written by the ShackLog Settings page; read over %s\n" % CONF_PATH)
        pg.write(fh)
    os.replace(tmp, PAGE_CONF)


def _one_line(key, v):
    if "\n" in v or "\r" in v:
        raise ValueError("%s: one line only" % key)


def post_settings(body):
    f = json.loads(body or "{}")
    pg = _page_conf()
    changed, restart = [], False
    for name, (sec, key, kind, now) in SETTINGS.items():
        if name not in f:
            continue
        v = f[name]
        if kind == "secret":
            if v is None or v == "":                     # empty = keep; {"clear": true} = remove
                continue
            if isinstance(v, dict) and v.get("clear"):
                v = ""
        v = str(v).strip()
        _one_line(key, v)
        if kind == "int":
            if not re.match(r"^\d{1,5}$", v) or int(v) > 65535:
                raise ValueError("%s.%s must be a number, 0 to 65535" % (sec, key))
            if name in ("port", "db_port") and int(v) == 0:
                raise ValueError("%s.%s cannot be 0" % (sec, key))
        if kind == "repo" and v and not re.match(r"^[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}$", v):
            raise ValueError("Publish repository: owner/name, for example AC9HP/log")
        if kind == "name" and not re.match(r"^[A-Za-z0-9_]{1,64}$", v):
            raise ValueError("database name: letters, digits and _ only")
        new = int(v) if kind == "int" else v
        if new == conf_get(name):
            continue
        if not pg.has_section(sec):
            pg.add_section(sec)
        pg.set(sec, key, v)
        changed.append("%s.%s" % (sec, key))
        if now:
            conf_set(name, new)
        else:
            restart = True
    if "boards" in f:
        bl = []
        for b in f["boards"]:
            n, a = str(b.get("name", "")).strip(), str(b.get("addr", "")).strip()
            if not n and not a:
                continue
            if not re.match(r"^[A-Za-z0-9_.-]{1,32}$", n):
                raise ValueError("RigDeck name %r: letters, digits, - _ . only" % n)
            if not re.match(r"^[A-Za-z0-9.:-]{1,64}$", a):
                raise ValueError("RigDeck %s: address %r" % (n, a))
            bl.append({"name": n, "addr": a})
        if bl != CONF["boards"]:
            if pg.has_section("rigdeck"):
                pg.remove_section("rigdeck")
            pg.add_section("rigdeck")
            for b in bl:
                pg.set("rigdeck", b["name"], b["addr"])
            CONF["boards"] = bl
            changed.append("RigDecks")
    if "station" in f:
        st = {}
        for k in STATION:
            v = str(f["station"].get(k, "") or "").strip()
            _one_line(k, v)
            if v and k in ("mydxcc", "mycqzone", "myituZone") and not re.match(r"^\d{1,3}$", v):
                raise ValueError("%s must be a number" % k)
            if v and k in ("mylat", "mylon", "txpwr") and not re.match(r"^-?\d{1,4}(\.\d+)?$", v):
                raise ValueError("%s must be a number" % k)
            if v:
                st[k] = v.upper() if k in ("stationcallsign",) else v
        if st != CONF["station"]:
            if pg.has_section("station"):
                pg.remove_section("station")
            pg.add_section("station")
            for k, v in st.items():
                pg.set("station", k, v)
            CONF["station"] = st
            changed.append("station")
    if changed:
        _page_save(pg)
        if any(k in ("qrz.user", "qrz.password") for k in changed):
            import lookup
            lookup.QRZX.key, lookup.QRZX.err, lookup.QRZX.cache = "", "", {}
        event("info", "settings", "settings changed: " + ", ".join(changed) + (" (after a restart)" if restart else ""))
    return {"changed": changed, "restart": restart}


# ---------------------------------------------------------------- publish: a read-only copy on GitHub Pages
def api_publish(q):
    import publish
    st = publish.status()
    st["repo"] = CONF["publish_repo"]
    st["site"] = publish.site_url(CONF["publish_repo"]) if CONF["publish_repo"] else ""
    st["token_set"] = bool(CONF["publish_token"])
    st["every"] = CONF["publish_every"]
    return st


def post_publish(body):
    import publish
    if not CONF["publish_repo"] or not CONF["publish_token"]:
        raise ValueError("Set the repository and the token first, and Save")
    return job("publish", publish.run, "by hand")


# ---------------------------------------------------------------- the database: test, create
SCHEMA = os.path.join(HERE, "schema.sql")


def _dbform(f):
    """The database fields of the form, the saved ones where the form leaves them empty."""
    d = dict(CONF["db"])
    for k in ("host", "port", "user", "password", "database"):
        v = f.get("db_" + k)
        if v not in (None, ""):
            d[k] = int(v) if k == "port" else str(v).strip()
    if not re.match(r"^[A-Za-z0-9_]{1,64}$", d["database"]):
        raise ValueError("database name: letters, digits and _ only")
    return d


def _connect(d, user, pw, database=None):
    return pymysql.connect(host=d["host"], port=int(d["port"]), user=user, password=pw, database=database,
                           charset="utf8mb4", autocommit=True, cursorclass=pymysql.cursors.DictCursor,
                           connect_timeout=10, read_timeout=60)


def post_dbtest(body):
    d = _dbform(json.loads(body or "{}"))
    out = {"host": d["host"], "port": d["port"], "user": d["user"], "database": d["database"]}
    try:
        con = _connect(d, d["user"], d["password"])
    except Exception as e:
        code = e.args[0] if getattr(e, "args", None) else 0
        why = {1045: "wrong user or password", 2059: "no such user, or wrong password", 1044: "not allowed",
               2003: "no database server answers there", 2005: "unknown host"}.get(code, "")
        out.update(ok=False, msg="cannot log in%s: %s" % (" (%s)" % why if why else "", e))
        return out
    try:
        with con.cursor() as cur:
            cur.execute("SELECT VERSION() v")
            out["server"] = cur.fetchone()["v"]
            cur.execute("SELECT COUNT(*) n FROM information_schema.schemata WHERE schema_name = %s", (d["database"],))
            if not cur.fetchone()["n"]:
                out.update(ok=False, exists=False, msg="logged in; there is no database %s (it can be created below)" % d["database"])
                return out
            cur.execute("SELECT COUNT(*) n FROM information_schema.tables WHERE table_schema = %s AND table_name = 'log'",
                        (d["database"],))
            if not cur.fetchone()["n"]:
                out.update(ok=False, exists=True, table=False,
                           msg="database %s is there but has no log table (it can be created below)" % d["database"])
                return out
            cur.execute("SELECT COUNT(*) n, MAX(qsodate) last FROM `%s`.log" % d["database"])
            r = cur.fetchone()
            cur.execute("SHOW GRANTS")
            grants = " ".join(list(x.values())[0] for x in cur.fetchall()).upper()
            can = all(w in grants for w in ("SELECT", "INSERT", "UPDATE", "DELETE")) or "ALL PRIVILEGES" in grants
            out.update(ok=True, exists=True, table=True, contacts=r["n"], last=str(r["last"] or ""), can_write=can,
                       msg="%s contacts, newest %s%s" % (format(r["n"], ","), r["last"] or "-",
                                                          "" if can else "; this login may not be allowed to write"))
            return out
    finally:
        con.close()


def post_dbcreate(body):
    """A new database with the log tables (schema.sql), and (if asked) the login ShackLog uses. Never into a database that
    already has a log table. The admin login is used for this only and not kept."""
    f = json.loads(body or "{}")
    d = _dbform(f)
    au, ap = (f.get("admin_user") or "").strip(), f.get("admin_password") or ""
    if not au:
        au, ap = d["user"], d["password"]
    if f.get("make_user") and (not d["user"] or not d["password"]):
        raise ValueError("give the ShackLog login a user name and a password")
    _one_line("user", d["user"])
    steps = []
    con = _connect(d, au, ap)
    try:
        with con.cursor() as cur:
            cur.execute("SELECT COUNT(*) n FROM information_schema.tables WHERE table_schema = %s AND table_name = 'log'",
                        (d["database"],))
            if cur.fetchone()["n"]:
                raise ValueError("database %s already has a log table: nothing was changed" % d["database"])
            cur.execute("CREATE DATABASE IF NOT EXISTS `%s` CHARACTER SET utf8mb3" % d["database"])
            steps.append("database %s" % d["database"])
            cur.execute("USE `%s`" % d["database"])
            sql = open(SCHEMA, encoding="utf-8").read()
            sql = "\n".join(x for x in sql.splitlines() if not x.startswith("--"))
            for stmt in [x.strip() for x in sql.split(";") if x.strip()]:
                cur.execute(stmt)
            steps.append("tables log and informations")
            if f.get("make_user"):
                local = d["host"] in ("localhost", "127.0.0.1", "::1")
                hosts = ["localhost", "127.0.0.1"] if local else ["%"]
                for h in hosts:
                    cur.execute("CREATE USER IF NOT EXISTS %s@%s IDENTIFIED BY %s", (d["user"], h, d["password"]))
                    cur.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON `%s`.* TO %%s@%%s" % d["database"], (d["user"], h))
                steps.append("login %s (read and write contacts, no table changes)" % d["user"])
    finally:
        con.close()
    event("info", "settings", "database created: " + "; ".join(steps))
    save = {"db_" + k: str(d[k]) for k in ("host", "port", "user", "database")}
    if f.get("db_password"):
        save["db_password"] = f["db_password"]
    r = post_settings(json.dumps(save))
    return {"ok": True, "steps": steps, "changed": r["changed"], "restart": True}


def post_qrztest(body):
    import lookup
    f = json.loads(body or "{}")
    call = (f.get("call") or "W1AW").upper()
    lookup.QRZX.cache.pop(call, None)
    r = lookup.QRZX.lookup(call)
    if r is None:
        return {"ok": False, "msg": lookup.QRZX.err or "no QRZ.com login set"}
    if not r:
        return {"ok": True, "msg": "logged in; %s not found on QRZ.com" % call}
    return {"ok": True, "msg": "%s: %s, %s %s, grid %s" % (r.get("call", call), (r.get("fname", "") + " " + r.get("name", "")).strip(),
                                                         r.get("addr2", ""), r.get("state", ""), r.get("grid", ""))}


def post_restart(body):
    event("info", "settings", "restart asked for on the Settings page")
    # systemd (Restart=on-failure) or, on Windows, winrun.py starts it again
    threading.Timer(1.0, lambda: os._exit(75)).start()
    return {"ok": True}


def post_undo(body):
    import writer
    f = json.loads(body or "{}")
    return job("undo", writer.undo, f.get("batch", ""))


# ---------------------------------------------------------------- the Logs page
def api_logs(q):
    lv = q.get("level", "")
    n = min(int(q.get("n", "500")), 3000)
    ev = [e for e in list(EVENTS) if not lv or e["level"] in lv.split(",")]
    return {"events": ev[-n:][::-1]}


def api_journal(q):
    import writer
    ent = writer.journal(int(q.get("n", "2000")))
    batches = collections.OrderedDict()
    for e in ent:
        b = batches.setdefault(e["batch"], {"batch": e["batch"], "by": e["by"], "t": e["t"], "why": e["why"],
                                            "ops": collections.Counter(), "calls": [], "undone": False})
        b["ops"][e["op"]] += 1
        r = e.get("after") or e.get("before") or {}
        if len(b["calls"]) < 8:
            b["calls"].append(r.get("callsign", ""))
    undone = {re.sub(r"^undo of ", "", b["why"]) for b in batches.values() if b["by"] == "undo"}
    out = []
    for b in batches.values():
        b["undone"] = b["batch"] in undone
        b["ops"] = dict(b["ops"])
        out.append(b)
    return {"batches": out[::-1][:300], "backups": writer.backups()}


def api_batch(q):
    import writer
    return {"entries": writer.journal(batch=q.get("batch", ""))}


def api_received(q):
    import intake
    return {"received": intake.received(int(q.get("n", "500")), q.get("board", ""))[::-1]}


def api_compare(q):
    """(1) Each RigDeck sending here: its contacts since it began, received or not, in the log or not.
    (2) How full the records are: ShackLog's against other programs' over the same days, field by field."""
    import intake
    days = max(1, min(int(q.get("days", "7")), 365))
    rec = intake.received(100000)
    first = {}
    for e in rec:
        first.setdefault(e["board"], e)
    got = {(e["board"], e["call"].upper(), e["date"], e["time"][:4]) for e in rec}
    boards = []
    win = CONF["match_min"] * 60
    for b in CONF["boards"]:
        if b["name"] not in first:
            continue
        f = first[b["name"]]
        since = adif_time({"QSO_DATE": f["date"], "TIME_ON": f["time"]})
        res = {"name": b["name"], "since": time.strftime("%Y-%m-%d %H:%M", time.gmtime(since)), "on_board": 0,
               "received": 0, "in_log": 0, "by": {}, "problems": [], "err": ""}
        try:
            text = fetch_adif(b["addr"], "/archive.adi", 120)
        except Exception as e:
            res["err"] = "archive not read (%s)" % e
            boards.append(res)
            continue
        seen = set()
        for r, raw in adif_records(text):
            t = adif_time(r)
            if t < since - 60:
                continue
            call = r.get("CALL", "").upper()
            k = (call, r.get("QSO_DATE", ""), r.get("TIME_ON", "")[:4])
            if k in seen:
                continue
            seen.add(k)
            res["on_board"] += 1
            rv = (b["name"],) + k in got
            res["received"] += rv
            band = r.get("BAND", "").lower()
            hits = [x for x in IDX.for_call(call) if x[2] == band and abs(x[4] - t) <= win]
            res["in_log"] += bool(hits)
            if hits:
                pr = query("SELECT programid FROM log WHERE qsoid = %s", (hits[0][0],))
                p = (pr[0]["programid"] or "(none)") if pr else "?"
                res["by"][p] = res["by"].get(p, 0) + 1
            if not rv or not hits or len(hits) > 1:
                res["problems"].append({"call": call, "time": time.strftime("%Y-%m-%d %H:%M", time.gmtime(t)),
                                        "band": band, "received": rv, "in_log": len(hits)})
        boards.append(res)
    cols = [c for c in ("name", "qth", "address", "state", "cnty", "email", "gridsquare", "lat", "lon", "distance",
                        "dxcc", "country", "cont", "cqzone", "ituzone", "pfx", "freq", "rstsent", "rstrcvd", "txpwr",
                        "qslvia", "mygridsquare", "mylat", "mylon", "mycity", "mystate", "myrig", "sfi", "kindex",
                        "contactreferences", "qsoenddate")]
    fill = {}
    for prog, cond in (("ShackLog", "IFNULL(programid, '') = 'ShackLog'"), ("other", "IFNULL(programid, '') <> 'ShackLog'")):
        rows = query("SELECT " + ", ".join(cols) + " FROM log WHERE " + cond + " AND qsodate > UTC_TIMESTAMP() - "
                     "INTERVAL %s DAY", (days,))
        n = len(rows)
        fill[prog] = {"n": n, "cols": {c: (round(100.0 * sum(1 for r in rows if r[c] not in (None, "", 0) and
                                                               str(r[c]) not in ("0.000", "0E-10", "[]")) / n) if n else None)
                                       for c in cols}}
    return {"days": days, "boards": boards, "fill": fill, "cols": cols}


def api_backups(q):
    import writer
    return {"backups": writer.backups()}


API = {"/api/recent": api_recent, "/api/search": api_search, "/api/worked": api_worked, "/api/qso": api_qso,
       "/api/stats": api_stats, "/api/check": api_check, "/api/status": api_status, "/api/audit": api_audit,
       "/api/job": api_job, "/api/autofix": api_autofix, "/api/logs": api_logs, "/api/journal": api_journal,
       "/api/batch": api_batch, "/api/received": api_received, "/api/compare": api_compare,
       "/api/backups": api_backups, "/api/settings": api_settings,
       "/api/publish": lambda q: api_publish(q)}
POST = {"/api/add": lambda body, q: post_add(body), "/api/import": post_import,
        "/api/autofix": lambda body, q: post_autofix(body), "/api/undo": lambda body, q: post_undo(body),
        "/api/settings": lambda body, q: post_settings(body), "/api/qrztest": lambda body, q: post_qrztest(body),
        "/api/restart": lambda body, q: post_restart(body), "/api/dbtest": lambda body, q: post_dbtest(body),
        "/api/dbcreate": lambda body, q: post_dbcreate(body),
        "/api/publish": lambda body, q: post_publish(body)}


# ---------------------------------------------------------------- web server
class H(BaseHTTPRequestHandler):
    server_version = "ShackLog/" + VERSION

    def log_message(self, fmt, *a):
        pass

    def send(self, code, body, ctype):
        b = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        if u.path in API:
            try:
                self.send(200, json.dumps(API[u.path](q), default=str), "application/json")
            except Exception as e:
                event("error", "web", "%s: %s\n%s" % (u.path, e, traceback.format_exc(limit=6)))
                self.send(500, json.dumps({"err": str(e)}), "application/json")
            return
        if u.path in ("/", "/index.html"):
            with open(os.path.join(HERE, "static", "index.html"), "rb") as f:
                self.send(200, f.read(), "text/html; charset=utf-8")
            return
        self.send(404, "not found", "text/plain")

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        n = int(self.headers.get("Content-Length", "0"))
        if n > 50 << 20:
            self.send(413, json.dumps({"err": "file too big"}), "application/json")
            return
        body = self.rfile.read(n)
        if u.path not in POST:
            self.send(404, "not found", "text/plain")
            return
        try:
            arg = body if u.path == "/api/import" else body.decode("utf-8")
            self.send(200, json.dumps(POST[u.path](arg, q), default=str), "application/json")
        except ValueError as e:
            event("warn", "web", "%s: %s" % (u.path, e))
            self.send(400, json.dumps({"err": str(e)}), "application/json")
        except Exception as e:
            event("error", "web", "%s: %s\n%s" % (u.path, e, traceback.format_exc(limit=6)))
            self.send(500, json.dumps({"err": str(e)}), "application/json")


def main():
    if not IDX.loaded:
        try:
            IDX.full()
        except Exception as e:
            IDX.error = str(e)
            print("index:", e, flush=True)
    threading.Thread(target=IDX.loop, daemon=True).start()
    os.makedirs(STATE_DIR, exist_ok=True)
    events_load()
    import lookup, qrzlog, intake
    threading.Thread(target=lookup.CTY.load, daemon=True).start()
    qrzlog.start()
    intake.start()
    import publish
    threading.Thread(target=publish.loop, daemon=True).start()
    srv = ThreadingHTTPServer((CONF["bind"], CONF["port"]), H)
    event("info", "server", "ShackLog %s on %s:%d" % (VERSION, CONF["bind"], CONF["port"]))
    srv.serve_forever()


if __name__ == "__main__":
    sys.exit(main())
