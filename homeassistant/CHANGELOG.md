# Changelog

## 0.1.7

- fiche moved to `amaranthstudio-com/fiche` on GitHub, and its image moved along.

## 0.1.6

- `./etl/schedule.sh --ha` also sends new chats to Home Assistant every hour.
- fiche picks up what `./homeassistant/sync.sh` sends without a restart.
- Chats are still collected when Home Assistant is out of reach, and sent later.

## 0.1.5

- `./etl/sync.sh --desktop` also collects recently opened chats from the Claude
  and ChatGPT desktop apps, and Cowork sessions.
- `./etl/schedule.sh` runs the sync every hour on macOS and Linux.
- Part of a chat from a desktop app adds to a full export and never replaces it.

The index is rebuilt once after this update.

## 0.1.4

- Searching for a single letter is much faster.
- Uses less memory while importing and when opening long sessions.
- Files that could not be read for a moment are tried again.
- Chats in an unknown format are reported instead of skipped silently.
- Uploads report what they added, and refused files say why.
- Shows progress while the index is rebuilt, and rebuilds a damaged one.
- Stops right away instead of after ten seconds.
- Searching for only `-word` lists every chat without it.

The index is rebuilt once after this update.

## 0.1.3

- `sync.sh` moved to `etl/sync.sh`. Nothing else changes.

## 0.1.2

- New logo, also in the browser tab.

## 0.1.1

- One bar on top: search, result count and import. The search field takes all
  the room that is left.

## 0.1.0

First release.
