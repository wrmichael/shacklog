"""An ADIF record (from a RigDeck, a file or the form) made into a row of the log table, filled in."""
import datetime as dt
import json
import re

import server as S
import lookup as L

US = {291, 6, 110}            # USA, Alaska, Hawaii: WAS and US counties
CONF_SERVICES = ("QSL", "EQSL", "LOTW", "QRZCOM", "HAMQTH", "HRDLOG", "CLUBLOG")


def adif_mode(r):
    m, sub = (r.get("MODE") or "").upper(), (r.get("SUBMODE") or "").upper()
    if m in ("MFSK", "PSK", "OLIVIA", "CONTESTI", "DOMINO", "THOR", "JT4", "JT9", "JT65", "QRA64") and sub:
        return sub
    if m == "SSB" or sub in ("USB", "LSB"):
        return "SSB"
    return m or sub


def adif_dt(d, t):
    d, t = (d or "").strip(), ((t or "").strip() + "000000")[:6]
    try:
        return dt.datetime.strptime(d + t, "%Y%m%d%H%M%S")
    except ValueError:
        return None


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def refs(row):
    out = []
    dx, cont = row.get("dxcc") or 0, row.get("cont") or ""
    sig, info = (row.get("sig") or "").upper(), (row.get("siginfo") or "").upper()
    if sig in ("POTA", "SOTA", "WWFF", "IOTA") and info:
        for p in info.split(","):
            out.append({"AC": sig, "R": p.strip(), "SUB": [], "GRA": []})
    if dx:
        out.append({"AC": "DXCC", "R": str(dx), "G": cont, "SUB": [], "GRA": []})
    if cont:
        out.append({"AC": "WAC", "R": cont, "SUB": [], "GRA": []})
    if dx in US and row.get("state"):
        out.append({"AC": "WAS", "R": row["state"].upper(), "SUB": [], "GRA": []})
    if row.get("cqzone"):
        out.append({"AC": "WAZ", "R": str(row["cqzone"]), "SUB": [], "GRA": []})
    if row.get("ituzone"):
        out.append({"AC": "WITUZ", "R": str(row["ituzone"]), "SUB": [], "GRA": []})
    if row.get("pfx"):
        out.append({"AC": "WPX", "R": row["pfx"], "G": str(dx), "SUB": [], "GRA": []})
    if dx in US and row.get("state") and row.get("cnty"):
        out.append({"AC": "USA-CA", "R": (row["state"] + "-" + row["cnty"]).upper(), "SUB": [], "GRA": []})
    g = (row.get("gridsquare") or "")[:4]
    if len(g) == 4:
        out.append({"AC": "VUCC", "R": g[:2].upper() + g[2:], "G": str(dx), "SUB": [], "GRA": []})
    return json.dumps(out, separators=(",", ":"))


def confirmations(r):
    """The QSL defaults for a new contact; QSL fields in the ADIF (an import) are kept."""
    out = []
    for ct in CONF_SERVICES:
        c = {"CT": ct, "S": "Requested", "R": "Requested" if ct in ("QSL", "EQSL", "LOTW") else "No",
             "SV": "Electronic", "RV": "Electronic"}
        pre = {"QSL": "QSL", "EQSL": "EQSL_QSL", "LOTW": "LOTW_QSL", "QRZCOM": "QRZCOM_QSO_UPLOAD"}.get(ct)
        if pre:
            for side, k in (("S", "SENT"), ("R", "RCVD")):
                v = (r.get(pre + "_" + k) or r.get(pre + k[0]) or "").upper()
                if ct == "QRZCOM":
                    v = (r.get("QRZCOM_QSO_UPLOAD_STATUS") or "").upper() if side == "S" else ""
                if v == "Y":
                    c[side] = "Yes"
                    d = r.get(pre + ("SDATE" if side == "S" else "RDATE")) or r.get(pre + "_" + k + "_DATE")
                    if d and len(d) == 8:
                        c["SD" if side == "S" else "RD"] = "%s-%s-%sT00:00:00Z" % (d[:4], d[4:6], d[6:])
                elif v == "N":
                    c[side] = "No"
        out.append(c)
    return out


