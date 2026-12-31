"""Publish: a read-only copy of the log as a static web site in a GitHub repository (GitHub Pages), so anyone can
look themselves up or see the stats with no login, and nothing at home is open to the internet.

What goes out, and nothing else: call, date and time (UTC), band, mode, country, DXCC entity and whether the
contact is confirmed (LoTW or QSL card). No names, addresses, e-mail, notes or QSL details.

The files are written through GitHub's REST API with a token that may write to that one repository (a
fine-grained personal access token, Contents: read and write). No git needed. Only files whose contents changed
are uploaded, as one commit.
"""
import base64
import calendar
import collections
import hashlib
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request

import server as S

HERE = os.path.dirname(os.path.abspath(__file__))
STATUS_PATH = os.path.join(S.STATE_DIR, "publish.json")
LOCK = threading.Lock()
BAND_ORDER = ["2190m", "630m", "160m", "80m", "60m", "40m", "30m", "20m", "17m", "15m", "12m", "10m", "8m", "6m",
              "5m", "4m", "2m", "1.25m", "70cm", "33cm", "23cm", "13cm", "9cm", "6cm", "3cm", "1.25cm"]
CONF_RE = re.compile(r'"R"\s*:\s*"Yes"')


def status():
    try:
        with open(STATUS_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save_status(st):
    tmp = STATUS_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f)
    os.replace(tmp, STATUS_PATH)


def site_url(repo):
    owner, _, name = repo.partition("/")
    if name.lower() == owner.lower() + ".github.io":
        return "https://%s/" % name.lower()
    return "https://%s.github.io/%s/" % (owner.lower(), name)


def _key(call):
    """Which lookup file a call is in: its first two characters (letters and digits; others as _)."""
    k = "".join(ch if ch.isalnum() else "_" for ch in call[:2].upper())
    return (k + "__")[:2]


def _confirmed(js):
    if not js or not CONF_RE.search(js):
        return False
    try:
        for e in json.loads(js):
            if e.get("CT") in ("LOTW", "QSL") and e.get("R") == "Yes":
                return True
    except ValueError:
        pass
    return False


def build(title=""):
    """The site's files: {path: bytes}."""
    calls = collections.defaultdict(list)
    years, bands, modes = collections.Counter(), collections.Counter(), collections.Counter()
    ent = {}                                   # dxcc -> [name, worked bands, confirmed bands]
    recent = collections.deque(maxlen=30)
    total, first, last, conf_n = 0, None, None, 0
    with S.db().cursor(S.pymysql.cursors.SSCursor) as cur:
        cur.execute("SELECT callsign, qsodate, band, mode, country, dxcc, qsoconfirmations FROM log ORDER BY qsodate")
        for call, when, band, mode, country, dxcc, qc in cur:
            call = (call or "").upper().strip()
            if not call or when is None or when.year < 1950:   # no date (1899-12-30): left out
                continue
            band = (band or "").lower()
            mode = S.norm_mode((mode or "").upper())
            ok = _confirmed(qc)
            t = when.strftime("%Y-%m-%d %H:%M")
            calls[call].append([t, band, mode, 1 if ok else 0])
            total += 1
            conf_n += ok
            first = first or t
            last = t
            years[when.year] += 1
            bands[band] += 1
            modes[mode] += 1
            d = int(dxcc or 0)
            if d > 0:
                e = ent.setdefault(d, [country or "", set(), set()])
                if country and not e[0]:
                    e[0] = country
                e[1].add(band)
                if ok:
                    e[2].add(band)
            recent.append([t, call, band, mode, country or ""])
        cur.execute("SELECT stationcallsign, COUNT(*) c FROM log WHERE stationcallsign <> '' "
                    "GROUP BY stationcallsign ORDER BY c DESC LIMIT 1")
        row = cur.fetchone()
    station = (row[0] if row else "").upper()
    border = {b: i for i, b in enumerate(BAND_ORDER)}
    bsort = lambda bs: sorted(bs, key=lambda b: (border.get(b, 99), b))
    summary = {
        "station": station, "title": title or ((station + " log") if station else "Log"),
        "updated": time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime()), "total": total, "calls": len(calls),
        "confirmed": conf_n, "first": first or "", "last": last or "",
        "years": sorted(years.items()), "bands": [[b, bands[b]] for b in bsort(bands)],
        "modes": modes.most_common(),
        "dxcc": {"worked": len(ent), "confirmed": sum(1 for e in ent.values() if e[2]),
                 "list": sorted(([e[0], bsort(e[1]), bsort(e[2])] for e in ent.values()), key=lambda x: x[0])},
        "recent": list(reversed(recent)),
    }
    files = {"data/summary.json": json.dumps(summary, separators=(",", ":")).encode()}
    groups = collections.defaultdict(dict)
    for c, q in calls.items():
        groups[_key(c)][c] = q
    for k, g in groups.items():
        files["data/c/%s.json" % k] = json.dumps(g, separators=(",", ":"), sort_keys=True).encode()
    with open(os.path.join(HERE, "static", "public.html"), "rb") as f:
        files["index.html"] = f.read()
    files[".nojekyll"] = b""
    return files, summary


# ---------------------------------------------------------------- GitHub
class GitHubError(Exception):
    pass


