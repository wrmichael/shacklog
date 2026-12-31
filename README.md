# ShackLog

A ham radio logbook that runs in your web browser. ShackLog runs on a computer at home, such as a Linux box, a
Raspberry Pi or a Windows PC, and every phone, tablet and PC on your network can use the same log.

It keeps the log in a MariaDB or MySQL database. If you have no database yet, ShackLog makes one for you. It can
also work on an existing log database with the same table layout ([docs/database.md](docs/database.md)), next to
the program that made it.

It was written for [RigDeck](https://github.com/wrmichael/RigDeck) stations, which send each contact to ShackLog
as it is logged, but it works as a logbook on its own too.

## What it does
- **Log**: search by call, band, mode and date; see everything about a contact.
- **Worked before**: has this call been worked, and on which bands and modes.
- **Add a contact by hand**, or **import an ADIF file**. The import first shows which contacts are new, which are
  already in the log and which are in the file twice, then adds only the new ones.
- **Receives contacts as they are logged**: ADIF over UDP or TCP, on port 2333. RigDeck's "Send log to"
  works with it. A contact that is already in the log is not added twice.
- **Fills in new contacts**: name, QTH, grid, country, zones, award references (DXCC, WAS, WAZ, WPX,
  VUCC, counties, POTA ...), distance. It uses a QRZ.com XML lookup if you have a QRZ.com subscription, else your
  earlier contact with the same call, else the country file from country-files.com.
- **Uploads new contacts to your QRZ.com logbook**, if you give it your logbook API key.
- **Audit and Auto fix**: finds duplicates, bad calls, wrong bands, frequencies outside their band, odd times and
  grids. Auto fix shows a plan first. Sure fixes are ticked; guesses are not, and each comes with its choices.
- **RigDeck check and RigDeck feed**: compare each RigDeck's own log with what reached the logbook, and save what
  is missing as ADIF.
- **Publish a read-only copy for anyone to see**, with no login: a small web site on GitHub Pages where people
  look themselves up, and see the latest contacts, bands, modes and DXCC entities. Only call, time, band, mode,
  country and confirmed go out, and nothing at home is opened to the internet.
- **Stats**, and a **Logs** page: errors, and every change made to the log, each with an Undo button.
- **Settings page** for everything: the database, QRZ.com, ports, your RigDecks and your station.

## Your log is safe
- ShackLog **never changes the database's tables**: it only reads, adds, changes and deletes contacts.
- **Before the first change each day**, and before every import, auto fix or undo, it saves a backup of the log
  table. The newest 14 backups are kept.
- **Every change is written to a journal** with the contact as it was before, so any batch of changes can be undone
  from the Logs page.
- Even so, **make your own full backup of the database before you first use it** on a log you care about.

## Get started
1. **Install**: see [docs/install.md](docs/install.md) for Linux, Raspberry Pi and Windows.
2. **Open the page**: `http://<that computer's address>:7373/`.
3. **Settings tab**: give it your database, or have it create one. Add your station, your QRZ.com details (if any)
   and your RigDecks.
4. **Read [docs/guide.md](docs/guide.md)** for each page, RigDeck setup, backups and moving from another logger.

## What it runs on
- **Python 3.9 or newer**, plus PyMySQL, which the installers fetch.
- **A database:** MariaDB or MySQL, on the same computer or another one.
- **Memory:** about 150 MB with a 280,000-contact log.

Tested so far:
- Debian 11 with MariaDB 10.6, as the main logbook since December 2026.
- Windows 11 with Python 3.15 and MariaDB 11.4.

Not tested yet:
- Raspberry Pi. It should run on a Pi 4 or newer with Raspberry Pi OS; the Linux installer is the one to use.
- MySQL.
- The Windows installer script.

Reports welcome.

**The page has no login.** Anyone who can reach it can read and change the log, so keep it on your home network
and do not open its ports to the internet.

## Not done (yet)
- Uploads to LoTW, eQSL, HamQTH, HRDLog and Club Log. ShackLog marks new contacts "Requested" for them, but does
  not send them.
- SQLite or other database types. ShackLog needs MariaDB or MySQL. With a log kept elsewhere, export it to ADIF and
  import that file into a new ShackLog database.

## More
- [docs/install.md](docs/install.md): installing, updating and removing.
- [docs/guide.md](docs/guide.md): using it.
- [docs/database.md](docs/database.md): the database layout, as ShackLog reads and writes it.
- [CHANGELOG.md](CHANGELOG.md): versions.

## License
MIT: see [LICENSE](LICENSE).
