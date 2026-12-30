#!/bin/sh
set -e
cd "$(dirname "$0")/.."
agent="$HOME/Library/LaunchAgents/fiche.sync.plist"
units="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
mac() { [ "$(uname)" = Darwin ]; }
script=etl/sync.sh
desktop=""
host=""
[ $# -gt 0 ] || set -- ""
for option; do case "$option" in
  remove)
    if mac; then
      launchctl bootout "gui/$(id -u)/fiche.sync" 2>/dev/null || true
      rm -f "$agent"
    else
      systemctl --user disable --now fiche-sync.timer 2>/dev/null || true
      rm -f "$units/fiche-sync.service" "$units/fiche-sync.timer"
      systemctl --user daemon-reload
    fi
    echo "fiche no longer syncs by itself"
    exit ;;
  "") ;;
  --desktop) desktop="$option" ;;
  --ha) script=homeassistant/sync.sh ;;
  --ha=?*) script=homeassistant/sync.sh; host="${option#--ha=}" ;;
  *) echo "usage: $0 [--desktop] [--ha[=user@host]] | remove" >&2; exit 1 ;;
esac; done
if mac; then
  xml() { printf %s "$1" | sed 's/&/\&amp;/g; s/</\&lt;/g'; }
  mkdir -p "$(dirname "$agent")" "$HOME/Library/Logs"
  cat > "$agent" <<END
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>fiche.sync</string>
  <key>ProgramArguments</key><array><string>/bin/sh</string><string>$(xml "$PWD/$script")</string>${desktop:+<string>$desktop</string>}${host:+<string>$(xml "$host")</string>}</array>
  <key>EnvironmentVariables</key><dict><key>PORT</key><string>${PORT:-4747}</string></dict>
  <key>StartInterval</key><integer>3600</integer>
  <key>RunAtLoad</key><true/>
  <key>StandardOutPath</key><string>$HOME/Library/Logs/fiche.log</string>
  <key>StandardErrorPath</key><string>$HOME/Library/Logs/fiche.log</string>
</dict>
</plist>
END
  launchctl bootout "gui/$(id -u)/fiche.sync" 2>/dev/null || true
  launchctl bootstrap "gui/$(id -u)" "$agent"
  echo "syncing every hour, the log is in ~/Library/Logs/fiche.log"
else
  path="$(printf %s "$PWD/$script" | sed 's/%/%%/g')"
  mkdir -p "$units"
  cat > "$units/fiche-sync.service" <<END
[Service]
Type=oneshot
Environment=PORT=${PORT:-4747}
ExecStart=/bin/sh "$path" $desktop $host
END
  cat > "$units/fiche-sync.timer" <<END
[Timer]
OnCalendar=hourly
Persistent=true
[Install]
WantedBy=timers.target
END
  systemctl --user daemon-reload
  systemctl --user enable --now fiche-sync.timer
  echo "syncing every hour, see journalctl --user -u fiche-sync"
fi
