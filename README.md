<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/logo-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/logo.svg">
  <img alt="fiche" src="docs/logo.svg" width="260">
</picture>

> Self-hosted archive for all your AI chats and coding agents, searchable instantly.

fiche brings Claude, ChatGPT, Grok, DeepSeek, Gemini, Claude Code, Codex and pi
together in one archive on your own machine. It reads their full exports as they
are and finds any line in a fraction of a second.

![fiche in a browser and on a phone](docs/screenshot.png)

## Getting started

```sh
docker compose up -d --build
```

Open http://localhost:4747, click the import icon in the top right corner and
drop in an export. The import page explains where each provider hides the
button for it.

### Home Assistant

fiche also runs as an app with a sidebar panel, behind Home Assistant's own
login.

[![Add the fiche repository to your Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Famaranthstudio-com%2Ffiche)

Add the repository with the button, then install **fiche** from the app store.
[The app's documentation](homeassistant/DOCS.md) covers sending your coding
agents' sessions to it.

## How it works

### Files

`data/` is the archive. It holds the exports exactly as you got them, zips stay
zipped. Back up this folder and you have everything.

The search index is made from those files and can be thrown away. Delete the
`index` volume and the next start builds it again.

### Importing

Upload in the browser, or put files anywhere under `data/` and hit Scan.

| Source | You need |
| --- | --- |
| Claude | every zip from the export |
| Claude Code, Codex, pi | `./etl/sync.sh` |
| Claude and ChatGPT desktop apps | `./etl/sync.sh --desktop` |
| ChatGPT | the export zip or zips |
| DeepSeek | the export zip, old and v3 layout |
| Grok | the export zip |
| Gemini | Google Takeout, My Activity, Gemini Apps, as JSON |

A newer export updates the chats you already have. Chats that are missing from
it, because you deleted them at the provider, stay in the archive.

### Coding agents

```sh
./etl/sync.sh
```

This copies the sessions of Claude Code, Codex and pi from your home folder to
`data/`. Run it regularly: Claude Code deletes sessions after 30 days by
default. When a session gets shorter at the source, the longer
copy stays in the archive as a chat of its own.

### Desktop apps

```sh
./etl/sync.sh --desktop
```

This also reads what the Claude and ChatGPT desktop apps left on your disk, on
macOS and Linux: Cowork sessions, and the chats in the apps' own caches. It
makes no requests to either provider and does not touch your login. It needs
Python 3.9 or newer.

Those caches hold only chats you opened recently, and of a long Claude chat
often just the last part. Every run adds to the archive what the last one did
not have, so an hourly run keeps most of what you open. A full export is still
the only way to get everything, and is never replaced by a shorter copy from an
app. Temporary chats are skipped.

The caches are undocumented, so an update of either app can break this.

### Every hour

```sh
./etl/schedule.sh --desktop
./etl/schedule.sh remove
```

Uses launchd on macOS and a systemd user timer on Linux. Leave out `--desktop`
to sync only the coding agents. The macOS log is `~/Library/Logs/fiche.log`.

This fills the archive on your computer only. Add `--ha` to also send
everything new to Home Assistant, see [its documentation](homeassistant/DOCS.md#coding-agents).

### Searching

<img src="docs/search.png" alt="Searching for sourdough in fiche" width="380" align="right">

| Type | Finds |
| --- | --- |
| `docker compose` | messages with both words |
| `dock` | docker, dockerfile, docking |
| `"exact phrase"` | those words in that order |
| `docker -podman` | chats that never mention podman |

Tool calls, thinking and subagents are left out until you tick **Tool calls**.
In a chat they sit collapsed at the spot where they happened.

### Filtering

Tick months, projects, models, sources or sizes in the sidebar. Ticks in one
list widen the result, ticks in different lists narrow it down. Click the name
of a month to jump there instead.

<br clear="right">

### On a phone

The same archive in one column. Months become a strip along the top, and the
filters open from the bar at the bottom.

### Keyboard

| | |
| --- | --- |
| <kbd>/</kbd> | go to search |
| <kbd>↓</kbd> | from search to the first result |
| <kbd>↑</kbd> <kbd>↓</kbd> <kbd>Home</kbd> <kbd>End</kbd> | move through a list |
| <kbd>Space</kbd> | tick a filter |
| <kbd>Enter</kbd> | open a chat |
| <kbd>n</kbd> <kbd>p</kbd> | next and previous hit in a chat |
| <kbd>Esc</kbd> | back to the list |

The borders between columns can be dragged. Double-click one, or press
<kbd>Enter</kbd> on it, to reset it.

## Privacy

Nothing leaves your machine. fiche makes no requests to the outside, and by
default only answers on `localhost`.

There is no login, so keep it off the public internet. To open it under another
hostname, publish the port in `compose.yaml` and set
`HOSTS=localhost,127.0.0.1,your.host` under `environment`.

## How it is made

About 1,500 lines of Python and 700 of JavaScript. No dependencies: only
Python's standard library, SQLite's full text search and plain JavaScript. No
framework, no build step.

| Path | Does |
| --- | --- |
| `etl/sync.sh` | collects the sessions of your coding agents |
| `etl/desktop.py` | reads chats from the caches of the Claude and ChatGPT desktop apps |
| `etl/schedule.sh` | runs the sync every hour |
| `etl/importers.py` | turns every export format into the same conversation |
| `server/archive.py` | the database, scanning and searching |
| `server/app.py` | serves the page and the API, takes uploads |
| `web/` | the page |
| `homeassistant/` | the Home Assistant app |

Every provider ends up in the same two tables:

- `conversation`: provider, title, dates, model, project, token usage
- `message`: role, kind, text, date, model, and whether it is `active`. Messages
  on an abandoned branch, after an edit or retry, are not.

A new provider is one function in `etl/importers.py` that returns
`conversation(...)`, and one line in `from_item`. Any change to that file
rebuilds the index on the next start.

The tests need Python 3.14 or newer:

```sh
python3 -m unittest tests/test_fiche.py
```

## Known limits

- Gemini exports loose prompts without saying which chat they came from, so
  each prompt is its own entry.
- Mistral is not supported, for lack of a reliable description of its export.
- Large tool outputs that Claude Code keeps in separate files are archived, but
  not searchable.

## Credits

The provider marks in `web/logos.svg` come from
[lobe-icons](https://github.com/lobehub/lobe-icons) (MIT). The logos are
trademarks of their owners.

This project was made with the help of Claude.

## License

[MIT](LICENSE)

A project by [amaranth studio](https://amaranthstudio.com/).
