#!/bin/sh
set -e
cd "$(dirname "$0")/.."
# cp -c clones on APFS, so copies take no space until the original changes or is pruned
copy() {
  [ -d "$1" ] || return 0
  (cd "$1" && find . -type f \( -name '*.jsonl' -o -name '*.jsonl.zst' -o -path '*/tool-results/*' \)) | while IFS= read -r file; do
    target="data/agents/$2/$file"
    [ -e "$target" ] && [ ! "$1/$file" -nt "$target" ] && continue
    mkdir -p "$(dirname "$target")"
    cp -cp "$1/$file" "$target.part" 2>/dev/null || cp -p "$1/$file" "$target.part" || { echo "failed: $1/$file" >&2; continue; }
    if [ -e "$target" ] && [ "$(wc -c < "$target.part")" -lt "$(wc -c < "$target")" ]; then
      case "$target" in *.jsonl.zst) end=.jsonl.zst ;; *.jsonl) end=.jsonl ;; *) end="" ;; esac
      mv "$target" "${target%"$end"}.$(date +%s)$end"
    fi
    mv "$target.part" "$target"
  done
  echo "$2: $(find "data/agents/$2" -type f | wc -l | tr -d ' ') files"
}
copy ~/.claude/projects claude-code
copy ~/.codex/sessions codex
copy ~/.codex/archived_sessions codex-archived
copy ~/.pi/agent/sessions pi
if [ "$1" = "--desktop" ]; then
  for app in "$HOME/Library/Application Support/Claude" "$HOME/.config/Claude"; do
    [ -d "$app/local-agent-mode-sessions" ] || continue
    find "$app/local-agent-mode-sessions" -type d -path '*/.claude/projects' -prune | while IFS= read -r folder; do copy "$folder" claude-cowork; done | tail -n 1
  done
  python3 etl/desktop.py || echo "the desktop apps were skipped, this needs python3" >&2
fi
curl -fsS -X POST -H 'X-Fiche: 1' "http://localhost:${PORT:-4747}/api/scan" >/dev/null 2>&1 || echo "fiche is not running, the next start picks these up"
