import json
import os
import re
import sqlite3
import threading
import zlib
from contextlib import closing
from itertools import chain
from pathlib import Path

from etl import importers

DATA = Path(os.environ.get("DATA", "data"))
INDEX = Path(os.environ.get("INDEX", "data/index.db"))
READABLE = ("text", "file", "title")
PREVIEW = "CASE WHEN kind IN ('file', 'image') OR kind = 'text' AND active THEN text ELSE substr(trim(text, char(9, 10, 13, 32)), 1, 200) END"
DESKTOP = "desktop/"
MARKER = DATA / ".scan"
SUFFIXES = (".zip", ".json", ".jsonl", ".jsonl.zst")

SCHEMA = """
CREATE TABLE IF NOT EXISTS source (path TEXT PRIMARY KEY, stamp TEXT, conversations INTEGER, problems TEXT);
CREATE TABLE IF NOT EXISTS conversation (
  id INTEGER PRIMARY KEY, provider TEXT NOT NULL, source_id TEXT NOT NULL, title TEXT, created REAL, updated REAL,
  model TEXT, project TEXT, subagent INTEGER NOT NULL, messages INTEGER NOT NULL, turns INTEGER NOT NULL, usage TEXT, source TEXT, UNIQUE (provider, source_id));
CREATE TABLE IF NOT EXISTS message (
  id INTEGER PRIMARY KEY, conversation_id INTEGER NOT NULL REFERENCES conversation, position INTEGER NOT NULL,
  source_id TEXT, parent_id TEXT, role TEXT NOT NULL, kind TEXT NOT NULL, text TEXT NOT NULL, created REAL, model TEXT, active INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS message_conversation ON message (conversation_id, position);
CREATE INDEX IF NOT EXISTS conversation_updated ON conversation (updated);
CREATE VIRTUAL TABLE IF NOT EXISTS search USING fts5 (text, content='message', content_rowid='id', tokenize="unicode61 remove_diacritics 2");
CREATE TRIGGER IF NOT EXISTS message_added AFTER INSERT ON message BEGIN
  INSERT INTO search (rowid, text) VALUES (new.id, new.text); END;
CREATE TRIGGER IF NOT EXISTS message_removed AFTER DELETE ON message BEGIN
  INSERT INTO search (search, rowid, text) VALUES ('delete', old.id, old.text); END;
"""

status = {"running": False, "file": None, "done": 0, "total": 0, "added": 0, "error": None}
lock = threading.Lock()
wanted = threading.Event()


def connect():
    db = sqlite3.connect(INDEX, timeout=60)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode = WAL")
    db.execute("PRAGMA synchronous = NORMAL")
    return db


def clean(text):
    if text is None:
        return None
    return str(text).encode("utf-16", "surrogatepass").decode("utf-16", "replace").replace("\0", "")


def stored(db, id):
    messages = {}
    for row in db.execute("SELECT * FROM message WHERE conversation_id = ? AND kind != 'title' ORDER BY position", (id,)):
        m = messages.setdefault(row["source_id"], {"id": row["source_id"], "parent": row["parent_id"], "parts": [], **{key: row[key] for key in ("role", "created", "model", "active")}})
        m["parts"].append((row["kind"], row["text"]))
    return list(messages.values())


def join(export, recent):
    ids, start = {m["id"] for m in recent}, min((m["created"] or 0 for m in recent), default=0)
    return [m | {"active": m["active"] and (m["created"] or 0) <= start} for m in export if m["id"] not in ids] + recent


