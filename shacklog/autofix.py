"""Auto fix: common clean-ups, as a plan to look at and then apply.

Sure fixes (ticked by default):
  - one contact logged twice (same call, band and mode at most 2 minutes apart; one copy with no frequency, or both
    within 3 kHz): merged into one record. The copy kept is the one with more QSL history (then more fields); its
    empty fields are filled from the other, confirmations and award references are merged, the other is deleted.
  - a bad band with a correct copy of the contact (same call within 5 minutes, a real band): merged into that copy.
  - a frequency typed in Hz (14057000 on 20m): divided by 1000.
  - a band that is not an ADIF band but the frequency says which (band "20", 14256 kHz): band from the frequency.
  - a park in the call ("WB5N (K-3511)"): call WB5N, SIG POTA, SIG_INFO K-3511.
  - spaces or lower case in a call: tidied.
  - a call that is not a callsign and is no typo of one in the log (and not a listener's SWL number): deleted,
    here and in the QRZ.com logbook.
  - no country (DXCC 0), and QRZ.com knows the call: DXCC entity, country, continent, zones and award references
    from QRZ.com. Looked up without power or QRP suffixes (K4OIW/500MW -> K4OIW). /MM and /AM are left alone:
    they are in no entity.
Guesses (not ticked; each shows what it would do):
  - a likely typo of a call in the log (O for 0, a digit left out: KOWML -> K0WML, KDUVK -> KD9UVK): renamed
    (in QRZ.com too: the typo deleted, the right call uploaded).
  - a frequency outside the logged band: band from the frequency, or the frequency cleared, or a digit put back
    (1325 on 20m -> 14325); the default follows the band the other contacts of that hour were on.
  - a made-up band with no usable frequency: the band most contacts of that hour were on, frequency cleared.
  - no country, and QRZ.com does not know the call (not a listener number either): delete, or leave it.
Every change is journaled (Logs page, undo), and a backup of the log is made before applying.
"""
import collections
import json
import re
import threading
import time

import server as S
import writer as W
import qrzlog
import record as R

PLAN = {"id": "", "items": {}, "at": 0}
PLOCK = threading.Lock()
SWL_RE = re.compile(r"SWL|^[A-Z0-9]{1,4}-[A-Z0-9-]*[0-9]|^[A-Z][0-9]?/[0-9]{3,}")
PARK_RE = re.compile(r"^([A-Z0-9/]+)\s*\(([A-Z0-9]{1,4}-\d{4,5})\)$")
KEYCOLS = {"qsoid", "callsign", "band", "mode", "qsodate"}
JSONCOLS = {"qsoconfirmations", "contactreferences", "myreferences"}
B = S.BAND_KHZ


def empty(v):
    if v is None or v == "":
        return True
    if isinstance(v, (int, float)) or hasattr(v, "as_tuple"):
        return float(v) == 0
    return False


def conf(r):
    try:
        return json.loads(r.get("qsoconfirmations") or "[]")
    except ValueError:
        return None


def score(r):
    return (sum((c.get("S") == "Yes") + (c.get("R") == "Yes") * 2 for c in (conf(r) or [])),
            sum(not empty(v) for v in r.values()))


def merge_conf(t, f):
    ct, cf = conf(t), conf(f)
    if ct is None or cf is None:
        return None
    byt = {c.get("CT"): c for c in ct}
    for c in cf:
        o = byt.get(c.get("CT"))
        if o is None:
            ct.append(c)
            byt[c.get("CT")] = c
            continue
        for side, extra in (("S", ("SD", "SV")), ("R", ("RD", "RV"))):
            if c.get(side) == "Yes" and o.get(side) != "Yes":
                o[side] = "Yes"
                for x in extra:
                    if c.get(x):
                        o[x] = c[x]
        if c.get("EXT") and not o.get("EXT"):
            o["EXT"] = c["EXT"]
    return json.dumps(ct, separators=(",", ":"))


