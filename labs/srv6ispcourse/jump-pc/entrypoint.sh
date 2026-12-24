#!/bin/sh
set -e
mkdir -p /run/sshd
if [ -f /home/cave/.ssh/authorized_keys ]; then
  chmod 700 /home/cave/.ssh 2>/dev/null || true
  chmod 600 /home/cave/.ssh/authorized_keys 2>/dev/null || true
fi
# Start rsyslog first so /dev/log exists before sshd logs to syslog.
rsyslogd -n -i /run/rsyslogd.pid &
i=0
while [ ! -S /dev/log ] && [ "$i" -lt 50 ]; do
  sleep 0.1
  i=$((i + 1))
done
# Advertise LLDP on all interfaces (including the link to OSL-CORE1-SW).
mkdir -p /run/lldpd
/usr/sbin/lldpd || true
exec /usr/sbin/sshd -D
