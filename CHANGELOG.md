# Changelog

## 0.5.2 (2026-12-31)
- **RigDeck's test contact (T1EST) is no longer logged.** "Send test to logger" on a RigDeck sends a contact with
  the call T1EST; ShackLog now shows it under Received as "test" and does not add it to the log or QRZ.com.

## 0.5.1 (2026-12-31)
- **QRZ.com deletes work again.** Reading QRZ.com logbook records back (to find the copies to delete when a contact
  is deleted or its call is corrected) always found none, so those copies stayed on QRZ.com. The records came back
  HTML-escaped and were split at each "&". Fixed; Auto fix's QRZ.com clean-up now deletes them.

## 0.5 (2026-12-31)
- **Publish**: a read-only copy of the log on GitHub Pages, for anyone to see with no login. It has a callsign
  lookup, the latest contacts, bands, modes, years, and DXCC entities worked and confirmed. Only call, time, band,
  mode, country, DXCC and confirmed go out. ShackLog writes the files through GitHub's API with a token for that
  one repository; no git needed. After the first upload it sends only what changed, every 15 minutes when the log
  has changed. Settings, Publish; see the guide.

## 0.4.2 (2026-12-31)
- **The page's default port is now 7373** (was 8073; "73" is radio shorthand for best regards). New installs and the
  example settings use it. An existing install keeps the port in its settings; change it on the Settings page (Port).

## 0.4.1 (2026-12-30)
- **Auto fix: no country.**
  - **Country from QRZ.com** (sure fix): when QRZ.com knows the call, it sets the DXCC entity, country, continent,
    zones and award references. Calls with a power or QRP suffix are looked up without it (K4OIW/500MW as K4OIW).
  - **Not known on QRZ.com** (a guess): delete, or leave it.
- **Audit:** /MM and /AM stations get their own "Maritime mobile" section. They are in no DXCC entity, so they are
  no longer listed under "No country".
- **New contacts:** a call with a power or QRP suffix is looked up on QRZ.com without it, when the full call is
  not found.

## 0.4 (2026-12-30)
- **Windows 10 / 11:** `deploy/windows/install.ps1` and `uninstall.ps1`; `winrun.py` starts the server again after
  a Restart or a crash.
  - Tested on Windows 11 with Python 3.15 and MariaDB 11.4: database made from the Settings page, restart, add,
    import, RigDeck-style TCP and UDP sends, undo, backups restored and compared.
  - The installer script itself has not been run yet.
- **Backups without a shell:** mysqldump or mariadb-dump when one is found (the PATH, `[db] mysqldump =` in the
  settings file, the MariaDB / MySQL folders under Program Files). Otherwise ShackLog dumps the log table itself:
  69 s for 280,000 contacts, against 12 s for mysqldump.
- **Fixed:** two contacts ending in the same second and arriving at once (two RigDecks, or TCP and UDP) got the same
  record id, and the second was refused.
- **Database test** gives plain reasons when a login is refused.

## 0.3 (2026-12-30)
- **Settings page** for every setting:
  - the database, with a test;
  - the QRZ.com logbook key and XML login, with a test lookup;
  - the receive port, the RigDeck check window and the web port;
  - the RigDecks;
  - our station.

  Passwords and the key are never sent back to the page. Database and port changes apply after a restart (a
  button on the page).
- **No database yet:** the Settings page creates one. It makes a new database with the log tables
  (`shacklog/schema.sql`, the table layout only) and the login ShackLog uses (SELECT, INSERT, UPDATE, DELETE on
  that database). It does nothing if the database already has a `log` table.
- **A new log:** our station comes from the Settings page, and country names from the country file.
- **QRZ.com XML lookup** fills in new contacts.

## 0.2 (2026-12-30)
- **Writing to the log**, one batch at a time:
  - a journal of each change, with the contact as it was before, so it can be undone;
  - a backup of the log table before the first change each day, and before every auto fix, import and undo.
- **New pages:** Audit, Auto fix, Add, Import, RigDeck feed and Logs.
- **Receiving:** ADIF over UDP and TCP on port 2333, as RigDeck sends it. A contact already in the log (same
  call, band and mode within 2 minutes) is not added again.
- **New contacts filled in.** Uploaded to the QRZ.com logbook.

## 0.1 (2026-12-28)
- **Read only:** Log, Worked before, RigDeck check and Stats, on a MariaDB database.