def merge_refs(t, f, col):
    try:
        rt, rf = json.loads(t.get(col) or "[]"), json.loads(f.get(col) or "[]")
    except ValueError:
        return None
    have = {r.get("AC") for r in rt if r.get("R")}
    for r in rf:
        if r.get("R") and r.get("AC") not in have:
            rt.append(r)
            have.add(r.get("AC"))
    return json.dumps(rt, separators=(",", ":"))


def merge_sets(keep, drop, take_freq=True):
    """What to set on the copy kept, from the copy dropped. None when its JSON cannot be read."""
    sets = {}
    for c, v in drop.items():
        if c in KEYCOLS or c in JSONCOLS:
            continue
        if c == "freq" and not take_freq:
            continue
        if empty(keep.get(c)) and not empty(v):
            sets[c] = v
    mc = merge_conf(keep, drop)
    if mc is None:
        return None
    if mc != (keep.get("qsoconfirmations") or ""):
        sets["qsoconfirmations"] = mc
    for col in ("contactreferences", "myreferences"):
        m = merge_refs(keep, drop, col)
        if m is None:
            return None
        if m != (keep.get(col) or "[]") and m != "[]":
            sets[col] = m
    return sets


def good_band(r):
    b, f = (r["band"] or "").strip(), float(r["freq"] or 0)
    return b in B and (f == 0 or B[b][0] <= f <= B[b][1])


def digit_fix(band, khz):
    """1325 on 20m -> 14325: one digit put back so the frequency is in the band."""
    s = "%g" % khz
    if "." in s:
        return None
    lo, hi = B[band]
    for i in range(len(s) + 1):
        for d in "0123456789":
            v = float(s[:i] + d + s[i:])
            if lo <= v <= hi:
                return v
    return None


