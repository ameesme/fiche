#!/bin/sh
set -e
cd "$(dirname "$0")/.."
host="${1:-root@homeassistant.local}"
target="$(ssh "$host" 'ls -d /app_configs/*_fiche')"
[ "$(echo "$target" | wc -l)" -eq 1 ] || { echo "more than one fiche on $host:" "$target" >&2; exit 1; }
./etl/sync.sh
touch data/.pushing
[ -e data/.pushed ] && newer=yes || newer=""
(cd data && find . -type f ! -name '.*' ! -name '*.part' ${newer:+-newercm .pushed}) > data/.list
echo "sending $(wc -l < data/.list | tr -d ' ') files to $host"
if [ -s data/.list ]; then
  # Home Assistant has a small tar that only reads long names in the gnu format
  COPYFILE_DISABLE=1 tar --no-xattrs --format gnutar -czf - -C data -T data/.list | ssh "$host" "tar -xzf - -C $target && ha apps restart ${target##*/}"
fi
mv data/.pushing data/.pushed
