"""Filling in a new contact: who the station is (QRZ.com XML lookup, else earlier contacts with the
same call), its country and zones (QRZ, else earlier contacts, else AD1C's cty.csv), the award references, distance,
and our own station's details (copied from the newest contact another program logged for the same station call)."""
import csv
import io
import math
import os
import re
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

import server as S

STATE_DIR = S.STATE_DIR
CTY_URL = "https://www.country-files.com/cty/cty.csv"
UA = "ShackLog/" + S.VERSION


# ---------------------------------------------------------------- Maidenhead and distance
def grid_latlon(g):
    g = (g or "").strip()
    if not S.GRID_RE.match(g) or len(g) < 4:
        return None
    g = g[:2].upper() + g[2:4] + g[4:6].lower()
    lon = (ord(g[0]) - 65) * 20 - 180 + int(g[2]) * 2
    lat = (ord(g[1]) - 65) * 10 - 90 + int(g[3])
    if len(g) >= 6:
        lon += (ord(g[4]) - 97) * 5 / 60 + 2.5 / 60
        lat += (ord(g[5]) - 97) * 2.5 / 60 + 1.25 / 60
    else:
        lon += 1
        lat += 0.5
    return lat, lon


def km(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 6371.0 * 2 * math.asin(min(1, math.sqrt(h)))


# ---------------------------------------------------------------- WPX prefix
def wpx(call):
    c = (call or "").upper()
    parts = c.split("/")
    base = max(parts, key=len) if len(parts) > 1 else c
    pre = ""
    for p in parts:
        if p != base and p not in ("P", "M", "MM", "AM", "QRP", "R", "A") and not p.isdigit() and len(p) <= 4:
            pre = p
    if pre:
        return pre if re.search(r"\d", pre) else pre + "0"
    m = re.match(r"^([A-Z0-9]*?\d)[A-Z]*$", base) or re.match(r"^([A-Z0-9]*?\d+)", base)
    p = m.group(1) if m else base[:2] + "0"
    for x in parts:                       # W1ABC/4: the digit replaces the call's
        if x != base and x.isdigit() and len(x) == 1:
            p = re.sub(r"\d+$", x, p)
    return p


# ---------------------------------------------------------------- cty.csv (country file)
class Cty:
    def __init__(self):
        self.lock = threading.Lock()
        self.pre, self.exact, self.loaded = {}, {}, 0

    def load(self):
        path = os.path.join(STATE_DIR, "cty.csv")
        try:
            if not os.path.exists(path) or time.time() - os.path.getmtime(path) > 7 * 86400:
                req = urllib.request.Request(CTY_URL, headers={"User-Agent": UA})
                with urllib.request.urlopen(req, timeout=30) as f:
                    data = f.read()
                with open(path + ".new", "wb") as f:
                    f.write(data)
                os.replace(path + ".new", path)
        except Exception as e:
            S.event("warn", "lookup", "country file not downloaded: %s" % e)
        if not os.path.exists(path):
            return
        pre, exact, names = {}, {}, {}
        with open(path, encoding="latin-1") as f:
            for row in csv.reader(f):
                if len(row) < 10:
                    continue
                try:
                    ent = {"dxcc": int(row[2]), "cont": row[3], "cq": int(row[4]), "itu": int(row[5])}
                except ValueError:
                    continue
                names.setdefault(ent["dxcc"], (row[1], row[3]))
                for p in row[9].rstrip(";").split():
                    e = dict(ent)
                    m = re.search(r"\((\d+)\)", p)
                    if m:
                        e["cq"] = int(m.group(1))
                    m = re.search(r"\[(\d+)\]", p)
                    if m:
                        e["itu"] = int(m.group(1))
                    m = re.search(r"\{([A-Z]{2})\}", p)
                    if m:
                        e["cont"] = m.group(1)
                    key = re.sub(r"[\(\[\{<~].*$", "", p)
                    if key.startswith("="):
                        exact[key[1:]] = e
                    elif key:
                        pre.setdefault(key, e)
        with self.lock:
            self.pre, self.exact, self.names, self.loaded = pre, exact, names, time.time()

    def find(self, call):
        c = (call or "").upper()
        with self.lock:
            if c in self.exact:
                return self.exact[c]
            parts = c.split("/")
            cands = [p for p in parts if p not in ("P", "M", "MM", "AM", "QRP", "R", "A") and not p.isdigit()]
            base = max(parts, key=len)
            look = [p for p in cands if p != base and len(p) <= 4] or [base]
            for s in look:
                for n in range(len(s), 0, -1):
                    if s[:n] in self.pre:
                        return self.pre[s[:n]]
        return None


CTY = Cty()


# ---------------------------------------------------------------- QRZ.com XML lookup
class QrzXml:
    URL = "https://xmldata.qrz.com/xml/current/"

    def __init__(self):
        self.key, self.lock, self.cache, self.err = "", threading.Lock(), {}, ""

    def creds(self):
        return S.CONF.get("qrz_user", ""), S.CONF.get("qrz_password", "")

    def _get(self, params):
        req = urllib.request.Request(self.URL + "?" + urllib.parse.urlencode(params), headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=15) as f:
            root = ET.fromstring(f.read())
        ns = {"q": "http://xmldata.qrz.com"}
        sess = root.find("q:Session", ns)
        out = {"_err": "", "_key": ""}
        if sess is not None:
            out["_err"] = (sess.findtext("q:Error", "", ns) or "")
            out["_key"] = (sess.findtext("q:Key", "", ns) or "")
        cs = root.find("q:Callsign", ns)
        if cs is not None:
            for ch in cs:
                out[ch.tag.split("}")[1]] = (ch.text or "").strip()
        return out

    def lookup(self, call):
        user, pw = self.creds()
        if not user or not pw:
            return None
        call = call.upper()
        with self.lock:
            hit = self.cache.get(call)
            if hit and time.time() - hit[0] < 86400:
                return hit[1]
            for attempt in range(2):
                try:
                    if not self.key:
                        r = self._get({"username": user, "password": pw, "agent": "ShackLog" + S.VERSION})
                        if not r["_key"]:
                            self.err = r["_err"] or "no session key"
                            S.event("error", "qrz", "QRZ.com XML login failed: " + self.err)
                            return None
                        self.key = r["_key"]
                    r = self._get({"s": self.key, "callsign": call})
                    if not r["_key"]:                     # session ended: log in again
                        self.key = ""
                        continue
                    if "call" not in r:
                        self.cache[call] = (time.time(), {})
                        return {}
                    self.err = ""
                    self.cache[call] = (time.time(), r)
                    return r
                except Exception as e:
                    self.err = str(e)
                    S.event("warn", "qrz", "QRZ.com lookup of %s failed: %s" % (call, e))
                    return None
        return None


QRZX = QrzXml()

POWER_RE = re.compile(r"/(QRPP?\d*W?|\d+(\.\d+)?[MK]?W|\d*W)$")
PLAIN_SFX = re.compile(r"/(P|M|QRP|[0-9])$")


def base_call(call):
    """The call without power, QRP, /P, /M or a call-area digit at the end: K4OIW/500MW -> K4OIW,
    W1ABC/P/QRP -> W1ABC. A prefix or other suffix stays (KH6/W1ABC: a different entity)."""
    base = (call or "").strip().upper()
    while True:
        b2 = PLAIN_SFX.sub("", POWER_RE.sub("", base))
        if b2 == base:
            return base
        base = b2


def qrz_lookup(call):
    """QRZ.com for the call as logged, then (not found) for its base call."""
    q = QRZX.lookup(call)
    b = base_call(call)
    if not q and b != call.upper() and "/" not in b:
        q2 = QRZX.lookup(b)
        if q2:
            return q2
    return q


# ---------------------------------------------------------------- facts from the log itself
def dxcc_names():
    """dxcc number -> (country name as the log already writes it, continent), from the log."""
    out = {}
    for r in S.query("SELECT dxcc, country, cont, COUNT(*) n FROM log WHERE dxcc > 0 AND country <> '' "
                     "GROUP BY dxcc, country, cont ORDER BY n"):
        out[int(r["dxcc"])] = (r["country"], r["cont"])
    return out


_names = {"at": 0, "map": {}}


def country_of(dxcc):
    if time.time() - _names["at"] > 86400:
        try:
            _names["map"], _names["at"] = dxcc_names(), time.time()
        except Exception as e:
            S.event("warn", "lookup", "country names not read: %s" % e)
    n = int(dxcc or 0)
    # the name as the log already writes it; for a new log, the country file's
    return _names["map"].get(n) or getattr(CTY, "names", {}).get(n, ("", ""))


PAST_COLS = ("name", "qth", "address", "state", "cnty", "email", "qslvia", "dxcc", "country", "cont", "cqzone",
             "ituzone", "arrlsect", "gridsquare", "lat", "lon")


def past(call):
    """The newest earlier contact with this call that has a name or a country."""
    ids = [r[0] for r in sorted(S.IDX.for_call(call), key=lambda r: -r[4])[:20]]
    if not ids:
        return None
    rows = S.query("SELECT qsodate, " + ", ".join(PAST_COLS) + " FROM log WHERE qsoid IN (" +
                   ",".join(["%s"] * len(ids)) + ") ORDER BY qsodate DESC", ids)
    for r in rows:
        if r["name"] or r["dxcc"]:
            return r
    return None


def profile(station):
    """Our own station's details: the newest contact another program (not ShackLog) logged for this station call."""
    rows = S.query("SELECT * FROM log WHERE stationcallsign = %s AND IFNULL(programid, '') <> 'ShackLog' AND qsodate > UTC_TIMESTAMP() - "
                   "INTERVAL 400 DAY ORDER BY qsodate DESC LIMIT 1", (station,))
    if not rows:
        rows = S.query("SELECT * FROM log WHERE IFNULL(programid, '') <> 'ShackLog' ORDER BY qsodate DESC LIMIT 1")
    return rows[0] if rows else {}


def space_weather():
    rows = S.query("SELECT sfi, aindex, kindex, sunspots FROM log WHERE IFNULL(programid, '') <> 'ShackLog' AND "
                   "qsodate > UTC_TIMESTAMP() - INTERVAL 1 DAY AND sfi > 0 ORDER BY qsodate DESC LIMIT 1")
    return rows[0] if rows else {}
