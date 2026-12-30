# Database layout

ShackLog keeps the log in a MariaDB or MySQL database with two tables, `log` (one row per contact) and
`informations`. The Settings page creates them from [`shacklog/schema.sql`](../shacklog/schema.sql). ShackLog never
changes the tables; it only reads, adds, changes and deletes rows.

## Notes
- Key: (mode, qsodate, band, callsign); `qsoid` is unique, made from the contact's end time (yyyyMMddHHmmss + 3
  digits of milliseconds, e.g. 20261228154002653).
- Times are UTC. `freq` is in kHz (7075.103).
- `qsoconfirmations`: JSON list, one entry per service: CT = QSL, EQSL, LOTW, QRZCOM, HAMQTH, HRDLOG, CLUBLOG;
  S / R = sent / received (Yes, No, Requested ...); SV / RV = how (Electronic ...); SD = sent date (ISO, UTC);
  EXT = extra.
- `contactreferences`: JSON list of award references: AC = DXCC, VUCC, WAC, WAS, WAZ, WITUZ, WPX, USA-CA (county),
  POTA ...; R = the reference; G = group.
- `programid`: the program that logged the contact; `ShackLog` for ShackLog's own.

## Tables

```sql
CREATE TABLE `informations` (
  `programname` varchar(50) NOT NULL,
  `programversion` varchar(50) NOT NULL DEFAULT '',
  `dbversion` int(11) NOT NULL DEFAULT 0
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb3

CREATE TABLE `log` (
  `qsoid` bigint(17) NOT NULL,
  `callsign` varchar(50) NOT NULL,
  `band` varchar(10) NOT NULL,
  `mode` varchar(30) NOT NULL,
  `qsodate` datetime NOT NULL,
  `address` varchar(500) DEFAULT '',
  `arrlsect` varchar(50) DEFAULT '',
  `age` decimal(18,3) DEFAULT NULL,
  `aindex` decimal(18,3) DEFAULT NULL,
  `antaz` decimal(18,3) DEFAULT NULL,
  `antel` decimal(18,3) DEFAULT NULL,
  `antpath` varchar(50) DEFAULT '',
  `antenna` varchar(100) DEFAULT '',
  `arrlcheck` varchar(50) DEFAULT '',
  `bandrx` varchar(10) DEFAULT '',
  `callsignurl` varchar(300) DEFAULT '',
  `class` varchar(50) DEFAULT '',
  `cnty` varchar(200) DEFAULT '',
  `comment` varchar(500) DEFAULT '',
  `cont` varchar(2) DEFAULT '',
  `contactassociations` varchar(500) DEFAULT '',
  `contactedop` varchar(50) DEFAULT '',
  `contactreferences` longtext DEFAULT NULL,
  `contestid` varchar(50) DEFAULT '',
  `country` varchar(100) DEFAULT '',
  `cqzone` int(11) DEFAULT NULL,
  `distance` decimal(18,3) DEFAULT NULL,
  `dxcc` int(11) NOT NULL DEFAULT 0,
  `eqcall` varchar(50) DEFAULT NULL,
  `email` varchar(100) DEFAULT '',
  `forceinit` int(11) DEFAULT 0,
  `freq` decimal(18,3) NOT NULL DEFAULT 0.000,
  `freqrx` decimal(18,3) NOT NULL DEFAULT 0.000,
  `gridsquare` varchar(10) DEFAULT '',
  `ituzone` int(11) DEFAULT NULL,
  `kindex` decimal(18,3) DEFAULT NULL,
  `lat` decimal(18,10) DEFAULT NULL,
  `lon` decimal(18,10) DEFAULT NULL,
  `maxbursts` decimal(18,3) DEFAULT NULL,
  `msshower` varchar(50) DEFAULT '',
  `myassociations` varchar(500) DEFAULT '',
  `mydxcc` int(11) DEFAULT NULL,
  `mylat` decimal(18,10) DEFAULT NULL,
  `mylon` decimal(18,10) DEFAULT NULL,
  `mycity` varchar(100) DEFAULT '',
  `mycnty` varchar(200) DEFAULT '',
  `mycountry` varchar(100) DEFAULT '',
  `mycqzone` int(11) DEFAULT NULL,
  `mygridsquare` varchar(10) DEFAULT '',
  `myituZone` int(11) DEFAULT NULL,
  `myname` varchar(300) DEFAULT '',
  `mypostalcode` varchar(50) DEFAULT '',
  `myreferences` longtext DEFAULT NULL,
  `myrig` varchar(300) DEFAULT '',
  `mysig` varchar(300) DEFAULT '',
  `mysiginfo` varchar(300) DEFAULT '',
  `mystate` varchar(200) DEFAULT '',
  `mystreet` varchar(200) DEFAULT '',
  `name` varchar(300) DEFAULT '',
  `notes` varchar(2000) DEFAULT '',
  `nrbursts` decimal(18,3) DEFAULT NULL,
  `nrpings` decimal(18,3) DEFAULT NULL,
  `operator` varchar(50) DEFAULT '',
  `ownercallsign` varchar(50) DEFAULT '',
  `pfx` varchar(50) DEFAULT '',
  `precedence` varchar(50) DEFAULT '',
  `programid` varchar(50) DEFAULT '',
  `programversion` varchar(50) DEFAULT '',
  `propmode` varchar(50) DEFAULT '',
  `qslmsg` varchar(300) DEFAULT '',
  `qslvia` varchar(300) DEFAULT '',
  `qsocomplete` varchar(50) DEFAULT '',
  `qsoconfirmations` longtext DEFAULT NULL,
  `qsoenddate` datetime DEFAULT NULL,
  `qsorandom` int(11) NOT NULL DEFAULT 1,
  `qth` varchar(300) DEFAULT '',
  `rstrcvd` varchar(10) DEFAULT '',
  `rstsent` varchar(10) DEFAULT '',
  `rxpwr` decimal(18,3) DEFAULT NULL,
  `satelliteqso` int(11) DEFAULT 0,
  `satmode` varchar(50) DEFAULT '',
  `satname` varchar(300) DEFAULT '',
  `sfi` decimal(18,3) DEFAULT NULL,
  `sig` varchar(300) DEFAULT '',
  `siginfo` varchar(300) DEFAULT '',
  `stationcallsign` varchar(50) NOT NULL,
  `srx` decimal(18,3) DEFAULT NULL,
  `srxstring` varchar(50) DEFAULT '',
  `state` varchar(200) DEFAULT '',
  `stx` decimal(18,3) DEFAULT NULL,
  `stxstring` varchar(50) DEFAULT '',
  `swl` int(11) DEFAULT 0,
  `txpwr` decimal(18,3) DEFAULT NULL,
  `mufday` decimal(18,3) DEFAULT 0.000,
  `reliability` decimal(18,3) DEFAULT 0.000,
  `signaltonoiseratio` decimal(18,3) DEFAULT 0.000,
  `sunspots` int(11) DEFAULT 0,
  PRIMARY KEY (`mode`,`qsodate`,`band`,`callsign`),
  UNIQUE KEY `QsoId_UNIQUE` (`qsoid`),
  KEY `log_qsodate_IDX` (`qsodate`) USING BTREE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb3
```