def build(r, source):
    """ADIF fields (upper-case names) -> (row, notes). Raises ValueError when the record cannot be logged."""
    call = (r.get("CALL") or "").strip().upper()
    if not call:
        raise ValueError("no CALL")
    start = adif_dt(r.get("QSO_DATE"), r.get("TIME_ON"))
    if not start:
        raise ValueError("no QSO_DATE / TIME_ON")
    end = adif_dt(r.get("QSO_DATE_OFF") or r.get("QSO_DATE"), r.get("TIME_OFF")) or start
    if end < start:
        end = start
    khz = (num(r.get("FREQ")) or 0) * 1000
    band = (r.get("BAND") or "").strip().lower() or S.band_of(khz)
    if not band:
        raise ValueError("no BAND or FREQ")
    mode = adif_mode(r)
    if not mode:
        raise ValueError("no MODE")
    notes = []
    station = (r.get("STATION_CALLSIGN") or r.get("OPERATOR") or "").upper()
    prof = L.profile(station) if station else L.profile("")
    mystn = S.CONF.get("station", {})                   # the Settings page's station, after the log's own profile
    station = station or prof.get("stationcallsign") or mystn.get("stationcallsign", "") or ""
    row = {"callsign": call, "band": band, "mode": mode, "qsodate": start, "qsoenddate": end,
           "freq": round(khz, 3), "freqrx": round((num(r.get("FREQ_RX")) or 0) * 1000, 3),
           "bandrx": (r.get("BAND_RX") or "").lower(),
           "rstsent": r.get("RST_SENT", ""), "rstrcvd": r.get("RST_RCVD", ""),
           "gridsquare": r.get("GRIDSQUARE", ""), "name": r.get("NAME", ""), "qth": r.get("QTH", ""),
           "state": r.get("STATE", ""), "cnty": r.get("CNTY", ""), "comment": r.get("COMMENT", ""),
           "notes": r.get("NOTES", ""), "email": r.get("EMAIL", ""), "qslvia": r.get("QSL_VIA", ""),
           "qslmsg": r.get("QSLMSG", ""), "contestid": r.get("CONTEST_ID", ""),
           "srxstring": r.get("SRX_STRING", ""), "stxstring": r.get("STX_STRING", ""),
           "srx": num(r.get("SRX")), "stx": num(r.get("STX")), "propmode": r.get("PROP_MODE", ""),
           "satname": r.get("SAT_NAME", ""), "satmode": r.get("SAT_MODE", ""),
           "sig": r.get("SIG", ""), "siginfo": r.get("SIG_INFO", ""),
           "mysig": r.get("MY_SIG", ""), "mysiginfo": r.get("MY_SIG_INFO", ""),
           "txpwr": num(r.get("TX_PWR")), "rxpwr": num(r.get("RX_PWR")),
           "stationcallsign": station, "operator": (r.get("OPERATOR") or "").upper(),
           "ownercallsign": (r.get("OWNER_CALLSIGN") or "").upper(),
           "mygridsquare": r.get("MY_GRIDSQUARE", ""), "myrig": r.get("MY_RIG", ""),
           "dxcc": int(num(r.get("DXCC")) or 0), "country": r.get("COUNTRY", ""), "cont": r.get("CONT", ""),
           "cqzone": int(num(r.get("CQZ")) or 0) or None, "ituzone": int(num(r.get("ITUZ")) or 0) or None,
           "pfx": r.get("PFX", "") or L.wpx(call), "address": r.get("ADDRESS", ""),
           "qsocomplete": "1", "qsorandom": 1, "swl": 0, "forceinit": 0, "satelliteqso": 1 if r.get("SAT_NAME") else 0,
           "programid": "ShackLog", "programversion": S.VERSION}
    for k, a in (("POTA_REF", "POTA"), ("SOTA_REF", "SOTA"), ("WWFF_REF", "WWFF")):
        if r.get(k) and not row["sig"]:
            row["sig"], row["siginfo"] = a, r[k]
    for k, a in (("MY_POTA_REF", "POTA"), ("MY_SOTA_REF", "SOTA"), ("MY_WWFF_REF", "WWFF")):
        if r.get(k) and not row["mysig"]:
            row["mysig"], row["mysiginfo"] = a, r[k]
    # our own station: the log's newest profile, the grid from the record
    for k in ("mycity", "mycnty", "mycountry", "mycqzone", "mydxcc", "myituZone", "mylat", "mylon", "myname",
              "mypostalcode", "mystate", "mystreet", "myrig", "operator", "ownercallsign", "txpwr", "mygridsquare"):
        if (row.get(k) in (None, "", 0)) and prof.get(k) not in (None, ""):
            row[k] = prof[k]
        elif (row.get(k) in (None, "", 0)) and mystn.get(k) and (not prof or k == "mygridsquare"):
            v = mystn[k]
            if k in ("mydxcc", "mycqzone", "myituZone"):
                v = int(v)
            elif k in ("mylat", "mylon", "txpwr"):
                v = float(v)
            row[k] = v
    # the station worked: QRZ.com, else an earlier contact, else the country file
    q = L.QRZX.lookup(call)
    if q:
        nm = (q.get("fname", "") + " " + q.get("name", "")).strip()
        addr = [q.get("addr1", ""), q.get("addr2", ""),
                (q.get("state", "").title() + ", " + q.get("zip", "")).strip(", "), q.get("country", "")]
        fill = {"name": nm, "qth": q.get("addr2", ""), "state": q.get("state", ""), "cnty": q.get("county", ""),
                "email": q.get("email", ""), "qslvia": q.get("qslmgr", ""),
                "address": " \r\n".join(a for a in addr if a),
                "gridsquare": q.get("grid", ""), "dxcc": int(num(q.get("dxcc")) or 0),
                "cqzone": int(num(q.get("cqzone")) or 0) or None, "ituzone": int(num(q.get("ituzone")) or 0) or None,
                "lat": num(q.get("lat")), "lon": num(q.get("lon"))}
        for k, v in fill.items():
            if row.get(k) in (None, "", 0) and v not in (None, ""):
                row[k] = v
        notes.append("QRZ.com")
    elif L.QRZX.creds()[0]:
        notes.append("QRZ.com: " + (L.QRZX.err or "not found"))
    p = L.past(call)
    if p:
        for k in L.PAST_COLS:
            if k in ("lat", "lon", "gridsquare"):
                continue
            if row.get(k) in (None, "", 0) and p.get(k) not in (None, "", 0):
                row[k] = p[k]
        g, pg = (row["gridsquare"] or "")[:4].upper(), (p.get("gridsquare") or "")[:4].upper()
        if row.get("lat") is None and p.get("lat") and g and g == pg:     # same place: its exact position
            row["lat"], row["lon"] = float(p["lat"]), float(p["lon"])
        notes.append("earlier contact " + p["qsodate"].strftime("%Y-%m-%d"))
    if not row["dxcc"] or not row["cqzone"] or not row["cont"]:
        e = L.CTY.find(call)
        if e:
            row["dxcc"] = row["dxcc"] or e["dxcc"]
            row["cqzone"] = row["cqzone"] or e["cq"]
            row["ituzone"] = row["ituzone"] or e["itu"]
            row["cont"] = row["cont"] or e["cont"]
            notes.append("country file")
    if row["dxcc"]:
        name, cont = L.country_of(row["dxcc"])
        row["country"] = name or row["country"]
        row["cont"] = row["cont"] or cont
    else:
        notes.append("country not found")
    # positions and distance
    if row.get("lat") is None:
        ll = L.grid_latlon(row["gridsquare"])
        if ll:
            row["lat"], row["lon"] = round(ll[0], 6), round(ll[1], 6)
    mine = (num(row.get("mylat")), num(row.get("mylon")))
    if row.get("lat") is not None and mine[0] is not None:
        row["distance"] = round(L.km(mine, (float(row["lat"]), float(row["lon"]))), 2)
    sw = L.space_weather()
    for k in ("sfi", "aindex", "kindex", "sunspots"):
        if sw.get(k) is not None:
            row[k] = sw[k]
    row["contactreferences"] = refs(row)
    row["qsoconfirmations"] = json.dumps(confirmations(r), separators=(",", ":"))
    row["myreferences"] = None
    if row["mysig"] and row["mysiginfo"]:
        row["myreferences"] = json.dumps([{"AC": row["mysig"].upper(), "R": p.strip(), "SUB": [], "GRA": []}
                                          for p in row["mysiginfo"].split(",")], separators=(",", ":"))
    row["comment"] = row["comment"] or ""
    for k in list(row):
        if isinstance(row[k], str):
            row[k] = row[k].strip()
    return row, notes


def to_adif(row):
    """A row as ADIF, for the QRZ.com logbook."""
    f = lambda k, v: "<%s:%d>%s " % (k, len(str(v).encode("utf-8")), v) if v not in (None, "") else ""
    m = row["mode"]
    mode, sub = (("MFSK", m) if m in ("FT4", "FST4", "JS8", "Q65") else ("SSB", "") if m in ("USB", "LSB") else (m, ""))
    khz = float(row.get("freq") or 0)
    return (f("CALL", row["callsign"]) + f("QSO_DATE", row["qsodate"].strftime("%Y%m%d")) +
            f("TIME_ON", row["qsodate"].strftime("%H%M%S")) + f("BAND", row["band"]) + f("MODE", mode) +
            f("SUBMODE", sub) + (f("FREQ", "%.6f" % (khz / 1000)) if khz else "") + f("RST_SENT", row.get("rstsent")) +
            f("RST_RCVD", row.get("rstrcvd")) + f("GRIDSQUARE", row.get("gridsquare")) +
            f("STATION_CALLSIGN", row.get("stationcallsign")) + f("MY_GRIDSQUARE", row.get("mygridsquare")) +
            f("TX_PWR", int(float(row["txpwr"])) if row.get("txpwr") else "") + "<EOR>")