def store(db, c, source):
    count = sum(len(m["parts"]) for m in c["messages"])
    if not count:
        return False
    old = db.execute("SELECT id, title, created, updated, messages, source FROM conversation WHERE provider = ? AND source_id = ?", (c["provider"], c["id"])).fetchone()
    if old:
        newer, desktop = (c["updated"] or 0) > (old["updated"] or 0), source.startswith(DESKTOP)
        # a desktop app often keeps only the end of a chat, so it adds to an export and never replaces it
        if desktop and not old["source"].startswith(DESKTOP):
            if not newer:
                return False
            c = c | {"messages": join(stored(db, old["id"]), c["messages"]), "title": old["title"], "created": old["created"]}
            source = old["source"]
        elif not desktop and old["source"].startswith(DESKTOP):
            if (c["updated"] or 0) < (old["updated"] or 0):
                c = c | {"messages": join(c["messages"], stored(db, old["id"])), "updated": old["updated"]}
        elif (c["updated"] or 0, count) < (old["updated"] or 0, old["messages"]):
            return False
        count = sum(len(m["parts"]) for m in c["messages"])
        db.execute("DELETE FROM message WHERE conversation_id = ?", (old["id"],))
        db.execute("DELETE FROM conversation WHERE id = ?", (old["id"],))
    turns = sum(m["role"] == "user" and m["active"] and any(kind in ("text", "file", "image") for kind, _ in m["parts"]) for m in c["messages"])
    title = clean(c["title"])
    id = db.execute(
        "INSERT INTO conversation VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (c["key"], c["provider"], c["id"], title, c["created"], c["updated"], c["model"], clean(c["project"]), c["subagent"], count, turns, json.dumps(c["usage"]), source),
    ).lastrowid
    parts = ((m, kind, text) for m in c["messages"] for kind, text in m["parts"])
    rows = chain([(id, 0, None, None, "title", "title", title, c["created"], None, 1)], (
        (id, n, clean(m["id"]), clean(m["parent"]), m["role"] or "system", kind, clean(text), m["created"], m["model"], m["active"])
        for n, (m, kind, text) in enumerate(parts, 1)))
    db.executemany("INSERT INTO message (conversation_id, position, source_id, parent_id, role, kind, text, created, model, active) VALUES (?,?,?,?,?,?,?,?,?,?)", rows)
    return True


def files():
    found = (p for p in DATA.rglob("*") if p.name.lower().endswith(SUFFIXES) and "tool-results" not in p.parts and p.is_file())
    return sorted(found, key=lambda p: p.stat().st_mtime)


def read(db, path, stamp):
    skipped, found, added, name = [], 0, 0, clean(str(path))
    try:
        for c in importers.read(path, skipped):
            found += 1
            added += store(db, c, clean(str(path.relative_to(DATA))))
    except Exception as error:
        db.rollback()
        added = 0
        skipped.append(f"{name}: {type(error).__name__} {error}")
        # without a stamp the next scan tries this file again
        if isinstance(error, (*importers.TEMPORARY, sqlite3.Error)):
            stamp = None
    if len(skipped) > 50:
        skipped[50:] = [f"{name}: and {len(skipped) - 50} more"]
    db.execute("INSERT OR REPLACE INTO source VALUES (?,?,?,?)", (name, stamp, found, clean("\n".join(skipped))))
    db.commit()
    return added


def scan():
    with lock, closing(connect()) as db:
        status.update(running=True, file=None, done=0, total=0, added=0, error=None)
        try:
            known, todo, present = dict(db.execute("SELECT path, stamp FROM source").fetchall()), [], set()
            for path in files():
                info = path.stat()
                stamp = f"{info.st_size}-{info.st_mtime_ns}"
                present.add(clean(str(path)))
                if known.get(clean(str(path))) != stamp:
                    todo.append((path, stamp))
            db.executemany("DELETE FROM source WHERE path = ?", [(path,) for path in known.keys() - present])
            db.commit()
            status["total"] = len(todo)
            for path, stamp in todo:
                status["file"] = clean(str(path.relative_to(DATA)))
                status["added"] += read(db, path, stamp)
                status["done"] += 1
        except Exception as error:
            status["error"] = f"Scan stopped: {type(error).__name__} {error}"
        finally:
            status.update(running=False, file=None)


def marked():
    try:
        return MARKER.stat().st_mtime_ns
    except OSError:
        return None


def work(pause=5):
    seen = marked()
    while True:
        asked, now = wanted.wait(pause), marked()
        if not asked and now in (seen, None):
            continue
        seen = now
        status["running"] = True
        wanted.clear()
        try:
            scan()
        except Exception as error:
            status.update(running=False, error=f"Scan stopped: {type(error).__name__} {error}")


def match(query):
    terms = re.findall(r'(-?)(?:"([^"]+)"|(\S+))', query)
    wanted, unwanted = [], []
    for minus, phrase, word in terms:
        text = (phrase or word).replace('"', "")
        if not re.search(r"\w", text):
            continue
        (unwanted if minus else wanted).append(f'"{text}"' + ("" if phrase else "*"))
    return " AND ".join(wanted), " OR ".join(unwanted)


