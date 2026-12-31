# Using ShackLog

Open `http://<ShackLog's computer>:7373/` in any browser on your network. The line at the top right shows:
- how many contacts the log holds;
- whether ShackLog is receiving, and on which port;
- whether QRZ.com upload and lookup are on;
- any recent errors, with details on the Logs page;
- if the database cannot be reached, the reason, and a pointer to Settings.

Contents:
- [The pages](#the-pages)
- [Sending contacts from RigDeck](#sending-contacts-from-rigdeck)
- [Other programs](#other-programs)
- [How new contacts are filled in](#how-new-contacts-are-filled-in)
- [Backups, undo and restoring](#backups-undo-and-restoring)
- [Moving from another logger](#moving-from-another-logger)
- [Good to know](#good-to-know)

## The pages

**Log**
The newest contacts. Search by call, band, mode and dates. `AC9` finds calls that start with AC9; `*` stands for any
letters, so `*/P` finds portable calls and `K*HP` finds calls that start with K and have HP later. Click a contact to see every field.

**Worked before**
Type a call: every contact with it, and the bands and modes it was worked on.

**RigDeck check**
Reads the log and archive of each RigDeck listed on the Settings page, and looks for each of its contacts in this
log: same call and band, within the minutes set in Settings. Contacts that are missing are listed, with their ADIF,
so they can be imported. Nothing is changed.

**Audit**
Looks through the whole log and only reads; nothing is changed. It finds:
- duplicates;
- calls that are not callsigns, and listener (SWL) numbers;
- frequencies outside their band, and made-up bands;
- odd times, bad grid squares and reports;
- contacts with no country (maritime and aeronautical mobile, /MM and /AM, are listed on their own: they are
  in no DXCC entity).

**Auto fix**
**Look for problems** makes a plan. Nothing is changed until you press **Apply the ticked fixes**.

Sure fixes are ticked:
- contacts logged twice are merged into one, keeping the QSL history and filling empty fields from the other copy;
- a bad band where a correct copy of the contact exists;
- a frequency entered in Hz;
- a band name corrected from the frequency;
- a park reference typed into the call;
- no country, where QRZ.com knows the call (looked up without power or QRP suffixes such as /500MW);
- calls that are not callsigns: deleted, in your QRZ.com logbook too if an API key is set.

Guesses are not ticked:
- a likely typo of a call that is in the log;
- a frequency outside its band;
- a made-up band;
- a call QRZ.com does not know: delete it, or leave it.

Each guess offers its choices; the choice that matches nearby contacts comes first. A backup is made before
anything is changed, and the whole run can be undone on the Logs page.

**Add**
Log a contact by hand.
- **Look up** shows what ShackLog would store, without saving.
- **Log it** saves it.
- Untick **to QRZ.com** to keep it out of your QRZ.com logbook.
- A contact already in the log is not added again: same call, band and mode within 2 minutes.

**Import**
An ADIF file (`.adi`, `.adif`, up to 50 MB).
1. **Check** lists each contact as new, already in the log, or twice in the file.
2. **Add the new ones** adds only the new ones, filled in like any new contact. Untick **to QRZ.com** if they are
   already in your QRZ.com logbook.

A backup is made first, and the whole import can be undone on the Logs page.

**RigDeck feed**
For each RigDeck sending to ShackLog:
- what it has logged since it began sending here;
- which contacts arrived;
- which are in the log, and which program wrote them.

Below that, a field-by-field comparison of how complete ShackLog's records are next to those other programs wrote in the same log.

**Logs**
- Errors, warnings and events.
- **Changes to the log:** every batch of changes (a contact received, added, imported, an auto fix run, an undo),
  each with **Undo**.
- The list of backups.

**Stats**
Contacts by year, band and mode.

**Settings**
Everything: database, QRZ.com, ports, RigDecks, your station. See [install.md](install.md#first-start-the-settings-page).
Database and port changes apply after **Restart ShackLog**.

## Sending contacts from RigDeck
On each RigDeck, go to Settings, Logging, **Send log to**:
- choose **TCP** with a bare ADIF record (or UDP);
- give the address of ShackLog's computer;
- give the port: 2333, or the receive port set on ShackLog's Settings page.

TCP is the better choice: with UDP, a contact that does not arrive is lost without either side knowing.

If contacts were made while ShackLog could not be reached (in the field, or with the computer off), use RigDeck's
**Send unsent** when back. ShackLog skips the ones it already has.

RigDeck's **Send test to logger** sends a contact with the call T1EST. ShackLog shows it on the RigDeck feed page as
"test" and does not add it to the log.

To also see the RigDeck on the RigDeck check and RigDeck feed pages, add it under RigDecks on the Settings page,
with the same address.

## Other programs
Any program that sends ADIF records over UDP or TCP to the receive port can log to ShackLog: one or more records per
packet or connection, each ending in `<EOR>`. So far it has been tested with RigDeck only. The WSJT-X UDP message
format is not read; send plain ADIF.

## How new contacts are filled in
Every new contact is filled in as fully as it can be. The fields come from, in order:

1. **What was sent:** the ADIF record itself, or the form.
2. **QRZ.com**, if a login with an XML subscription is set: name, address, QTH, state, county, grid, position,
   e-mail, QSL manager, DXCC entity and zones.
3. **Your newest earlier contact with the same call**, for whatever is still empty. When the grid is the same, its
   exact position is used too.
4. **The country file** (AD1C's, from country-files.com, fetched weekly): DXCC entity, continent, CQ and ITU zones.

Then ShackLog adds the rest:
- **Your station:** from the newest contact another program logged for the same station call, or from Settings,
  Our station.
- **Award references:** DXCC, WAC, WAS, WAZ, WITUZ, WPX, US counties, VUCC, POTA / SOTA / WWFF.
- **Distance**, and **space weather** from the newest contact another program logged today, if there is one.
- **QSL fields** for each service (QSL, eQSL, LoTW, QRZ.com, HamQTH, HRDLog, Club Log): sent = "Requested".

New contacts carry the program name `ShackLog`.

With a QRZ.com API key, each new contact is then uploaded to your QRZ.com logbook and marked as sent there.

## Publishing a read-only copy

ShackLog can keep a public, read-only copy of the log on GitHub Pages: a web site anyone can open with no login.
Visitors can look up a callsign ("Are you in the log?"), and see the latest contacts, contacts by band, mode and
year, and the DXCC entities worked and confirmed (LoTW or QSL card). Your home network stays closed: ShackLog
sends the files to GitHub, and GitHub serves them.

What goes out: call, date and time (UTC), band, mode, country, DXCC entity, and whether the contact is confirmed.
No names, addresses, e-mail, notes or QSL details. Contacts with no date are left out.

To set it up:

1. On GitHub, make a new **public** repository, for example `log`.
2. In the repository's Settings, Pages: "Deploy from a branch", branch `main`, folder `/ (root)`. (GitHub may
   only offer this after the first publish; come back to it then.)
3. Make a token that can write to that repository only: GitHub, Settings, Developer settings, Personal access
   tokens, **Fine-grained tokens**, Generate new token. Repository access: "Only select repositories", the new
   one. Permissions: **Contents: Read and write**. Copy the token.
4. In ShackLog, Settings, Publish: the repository as `owner/name`, the token, how often (minutes), and a title if
   you want one. Save, then **Publish now**.

The first publish uploads everything and takes a few minutes. After that ShackLog publishes on its own when the
log has changed (every 15 minutes unless you set another number; 0 = only with Publish now), and sends only the
files that changed. The site is at `https://<owner>.github.io/<name>/`. A link with a call on the end,
`https://<owner>.github.io/<name>/#W1AW`, opens with that call looked up.

## Backups, undo and restoring
- **Automatic backups** of the log table go to the backups folder: `/var/lib/shacklog/backups` on Linux,
  `C:\ProgramData\ShackLog\state\backups` on Windows. One is made before the first change each day, and one before
  every import, auto fix and undo. The newest 14 are kept. They are SQL files, compressed with gzip.
- **Undo** (Logs page) puts one batch of changes back as it was: all of it, or, if a contact in it has been deleted
  since, nothing. An undo is a batch too, so it can be undone.
- **Restoring a backup** replaces the whole log table with the one in the backup. Do this only if undo is not
  enough, and stop ShackLog first:
  ```
  gunzip -c log-YYYYMMDD-HHMMSSZ-why.sql.gz | mariadb -u <admin> -p <database>
  ```
  On Windows, unpack the `.gz` file (7-Zip can), then run
  `"C:\Program Files\MariaDB <version>\bin\mariadb.exe" -u root -p <database> < log-....sql`.

These backups cover the log table only. Keep your own full backups of the database as well, for example with
`mysqldump --all-databases`.

## Moving from another logger
**Your old log in a MariaDB or MySQL database with the same layout** ([database.md](database.md)):
1. Point ShackLog at that database (Settings, Database).
2. Both programs can then be used on the same log. ShackLog sees contacts the other program adds within 30 seconds.
3. Move your RigDecks and other senders to ShackLog one at a time, and watch the RigDeck feed page.

**Any other logger:**
1. Create a new database on the Settings page.
2. Export the log to ADIF in the old program.
3. Import the file on the Import page.

For a large log, do this before you enter the QRZ.com login and key. Then the import does not look up every contact
on QRZ.com or upload them all. Imports of a few thousand contacts at once have not been tested yet.

**Not done by ShackLog:** uploads to LoTW, eQSL, HamQTH, HRDLog and Club Log. New contacts are marked "Requested"
for those, but not sent.

## Good to know
- **No login:** anyone who can reach the page can change the log. Keep it on your home network.
- **Memory:** ShackLog keeps the call, band, mode and time of every contact in memory, about 150 MB for 280,000
  contacts. It adds new contacts every 30 seconds and reloads everything every 10 minutes, so changes made by
  other programs show up within 30 seconds.
- **Times are UTC** everywhere.
- **Problems:** look at the Logs page first.
  - Linux: `sudo journalctl -u shacklog -n 100`
  - Windows: `C:\ProgramData\ShackLog\state\shacklog.log`
