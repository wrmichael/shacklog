#!/bin/sh
# Install or update ShackLog on the database server (Debian), as root, from the repo folder.
set -e
# Needs python3, PyMySQL and mysqldump (backups of the log table before writes). PyMySQL may also be copied to
# /opt/shacklog/vendor/pymysql instead of the system package.
command -v python3 >/dev/null || apt-get install -y python3
command -v mysqldump >/dev/null || apt-get install -y mariadb-client
[ -d /opt/shacklog/vendor/pymysql ] || python3 -c "import pymysql" 2>/dev/null || apt-get install -y python3-pymysql
id shacklog >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin shacklog
mkdir -p /opt/shacklog/static /etc/shacklog
cp shacklog/*.py shacklog/schema.sql /opt/shacklog/
cp shacklog/static/index.html /opt/shacklog/static/
[ -f /etc/shacklog/shacklog.ini ] || cp config.example.ini /etc/shacklog/shacklog.ini
# the database login: here, or set on the Settings page (which can also create the database)
[ -f /etc/shacklog/db.cnf ] || printf '[client]\n' > /etc/shacklog/db.cnf
chown root:shacklog /etc/shacklog/db.cnf /etc/shacklog/shacklog.ini
chmod 640 /etc/shacklog/db.cnf /etc/shacklog/shacklog.ini
cp deploy/shacklog.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable shacklog
systemctl restart shacklog
sleep 2
systemctl --no-pager status shacklog | head -5