def build_plan():
    t0 = time.time()
    rows = []
    with S.db().cursor(S.pymysql.cursors.SSDictCursor) as cur:
        cur.execute("SELECT qsoid, callsign, band, mode, qsodate, freq, dxcc FROM log")
        for r in cur:
            rows.append(r)
    byid = {r["qsoid"]: r for r in rows}
    calls = collections.Counter((r["callsign"] or "").strip().upper() for r in rows)
    byday = collections.defaultdict(list)
    for r in rows:
        byday[r["qsodate"].date()].append(r)
    items, used = [], set()

    def add(group, kind, text, choices, ids, default=None):
        items.append({"id": "%s-%d" % (kind, len(items)), "group": group, "kind": kind, "text": text,
                      "choices": choices, "choice": default or choices[0]["key"], "ids": [str(i) for i in ids]})
        used.update(ids)

    def tag(r):
        return "%s %s %s %s %s" % (r["qsodate"].strftime("%Y-%m-%d %H:%M"), r["callsign"], r["band"], r["mode"],
                                   ("%.1f kHz" % float(r["freq"])) if float(r["freq"] or 0) else "no frequency")

    def near_band(r, hours=2):
        t = r["qsodate"]
        c = collections.Counter(o["band"] for d in (-1, 0, 1)
                                for o in byday.get((t + S.dt.timedelta(days=d)).date(), [])
                                if o["qsoid"] != r["qsoid"] and good_band(o) and abs((o["qsodate"] - t).total_seconds()) <= hours * 3600)
        return c.most_common(1)[0][0] if c else ""

    def twin(r, call=None, secs=300):
        call = call or (r["callsign"] or "").strip().upper()
        best = None
        for o in byday.get(r["qsodate"].date(), []):
            if o["qsoid"] == r["qsoid"] or o["qsoid"] in used or (o["callsign"] or "").upper() != call or not good_band(o):
                continue
            d = abs((o["qsodate"] - r["qsodate"]).total_seconds())
            if d <= secs and (best is None or d < best[0]):
                best = (d, o)
        return best[1] if best else None

    # ---- calls
    for r in rows:
        raw = r["callsign"] or ""
        cu = raw.strip().upper()
        if S.CALL_RE.match(raw):
            continue
        m = PARK_RE.match(cu)
        if m:
            add("sure", "park", "%s: call %s, POTA %s" % (tag(r), m.group(1), m.group(2)),
                [{"key": "fix", "label": "fix", "op": {"rename": m.group(1), "sets": {"sig": "POTA", "siginfo": m.group(2)}}}], [r["qsoid"]])
            continue
        if S.CALL_RE.match(cu.replace(" ", "")):
            fixed = cu.replace(" ", "")
            add("sure", "tidy", "%s: call written '%s' -> %s" % (tag(r), raw, fixed),
                [{"key": "fix", "label": "fix", "op": {"rename": fixed}}], [r["qsoid"]])
            continue
        if SWL_RE.search(cu):
            continue
        cands = set()
        for i, ch in enumerate(cu):
            if ch == "O":
                cands.add(cu[:i] + "0" + cu[i + 1:])
        for i in range(1, len(cu)):
            for d in "0123456789":
                cands.add(cu[:i] + d + cu[i:])
        cands = sorted((c for c in cands if S.CALL_RE.match(c) and calls.get(c)), key=lambda c: -calls[c])
        if cands:
            c = cands[0]
            add("guess", "typo", "%s: likely %s (%d contacts in the log)%s" % (
                tag(r), c, calls[c], (", or " + ", ".join(cands[1:4])) if len(cands) > 1 else ""),
                [{"key": "fix", "label": "rename to " + c, "op": {"rename": c, "qrz": "rename"}}] +
                [{"key": "c%d" % i, "label": "rename to " + o, "op": {"rename": o, "qrz": "rename"}} for i, o in enumerate(cands[1:4])] +
                [{"key": "del", "label": "delete", "op": {"delete": True, "qrz": "delete"}}], [r["qsoid"]])
        else:
            add("sure", "junk", "%s: not a callsign; delete (also in QRZ.com)" % tag(r),
                [{"key": "del", "label": "delete", "op": {"delete": True, "qrz": "delete"}}], [r["qsoid"]])

    # ---- bands and frequencies
    for r in rows:
        if r["qsoid"] in used or good_band(r):
            continue
        b, f = (r["band"] or "").strip(), float(r["freq"] or 0)
        tw = twin(r)
        if tw:
            add("sure", "badband", "%s: same contact as %s; merge into it" % (tag(r), tag(tw)),
                [{"key": "fix", "label": "merge", "op": {"merge_into": tw["qsoid"]}}], [r["qsoid"], tw["qsoid"]])
            continue
        if f > 1e5 and S.band_of(f / 1000) and (b not in B or S.band_of(f / 1000) == b):
            nb = S.band_of(f / 1000)
            add("sure", "hz", "%s: frequency in Hz -> %.3f kHz%s" % (tag(r), f / 1000, "" if nb == b else ", band " + nb),
                [{"key": "fix", "label": "fix", "op": {"sets": {"freq": round(f / 1000, 3), "band": nb}}}], [r["qsoid"]])
            continue
        if b not in B:
            if f and S.band_of(f):
                add("sure", "bandname", "%s: band from the frequency: %s" % (tag(r), S.band_of(f)),
                    [{"key": "fix", "label": "fix", "op": {"sets": {"band": S.band_of(f)}}}], [r["qsoid"]])
            else:
                nb = near_band(r)
                if nb:
                    add("guess", "band", "%s: no such band; that hour's contacts were mostly on %s" % (tag(r), nb),
                        [{"key": "fix", "label": nb + ", no frequency", "op": {"sets": {"band": nb, "freq": 0}}}], [r["qsoid"]])
            continue
        fb, nb, dfix = S.band_of(f), near_band(r), digit_fix(b, f)
        ch = []
        if fb:
            ch.append({"key": "band", "label": "band %s (the frequency's)" % fb, "op": {"sets": {"band": fb}}})
        if dfix:
            ch.append({"key": "digit", "label": "%.0f kHz" % dfix, "op": {"sets": {"freq": dfix}}})
        ch.append({"key": "clear", "label": "keep %s, no frequency" % b, "op": {"sets": {"freq": 0}}})
        default = "band" if fb and nb == fb else ("digit" if dfix else "clear")
        add("guess", "freq", "%s: %.1f kHz is %s; that hour's contacts were mostly on %s" % (
            tag(r), f, fb or "outside every band", nb or "?"), ch, [r["qsoid"]], default)

    # ---- no country: QRZ.com (the call without power / QRP suffixes), else the country file
    import lookup as L
    nocty = [r for r in rows if r["qsoid"] not in used and not r["dxcc"] and not S.MOBILE_RE.search((r["callsign"] or "").upper())
             and not SWL_RE.search((r["callsign"] or "").upper())]
    seen = {}
    for r in nocty:
        cu = (r["callsign"] or "").strip().upper()
        if cu not in seen:
            seen[cu] = country_for(cu, L)
        c = seen[cu]
        if c is None:
            continue
        if c.get("dxcc"):
            add("sure", "country", "%s: %s (DXCC %d%s), from %s" % (tag(r), c["country"] or "?", c["dxcc"],
                                                                     ", looked up as " + c["base"] if c["base"] != cu else "", c["src"]),
                [{"key": "fix", "label": "set", "op": {"country": c}}], [r["qsoid"]])
        else:
            add("guess", "noqrz", "%s: QRZ.com does not know %s and no country fits" % (tag(r), c["base"]),
                [{"key": "keep", "label": "leave it", "op": {"none": True}},
                 {"key": "del", "label": "delete (also in QRZ.com)", "op": {"delete": True, "qrz": "delete"}}], [r["qsoid"]])

    # ---- one contact logged twice
    key = lambda r: ((r["callsign"] or "").upper(), (r["band"] or "").lower(), S.norm_mode(r["mode"]))
    srt = sorted((r for r in rows if r["qsoid"] not in used), key=lambda r: key(r) + (r["qsodate"],))
    pairs = []
    for a, b2 in zip(srt, srt[1:]):
        if key(a) != key(b2) or (b2["qsodate"] - a["qsodate"]).total_seconds() > 120:
            continue
        fa, fb2 = float(a["freq"] or 0), float(b2["freq"] or 0)
        if fa and fb2 and abs(fa - fb2) >= 3:
            continue
        if a["qsoid"] in used or b2["qsoid"] in used:
            continue
        pairs.append((a, b2))
        used.update((a["qsoid"], b2["qsoid"]))
    for a, b2 in pairs:
        add("sure", "dupe", "%s: logged twice, %d s apart%s; merge" % (
            tag(a), (b2["qsodate"] - a["qsodate"]).total_seconds(),
            ", one copy with no frequency" if not float(a["freq"] or 0) or not float(b2["freq"] or 0) else ""),
            [{"key": "fix", "label": "merge", "op": {"pair": [a["qsoid"], b2["qsoid"]]}}], [a["qsoid"], b2["qsoid"]])
    plan = {"id": time.strftime("%Y%m%d%H%M%S"), "at": time.time(), "items": {i["id"]: i for i in items},
            "seconds": round(time.time() - t0, 1), "contacts": len(rows)}
    with PLOCK:
        PLAN.clear()
        PLAN.update(plan)
    return plan_out()


