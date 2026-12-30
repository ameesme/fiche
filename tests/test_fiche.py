import base64
import gzip
import http.client
import io
import json
import os
import plistlib
import shutil
import signal
import sqlite3
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from compression import zstd
from contextlib import closing
from pathlib import Path
from unittest import mock

ROOT = Path(tempfile.mkdtemp())
os.environ |= {"DATA": str(ROOT / "data"), "INDEX": str(ROOT / "index.db")}
sys.path.insert(0, str(Path(__file__).parent.parent))
from etl import desktop, importers
from server import app, archive


def one(item):
    return importers.from_item(item)


def texts(c, kind="text", active=True):
    return [t for m in c["messages"] if m["active"] == active for k, t in m["parts"] if k == kind]


def claude_chat(updated="2026-01-02T00:00:00Z", text="hello zebra"):
    say = lambda id, parent, sender, text, at: {"uuid": id, "parent_message_uuid": parent, "sender": sender, "text": "", "created_at": at,
                                               "content": [{"type": "text", "text": text}], "attachments": [], "files": []}
    return {"uuid": "c1", "name": "Zoo", "created_at": "2026-01-01T00:00:00Z", "updated_at": updated, "chat_messages": [
        say("a", "root", "human", text, "2026-01-01T00:00:00Z"),
        say("b", "a", "assistant", "first try", "2026-01-01T00:01:00Z"),
        say("c", "a", "assistant", "second try", "2026-01-01T00:02:00Z")]}


