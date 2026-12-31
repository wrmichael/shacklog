"""New contacts: from RigDecks (ADIF over UDP or TCP), the form and ADIF files.
Each is checked against the log (same call, band and mode within 2 minutes = already logged), filled in, written,
then uploaded to the QRZ.com logbook. Every record received is kept in received.jsonl for the Logs page."""
import json
import os
import socket
import socketserver
import threading
import time

import server as S
import record as R
import writer as W
import qrzlog
from lookup import STATE_DIR

RECEIVED = os.path.join(STATE_DIR, "received.jsonl")
DUPE_S = 120
_rlock = threading.Lock()


def find_dupe(row):
    t = S.epoch(row["qsodate"])
    m = S.norm_mode(row["mode"])
    for r in S.IDX.for_call(row["callsign"]):
        if r[2] == row["band"] and S.norm_mode(r[3]) == m and abs(r[4] - t) <= DUPE_S:
            return r[0]
    return None


def board_name(addr):
    for b in S.CONF["boards"]:
        if b["addr"] == addr:
            return b["name"]
    return addr


def note_received(e):
    with _rlock:
        with open(RECEIVED, "a", encoding="utf-8") as f:
            f.write(json.dumps(e, default=str) + "\n")


def received(n=500, board=""):
    out = []
    if os.path.exists(RECEIVED):
        with open(RECEIVED, encoding="utf-8") as f:
            for line in f:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if not board or e.get("board") == board:
                    out.append(e)
    return out[-n:]


def log_one(rec, by, upload=True, batch=None, why=""):
    """One ADIF record (dict) into the log. Returns (result, qsoid, notes): added / duplicate / error."""
    try:
        row, notes = R.build(rec, by)
    except ValueError as e:
        return "error", "", [str(e)]
    note = why or ("from " + by)
    if batch is not None:
        d = find_dupe(row)
        if d:
            return "duplicate", str(d), ["already in the log"]
        row["qsoid"] = batch.new_id(row["qsoenddate"])
        batch.insert(row, note)
    else:
        with W.Batch(by, note) as b:            # the check and the id under the writer lock: two sends at once
            d = find_dupe(row)
            if d:
                return "duplicate", str(d), ["already in the log"]
            row["qsoid"] = b.new_id(row["qsoenddate"])
            b.insert(row)
    if upload and qrzlog.key():
        qrzlog.Q.put((row["qsoid"], 0))
    return "added", str(row["qsoid"]), notes


TEST_CALL = "T1EST"   # RigDeck's test contact (Send test to logger): shown under Received, never logged


def handle_text(text, src, proto):
    recs = S.adif_records(text if "<EOR>" in text.upper() else text + "<EOR>")
    if not recs:
        S.event("warn", "receive", "%s from %s: no ADIF record in %d bytes" % (proto, src, len(text)))
    for rec, raw in recs:
        rec = {k: v.encode("latin-1", "replace").decode("utf-8", "replace") for k, v in rec.items()}
        try:
            if (rec.get("CALL") or "").strip().upper() == TEST_CALL:     # a RigDeck "Send test to logger"
                res, qid, notes = "test", "", ["test contact: received, not logged"]
            else:
                res, qid, notes = log_one(rec, "rigdeck", why="from %s (%s)" % (board_name(src), proto))
        except Exception as e:
            res, qid, notes = "error", "", [str(e)]
            S.event("error", "receive", "%s from %s: %s" % (rec.get("CALL", "?"), board_name(src), e))
        note_received({"t": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()), "src": src, "board": board_name(src),
                       "proto": proto, "call": rec.get("CALL", ""), "date": rec.get("QSO_DATE", ""),
                       "time": rec.get("TIME_ON", ""), "band": rec.get("BAND", ""), "mode": rec.get("MODE", ""),
                       "result": res, "qsoid": qid, "notes": notes, "raw": raw.encode("latin-1", "replace").decode("utf-8", "replace")})
        S.event("info" if res != "error" else "error", "receive", "%s %s from %s (%s): %s %s" % (
            rec.get("CALL", "?"), rec.get("BAND", ""), board_name(src), proto, res, "; ".join(notes)))


class Udp(socketserver.BaseRequestHandler):
    def handle(self):
        data = self.request[0]
        threading.Thread(target=handle_text, args=(data.decode("latin-1"), self.client_address[0], "UDP"), daemon=True).start()


class Tcp(socketserver.BaseRequestHandler):
    def handle(self):
        self.request.settimeout(15)
        buf = b""
        try:
            while len(buf) < 1 << 20:
                d = self.request.recv(65536)
                if not d:
                    break
                buf += d
        except socket.timeout:
            pass
        if buf.strip():
            handle_text(buf.decode("latin-1"), self.client_address[0], "TCP")


class TServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True


class UServer(socketserver.ThreadingMixIn, socketserver.UDPServer):
    allow_reuse_address = True
    daemon_threads = True


def start():
    port = S.CONF.get("receive_port", 0)
    if not port:
        S.event("info", "receive", "receiving from RigDecks is off ([receive] port)")
        return
    for cls, h, name in ((UServer, Udp, "UDP"), (TServer, Tcp, "TCP")):
        try:
            srv = cls((S.CONF["bind"], port), h)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            S.event("info", "receive", "listening for ADIF on %s port %d" % (name, port))
        except OSError as e:
            S.event("error", "receive", "%s port %d not opened: %s" % (name, port, e))
