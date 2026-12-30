# Installing ShackLog

ShackLog is a small Python program. It runs as a background service and serves its page on port 8073. You need:

- **A computer that stays on:** Linux (Debian, Ubuntu, Raspberry Pi OS), or Windows 10 / 11.
- **Python 3.9 or newer.**
- **A MariaDB or MySQL database:** an existing log database with ShackLog's table layout, or a new one. It can be on the same computer or
  on another one on your network.

Contents:
- [Linux and Raspberry Pi](#linux-and-raspberry-pi)
- [Windows](#windows)
- [First start: the Settings page](#first-start-the-settings-page)
- [Updating](#updating)
- [Removing](#removing)

---

## Linux and Raspberry Pi

For Debian, Ubuntu and Raspberry Pi OS (on a Pi 4 or newer). The installer uses `apt-get` and systemd. On other
Linux systems, install `python3`, PyMySQL and `mysqldump` with your package tool, then run the same installer.

### 1. A database (skip this if you already have one)
To keep the log on this computer, install MariaDB:
```
sudo apt-get update
sudo apt-get install -y mariadb-server
```
On Debian and Raspberry Pi OS, MariaDB's `root` login works only from the command line, not with a password. The
Settings page needs a login with a password to create the database, so make one now. Pick your own password in
place of `choose-a-password`:
```
sudo mariadb -e "CREATE USER 'admin'@'localhost' IDENTIFIED BY 'choose-a-password'; GRANT ALL ON *.* TO 'admin'@'localhost' WITH GRANT OPTION;"
```
It is used only once, to create the database. You can remove it afterwards with
`sudo mariadb -e "DROP USER 'admin'@'localhost'"`.

### 2. Get ShackLog and install it
```
sudo apt-get install -y git
git clone https://github.com/wrmichael/shacklog.git
cd shacklog
sudo sh deploy/install.sh
```
The installer does the following:
- installs what is missing (`python3`, `python3-pymysql`, `mariadb-client` for backups);
- makes a `shacklog` system user;
- copies the program to `/opt/shacklog`;
- puts a settings file in `/etc/shacklog/shacklog.ini`;
- starts the `shacklog` service, which also starts at boot.

Its state is kept in `/var/lib/shacklog`: the Settings page's settings, the backups, the journal of changes and the
event log.

### 3. Open the page
`http://<this computer's address>:8073/`. On the computer itself: `http://localhost:8073/`.

Go on to [First start](#first-start-the-settings-page).

**Service commands:**
- `sudo systemctl status shacklog`
- `sudo systemctl restart shacklog`
- the program's output: `sudo journalctl -u shacklog -f`

---

## Windows

### 1. Python
Install Python 3.9 or newer from [python.org](https://www.python.org/downloads/windows/). The Microsoft Store
version will not work: ShackLog runs as a background task, and that version cannot be started that way.

### 2. A database (skip this if you already have one)
Install MariaDB from [mariadb.org](https://mariadb.org/download/) (the MSI package). During setup, set a `root`
password and note it: the Settings page uses it once, to create the database.

### 3. Get ShackLog and install it
Download the repository: on GitHub, choose Code, then Download ZIP, and unpack it. Or use `git clone`. Then open
PowerShell **as Administrator** in that folder and run:
```
powershell -ExecutionPolicy Bypass -File deploy\windows\install.ps1
```
The installer does the following:
- copies ShackLog to `C:\Program Files\ShackLog`, with PyMySQL beside it (your Python install is not changed);
- keeps the settings, backups and journal in `C:\ProgramData\ShackLog`, which only Administrators and the system
  can read, because it holds passwords;
- opens ports 8073 (the page) and 2333 (receiving ADIF) in Windows Firewall, for private networks only;
- runs ShackLog at boot as the scheduled task "ShackLog", which starts it again after a restart or a crash.

The program's output is in `C:\ProgramData\ShackLog\state\shacklog.log`.

**Options:**
- `-WebPort 8080` and `-ReceivePort 2334`: other ports.
- `-Python C:\path\to\python.exe`: a particular Python.

**Port 2333 already in use:** if another program on the same PC already receives on port 2333 (for example
another logger), choose another receive port.

**Backups:** these use `mysqldump.exe` (or `mariadb-dump.exe`) when it is found under `C:\Program Files\MariaDB ...`
or `MySQL`. Otherwise ShackLog writes the backup itself, which is slower.

### 4. Open the page
`http://localhost:8073/`, or `http://<this PC's address>:8073/` from other devices.

---

## First start: the Settings page

Open the **Settings** tab.

### Database
**Using an existing log database (MariaDB / MySQL, the layout in [database.md](database.md)):**
1. Enter its host, port (3306), database name, user and password.
2. Press **Test the database**. It should say how many contacts the log holds and whether this login can write.
3. Press **Save**, then **Restart ShackLog**.

Give ShackLog its own login, one that can read and write contacts but not change tables, rather than an admin
login. The "create" step below makes one for a new database. For an existing database, run this once as an admin
(with your own password):
```sql
CREATE USER 'shacklog'@'localhost' IDENTIFIED BY 'another-password';
GRANT SELECT, INSERT, UPDATE, DELETE ON shacklog.* TO 'shacklog'@'localhost';
```
If ShackLog runs on another computer than the database, use `'shacklog'@'%'` in place of `'shacklog'@'localhost'`.
The database server must also accept network connections: MariaDB's `bind-address` setting.

**Starting with no database:**
1. Enter the host (`localhost` if MariaDB is on this computer), port 3306 and a database name, for example
   `shacklog`.
2. Enter the user name and password ShackLog should use, for example `shacklog` and a new password.
3. Open **No database yet? Create one**, and give an admin login: `admin` from step 1 on Linux, or `root` and its
   password on Windows. Keep "also make the login above" ticked.
4. Press **Create the database**.

This makes an empty database with the log tables and ShackLog's own login. It never touches a database that
already has a `log` table. The admin login is not saved. Then press **Restart ShackLog**.

### Our station
Your call, grid, address, zones, position, rig and power. ShackLog puts them on each new contact. If the log
already has contacts logged by another program, its newest one for the same station call is used first.

### QRZ.com (optional)
- **Logbook API key**, from your QRZ.com logbook's settings: new contacts are uploaded to your QRZ.com logbook.
- **Login (callsign) and password:** with a QRZ.com XML data subscription, new contacts are filled in from QRZ.com.
  **Test the login** looks up a call to check it.

### Receiving and RigDecks
- **Receive port:** where RigDecks and other programs send ADIF. 2333 by default; 0 turns it off.
- **RigDecks:** a name and address for each RigDeck. The RigDeck check and RigDeck feed pages read their logs.

### Where settings are kept
| Linux | Windows |
|---|---|
| `/var/lib/shacklog/settings.ini` | `C:\ProgramData\ShackLog\state\settings.ini` |
| over `/etc/shacklog/shacklog.ini` | over `C:\ProgramData\ShackLog\shacklog.ini` |

What the page saves comes first. Passwords and the API key are never shown on the page again: leave those fields
empty to keep them.

---

## Updating
Get the new version (`git pull` in the folder, or a new ZIP), then run the installer again. Settings, backups and
the journal are kept.
- **Linux:** `sudo sh deploy/install.sh`
- **Windows:** PowerShell as Administrator: `powershell -ExecutionPolicy Bypass -File deploy\windows\install.ps1`

## Removing
Removing ShackLog never touches the database or the log in it.

**Linux:**
```
sudo systemctl disable --now shacklog
sudo rm /etc/systemd/system/shacklog.service
sudo rm -r /opt/shacklog
```
`/etc/shacklog` (settings) and `/var/lib/shacklog` (backups, journal) are left. Delete them too if you do not need
them.

**Windows:** PowerShell as Administrator, in the ShackLog folder:
```
powershell -ExecutionPolicy Bypass -File deploy\windows\uninstall.ps1
```
Add `-RemoveData` to delete the settings and backups too.