def country_for(call, L):
    """{dxcc, country, cont, cq, itu, base, src} for a call with no country; dxcc 0: nobody knows it; None: QRZ.com
    could not be asked (no login, or it failed) and the country file has no answer either."""
    base = L.base_call(call)                      # K4OIW/500MW, AA9GL/QRP5W, W1ABC/P/QRP -> the call itself
    out = {"base": base, "dxcc": 0, "country": "", "cont": "", "cq": None, "itu": None, "src": ""}
    # a prefix or a country suffix changes the entity (KH6/W1ABC, W1ABC/KH6): the country file reads those
    portable = "/" in base
    q = None if portable else L.QRZX.lookup(base)
    if q and re.match(r"^\d+$", q.get("dxcc") or "") and int(q["dxcc"]):
        d = int(q["dxcc"])
        e = L.CTY.find(base) or {}
        out.update(dxcc=d, cq=int(q["cqzone"]) if (q.get("cqzone") or "").isdigit() else e.get("cq"),
                   itu=int(q["ituzone"]) if (q.get("ituzone") or "").isdigit() else e.get("itu"), src="QRZ.com")
    elif portable or q is None:
        e = L.CTY.find(base)
        if e:
            out.update(dxcc=e["dxcc"], cq=e["cq"], itu=e["itu"], cont=e["cont"], src="the country file")
        elif q is None and not portable:
            return None
    if out["dxcc"]:
        name, cont = L.country_of(out["dxcc"])
        out["country"] = name or (q or {}).get("country", "")
        out["cont"] = out["cont"] or cont or (L.CTY.find(base) or {}).get("cont", "")
    return out


