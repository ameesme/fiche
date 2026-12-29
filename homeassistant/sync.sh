#!/bin/sh
set -e
cd "$(dirname "$0")/.."
host="${1:-root@homeassistant.local}"
target=/app_configs/local_fiche
./sync.sh
touch data/.pushing
[ -e data/.pushed ] && newer=yes || newer=""
(cd data && find . -type f ! -name '.*' ! -name '*.part' ${newer:+-newercm .pushed}) > data/.list
echo "sending $(wc -l < data/.list | tr -d ' ') files to $host"
if [ -s data/.list ]; then
  # Home Assistant has a small tar that only reads long names in the gnu format
  COPYFILE_DISABLE=1 tar --no-xattrs --format gnutar -czf - -C data -T data/.list | ssh "$host" "tar -xzf - -C $target && ha apps restart local_fiche"
fi
mv data/.pushing data/.pushed
