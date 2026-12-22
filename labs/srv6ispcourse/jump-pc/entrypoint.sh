#!/bin/sh
set -e
mkdir -p /run/sshd
if [ -f /home/cave/.ssh/authorized_keys ]; then
  chmod 700 /home/cave/.ssh 2>/dev/null || true
  chmod 600 /home/cave/.ssh/authorized_keys 2>/dev/null || true
fi
exec /usr/sbin/sshd -D -e
