#!/bin/sh
set -e
cd "$(dirname "$0")/.."
desktop=""
[ "$1" != "--desktop" ] || { desktop="$1"; shift; }
host="${1:-root@homeassistant.local}"
# without these a connection lost during sleep would block every later run
remote() { ssh -o ConnectTimeout=10 -o ServerAliveInterval=15 "$@"; }
./etl/sync.sh $desktop
target="$(remote "$host" 'ls -d /app_configs/*_fiche')"
[ "$(echo "$target" | wc -l)" -eq 1 ] || { echo "more than one fiche on $host:" "$target" >&2; exit 1; }
app="${target##*/}"
pushed="data/.pushed-$(echo "$host-$app" | tr -c 'A-Za-z0-9_.\n-' '-')"
# an empty app folder means a fresh install, so it needs everything
[ -n "$(remote "$host" "ls $target")" ] || rm -f "$pushed"
rm -f data/.failed
touch data/.pushing
[ -e "$pushed" ] && newer=yes || newer=""
(cd data && find . -type f ! -name '.*' ! -name '*.part' ${newer:+-newercm "../$pushed"}) > data/.list
echo "sending $(wc -l < data/.list | tr -d ' ') files to $host"
if [ -s data/.list ]; then
  # Home Assistant has a small tar that only reads long names in the gnu format
  tar --version | grep -q bsdtar && format=gnutar || format=gnu
  { COPYFILE_DISABLE=1 tar --no-xattrs --format "$format" -czf - -C data -T data/.list || touch data/.failed; } | remote "$host" "tar -xzf - -C $target && touch $target/.scan"
fi
[ ! -e data/.failed ] || { echo "not everything was sent, the next run tries again" >&2; exit 1; }
mv data/.pushing "$pushed"
