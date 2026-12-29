#!/bin/sh
set -e
cd "$(dirname "$0")/.."
host="${1:-root@homeassistant.local}"
target="$(ssh "$host" 'ls -d /app_configs/*_fiche')"
[ "$(echo "$target" | wc -l)" -eq 1 ] || { echo "more than one fiche on $host:" "$target" >&2; exit 1; }
app="${target##*/}"
pushed="data/.pushed-$(echo "$host-$app" | tr -c 'A-Za-z0-9_.\n-' '-')"
./etl/sync.sh
# an empty app folder means a fresh install, so it needs everything
[ -n "$(ssh "$host" "ls $target")" ] || rm -f "$pushed"
rm -f data/.failed
touch data/.pushing
[ -e "$pushed" ] && newer=yes || newer=""
(cd data && find . -type f ! -name '.*' ! -name '*.part' ${newer:+-newercm "../$pushed"}) > data/.list
echo "sending $(wc -l < data/.list | tr -d ' ') files to $host"
if [ -s data/.list ]; then
  # Home Assistant has a small tar that only reads long names in the gnu format
  tar --version | grep -q bsdtar && format=gnutar || format=gnu
  { COPYFILE_DISABLE=1 tar --no-xattrs --format "$format" -czf - -C data -T data/.list || touch data/.failed; } | ssh "$host" "tar -xzf - -C $target && ha apps restart $app"
fi
[ ! -e data/.failed ] || { echo "not everything was sent, the next run tries again" >&2; exit 1; }
mv data/.pushing "$pushed"
