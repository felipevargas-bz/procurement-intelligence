#!/bin/sh
set -eu
cd /patches
set --
while IFS= read -r package; do
    name=${package%%=*}
    if [ "$(dpkg-query -W -f '${db:Status-Status}' "$name" 2>/dev/null || :)" = installed ]; then
        set -- "$@" "$package"
    fi
done < bookworm.lock
apt-get update -qq
apt-get install -y --only-upgrade --no-install-recommends "$@"
rm -rf /var/lib/apt/lists/*