class Importers(unittest.TestCase):
    def test_claude_branches(self):
        c = one(claude_chat())
        self.assertEqual(texts(c), ["hello zebra", "second try"])
        self.assertEqual(texts(c, active=False), ["first try"])

    def test_chatgpt(self):
        node = lambda parent, role, content, **meta: {"parent": parent, "message": {"author": {"role": role}, "content": content, "create_time": 1.7e9, "metadata": meta}}
        c = one({"id": "x", "title": "T", "create_time": 1.7e9, "current_node": "d", "mapping": {
            "root": {"parent": None, "message": None},
            "a": node("root", "user", {"content_type": "multimodal_text", "parts": [{"content_type": "image_asset_pointer", "asset_pointer": "sediment://file_1"}, "look"]}),
            "b": node("a", "assistant", {"content_type": "thoughts", "thoughts": [{"summary": "Hm", "content": "thinking"}]}),
            "old": node("a", "assistant", {"content_type": "text", "parts": ["old answer"]}),
            "d": node("b", "assistant", {"content_type": "text", "parts": ["answer \ue200cite\ue202turn0\ue201done"]}, model_slug="gpt-5")}})
        self.assertEqual(texts(c), ["look", "answer done"])
        self.assertEqual(texts(c, "thinking"), ["Hm\nthinking"])
        self.assertEqual(texts(c, active=False), ["old answer"])
        self.assertIn("gpt-5", [m["model"] for m in c["messages"]])

    def test_chatgpt_children_only(self):
        say = lambda role, text: {"author": {"role": role}, "content": {"content_type": "text", "parts": [text]}}
        c = one({"id": "x", "mapping": {"a": {"message": say("user", "q"), "children": ["b"]}, "b": {"message": say("assistant", "r"), "children": []}}, "current_node": "b"})
        self.assertEqual(texts(c), ["q", "r"])

    def test_deepseek_both_generations(self):
        fragments = [[{"type": "REQUEST", "content": "q"}], [{"type": "THINK", "content": "hm"}, {"type": "RESPONSE", "content": "a"}]]
        old = {"id": "d", "title": "D", "inserted_at": "2026-01-01T00:00:00+08:00", "mapping": {"root": {"parent": None, "message": None}} | {
            str(n): {"parent": str(n - 1) if n else "root", "message": {"fragments": f, "inserted_at": f"2026-01-01T00:0{n}:00+08:00"}} for n, f in enumerate(fragments)}}
        new = {"id": "d", "title": "D", "inserted_at": "2026-01-01T00:00:00Z", "current_message_id": 1,
               "messages": [{"id": 0, "parent_id": None, "role": "USER", "fragments": fragments[0]}, {"id": 1, "parent_id": 0, "role": "ASSISTANT", "fragments": fragments[1]}]}
        for c in map(one, (old, new)):
            self.assertEqual((c["provider"], texts(c), texts(c, "thinking")), ("deepseek", ["q", "a"], ["hm"]))
            self.assertEqual([m["role"] for m in c["messages"]], ["user", "assistant"])

    def test_grok_and_gemini(self):
        c = one({"conversation": {"id": "g", "title": "G"}, "responses": [
            {"response": {"_id": "1", "sender": "human", "message": "q", "create_time": {"$date": {"$numberLong": "1760000000000"}}}},
            {"response": {"_id": "2", "parent_response_id": "1", "sender": "ASSISTANT", "message": "a", "create_time": {"$date": {"$numberLong": "1760000001000"}}}}]})
        self.assertEqual((texts(c), c["created"]), (["q", "a"], 1760000000))
        c = one({"header": "Gemini Apps", "title": "Prompted why", "time": "2026-01-01T00:00:00Z", "safeHtmlItem": [{"html": "<p>be&amp;cause</p>"}]})
        self.assertEqual(texts(c), ["why", "be&cause"])

    def test_transcripts(self):
        cases = {
            "cc.jsonl": [{"type": "user", "sessionId": "s", "uuid": "1", "cwd": "/x", "message": {"content": "do it"}},
                         {"type": "user", "sessionId": "s", "uuid": "2", "message": {"content": "<system-reminder>no</system-reminder>"}},
                         {"type": "assistant", "sessionId": "s", "uuid": "3", "message": {"model": "m", "content": [{"type": "text", "text": "done"}]}}],
            "cx.jsonl.zst": [{"type": "session_meta", "payload": {"cwd": "/x"}},
                             {"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "do it"}]}},
                             {"type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "done"}]}}],
            "pi.jsonl": [{"type": "session", "id": "s", "cwd": "/x"},
                         {"type": "message", "id": "1", "parentId": None, "message": {"role": "user", "content": [{"type": "text", "text": "do it"}]}},
                         {"type": "message", "id": "2", "parentId": "1", "message": {"role": "assistant", "content": [{"type": "text", "text": "done"}]}}]}
        for name, rows in cases.items():
            path, raw = ROOT / name, "\n".join(map(json.dumps, rows)).encode()
            path.write_bytes(zstd.compress(raw) if name.endswith("zst") else raw)
            [c] = importers.read(path, [])
            self.assertEqual((texts(c), c["project"]), (["do it", "done"], "/x"), name)

    def test_claude_code_rewind_and_injected_text(self):
        say = lambda id, parent, kind, text: {"type": kind, "sessionId": "s", "uuid": id, "parentUuid": parent, "message": {"content": text if kind == "user" else [{"type": "text", "text": text}]}}
        c = importers.claude_code([
            say("1", None, "user", "start"), say("2", "1", "assistant", "ok"),
            say("3", "2", "user", "wrong"), say("4", "3", "assistant", "oops"),
            say("5", "2", "user", "<system-reminder>\nx\n</system-reminder>\nright"), say("6", "5", "assistant", "yes"),
            say("7", "6", "user", "<command-name>/go</command-name>\n<command-args>fast please</command-args>")], "s", "s.jsonl")
        self.assertEqual(texts(c), ["start", "ok", "right", "yes", "fast please"])
        self.assertEqual(texts(c, active=False), ["wrong", "oops"])

    def test_tokens_are_counted_once(self):
        usage = {"input_tokens": 1, "cache_creation_input_tokens": 2, "cache_read_input_tokens": 30, "output_tokens": 4}
        row = lambda id: {"type": "assistant", "sessionId": "s", "uuid": id, "message": {"id": "m1", "usage": usage, "content": [{"type": "text", "text": id}]}}
        self.assertEqual(importers.claude_code([row("1"), row("2")], "s", "s.jsonl")["usage"], {"read": 3, "cached": 30, "written": 4})
        count = lambda n: {"type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": {"input_tokens": n, "cached_input_tokens": 5, "output_tokens": 2}}}}
        self.assertEqual(importers.codex([count(8), count(9)], "s")["usage"], {"read": 4, "cached": 5, "written": 2})
        self.assertIsNone(one(claude_chat())["usage"])

    def test_machine_text_is_hidden_and_own_text_stays(self):
        report = '<agent-message from="a1">\nreport\n</agent-message>'
        paste = '<pasted_content id="0f">\nmine\n</pasted_content id="0f">\n\nfix it'
        reply = '<send_user_message_question_reply>\n[{"question":"License?","answer":"MIT"}]\n</send_user_message_question_reply>'
        kinds = lambda text: [(k, t.strip()) for k, t in importers.typed(text) if t.strip()]
        self.assertEqual(kinds(report), [("context", report)])
        self.assertEqual(kinds(paste), [("text", "mine\n\n\nfix it")])
        self.assertEqual(kinds(reply), [("text", "License?\nMIT")])

    def test_equal_timestamps_keep_the_answer(self):
        chat = claude_chat()
        for m in chat["chat_messages"]:
            m["created_at"] = "2026-01-01T00:00:00Z"
        self.assertEqual(texts(one(chat)), ["hello zebra", "second try"])

    def test_missing_id_is_an_error(self):
        with self.assertRaises(ValueError):
            one({"mapping": {}})

    def test_streaming_crosses_chunks(self):
        items = [{"n": n, "text": "é" * 700_000} for n in range(4)]
        self.assertEqual(list(importers.stream_array(io.StringIO(json.dumps(items)[1:]))), items)
        with self.assertRaises(ValueError):
            list(importers.stream_array(io.StringIO('{"a": 1}, {"b"')))


class Archive(unittest.TestCase):
    def setUp(self):
        archive.INDEX.unlink(missing_ok=True)
        for path in archive.files():
            path.unlink()
        archive.setup()
        self.db = archive.connect()
        self.addCleanup(self.db.close)

    def drop(self, name, *chats):
        path = archive.DATA / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("conversations.json", json.dumps(chats))
        archive.scan()

    def found(self, q, **p):
        return archive.search(self.db, {"q": q, **p})["total"]["conversations"]

    def test_pasted_images_are_read_from_the_transcript(self):
        shot = lambda data: {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": base64.b64encode(data).decode()}}
        rows = [{"type": "user", "sessionId": "s", "uuid": "u1", "message": {"content": [shot(b"one"), shot(b"two"), {"type": "text", "text": "look"}]}},
                {"type": "attachment", "sessionId": "s", "uuid": "u2", "attachment": {"type": "queued_command", "prompt": [{"type": "text", "text": "and"}, shot(b"three")]}},
                {"type": "user", "sessionId": "s", "uuid": "u3", "message": {"content": [{"type": "image", "source": {"media_type": "image/svg+xml", "data": "PHN2Zz4="}}]}}]
        archive.DATA.mkdir(parents=True, exist_ok=True)
        (archive.DATA / "s.jsonl").write_text("\n".join(map(json.dumps, rows)))
        archive.scan()
        ids = [r[0] for r in self.db.execute("SELECT id FROM message WHERE kind = 'image' ORDER BY position")]
        self.assertEqual([archive.image(self.db, id) for id in ids], [("image/png", b"one"), ("image/png", b"two"), ("image/png", b"three")])
        self.assertEqual(self.db.execute("SELECT turns FROM conversation").fetchone()[0], 3)
        self.assertNotIn("[image]", [r[0] for r in self.db.execute("SELECT text FROM message WHERE kind = 'text'")])

    def fresh(self):
        self.db.execute("DROP TABLE IF EXISTS hit")

    def test_reimport_updates_and_never_goes_back(self):
        self.drop("1.zip", claude_chat())
        self.assertEqual(self.found("zeb"), 1); self.fresh()
        self.drop("2.zip", claude_chat("2026-02-01T00:00:00Z", "hello giraffe"))
        self.assertEqual(self.found("zebra"), 0); self.fresh()
        self.drop("3.zip", claude_chat("2025-01-01T00:00:00Z", "hello walrus"))
        self.assertEqual(self.found("giraffe"), 1); self.fresh()
        self.assertEqual(self.found("walrus"), 0); self.fresh()
        self.drop("4.zip")
        self.assertEqual(self.found("giraffe"), 1)

    def test_desktop_window_never_replaces_an_export(self):
        full = claude_chat()
        late = {"uuid": "z", "parent_message_uuid": "gone", "sender": "human", "content": [{"type": "text", "text": "later"}], "created_at": "2026-01-05T00:00:00Z"}
        window = {"partial": True, "uuid": "c1", "name": None, "updated_at": "2026-01-05T00:00:00Z", "chat_messages": [late]}
        for order in ((full, "a.zip", window, "desktop/w.json"), (window, "desktop/w.json", full, "a.zip")):
            with closing(archive.connect()) as db:
                for item, source in zip(order[::2], order[1::2]):
                    archive.store(db, one(item), source)
                row = db.execute("SELECT id, title, source FROM conversation WHERE source_id = 'c1'").fetchone()
                found = [(m["text"], m["active"]) for m in archive.conversation(db, row["id"])["messages"]]
                self.assertEqual((row["title"], row["source"]), ("Zoo", "a.zip"))
                self.assertEqual(found, [("hello zebra", 1), ("first try", 0), ("second try", 1), ("later", 1)])
                db.rollback()

    def test_query_syntax(self):
        self.drop("1.zip", claude_chat(text='café "quoted" C++ foo-bar'))
        for query, count in {"cafe": 1, '"foo bar"': 1, "cafe -quoted": 0, 'c++ "': 1, "AND OR (": 0, "zoo": 1, "***": 0}.items():
            self.assertEqual(self.found(query), count, query); self.fresh()

    def test_bad_files_do_not_stop_the_rest(self):
        archive.DATA.mkdir(exist_ok=True)
        (archive.DATA / "broken.zip").write_bytes(b"nope")
        (archive.DATA / "broken.json").write_text("[{")
        self.drop("ok.zip", claude_chat(text="lone \ud800 surrogate"))
        self.assertEqual(self.found("surrogate"), 1)
        self.assertEqual(len(archive.meta(self.db)["problems"]), 2)
        archive.scan()
        self.assertEqual(len(archive.meta(self.db)["problems"]), 2)

    def test_project_filter_keeps_the_other_counts(self):
        self.drop("1.zip", claude_chat())
        self.db.execute("INSERT INTO conversation SELECT 1, provider, 'b', title, created, updated, model, '/b', 0, messages, turns, usage, source FROM conversation")
        self.db.execute("UPDATE conversation SET project = '/a' WHERE id != 1")
        self.db.commit()
        found = archive.search(self.db, {"project": ["/b"]})
        self.assertEqual((found["total"]["conversations"], found["everything"]), (1, 2))
        self.assertEqual(found["facets"], [{"value": "/a", "n": 1}, {"value": "/b", "n": 1}])
        self.db.execute("UPDATE conversation SET model = 'moonshotai/kimi-k3' WHERE id = 1")
        self.db.commit(); self.fresh()
        found = archive.search(self.db, {"by": "model", "size": ["1 message"]})
        self.assertEqual({f["value"] for f in found["facets"]}, {"Anthropic/unknown", "moonshotai/kimi-k3"}); self.fresh()
        self.assertEqual(archive.search(self.db, {"by": "project", "model": ["Anthropic/unknown"]})["total"]["conversations"], 1); self.fresh()
        self.assertEqual(archive.search(self.db, {"by": "model", "model": ["Anthropic/unknown", "moonshotai/kimi-k3"]})["total"]["conversations"], 2); self.fresh()
        self.assertEqual({m["maker"] for m in archive.meta(self.db)["models"]}, {"Anthropic", "Moonshot AI"})
        found = archive.search(self.db, {"by": "month", "month": ["1999-01"]})
        self.assertEqual((found["total"]["conversations"], sum(f["n"] for f in found["facets"])), (0, 2))

    def test_link_survives_a_rebuilt_index(self):
        self.drop("1.zip", claude_chat())
        find = lambda: archive.search(self.db, {"q": "zebra"})["results"][0]["id"]
        before = find(); self.fresh()
        for table in ("message", "conversation", "source"):
            self.db.execute(f"DELETE FROM {table}")
        self.db.commit()
        self.drop("0.zip", {**claude_chat(), "uuid": "other"})
        self.assertIn(before, [r["id"] for r in archive.search(self.db, {"q": "zebra"})["results"]])

    def test_scan_waits_for_a_running_scan(self):
        archive.lock.acquire()
        waiting = threading.Thread(target=self.drop, args=("late.zip", claude_chat()))
        waiting.start()
        archive.lock.release()
        waiting.join(10)
        self.assertEqual(self.found("zebra"), 1)

    def test_corrupt_inner_zip_keeps_the_rest(self):
        archive.DATA.mkdir(exist_ok=True)
        with zipfile.ZipFile(archive.DATA / "OUTER.ZIP", "w") as z:
            z.writestr("a.json", json.dumps([claude_chat()]))
            z.writestr("b.zip", b"nope")
        archive.scan()
        self.assertEqual((self.found("zebra"), len(archive.meta(self.db)["problems"])), (1, 1))

    def test_minus_drops_the_conversation_and_reader_hits_match(self):
        self.drop("1.zip", claude_chat())
        self.assertEqual(self.found("first -zebra"), 0); self.fresh()
        id = archive.search(self.db, {"q": "zoo"})["results"][0]["id"]
        self.assertEqual(archive.conversation(self.db, id, "zoo")["hits"], [])
        self.assertEqual(len(archive.conversation(self.db, id, "zebra")["hits"]), 1)

    def test_many_unknown_items_do_not_stop_the_file(self):
        self.drop("1.zip", *[{"junk": n} for n in range(300)], claude_chat())
        self.assertEqual(self.found("zebra"), 1)


    def test_temporary_failure_is_tried_again(self):
        for error in (PermissionError("no"), sqlite3.OperationalError("database or disk is full")):
            with mock.patch.object(archive, "store", side_effect=error):
                self.drop("1.zip", claude_chat())
            self.assertEqual((self.found("zebra"), len(archive.meta(self.db)["problems"])), (0, 1)); self.fresh()
            archive.scan()
            self.assertEqual((self.found("zebra"), archive.meta(self.db)["problems"]), (1, [])); self.fresh()
            self.db.executescript("DELETE FROM message; DELETE FROM conversation; DELETE FROM source")

    def test_broken_file_is_not_tried_again(self):
        archive.DATA.mkdir(exist_ok=True)
        (archive.DATA / "broken.json").write_text("[{")
        archive.scan()
        archive.scan()
        self.assertEqual((archive.status["total"], len(archive.meta(self.db)["problems"])), (0, 1))
        (archive.DATA / "broken.json").unlink()
        archive.scan()
        self.assertEqual(archive.meta(self.db)["problems"], [])

    def test_unknown_format_is_reported(self):
        self.drop("1.zip", *[{"junk": n} for n in range(300)], claude_chat())
        self.assertIn("300 conversations in an unknown format", archive.meta(self.db)["problems"][0])

    def test_long_problem_lists_say_how_many_are_missing(self):
        self.drop("1.zip", *[{"mapping": {}, "n": n} for n in range(60)])
        problems = archive.meta(self.db)["problems"]
        self.assertEqual(len(problems), 51)
        self.assertIn("and 10 more", problems[-1])

    def test_scan_that_stops_says_so(self):
        with mock.patch.object(archive, "files", side_effect=OSError("gone")):
            archive.scan()
        self.assertIn("gone", archive.status["error"])
        self.assertFalse(archive.status["running"])

    def test_strange_file_name_does_not_stop_the_scan(self):
        strange = archive.DATA / "\udcff.json"
        self.drop("1.zip", claude_chat())
        good = archive.DATA / "1.zip"
        self.db.execute("DELETE FROM source"); self.db.commit()
        with mock.patch.object(archive, "files", return_value=[strange, good]), mock.patch.object(Path, "stat", return_value=good.stat()):
            archive.scan()
        self.assertEqual((archive.status["done"], archive.status["error"]), (2, None))

    def test_damaged_index_is_rebuilt(self):
        self.db.close()
        archive.INDEX.write_bytes(b"garbage" * 1000)
        archive.setup()
        self.db = archive.connect()
        self.addCleanup(self.db.close)
        self.drop("1.zip", claude_chat())
        self.assertEqual(self.found("zebra"), 1)

    def test_only_minus_lists_the_rest(self):
        self.drop("1.zip", claude_chat(), {**claude_chat(text="hello walrus"), "uuid": "c2"})
        self.assertEqual(self.found("-walrus"), 1)

    def test_every_result_has_its_snippet(self):
        self.drop("1.zip", *[{**claude_chat(text=f"zebra number {n}"), "uuid": f"c{n}"} for n in range(5)])
        found = archive.search(self.db, {"q": "zeb"})["results"]
        self.assertEqual({r["snippet"] for r in found}, {f"\2zebra\3 number {n}" for n in range(5)})

    def test_session_is_recognised_late(self):
        rows = [{"type": "note", "n": n} for n in range(80)] + [{"type": "user", "sessionId": "s", "uuid": "u", "message": {"content": "hello zebra"}}]
        archive.DATA.mkdir(exist_ok=True)
        (archive.DATA / "late.jsonl").write_text("\n".join(map(json.dumps, rows)))
        archive.scan()
        self.assertEqual(self.found("zebra"), 1)

    def test_tool_output_is_sent_on_request(self):
        output = "first line\n" + "x" * 5000
        rows = [{"type": "assistant", "sessionId": "s", "uuid": "u", "message": {"content": [{"type": "text", "text": "y" * 5000}, {"type": "tool_result", "content": output}]}}]
        archive.DATA.mkdir(exist_ok=True)
        (archive.DATA / "s.jsonl").write_text("\n".join(map(json.dumps, rows)))
        archive.scan()
        spoken, tool = archive.conversation(self.db, self.db.execute("SELECT id FROM conversation").fetchone()[0])["messages"]
        self.assertEqual((len(spoken["text"]), len(tool["text"])), (5000, 200))
        self.assertEqual(archive.text(self.db, tool["id"])["text"], f"result\n{output}")


def varint(n):
    out = b""
    while n > 127:
        out, n = out + bytes([n & 127 | 128]), n >> 7
    return out + bytes([n])


def v8(value):
    if isinstance(value, dict):
        return b"o" + b"".join(v8(k) + v8(v) for k, v in value.items()) + b"{" + varint(len(value))
    if isinstance(value, list):
        return b"A" + varint(len(value)) + b"".join(map(v8, value)) + b"$\0" + varint(len(value))
    if isinstance(value, str):
        return b"c" + varint(len(value.encode("utf-16-le"))) + value.encode("utf-16-le") if not value.isascii() else b'"' + varint(len(value)) + value.encode()
    return b"N" + struct.pack("<d", value) if isinstance(value, (int, float)) else b"0"


def in_journal(value):
    value = b"\1" + b"\xff\x15\xff\x0f" + v8(value)
    record = struct.pack("<QI", 1, 1) + b"\1" + varint(3) + b"key" + varint(len(value)) + value
    return b"\0\0\0\0" + struct.pack("<HB", len(record), 1) + record


def in_cache(id, chat):
    key = f"1/0/https://chatgpt.com/backend-api/conversations/{id}?num_turns=10".encode()
    return b"\0" * 12 + struct.pack("<I", len(key)) + b"\0" * 8 + key + gzip.compress(json.dumps(chat).encode()) + desktop.END + b"content-encoding: gzip"


class Desktop(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        patch = mock.patch.object(desktop, "OUT", self.root / "out")
        patch.start()
        self.addCleanup(patch.stop)

    def window(self, *names, at=1):
        messages = [{"uuid": n, "parent_message_uuid": f"before-{n}" if i == 0 else names[i - 1], "sender": "human", "content": [{"type": "text", "text": f"zoë {n}"}], "created_at": f"2026-01-0{at}T00:0{i}:00Z"} for i, n in enumerate(names)]
        folder = self.root / "IndexedDB" / "https_claude.ai_0.indexeddb.leveldb"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "1.log").write_bytes(in_journal({"conversationUuid": "w1", "conversationUpdatedAt": 1.7e12 + at, "writtenAt": at, "tree": {"kind": "hub_transcript", "messages": messages}}))
        desktop.save("claude", desktop.claude(self.root))
        return json.loads((self.root / "out/claude/w1.json").read_text())

    def test_claude_windows_add_up(self):
        self.window("a", "b")
        c = one(self.window("y", "z", at=2))
        self.assertEqual(texts(c), ["zoë a", "zoë b", "zoë y", "zoë z"])

    def test_chatgpt_pages(self):
        cache, id = self.root / "Default/Cache/Cache_Data", "0" * 8 + "-1111-2222-3333-" + "4" * 12
        cache.mkdir(parents=True)
        say = lambda id, parent, role: {"id": id, "author": {"role": role}, "content": {"content_type": "text", "parts": [id]}, "metadata": {"parent_id": parent}}
        chat = {"conversation_id": id, "title": "T", "update_time": 2, "current_node": "c", "messages": [say("a", "root", "user"), say("b", "a", "assistant"), say("c", "gone", "user")]}
        (cache / "x_0").write_bytes(in_cache(id, chat))
        (cache / "y_0").write_bytes(b"broken" * 9)
        desktop.save("chatgpt", desktop.chatgpt(self.root))
        self.assertEqual(texts(one(json.loads((self.root / f"out/chatgpt/{id}.json").read_text()))), ["a", "b", "c"])
        (cache / "x_0").write_bytes(in_cache(id, chat | {"conversation_id": "tmp", "is_temporary_chat": True}))
        self.assertEqual(list(desktop.chatgpt(self.root)), [])

    def test_snappy(self):
        self.assertEqual(desktop.snappy(b"\x0a\x04ab\x1d\x02"[:3] + b"b" + b"\x11\x02"), b"ab" * 5)

    @unittest.skipUnless(shutil.which("brotli"), "needs the brotli command")
    def test_brotli_grows_its_buffer(self):
        text = b"zebra " * 500_000
        self.assertEqual(desktop.brotli(subprocess.run(["brotli", "-c"], input=text, capture_output=True).stdout), text)


class Ingress(unittest.TestCase):
    def setUp(self):
        self.server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(setattr, app, "INGRESS", app.INGRESS)
        archive.setup()

    def ask(self, method, path, **options):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        self.addCleanup(connection.close)
        connection.request(method, path, **options)
        return connection.getresponse()

    def test_only_the_proxy_gets_in(self):
        app.INGRESS = "172.30.32.2"
        self.assertEqual(self.ask("GET", "/").status, 403)
        app.INGRESS = "127.0.0.1"
        self.assertEqual(self.ask("GET", "/", headers={"Host": "elsewhere"}).status, 200)

    def test_chunked_upload_arrives_whole(self):
        parts = [b"[" + b" " * 70000, b"]"]
        self.assertEqual(self.ask("POST", "/api/import?name=chunked.json", body=iter(parts), headers={"X-Fiche": "1"}, encode_chunked=True).status, 200)
        saved = next((archive.DATA / "exports" / "uploads").rglob("chunked.json"))
        self.assertEqual(saved.read_bytes(), b"".join(parts))

    def test_scan_after_upload_reports_what_was_added(self):
        threading.Thread(target=archive.work, daemon=True).start()
        body = json.dumps([{**claude_chat(), "uuid": f"up{n}"} for n in range(7)])
        self.ask("POST", "/api/import?name=chats.json", body=body, headers={"X-Fiche": "1"})
        self.ask("POST", "/api/scan", headers={"X-Fiche": "1"})
        self.assertTrue(self.status()["running"])
        for _ in range(100):
            if not self.status()["running"]:
                break
            time.sleep(0.05)
        self.assertEqual((self.status()["running"], self.status()["added"]), (False, 7))

    def status(self):
        return json.loads(self.ask("GET", "/api/meta").read())["status"]

    def test_full_disk_is_reported(self):
        with mock.patch.object(Path, "rename", side_effect=OSError(28, "No space left on device")):
            answer = self.ask("POST", "/api/import?name=full.json", body=b"x" * 3_000_000, headers={"X-Fiche": "1"})
        self.assertEqual((answer.status, json.loads(answer.read())["error"]), (507, "could not save full.json: No space left on device"))
        self.assertEqual(list(archive.DATA.rglob("full.json*")), [])


class Scripts(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        for folder in ("etl", "homeassistant"):
            shutil.copytree(Path(__file__).parents[1] / folder, self.root / "fiche" / folder)
        self.data = self.root / "fiche" / "data"
        self.sessions = self.root / ".claude" / "projects"
        for folder in (self.data, self.sessions, self.root / "bin"):
            folder.mkdir(parents=True)
        self.install("one")
        for name, script in {"ssh": 'while [ "$1" = -o ]; do shift 2; done; [ ! -e "$HOME/offline" ] || exit 255; host="$1"; shift; eval "$(echo "$*" | sed "s#/app_configs#$HOME/$host#g")"', "curl": "exit 1"}.items():
            (self.root / "bin" / name).write_text(f"#!/bin/sh\n{script}\n")
            (self.root / "bin" / name).chmod(0o755)

    def install(self, host):
        (self.root / host / "x_fiche").mkdir(parents=True)

    def run_script(self, *command):
        return subprocess.run(["sh", *command], cwd=self.root / "fiche", capture_output=True, text=True, env={**os.environ, "HOME": str(self.root), "XDG_CONFIG_HOME": str(self.root / ".config"), "PATH": f"{self.root / 'bin'}:{os.environ['PATH']}"})

    def send(self, host="one"):
        return self.run_script("homeassistant/sync.sh", host)

    def arrived(self, host="one"):
        return sorted(p.name for p in (self.root / host / "x_fiche").rglob("*") if p.is_file())

    def test_shorter_session_keeps_the_longer_copy_readable(self):
        session = self.sessions / "s.jsonl"
        session.write_text("long " * 20)
        self.run_script("etl/sync.sh")
        session.write_text("short")
        os.utime(session, (time.time() + 5,) * 2)
        self.run_script("etl/sync.sh")
        copies = sorted((self.data / "agents" / "claude-code").glob("*.jsonl"), key=lambda p: p.stat().st_size)
        self.assertEqual([p.read_text() for p in copies], ["short", "long " * 20])

    def test_desktop_is_opt_in_and_leaves_audit_logs(self):
        cowork = self.root / ".config/Claude/local-agent-mode-sessions/a/local_b"
        (cowork / ".claude/projects/p").mkdir(parents=True)
        (cowork / "audit.jsonl").write_text("{}")
        (cowork / ".claude/projects/p/s.jsonl").write_text("{}")
        self.run_script("etl/sync.sh")
        self.assertFalse((self.data / "agents/claude-cowork").exists())
        self.assertEqual(self.run_script("etl/sync.sh", "--desktop").returncode, 0)
        self.assertEqual([p.name for p in (self.data / "agents/claude-cowork").rglob("*.jsonl")], ["s.jsonl"])

    def test_schedule_on_both_systems(self):
        for system, file in (("Darwin", "Library/LaunchAgents/fiche.sync.plist"), ("Linux", ".config/systemd/user/fiche-sync.service")):
            for name, script in {"uname": f"echo {system}", "launchctl": "exit 0", "systemctl": "exit 0"}.items():
                (self.root / "bin" / name).write_text(f"#!/bin/sh\n{script}\n")
                (self.root / "bin" / name).chmod(0o755)
            self.assertEqual(self.run_script("etl/schedule.sh", "--desktop").returncode, 0)
            text = (self.root / file).read_text()
            self.assertIn("--desktop", text)
            if system == "Darwin":
                self.assertEqual(plistlib.loads(text.encode())["ProgramArguments"][0], "/bin/sh")
            self.run_script("etl/schedule.sh", "remove")
            self.assertFalse((self.root / file).exists())

    def test_schedule_can_send_to_home_assistant(self):
        (self.root / "bin/uname").write_text("#!/bin/sh\necho Darwin\n")
        (self.root / "bin/launchctl").write_text("#!/bin/sh\n")
        for name in ("uname", "launchctl"):
            (self.root / "bin" / name).chmod(0o755)
        for options, expected in ((["--desktop"], ["etl/sync.sh", "--desktop"]), (["--ha"], ["homeassistant/sync.sh"]), (["--ha=one", "--desktop"], ["homeassistant/sync.sh", "--desktop", "one"])):
            self.assertEqual(self.run_script("etl/schedule.sh", *options).returncode, 0)
            command = plistlib.loads((self.root / "Library/LaunchAgents/fiche.sync.plist").read_bytes())["ProgramArguments"][1:]
            self.assertEqual([command[0].split("/fiche/")[1], *command[1:]], expected)
        (self.sessions / "s.jsonl").write_text("{}")
        self.assertEqual(self.run_script(*command).returncode, 0)
        self.assertEqual(self.arrived(), [".scan", "s.jsonl"])

    def test_offline_still_collects_and_sends_later(self):
        (self.sessions / "s.jsonl").write_text("{}")
        (self.root / "offline").touch()
        self.assertNotEqual(self.send().returncode, 0)
        self.assertTrue((self.data / "agents/claude-code/s.jsonl").exists())
        (self.root / "offline").unlink()
        self.assertEqual(self.send().returncode, 0)
        self.assertEqual(self.arrived(), [".scan", "s.jsonl"])

    def test_every_home_assistant_gets_everything(self):
        (self.data / "a.zip").write_text("a")
        self.assertEqual(self.send().returncode, 0)
        self.assertEqual(self.arrived(), [".scan", "a.zip"])
        (self.root / "one/x_fiche/.scan").unlink()
        self.assertIn("sending 0 files", self.send().stdout)
        self.assertEqual(self.arrived(), ["a.zip"])
        self.install("two")
        self.send("two")
        self.assertEqual(self.arrived("two"), [".scan", "a.zip"])
        shutil.rmtree(self.root / "one")
        self.install("one")
        self.send()
        self.assertEqual(self.arrived(), [".scan", "a.zip"])

    def test_failed_packing_is_tried_again(self):
        (self.data / "a.zip").write_text("a")
        (self.data / "b.zip").write_text("b")
        (self.data / "b.zip").chmod(0)
        self.assertEqual(self.send().returncode, 1)
        (self.data / "b.zip").chmod(0o644)
        self.assertEqual(self.send().returncode, 0)
        self.assertEqual(self.arrived(), [".scan", "a.zip", "b.zip"])


class Process(unittest.TestCase):
    def test_marker_starts_a_scan_without_a_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder, "data")
            env = {**os.environ, "DATA": str(data), "INDEX": f"{folder}/index.db", "PORT": "0"}
            count = lambda: sqlite3.connect(f"{folder}/index.db").execute("SELECT count(*) FROM conversation").fetchone()[0]
            process = subprocess.Popen([sys.executable, "-m", "server.app"], cwd=Path(__file__).parents[1], env=env, stdout=subprocess.PIPE, text=True)
            try:
                process.stdout.readline()
                time.sleep(1)
                data.mkdir(exist_ok=True)
                (data / "c.json").write_text(json.dumps([claude_chat()]))
                time.sleep(6)
                self.assertEqual(count(), 0)
                (data / ".scan").touch()
                until = time.time() + 15
                while not count() and time.time() < until:
                    time.sleep(0.2)
                self.assertEqual(count(), 1)
            finally:
                process.terminate()
                process.wait(5)
                process.stdout.close()

    def test_stops_when_asked(self):
        with tempfile.TemporaryDirectory() as folder:
            env = {**os.environ, "DATA": f"{folder}/data", "INDEX": f"{folder}/index.db", "PORT": "0"}
            process = subprocess.Popen([sys.executable, "-m", "server.app"], cwd=Path(__file__).parents[1], env=env, stdout=subprocess.PIPE, text=True)
            process.stdout.readline()
            process.send_signal(signal.SIGTERM)
            self.assertEqual(process.wait(5), 0)
            process.stdout.close()


if __name__ == "__main__":
    unittest.main()