MAKERS = {"claude": "Anthropic", "gpt": "OpenAI", "codex": "OpenAI", "gemini": "Google", "gemma": "Google", "qwen": "Alibaba", "kimi": "Moonshot AI", "deepseek": "DeepSeek",
          "grok": "xAI", "mistral": "Mistral", "llama": "Meta", "glm": "Zhipu", "minimax": "MiniMax"}
MAKER = "CASE " + " ".join(f"WHEN {column} LIKE '%{word}%' THEN '{maker}'" for column in ("c.model", "c.provider") for word, maker in MAKERS.items()) + " ELSE 'Other' END"
MODEL = f"coalesce(c.model, {MAKER} || '/unknown')"
MONTH = "strftime('%Y-%m', c.updated, 'unixepoch', 'localtime')"
FACETS = {
    "month": MONTH,
    "project": "c.project",
    "model": MODEL,
    "provider": "c.provider",
    "size": "CASE WHEN c.turns = 0 THEN NULL WHEN c.turns = 1 THEN '1 message' WHEN c.turns <= 5 THEN '2 to 5 messages' WHEN c.turns <= 20 THEN '6 to 20 messages' ELSE 'Over 20 messages' END",
}


def filters(p, by):
    where, args = ["1"], []
    if not p.get("all"):
        where.append("c.subagent = 0")
    for key, value in FACETS.items():
        if p.get(key) and key != by:
            where.append(f"{value} IN ({', '.join('?' * len(p[key]))})")
            args += p[key]
    return where, args


def hits(db, p, by):
    where, args = filters(p, by)
    query, unwanted = match(p.get("q", ""))
    if unwanted:
        where.append("c.id NOT IN (SELECT conversation_id FROM message WHERE id IN (SELECT rowid FROM search WHERE search MATCH ?))")
        args.append(unwanted)
    if query:
        kinds = "" if p.get("all") else f"AND m.kind IN {READABLE}"
        db.execute(
            f"""CREATE TEMP TABLE hit AS SELECT c.id AS conversation, m.id AS message, search.rank AS rank, {FACETS[by]} AS facet,
                {MONTH} AS month
                FROM search JOIN message m ON m.id = search.rowid JOIN conversation c ON c.id = m.conversation_id
                WHERE search MATCH ? {kinds} AND {' AND '.join(where)}""", [query, *args])
    elif p.get("q", "").strip() and not unwanted:
        db.execute("CREATE TEMP TABLE hit (conversation, message, rank, facet, month)")
    else:
        db.execute(
            f"""CREATE TEMP TABLE hit AS SELECT c.id AS conversation, NULL AS message, 0 AS rank, {FACETS[by]} AS facet,
                {MONTH} AS month
                FROM conversation c WHERE {' AND '.join(where)}""", args)
    return query


def search(db, p):
    by = p.get("by") if p.get("by") in FACETS else "project"
    query = hits(db, p, by)
    facets = [dict(r) for r in db.execute("SELECT facet AS value, count(DISTINCT conversation) AS n FROM hit WHERE facet IS NOT NULL GROUP BY facet ORDER BY n DESC, facet")]
    everything = db.execute("SELECT count(DISTINCT conversation) FROM hit").fetchone()[0]
    if p.get(by):
        db.execute(f"DELETE FROM hit WHERE facet IS NULL OR facet NOT IN ({', '.join('?' * len(p[by]))})", p[by])
    months = [dict(r) for r in db.execute("SELECT month, count(*) AS n, count(DISTINCT conversation) AS conversations FROM hit WHERE month IS NOT NULL GROUP BY month ORDER BY month")]
    total = db.execute("SELECT count(DISTINCT conversation) AS conversations, count(*) AS hits FROM hit").fetchone()
    order = "best" if query and p.get("sort") != "date" else "c.updated DESC"
    rows = db.execute(
        f"""SELECT c.id, c.provider, c.title, c.project, c.created, c.updated, c.subagent, c.turns, h.hits, h.message
            FROM (SELECT conversation, message, min(rank) AS best, count(*) AS hits FROM hit GROUP BY conversation) h
            JOIN conversation c ON c.id = h.conversation ORDER BY {order}, c.id LIMIT ? OFFSET ?""",
        [int(p.get("limit") or 50), int(p.get("offset") or 0)]).fetchall()
    results = [dict(row) for row in rows]
    if query:
        ids = [row["message"] for row in rows]
        # the plus keeps SQLite from starting the search over for every row
        snippets = dict(db.execute(f"SELECT rowid, snippet(search, 0, char(2), char(3), '…', 16) FROM search WHERE search MATCH ? AND +rowid IN ({', '.join('?' * len(ids))})", [query, *ids]).fetchall())
        for result in results:
            result["snippet"] = snippets.get(result["message"])
    return {"total": dict(total), "months": months, "facets": facets, "everything": everything, "results": results}