TITLES = {"dupe": "Logged twice", "badband": "Bad band, correct copy found", "hz": "Frequency in Hz",
          "bandname": "Band name", "park": "Park in the call", "tidy": "Spaces or lower case in the call",
          "junk": "Not a callsign", "typo": "Likely typo", "freq": "Frequency outside the band",
          "band": "Made-up band", "country": "Country from QRZ.com", "noqrz": "Not known on QRZ.com"}


def plan_out():
    with PLOCK:
        items = list(PLAN.get("items", {}).values())
        out = {"id": PLAN.get("id", ""), "seconds": PLAN.get("seconds", 0), "contacts": PLAN.get("contacts", 0),
               "groups": []}
    by = collections.OrderedDict()
    for k in ("dupe", "badband", "hz", "bandname", "park", "tidy", "junk", "country", "typo", "freq", "band", "noqrz"):
        by[k] = [i for i in items if i["kind"] == k]
    for k, lst in by.items():
        if lst:
            out["groups"].append({"kind": k, "title": TITLES[k], "group": lst[0]["group"], "count": len(lst),
                                  "items": [dict({x: i[x] for x in ("id", "text", "choice", "ids")},
                                                 choices=[{"key": c["key"], "label": c["label"]} for c in i["choices"]])
                                            for i in lst[:3000]]})
    return out


def full(cur, qsoid):
    cur.execute("SELECT * FROM log WHERE qsoid = %s", (qsoid,))
    return cur.fetchone()


def apply(picks, plan_id):
    """picks: [{"id": item id, "choice": key}] from the plan the page shows. One backup, one batch."""
    with PLOCK:
        if PLAN.get("id") != plan_id:
            raise RuntimeError("the plan has changed; look again before applying")
        items = PLAN["items"]
        work = [(items[p["id"]], p.get("choice") or items[p["id"]]["choice"]) for p in picks if p.get("id") in items]
    done, skipped, qrz_jobs = collections.Counter(), [], []
    with W.Batch("autofix", "auto fix", backup_first=True) as b:
        for it, choice in work:
            op = next((c["op"] for c in it["choices"] if c["key"] == choice), None)
            if op is None:
                continue
            rows = [b._get(int(i)) for i in it["ids"]]
            if any(x is None for x in rows):
                skipped.append(it["text"] + " (no longer in the log)")
                continue
            note = TITLES[it["kind"]] + ": " + it["text"]
            mark = len(b.entries)
            b.cur.execute("SAVEPOINT item")
            try:
                if one(b, it, op, rows, note, qrz_jobs, skipped):
                    done[it["kind"]] += 1
            except Exception as e:                      # e.g. the change would make a contact the log already has
                b.cur.execute("ROLLBACK TO SAVEPOINT item")
                del b.entries[mark:]
                skipped.append("%s (%s)" % (it["text"], e))
    qrz_res = qrz_after(qrz_jobs)
    with PLOCK:
        for it, _ in work:
            PLAN["items"].pop(it["id"], None)
    S.event("info", "autofix", "auto fix: %s, %d skipped; batch %s" % (dict(done), len(skipped), b.id))
    return {"done": dict(done), "skipped": skipped, "batch": b.id, "qrz": qrz_res}


