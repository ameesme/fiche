# fiche for Home Assistant

1. Run `./homeassistant/build.sh`. It gathers everything the app needs in `dist/fiche`.
2. Copy it over: `scp -r dist/fiche root@homeassistant.local:/local_apps/`.
3. In Home Assistant: Settings, Apps, Install app, reload, pick fiche under "Local apps" and install. Turn on "Show in sidebar".
4. Run `./homeassistant/sync.sh` to send the archive. It copies new sessions first, then sends what changed since last time and restarts the app, which imports it.

After a code change, repeat 1 and 2 and press Rebuild on the app's page. Another address goes after the script: `./homeassistant/sync.sh root@192.168.1.10`.

The archive lives in `/app_configs/local_fiche`, not in `/share`, because every app with access to `/share` could read it there. It is part of the app's backup, the index is not.

Opened from the sidebar, fiche trusts Home Assistant's login and only admins see it. There is no open port.
