"""ShackLog on Windows: runs server.py and starts it again when it stops with an error or for a restart (the
Settings page's Restart button), as systemd does on Linux. Output goes to ShackLog's state folder, shacklog.log.
Started at boot by the "ShackLog" scheduled task (deploy/windows/install.ps1)."""
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "ShackLog")
STATE = os.environ.get("SHACKLOG_STATE", os.path.join(BASE, "state"))
LOG = os.path.join(STATE, "shacklog.log")


def python_exe():
    """python.exe next to the pythonw.exe this runs under (the server's output is wanted)."""
    exe = sys.executable
    d, n = os.path.split(exe)
    if n.lower() == "pythonw.exe" and os.path.exists(os.path.join(d, "python.exe")):
        return os.path.join(d, "python.exe")
    return exe


def main():
    os.makedirs(STATE, exist_ok=True)
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    fails = 0
    while True:
        if os.path.exists(LOG) and os.path.getsize(LOG) > 5 << 20:
            os.replace(LOG, LOG + ".1")
        t0 = time.time()
        with open(LOG, "ab") as out:
            out.write(("%s winrun: starting ShackLog\r\n" % time.strftime("%Y-%m-%d %H:%M:%S")).encode())
            out.flush()
            rc = subprocess.call([python_exe(), os.path.join(HERE, "server.py")], stdout=out, stderr=subprocess.STDOUT,
                                 cwd=HERE, env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            out.write(("%s winrun: ShackLog stopped (%d)\r\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), rc)).encode())
        if rc == 0:
            return 0
        fails = fails + 1 if time.time() - t0 < 60 else 0       # failing at once again and again: wait longer
        time.sleep(5 if rc == 75 or fails < 3 else 60)


if __name__ == "__main__":
    sys.exit(main())