def one(b, it, op, rows, note, qrz_jobs, skipped):
    """One item of the plan; True when done."""
    if True:
            r = rows[0]
            if "pair" in op:
                a, c = rows
                keep, drop = (a, c) if score(a) >= score(c) else (c, a)
                sets = merge_sets(keep, drop)
                if sets is None:
                    skipped.append(it["text"] + " (unreadable confirmations)")
                    return False
                b.update(keep["qsoid"], sets, note)
                b.delete(drop["qsoid"], note)
            elif "merge_into" in op:
                keep = rows[1]
                tb = (keep["band"] or "").strip()
                sets = merge_sets(keep, r, take_freq=False)
                f = float(r["freq"] or 0)
                if not float(keep["freq"] or 0) and f and B[tb][0] <= f <= B[tb][1]:
                    sets["freq"] = r["freq"]
                b.update(keep["qsoid"], sets or {}, note)
                b.delete(r["qsoid"], note)
            elif op.get("none"):
                return False
            elif "country" in op:
                c = op["country"]
                sets = {"dxcc": c["dxcc"], "country": c["country"], "cont": c["cont"]}
                if c.get("cq"):
                    sets["cqzone"] = c["cq"]
                if c.get("itu"):
                    sets["ituzone"] = c["itu"]
                sets = {k: v for k, v in sets.items() if empty(r.get(k)) and not empty(v)}
                new = dict(r, **sets)
                m = merge_refs(r, {"contactreferences": R.refs(new)}, "contactreferences")
                if m and m != (r.get("contactreferences") or "[]"):
                    sets["contactreferences"] = m
                b.update(r["qsoid"], sets, note)
            elif op.get("delete"):
                b.delete(r["qsoid"], note)
                if op.get("qrz"):
                    qrz_jobs.append(("delete", r))
            else:
                sets = dict(op.get("sets", {}))
                if "rename" in op:
                    new = op["rename"]
                    b.cur.execute("SELECT * FROM log WHERE callsign = %s AND band = %s AND mode = %s AND qsodate = %s",
                                  (new, sets.get("band", r["band"]), r["mode"], r["qsodate"]))
                    clash = b.cur.fetchone()
                    if clash:                                   # the right call is already there: merge into it
                        ms = merge_sets(clash, r) or {}
                        ms.update({k: v for k, v in sets.items() if empty(clash.get(k))})
                        b.update(clash["qsoid"], ms, note)
                        b.delete(r["qsoid"], note)
                        if op.get("qrz"):
                            qrz_jobs.append(("delete", r))
                        return True
                    sets["callsign"] = new
                    sets["pfx"] = R.L.wpx(new)
                b.update(r["qsoid"], sets, note)
                if op.get("qrz") == "rename":
                    qrz_jobs.append(("rename", r))
            return True


def qrz_after(jobs):
    """QRZ.com logbook: deletes of junk and typo copies; the renamed contacts uploaded under the right call."""
    out = collections.Counter()
    if not qrzlog.key():
        return {"skipped": "no QRZ.com key"} if jobs else {}
    for kind, r in jobs:
        try:
            n = qrzlog.delete_matching(r["callsign"].strip(), r["qsodate"], r["band"])
            out["deleted"] += n
            if kind == "rename":
                qrzlog.Q.put((r["qsoid"], 0))
                out["uploads queued"] += 1
        except Exception as e:
            out["failed"] += 1
            S.event("error", "qrz", "QRZ.com clean-up of %s: %s" % (r["callsign"], e))
    return dict(out)
