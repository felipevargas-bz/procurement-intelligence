#!/bin/sh
set -eu

if ! freshclam --config-file=/opt/scanner/freshclam.conf; then
    if [ ! -f /var/lib/clamav/daily.cvd ] && [ ! -f /var/lib/clamav/daily.cld ]; then
        exit 1
    fi
fi
freshclam --daemon --daemon-notify=/opt/scanner/clamd.conf --config-file=/opt/scanner/freshclam.conf &
exec clamd --config-file=/opt/scanner/clamd.conf
