# fiche for Home Assistant

## Getting started

1. Install fiche, start it and turn on **Show in sidebar**.
2. Open it and click the import icon in the top right corner.
3. Drop in your exports. The page explains where each provider hides them.

Only admins see fiche. It has no open port and trusts Home Assistant's login.

## Coding agents

Claude Code, Codex and pi keep their sessions on your computer. To send them
over you need SSH access to Home Assistant, for example with the Advanced SSH &
Web Terminal app. Clone the repository on your computer and run:

```sh
./homeassistant/sync.sh
```

It collects new sessions, sends everything in `data/` that changed since last
time and restarts fiche, which imports it. It never deletes anything in Home
Assistant. Another address goes after the script:
`./homeassistant/sync.sh root@192.168.1.10`.

## Your data

The archive lives in fiche's own folder, `/app_configs/<id>_fiche`, where `<id>`
depends on the repository. It is not in `/share`, because every app with access
to that folder could read your chats there.

It is part of the app's backup, so a large archive makes large backups. The
search index is left out and gets rebuilt.

## Development

To try a change before releasing it, run `./homeassistant/build.sh` and copy the
result with `scp -r dist/fiche root@homeassistant.local:/local_apps/`. It shows
up under "Local apps", next to the released version and with its own archive.