def _gh(token, method, path, body=None):
    req = urllib.request.Request("https://api.github.com" + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None)
    req.add_header("Authorization", "Bearer " + token)
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    req.add_header("User-Agent", "ShackLog")
    if body is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read()).get("message", "")
        except ValueError:
            msg = ""
        return e.code, {"message": msg}
    except (urllib.error.URLError, OSError) as e:
        raise GitHubError("GitHub could not be reached: %s" % getattr(e, "reason", e))


def _check(code, j, what):
    if code >= 300:
        hint = {401: " (the token is wrong or has expired)",
                403: " (the token may not write to this repository: it needs Contents: read and write)",
                404: " (no such repository, or the token cannot see it)"}.get(code, "")
        raise GitHubError("%s: GitHub said %d %s%s" % (what, code, j.get("message", ""), hint))
    return j


def _blob_sha(data):
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def push(repo, token, files, message):
    """Uploads what changed as one commit on the default branch. Returns how many files changed."""
    code, info = _gh(token, "GET", "/repos/%s" % repo)
    info = _check(code, info, "the repository")
    branch = info.get("default_branch") or "main"
    code, ref = _gh(token, "GET", "/repos/%s/git/ref/heads/%s" % (repo, branch))
    if code in (404, 409):                     # an empty repository: the first file makes the branch
        code, j = _gh(token, "PUT", "/repos/%s/contents/.nojekyll" % repo,
                      {"message": "ShackLog: start the site", "content": "", "branch": branch})
        _check(code, j, "the first file")
        code, ref = _gh(token, "GET", "/repos/%s/git/ref/heads/%s" % (repo, branch))
    ref = _check(code, ref, "the branch")
    head = ref["object"]["sha"]
    code, commit = _gh(token, "GET", "/repos/%s/git/commits/%s" % (repo, head))
    commit = _check(code, commit, "the last commit")
    code, tree = _gh(token, "GET", "/repos/%s/git/trees/%s?recursive=1" % (repo, commit["tree"]["sha"]))
    tree = _check(code, tree, "the files")
    have = {t["path"]: t["sha"] for t in tree.get("tree", []) if t.get("type") == "blob"}
    entries = []
    for path, data in sorted(files.items()):
        sha = _blob_sha(data)
        if have.get(path) == sha:
            continue
        code, b = _gh(token, "POST", "/repos/%s/git/blobs" % repo,
                      {"content": base64.b64encode(data).decode(), "encoding": "base64"})
        b = _check(code, b, "uploading " + path)
        entries.append({"path": path, "mode": "100644", "type": "blob", "sha": b["sha"]})
    for path in have:                          # lookup files of calls no longer in the log
        if path.startswith("data/") and path not in files:
            entries.append({"path": path, "mode": "100644", "type": "blob", "sha": None})
    if not entries:
        return 0
    code, nt = _gh(token, "POST", "/repos/%s/git/trees" % repo, {"base_tree": commit["tree"]["sha"], "tree": entries})
    nt = _check(code, nt, "the new file list")
    code, nc = _gh(token, "POST", "/repos/%s/git/commits" % repo, {"message": message, "tree": nt["sha"], "parents": [head]})
    nc = _check(code, nc, "the commit")
    code, j = _gh(token, "PATCH", "/repos/%s/git/refs/heads/%s" % (repo, branch), {"sha": nc["sha"]})
    _check(code, j, "moving the branch")
    return len(entries)


# ---------------------------------------------------------------- running it
def run(why="by hand"):
    repo, token = S.CONF.get("publish_repo", ""), S.CONF.get("publish_token", "")
    if not repo or not token:
        raise ValueError("Publish: set the repository and the token first (Settings, Publish)")
    if not LOCK.acquire(blocking=False):
        raise ValueError("Publish: already running")
    st = status()
    t0 = time.time()
    try:
        files, summ = build(S.CONF.get("publish_title", ""))
        n = push(repo, token, files, "ShackLog: %d contacts, %s" % (summ["total"], summ["updated"]))
        st.update({"t": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()), "ok": True, "changed": n,
                   "contacts": summ["total"], "url": site_url(repo), "error": "", "secs": round(time.time() - t0, 1),
                   "sig": _sig()})
        S.event("info", "publish", "published %d contacts to %s (%d file(s) changed, %s, %.0f s)"
                % (summ["total"], repo, n, why, time.time() - t0))
        return st
    except Exception as e:
        st.update({"t": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()), "ok": False, "error": str(e)})
        S.event("error", "publish", "not published: %s" % e)
        raise
    finally:
        _save_status(st)
        LOCK.release()


def _sig():
    with S.IDX.lock:
        return [len(S.IDX.rows), S.IDX.max_id, S.IDX.loaded]


def loop():
    """Every few minutes (Settings, Publish: every N minutes; 0 = by hand only), when the log has changed."""
    while True:
        time.sleep(60)
        every = S.CONF.get("publish_every", 0)
        if not every or not S.CONF.get("publish_repo") or not S.CONF.get("publish_token"):
            continue
        st = status()
        last = calendar.timegm(time.strptime(st["t"], "%Y-%m-%d %H:%M:%S")) if st.get("t") else 0
        if time.time() - last < every * 60:
            continue
        sig = _sig()
        if st.get("ok") and st.get("sig", [None])[:2] == sig[:2] and time.time() - last < 6 * 3600:
            continue                           # nothing new (and an edit shows up within 6 hours)
        try:
            run("every %d min" % every)
        except Exception:
            pass