def conversation(db, id, query="", everything=False):
    row = db.execute("SELECT * FROM conversation WHERE id = ?", (id,)).fetchone()
    if not row:
        return None
    messages = db.execute(f"SELECT id, role, kind, {PREVIEW} AS text, created, model, active FROM message WHERE conversation_id = ? AND kind != 'title' ORDER BY position", (id,))
    result = dict(row) | {"messages": [dict(m) for m in messages], "usage": json.loads(row["usage"])}
    wanted, _ = match(query)
    if wanted:
        kinds = "" if everything else f"AND kind IN {READABLE}"
        found = db.execute(f"SELECT id FROM message WHERE conversation_id = ? AND kind != 'title' {kinds} AND id IN (SELECT rowid FROM search WHERE search MATCH ?) ORDER BY position", (id, wanted))
        result["hits"] = [r[0] for r in found]
    return result


def text(db, id):
    row = db.execute("SELECT text FROM message WHERE id = ?", (id,)).fetchone()
    return row and dict(row)


def image(db, id):
    row = db.execute("""SELECT c.source, c.source_id, m.source_id AS message,
        (SELECT count(*) FROM message o WHERE o.conversation_id = c.id AND o.source_id = m.source_id AND o.kind = 'image' AND o.position < m.position) AS n
        FROM message m JOIN conversation c ON c.id = m.conversation_id WHERE m.id = ? AND m.kind = 'image'""", (id,)).fetchone()
    path = row and DATA / row["source"]
    if not path or not path.is_file():
        return None
    with path.open("rb") as file:
        return importers.image(file, path, row["source_id"].rsplit("/", 1)[-1], row["message"], row["n"])


def meta(db):
    models = db.execute(f"SELECT DISTINCT {MODEL} AS value, {MAKER} AS maker FROM conversation c WHERE subagent = 0")
    sources = db.execute("SELECT path, conversations, problems FROM source ORDER BY path").fetchall()
    problems = [line for s in sources for line in s["problems"].splitlines()]
    empty = [s["path"] for s in sources if not s["conversations"] and not s["problems"]]
    months = db.execute("SELECT DISTINCT strftime('%Y-%m', updated, 'unixepoch', 'localtime') FROM conversation WHERE updated IS NOT NULL ORDER BY 1 DESC")
    return {"months": [r[0] for r in months], "models": [dict(r) for r in models], "status": status | {"running": status["running"] or wanted.is_set()}, "problems": problems, "empty": empty}


def setup():
    for folder in (DATA, INDEX.parent):
        folder.mkdir(parents=True, exist_ok=True)
    for partial in (DATA / "exports" / "uploads").rglob("*.part"):
        partial.unlink()
    version = zlib.crc32(Path(importers.__file__).read_bytes() + SCHEMA.encode()) & 0x7FFFFFFF
    try:
        with closing(connect()) as db:
            usable = db.execute("PRAGMA user_version").fetchone()[0] == version
    except sqlite3.DatabaseError as error:
        # a damaged file raises the bare class, a busy or full disk one of its subclasses
        if type(error) is not sqlite3.DatabaseError:
            raise
        usable = False
    if not usable:
        for suffix in ("", "-wal", "-shm"):
            Path(f"{INDEX}{suffix}").unlink(missing_ok=True)
    with closing(connect()) as db:
        db.executescript(SCHEMA)
        db.execute(f"PRAGMA user_version = {version}")
