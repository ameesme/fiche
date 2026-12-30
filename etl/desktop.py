#!/usr/bin/env python3
import ctypes
import ctypes.util
import json
import os
import re
import struct
import sys
import zlib
from itertools import chain
from pathlib import Path

HOME = Path.home()
OUT = Path(__file__).resolve().parents[1] / "data" / "desktop"
CLAUDE = (HOME / "Library/Application Support/Claude", HOME / ".config/Claude")
CHATGPT = (HOME / "Library/Caches/Codex", HOME / "Library/Application Support/Codex", HOME / ".cache/Codex", HOME / ".config/Codex")
CHAT = re.compile(r"/backend-api/conversations?/[0-9a-f-]{36}(\?\S*)?$")
END = bytes.fromhex("d8410d97456ffaf4")
NUMBER = struct.Struct("<d")


def varint(data, at):
    value = shift = 0
    while True:
        byte = data[at]
        at += 1
        value |= (byte & 127) << shift
        shift += 7
        if byte < 128:
            return value, at


def snappy(data):
    size, at = varint(data, 0)
    out = bytearray()
    while at < len(data) and len(out) < size:
        tag = data[at]
        at += 1
        kind = tag & 3
        if kind == 0:
            length = tag >> 2
            if length >= 60:
                extra = length - 59
                length = int.from_bytes(data[at:at + extra], "little")
                at += extra
            out += data[at:at + length + 1]
            at += length + 1
            continue
        if kind == 1:
            length, offset = (tag >> 2 & 7) + 4, tag >> 5 << 8 | data[at]
            at += 1
        else:
            width = 2 if kind == 2 else 4
            length, offset = (tag >> 2) + 1, int.from_bytes(data[at:at + width], "little")
            at += width
        start = len(out) - offset
        if start < 0 or not offset:
            raise ValueError("damaged snappy data")
        piece = bytes(out[start:start + length])
        out += (piece * (length // len(piece) + 1))[:length]
    if len(out) != size:
        raise ValueError("damaged snappy data")
    return bytes(out)


def block(data, offset, size):
    body = data[offset:offset + size]
    return snappy(body) if data[offset + size] == 1 else body


def entries(data):
    end, at, key = len(data) - 4 - 4 * struct.unpack("<I", data[-4:])[0], 0, b""
    while at < end:
        shared, at = varint(data, at)
        fresh, at = varint(data, at)
        size, at = varint(data, at)
        key = key[:shared] + data[at:at + fresh]
        at += fresh
        yield key, data[at:at + size]
        at += size


def table(data):
    footer, at, handle = data[-48:], 0, []
    for _ in range(4):
        value, at = varint(footer, at)
        handle.append(value)
    for _, pointer in entries(block(data, *handle[2:])):
        offset, at = varint(pointer, 0)
        for key, value in entries(block(data, offset, varint(pointer, at)[0])):
            number = int.from_bytes(key[-8:], "little")
            if number & 255:
                yield key[:-8], number >> 8, value


def journal(data):
    record, at = b"", 0
    while at + 7 <= len(data):
        left = 32768 - at % 32768
        size, kind = struct.unpack("<HB", data[at + 4:at + 7])
        if left < 7 or not kind:
            at += left
            continue
        piece = data[at + 7:at + 7 + size]
        at += 7 + size
        record = piece if kind in (1, 2) else record + piece
        if kind in (1, 4):
            yield from batch(record)


def batch(record):
    sequence, count = struct.unpack("<QI", record[:12])
    at = 12
    for number in range(sequence, sequence + count):
        kind = record[at]
        size, at = varint(record, at + 1)
        key = record[at:at + size]
        at += size
        if kind:
            size, at = varint(record, at)
            yield key, number, record[at:at + size]
            at += size


class V8:
    def __init__(self, data, at):
        self.data, self.at, self.seen = data, at, []

    def number(self):
        value, self.at = varint(self.data, self.at)
        return value

    def take(self, size):
        self.at += size
        return self.data[self.at - size:self.at]

    def double(self):
        return NUMBER.unpack(self.take(8))[0]

    def peek(self):
        while self.data[self.at] == 0:
            self.at += 1
        return chr(self.data[self.at])

    def tag(self):
        tag = self.peek()
        self.at += 1
        return tag

    def keep(self, value):
        self.seen.append(value)
        return value

    def fill(self, target, end, numbers):
        while self.peek() != end:
            key = self.value()
            target[key if isinstance(key, str) else str(key)] = self.value()
        self.tag()
        for _ in range(numbers):
            self.number()
        return target

    def value(self):
        tag = self.tag()
        if tag == '"':
            return self.take(self.number()).decode("latin-1")
        if tag == "c":
            return self.take(self.number()).decode("utf-16-le", "replace")
        if tag == "S":
            return self.take(self.number()).decode("utf-8", "replace")
        if tag == "I":
            value = self.number()
            return value >> 1 ^ -(value & 1)
        if tag == "U":
            return self.number()
        if tag == "N":
            return self.double()
        if tag in "TF":
            return tag == "T"
        if tag in "_0-":
            return None
        if tag == "^":
            return self.seen[self.number()]
        if tag in "Dn":
            return self.keep(self.double())
        if tag in "yx":
            return self.keep(tag == "y")
        if tag == "Z":
            header = self.number()
            return int.from_bytes(self.take(header >> 1), "little") * (-1 if header & 1 else 1)
        if tag == "s":
            slot = len(self.seen)
            self.keep(None)
            self.seen[slot] = self.value()
            return self.seen[slot]
        if tag == "o":
            return self.fill(self.keep({}), "{", 1)
        if tag == ";":
            return self.fill(self.keep({}), ":", 1)
        if tag == "a":
            self.number()
            return list(self.fill(self.keep({}), "@", 2).values())
        if tag == "A":
            items = self.keep([])
            for _ in range(self.number()):
                items.append(self.value())
            self.fill({}, "$", 2)
            return items
        if tag == "'":
            items = self.keep([])
            while self.peek() != ",":
                items.append(self.value())
            self.tag()
            self.number()
            return items
        raise ValueError(f"unknown V8 tag {tag!r}")


def unwrap(data):
    return snappy(data[3:]) if data[:3] == b"\xff\x11\x02" else data


def decode(data):
    at = 0
    if data[0] == 255 and data[1] >= 16:
        at = 15 if data[2] == 254 else 2
    if data[at] == 255:
        _, at = varint(data, at + 1)
    return V8(data, at).value()


def content(path):
    try:
        return path.read_bytes()
    except OSError:
        return b""


def records(folder):
    newest = {}
    for file in folder.glob("IndexedDB/https_claude.ai_0.indexeddb.leveldb/*"):
        if file.suffix not in (".ldb", ".log"):
            continue
        try:
            for key, number, value in (table if file.suffix == ".ldb" else journal)(content(file)):
                if number > newest.get(key, (-1,))[0]:
                    newest[key] = number, value
        except (IndexError, ValueError, struct.error):
            # the app is still writing the last record, the next run gets it
            continue
    for _, value in newest.values():
        if value:
            try:
                yield value[varint(value, 0)[1]:]
            except IndexError:
                continue
    for file in folder.glob("IndexedDB/https_claude.ai_0.indexeddb.blob/**/*"):
        if file.is_file():
            yield content(file)


def details(value, found):
    if isinstance(value, dict):
        if isinstance(value.get("uuid"), str) and isinstance(value.get("name"), str) and "current_leaf_message_uuid" in value:
            found[value["uuid"]] = value
        value = list(value.values())
    if isinstance(value, list):
        for item in value:
            details(item, found)


def claude(folder):
    chats, known, failed = {}, {}, 0
    for data in records(folder):
        try:
            data = unwrap(data)
            if b"hub_transcript" not in data and b"clientState" not in data:
                continue
            value = decode(data)
        except (IndexError, ValueError, struct.error, RecursionError):
            failed += b"hub_transcript" in data
            continue
        tree = value.get("tree") if isinstance(value, dict) else None
        if isinstance(tree, dict) and tree.get("kind") == "hub_transcript" and tree.get("messages"):
            old = chats.get(value["conversationUuid"])
            if not old or value["writtenAt"] > old["writtenAt"]:
                chats[value["conversationUuid"]] = value
        else:
            details(value, known)
    for id, chat in chats.items():
        about, tree = known.get(id, {}), chat["tree"]
        if about.get("is_temporary"):
            continue
        yield id, {
            "partial": True, "uuid": id, "name": about.get("name"), "created_at": about.get("created_at"), "updated_at": chat["conversationUpdatedAt"],
            "model": about.get("model") or (tree.get("facts") or {}).get("model"),
            "current_leaf_message_uuid": tree["messages"][-1]["uuid"], "chat_messages": tree["messages"]}
    if failed:
        print(f"claude: {failed} chats could not be read", file=sys.stderr)


def brotli(data):
    mac = sys.platform == "darwin"
    name = "/usr/lib/libcompression.dylib" if mac else ctypes.util.find_library("brotlidec") or "libbrotlidec.so.1"
    library, size = ctypes.CDLL(name), max(len(data) * 16, 1 << 16)
    while size < 1 << 30:
        out = ctypes.create_string_buffer(size)
        if mac:
            library.compression_decode_buffer.restype = ctypes.c_size_t
            written = library.compression_decode_buffer(out, ctypes.c_size_t(size), data, ctypes.c_size_t(len(data)), None, 0xB02)
            done = 0 < written < size
        else:
            length = ctypes.c_size_t(size)
            done = library.BrotliDecoderDecompress(ctypes.c_size_t(len(data)), data, ctypes.byref(length), out) == 1
            written = length.value
        if done:
            return out.raw[:written]
        size *= 4
    raise ValueError("damaged brotli data")


def cached(data):
    start = 24 + struct.unpack("<I", data[12:16])[0]
    if not CHAT.search(data[24:start].decode("latin-1")):
        return None
    end = data.index(END, start)
    body, encoding = data[start:end], re.search(rb"content-encoding:\s*(\w+)", data[end:], re.IGNORECASE)
    encoding = encoding[1].lower() if encoding else b""
    if encoding == b"br":
        body = brotli(body)
    elif encoding == b"gzip":
        body = zlib.decompress(body, 31)
    return json.loads(body)


def chatgpt(folder):
    files = [p for p in folder.glob("**/Cache_Data/*_0") if p.is_file()]
    failed = 0
    for file in sorted(files, key=lambda p: p.stat().st_mtime):
        data = content(file)
        if len(data) < 24:
            continue
        try:
            chat = cached(data)
        except (OSError, ValueError, zlib.error, struct.error):
            failed += 1
            continue
        if not isinstance(chat, dict) or not chat.get("conversation_id") or chat.get("is_temporary_chat"):
            continue
        if "mapping" not in chat:
            chat["mapping"] = {m["id"]: {"id": m["id"], "parent": (m.get("metadata") or {}).get("parent_id"), "children": [], "message": m} for m in chat.pop("messages", [])}
        if chat["mapping"]:
            yield chat["conversation_id"], {**chat, "partial": True}
    if failed:
        print(f"chatgpt: {failed} cached files could not be read", file=sys.stderr)


def merge(old, new):
    first, last = (new, old) if (new.get("update_time") or 0) < (old.get("update_time") or 0) else (old, new)
    chat = {**first, **{k: v for k, v in last.items() if v is not None}}
    if "mapping" in chat:
        chat["mapping"] = {**{k: v for k, v in first["mapping"].items() if k not in last["mapping"]}, **last["mapping"]}
    else:
        present = {m["uuid"] for m in last["chat_messages"]}
        chat["chat_messages"] = [m for m in first["chat_messages"] if m["uuid"] not in present] + last["chat_messages"]
    return chat


def save(name, chats):
    folder, ids = OUT / name, set()
    for id, chat in chats:
        if not re.fullmatch(r"[\w-]+", id):
            continue
        target = folder / f"{id}.json"
        before = target.read_text("utf-8") if target.exists() else None
        after = json.dumps(merge(json.loads(before), chat) if before else chat, ensure_ascii=True)
        ids.add(id)
        if after != before:
            folder.mkdir(parents=True, exist_ok=True)
            partial = target.with_suffix(".part")
            partial.write_text(after, "utf-8")
            partial.replace(target)
    print(f"{name} desktop: {len(ids)} chats on this computer, {len(list(folder.glob('*.json')))} in the archive")


if __name__ == "__main__":
    sys.setrecursionlimit(20000)
    for name, read, folders in (("claude", claude, CLAUDE), ("chatgpt", chatgpt, CHATGPT)):
        present = [folder for folder in folders if folder.is_dir()]
        if present:
            save(name, chain.from_iterable(map(read, present)))
