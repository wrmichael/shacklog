"""QRZ.com Logbook API: uploads of new contacts (a queue with retries), deletes, lookups by call."""
import html
import json
import queue
import threading
import time
import urllib.parse
import urllib.request

import server as S
import record as R

URL = "https://logbook.qrz.com/api"
Q = queue.Queue()
STATS = {"sent": 0, "dupe": 0, "fail": 0, "last": ""}


def key():
    return S.CONF.get("qrz_api_key", "")


def call(params):
    if not key():
        raise RuntimeError("no QRZ.com logbook key in shacklog.ini")
    p = dict(params, KEY=key())
    req = urllib.request.Request(URL, data=urllib.parse.urlencode(p).encode(), headers={"User-Agent": "ShackLog/" + S.VERSION})
    with urllib.request.urlopen(req, timeout=30) as f:
        text = f.read().decode("utf-8", "replace")
    # the ADIF comes last and is HTML-escaped (&lt;call:5&gt;...): its "&" do not separate fields
    head, sep, adif = text.partition("ADIF=")
    out = {}
    for part in head.split("&"):
        k, _, v = part.partition("=")
        if k:
            out[k] = urllib.parse.unquote_plus(v)
    if sep:
        out["ADIF"] = html.unescape(adif)
    return out


def insert(adif):
    r = call({"ACTION": "INSERT", "ADIF": adif})
    if r.get("RESULT") == "OK":
        return "ok", r.get("LOGID", "")
    reason = r.get("REASON", "") + r.get("EXTENDED", "")
    if "duplicate" in reason.lower():
        return "dupe", ""
    return "fail", reason or str(r)


def fetch_call(callsign):
    r = call({"ACTION": "FETCH", "OPTION": "CALL:%s,TYPE:ADIF,MAX:250" % callsign})
    if r.get("RESULT") not in ("OK", None) and r.get("COUNT", "0") == "0":
        return []
    return [rec for rec, _ in S.adif_records(r.get("ADIF", ""))]


def delete_matching(callsign, when, band):
    """Deletes QRZ.com logbook records of this call within 2 min of the time on the band. Returns how many."""
    ids = []
    for rec in fetch_call(callsign):
        t = S.adif_time(rec)
        if abs(t - S.epoch(when)) <= 120 and rec.get("BAND", "").lower() == (band or "").lower() and rec.get("APP_QRZLOG_LOGID"):
            ids.append(rec["APP_QRZLOG_LOGID"])
    if ids:
        r = call({"ACTION": "DELETE", "LOGIDS": ",".join(ids)})
        if r.get("RESULT") not in ("OK", "PARTIAL"):
            raise RuntimeError("QRZ.com delete failed: %s" % r)
    return len(ids)


def mark_sent(qsoid):
    """QRZCOM sent = Yes with the time."""
    import writer as W
    rows = S.query("SELECT qsoconfirmations FROM log WHERE qsoid = %s", (qsoid,))
    if not rows:
        return
    try:
        conf = json.loads(rows[0]["qsoconfirmations"] or "[]")
    except ValueError:
        conf = []
    for c in conf:
        if c.get("CT") == "QRZCOM":
            c["S"] = "Yes"
            c["SD"] = time.strftime("%Y-%m-%dT%H:%M:%S.0000000Z", time.gmtime())
    with W.Batch("qrz", "uploaded to QRZ.com") as b:
        b.update(qsoid, {"qsoconfirmations": json.dumps(conf, separators=(",", ":"))})


def worker():
    while True:
        qsoid, tries = Q.get()
        try:
            rows = S.query("SELECT * FROM log WHERE qsoid = %s", (qsoid,))
            if not rows:
                continue
            res, info = insert(R.to_adif(rows[0]))
            if res in ("ok", "dupe"):
                STATS["sent" if res == "ok" else "dupe"] += 1
                mark_sent(qsoid)
                S.event("info", "qrz", "%s %s to QRZ.com%s" % (rows[0]["callsign"], "uploaded" if res == "ok" else
                                                                   "already in QRZ.com", " (log id %s)" % info if info else ""))
            else:
                raise RuntimeError(info)
        except Exception as e:
            STATS["fail"] += 1
            STATS["last"] = str(e)
            if tries < 5:
                S.event("warn", "qrz", "QRZ.com upload of %s failed (%s); trying again in %d min" % (qsoid, e, 2 ** tries))
                threading.Timer(60 * 2 ** tries, lambda q=qsoid, n=tries: Q.put((q, n + 1))).start()
            else:
                S.event("error", "qrz", "QRZ.com upload of %s failed 6 times: %s" % (qsoid, e))
        time.sleep(1)


def start():
    threading.Thread(target=worker, daemon=True).start()
