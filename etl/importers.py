import base64
import hashlib
import io
import json
import re
import zipfile
from compression import zstd
from datetime import datetime, timezone
from html.parser import HTMLParser
from itertools import chain
from pathlib import Path

TAGS = r"agent-message|side-sessions-event|ci-monitor-event|preview-annotation-context|launch-selected-element|codex_internal_context|guardian_tool_descriptions|system-reminder|external_[\w-]+|in-app-browser-context|task-notification|local-command-[\w-]+|command-name|command-message|bash-std\w+|fork-boilerplate|environment_context|user_instructions|permissions[\w-]*|create-pr-command|artifact-content[\w-]*|turn_aborted|skill|INSTRUCTIONS"
INJECTED = re.compile(rf"^[ \t]*<({TAGS})\b[^>]*>.*?</\1[^>]*>", re.DOTALL | re.MULTILINE)
LEFTOVER = re.compile(rf"\s*(<({TAGS})\b|# AGENTS\.md instructions|Caveat: The messages below)")
TYPED = re.compile(r"</?(command-args|bash-input|pasted_content)\b[^>]*>")
ANSWERS = re.compile(r"<send_user_message_question_reply>(.*?)</send_user_message_question_reply>", re.DOTALL)
CITATION = re.compile("\ue200(?:file)?cite\ue202[^\ue201]*\ue201|【[^】]*†[^】]*】")
TRANSCRIPT = re.compile(r"\.jsonl(\.zst)?$")
PICTURES = ("image/png", "image/jpeg", "image/webp", "image/gif")
MARKERS = re.compile("[\ue200-\ue204]")
TEMPORARY = (OSError, MemoryError)
ROOTS = ("00000000-", "client-created-root")


class Unknown(Exception):
    pass


def epoch(value):
    if isinstance(value, dict):
        value = value.get("$date", value.get("$numberLong"))
        return epoch(value)
    if isinstance(value, str):
        try:
            value = float(value)
        except ValueError:
            try:
                parsed = datetime.fromisoformat(value)
            except ValueError:
                return None
            return (parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)).timestamp()
    if not value:
        return None
    return value / 1000 if value > 1e11 else float(value)


def dump(value):
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=1)


def part(kind, text):
    return kind, dump(text)


def answers(match):
    try:
        return "\n\n".join(f"{a['question']}\n{a['answer']}" for a in json.loads(match[1]))
    except (ValueError, KeyError, TypeError):
        return match[0]


def typed(text):
    text = ANSWERS.sub(answers, text)
    injected = "\n".join(m[0] for m in INJECTED.finditer(text))
    rest = TYPED.sub("", INJECTED.sub("", text)).strip()
    return [part("context", injected), part("context" if LEFTOVER.match(rest) else "text", rest)]


def flatten(content):
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        content = [content]
    texts = []
    for block in content or []:
        if isinstance(block, str):
            texts.append(block)
        elif isinstance(block, dict):
            heading = "\n".join(str(block[k]) for k in ("title", "url") if block.get(k))
            body = block.get("text") or f"[{block.get('type', 'block')}]"
            texts.append(f"{heading}\n{body}" if heading else body)
    return "\n".join(texts)


def picture(block):
    if not isinstance(block, dict) or block.get("type") != "image":
        return None
    source = block.get("source") or block
    type = source.get("media_type") or source.get("mimeType")
    return (type, source["data"]) if type in PICTURES and source.get("data") else None


def attached(block):
    return part("image" if picture(block) else "file", f"[{block.get('type')}]")


def image(file, path, stem, id, n):
    for stream, name in open_all(file, str(path), []):
        if TRANSCRIPT.sub("", name.rsplit("/", 1)[-1]) != stem:
            continue
        for line in stream:
            if id.encode() not in line:
                continue
            row = json.loads(line)
            if id in (row.get("uuid"), row.get("id")):
                blocks = (row.get("message") or {}).get("content") or (row.get("attachment") or {}).get("prompt")
                type, data = [p for p in map(picture, blocks) if p][n]
                return type, base64.b64decode(data)
    return None


def tally(usages, input, cached, output):
    usages = [u for u in usages if isinstance(u, dict)]
    add = lambda keys: sum(u.get(key) or 0 for u in usages for key in keys)
    return {"read": add(input), "cached": add(cached), "written": add(output)} if usages else None


def message(id, parent, role, parts, created=None, model=None):
    parts = [(kind, text) for kind, text in parts if text and text.strip()]
    return {"id": id, "parent": parent, "role": role, "parts": parts, "created": epoch(created), "model": model, "active": True}


def conversation(provider, id, title, messages, created=None, updated=None, model=None, project=None, subagent=False, usage=None):
    if id is None:
        raise ValueError("conversation without an id")
    messages = [m for m in messages if m["parts"]]
    times = [m["created"] for m in messages if m["created"]]
    first = next((t for m in messages if m["role"] == "user" for k, t in m["parts"] if k == "text"), "")
    return {
        "provider": provider,
        "id": str(id),
        "key": int.from_bytes(hashlib.blake2b(f"{provider}/{id}".encode(errors="replace"), digest_size=6).digest()),
        "title": (title or " ".join(first.split())[:90] or "Untitled").strip(),
        "created": epoch(created) or min(times, default=None),
        "updated": epoch(updated) or max(times, default=None),
        "model": model or next((m["model"] for m in reversed(messages) if m["model"]), None),
        "project": project,
        "subagent": subagent,
        "usage": usage,
        "messages": messages,
    }


def thread(messages, leaf=None, gaps=False):
    nodes = {m["id"]: m for m in messages}
    before = dict(zip(list(nodes)[1:], nodes)) if gaps else {}
    children, roots = {}, []
    for m in nodes.values():
        if m["parent"] in nodes and m["parent"] != m["id"]:
            children.setdefault(m["parent"], []).append(m)
        else:
            roots.append(m)
    if leaf not in nodes:
        leaf = max(reversed(nodes.values()), key=lambda m: m["created"] or 0, default={"id": None})["id"]
    path = set()
    while leaf in nodes and leaf not in path:
        path.add(leaf)
        parent = nodes[leaf]["parent"]
        leaf = parent if parent in nodes or str(parent).startswith(ROOTS) else before.get(leaf)
    ordered, seen, stack = [], set(), roots[::-1]
    while stack:
        m = stack.pop()
        if m["id"] in seen:
            continue
        seen.add(m["id"])
        m["active"] = m["id"] in path
        ordered.append(m)
        stack.extend(reversed(children.get(m["id"], [])))
    return ordered + [m | {"active": False} for id, m in nodes.items() if id not in seen]


def claude(c):
    messages = []
    for m in c["chat_messages"]:
        parts = []
        for b in m.get("content") or []:
            kind = b.get("type")
            if kind in ("text", "voice_note"):
                parts.append(part("text", b.get("text") or ""))
            elif kind == "thinking":
                parts.append(part("thinking", b.get("thinking") or "\n".join(s.get("summary") or "" for s in b.get("summaries") or [])))
            elif kind == "tool_use":
                parts.append(part("tool", f"{b.get('name')}\n{dump(b.get('input') or '')}"))
            elif kind == "tool_result":
                parts.append(part("tool", f"{b.get('name')} result\n{flatten(b.get('content'))}"))
            elif kind == "injected_prompt_block":
                parts.append(part("context", b.get("prompt") or ""))
            elif kind in ("image", "document"):
                parts.append(part("file", b.get("title") or f"[{kind}]"))
            elif kind != "token_budget":
                parts.append(part("context", b))
        if not any(kind == "text" and text.strip() for kind, text in parts):
            parts.append(part("text", m.get("text") or ""))
        for a in m.get("attachments") or []:
            parts.append(part("file", f"{a.get('file_name') or 'pasted text'}\n{a.get('extracted_content') or ''}"))
        for f in m.get("files") or []:
            parts.append(part("file", f.get("file_name") or "[file]"))
        role = "user" if m.get("sender") == "human" else "assistant"
        messages.append(message(m["uuid"], m.get("parent_message_uuid"), role, parts, m.get("created_at")))
    messages = thread(messages, c.get("current_leaf_message_uuid"), c.get("partial"))
    return conversation("claude", c["uuid"], c.get("name"), messages, c.get("created_at"), c.get("updated_at"), c.get("model"))


def claude_project(p):
    docs = [message(d.get("uuid"), None, "user", [part("file", f"{d.get('filename')}\n{d.get('content')}")], d.get("created_at"))
            for d in p.get("docs") or [] if d.get("content")]
    intro = message(p["uuid"], None, "user", [part("text", p.get("description") or ""), part("text", p.get("prompt_template") or "")], p.get("created_at"))
    return conversation("claude", p["uuid"], f"Project: {p.get('name') or 'untitled'}", [intro, *docs], p.get("created_at"), p.get("updated_at"), project=p.get("name"))


def claude_memory(m):
    parts = [part("text", m.get("conversations_memory") or "")]
    parts += [part("text", text) for text in (m.get("project_memories") or {}).values()]
    parts += [part("file", f"{f.get('path')}\n{f.get('content')}") for f in m.get("memory_files") or []]
    kind = "files" if "memory_files" in m else "summary"
    updated = max((f.get("updated_at") or "" for f in m.get("memory_files") or []), default=None)
    return conversation("claude", f"memory-{kind}-{m.get('account_uuid')}", f"Memory {kind}", [message("memory", None, "assistant", parts, updated)])


def claude_cloud(rows):
    sessions = {}
    for row in rows:
        sessions.setdefault(row["session_id"], []).append(row)
    for id, items in sessions.items():
        messages = []
        for n, row in enumerate(items):
            parts = []
            for b in row.get("content") or []:
                if b.get("type") == "text":
                    parts += typed(b.get("text") or "") if row.get("role") == "user" else [part("text", b.get("text") or "")]
                elif b.get("type") == "thinking":
                    parts.append(part("thinking", b.get("thinking") or b.get("text") or ""))
                else:
                    parts.append(part("tool", f"{b.get('name') or 'result'}\n{dump(b.get('input') or '') or flatten(b.get('content'))}"))
            messages.append(message(str(n), None, row.get("role"), parts, row.get("created_at")))
        yield conversation("claude-code", id, items[0].get("session_title"), messages)


def chatgpt_parts(m):
    content, meta = m.get("content") or {}, m.get("metadata") or {}
    kind, role = content.get("content_type"), (m.get("author") or {}).get("role")
    if kind == "thoughts":
        thoughts = content.get("thoughts") or content.get("parts") or []
        return [part("thinking", "\n\n".join(t if isinstance(t, str) else f"{t.get('summary', '')}\n{t.get('content', '')}" for t in thoughts))]
    if kind == "reasoning_recap":
        return [part("thinking", content.get("content") or flatten(content.get("parts")))]
    if kind == "user_editable_context":
        return [part("context", "\n\n".join(filter(None, (content.get("user_profile"), content.get("user_instructions"))))), part("context", flatten(content.get("parts")))]
    base = "text"
    if role == "system" or meta.get("is_visually_hidden_from_conversation"):
        base = "context"
    elif role == "tool" or (m.get("recipient") or "all") != "all":
        base = "tool"
    parts = []
    for p in content.get("parts") or []:
        if isinstance(p, str):
            parts.append(part(base, p))
        elif p.get("content_type") == "audio_transcription" or p.get("text"):
            parts.append(part(base, p.get("text") or ""))
        else:
            parts.append(part("file", f"[{(p.get('content_type') or 'attachment').replace('_asset_pointer', '')}] {p.get('asset_pointer') or ''}"))
    if not content.get("parts"):
        text = content.get("text") or content.get("result") or content.get("content")
        rest = {k: v for k, v in content.items() if k != "content_type" and v}
        parts.append(part(base if text else "context", text or (rest or "")))
    if role == "tool" or base == "tool":
        name = (m.get("author") or {}).get("name") or m.get("recipient") or "tool"
        parts = [(k, f"{name}\n{t}" if k == "tool" and t.strip() else t) for k, t in parts]
    for ref in meta.get("content_references") or []:
        if ref.get("matched_text", "").strip() and ref.get("alt"):
            parts = [(k, t.replace(ref["matched_text"], ref["alt"])) for k, t in parts]
    parts = [(k, MARKERS.sub("", CITATION.sub("", t))) for k, t in parts]
    return parts + [part("file", a.get("name") or "[file]") for a in meta.get("attachments") or []]


def chatgpt(c):
    messages = []
    for id, node in c["mapping"].items():
        m = node.get("message") or {}
        role = (m.get("author") or {}).get("role") or "system"
        messages.append(message(id, node.get("parent"), role, chatgpt_parts(m) if m else [], m.get("create_time"), (m.get("metadata") or {}).get("model_slug")))
    for id, node in c["mapping"].items():
        for child in node.get("children") or []:
            orphan = next((m for m in messages if m["id"] == child and not m["parent"]), None) if c["mapping"].get(child, {}).get("parent") is None else None
            if orphan:
                orphan["parent"] = id
    gizmos = (c.get("gizmo_id"), c.get("conversation_template_id"))
    project = next((g for g in gizmos if g and g.startswith("g-p-")), None)
    return conversation("chatgpt", c.get("conversation_id") or c.get("id"), c.get("title"), thread(messages, c.get("current_node"), c.get("partial")),
                        c.get("create_time"), c.get("update_time"), c.get("default_model_slug"), project)


DEEPSEEK_KINDS = {"REQUEST": "text", "RESPONSE": "text", "TEMPLATE_RESPONSE": "text", "THINK": "thinking"}


def deepseek(c):
    nodes = c["mapping"].items() if "mapping" in c else ((m.get("id"), {"parent": m.get("parent_id"), "message": m}) for m in c["messages"])
    messages = []
    for id, node in nodes:
        m = node.get("message") or {}
        types, parts = set(), []
        for f in m.get("fragments") or []:
            f = {"type": "RESPONSE", "content": f} if isinstance(f, str) else f
            kind = (f.get("type") or "").upper()
            types.add(kind)
            if kind == "FILE":
                parts += [part("file", x.get("file_name") or "[file]") for x in f.get("files") or [f]]
            elif kind in DEEPSEEK_KINDS:
                parts.append(part(DEEPSEEK_KINDS[kind], f.get("content") or ""))
            else:
                parts.append(part("tool", f"{kind}\n{dump(f.get('content') or f.get('results') or '')}"))
        if not parts:
            parts = [part("thinking", m.get("reasoning_content") or ""), part("text", m.get("content") or "")]
        role = (m.get("role") or "").lower()
        if role not in ("user", "assistant"):
            role = "user" if "REQUEST" in types or types == {"FILE"} else "assistant"
        parts += [part("file", f.get("file_name") or "[file]") for f in m.get("files") or []]
        messages.append(message(id, node.get("parent"), role, parts, m.get("inserted_at"), m.get("model")))
    leaf = c.get("current_message_id") or c.get("current_node")
    return conversation("deepseek", c["id"], c.get("title"), thread(messages, leaf), c.get("inserted_at"), c.get("updated_at"))


def grok(item):
    c, messages = item["conversation"], []
    for n, wrapper in enumerate(item.get("responses") or []):
        r = wrapper.get("response") or {}
        traces = r.get("agent_thinking_traces") or []
        traces = traces if isinstance(traces, list) else [traces]
        parts = [part("thinking", t if isinstance(t, str) else t.get("thinking_trace") or "") for t in traces]
        parts.append(part("text", r.get("message") or ""))
        role = "user" if str(r.get("sender")).lower() in ("human", "user") else "assistant"
        messages.append(message(r.get("_id") or n, r.get("parent_response_id") or (None if r.get("_id") else n - 1), role, parts, r.get("create_time"), r.get("model")))
    return conversation("grok", c.get("id") or c.get("_id"), c.get("title"), thread(messages, c.get("leaf_response_id")), c.get("create_time"), c.get("modify_time"))


class Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.out = []

    def handle_starttag(self, tag, attrs):
        self.out.append({"li": "\n- ", "p": "\n\n", "br": "\n", "tr": "\n", "pre": "\n```\n", "h1": "\n\n# ", "h2": "\n\n## ", "h3": "\n\n### "}.get(tag, ""))

    def handle_endtag(self, tag):
        self.out.append({"pre": "\n```\n", "td": " | "}.get(tag, ""))

    def handle_data(self, data):
        self.out.append(data)


def plain(html):
    parser = Text()
    parser.feed(html)
    return "".join(parser.out).strip()


def gemini(entry):
    prompt = entry["title"].removeprefix("Prompted ")
    answer = "\n\n".join(plain(x.get("html") or "") for x in entry.get("safeHtmlItem") or [])
    files = [part("file", s.get("value") or s.get("name") or "") for s in entry.get("subtitles") or []]
    id = hashlib.sha1(f"{entry.get('time')}{entry['title']}".encode("utf-8", "replace")).hexdigest()
    messages = [message("q", None, "user", [part("text", prompt), *files], entry.get("time")), message("a", "q", "assistant", [part("text", answer)], entry.get("time"))]
    return conversation("gemini", id, None, messages)


def claude_code(rows, stem, path):
    messages, seen, titles, prompts, usages, cwd, session = [], set(), {}, {}, {}, None, None
    for o in rows:
        cwd, session = cwd or o.get("cwd"), session or o.get("sessionId")
        kind = o.get("type")
        if kind in ("custom-title", "ai-title", "summary"):
            titles[kind] = o.get("customTitle") or o.get("aiTitle") or o.get("summary")
        queued = o.get("attachment") if kind == "attachment" else None
        if queued and queued.get("type") == "queued_command":
            prompt = queued.get("prompt")
            pictures = [b for b in prompt if picture(b)] if isinstance(prompt, list) else []
            text = flatten([b for b in prompt if b not in pictures] if pictures else prompt)
            by_hand = queued.get("commandMode") in (None, "prompt")
            messages.append(message(o.get("uuid"), None, "user", [*map(attached, pictures), *(typed(text) if by_hand else [part("context", text)])], o.get("timestamp")))
        if kind not in ("user", "assistant") or o.get("uuid") in seen:
            continue
        seen.add(o.get("uuid"))
        m, parts = o.get("message") or {}, []
        usages[m.get("id") or o.get("uuid")] = m.get("usage")
        content = m.get("content") or []
        for b in [{"type": "text", "text": content}] if isinstance(content, str) else content:
            if b.get("type") == "text":
                text = b.get("text") or ""
                if o.get("isMeta") or o.get("isCompactSummary"):
                    parts.append(part("context", text))
                else:
                    parts += typed(text) if kind == "user" else [part("text", text)]
            elif b.get("type") == "thinking":
                parts.append(part("thinking", b.get("thinking") or ""))
            elif b.get("type") == "tool_use":
                parts.append(part("tool", f"{b.get('name')}\n{dump(b.get('input') or '')}"))
            elif b.get("type") == "tool_result":
                parts.append(part("tool", f"result\n{flatten(b.get('content'))}"))
            else:
                parts.append(attached(b))
        model = m.get("model") if m.get("model") != "<synthetic>" else None
        messages.append(message(o.get("uuid"), None, kind, parts, o.get("timestamp"), model))
        # a second prompt under the same parent means the first one was rewound
        if kind == "user" and o.get("parentUuid") and any(k == "text" and t.strip() for k, t in parts):
            for m in messages[prompts.get(o["parentUuid"], len(messages)):-1]:
                m["active"] = False
            prompts[o["parentUuid"]] = len(messages) - 1
    subagent = "/subagents/" in path or stem.startswith("agent-")
    title = titles.get("custom-title") or titles.get("ai-title") or titles.get("summary")
    return conversation("claude-code", f"{session}/{stem}" if subagent else stem, title, messages, project=cwd, subagent=subagent,
                        usage=tally(usages.values(), ("input_tokens", "cache_creation_input_tokens"), ("cache_read_input_tokens",), ("output_tokens",)))


def codex(rows, stem):
    messages, cwd, model, subagent, total = [], None, None, False, None
    for n, o in enumerate(rows):
        p = o.get("payload") or {}
        kind, sub = o.get("type"), p.get("type")
        if kind == "session_meta" and cwd is None:
            cwd, subagent = p.get("cwd"), isinstance(p.get("source"), dict)
        elif kind == "turn_context":
            model = p.get("model") or model
        elif sub == "token_count":
            total = (p.get("info") or {}).get("total_token_usage") or total
        if kind != "response_item":
            continue
        role, parts = "assistant", []
        if sub == "message":
            role = p.get("role")
            for b in p.get("content") or []:
                text = b.get("text") or f"[{b.get('type')}]"
                parts += typed(text) if role == "user" else [part("text" if role == "assistant" else "context", text)]
        elif sub == "reasoning":
            parts.append(part("thinking", flatten(p.get("summary"))))
        elif sub in ("function_call", "custom_tool_call"):
            parts.append(part("tool", f"{p.get('name')}\n{dump(p.get('arguments') or p.get('input') or '')}"))
        elif sub in ("function_call_output", "custom_tool_call_output"):
            role = "tool"
            output = p.get("output")
            parts.append(part("tool", f"result\n{flatten(output)}"))
        elif sub == "web_search_call":
            parts.append(part("tool", f"web_search\n{dump(p.get('action') or '')}"))
        messages.append(message(str(n), None, role, parts, o.get("timestamp"), model if role == "assistant" else None))
    usage = tally([total], ("input_tokens",), ("cached_input_tokens",), ("output_tokens",))
    if usage:
        usage["read"] -= usage["cached"]
    return conversation("codex", stem, None, messages, project=cwd, subagent=subagent, usage=usage)


def pi(rows, stem):
    messages, usages, cwd, title = [], [], None, None
    for o in rows:
        cwd = cwd or (o.get("cwd") if o.get("type") == "session" else None)
        if o.get("type") == "session_info":
            title = o.get("name") or title
        m = (o.get("message") or {}) if o.get("type") == "message" else {}
        role, parts = m.get("role") or "system", []
        usages.append(m.get("usage"))
        content = m.get("content") or []
        for b in [{"type": "text", "text": content}] if isinstance(content, str) else content:
            if b.get("type") == "text":
                base = {"user": "text", "assistant": "text", "toolResult": "tool"}.get(role, "context")
                text = b.get("text") or ""
                parts.append(part(base, f"{m.get('toolName')} result\n{text}" if base == "tool" else text))
            elif b.get("type") == "thinking":
                parts.append(part("thinking", b.get("thinking") or ""))
            elif b.get("type") == "toolCall":
                parts.append(part("tool", f"{b.get('name')}\n{dump(b.get('arguments') or '')}"))
            else:
                parts.append(attached(b))
        if role == "bashExecution":
            parts.append(part("tool", f"$ {m.get('command')}\n{m.get('output')}"))
        if o.get("id"):
            messages.append(message(o["id"], o.get("parentId"), "tool" if role == "toolResult" else role, parts, o.get("timestamp"), m.get("model")))
    leaf = messages[-1]["id"] if messages else None
    usage = tally(usages, ("input", "cacheWrite"), ("cacheRead",), ("output",))
    if usage:
        usage["cost"] = sum((u.get("cost") or {}).get("total") or 0 for u in usages if u)
    return conversation("pi", stem, title, thread(messages, leaf), project=cwd, usage=usage)


def from_item(item):
    if not isinstance(item, dict):
        raise Unknown
    if "chat_messages" in item:
        return claude(item)
    if isinstance(item.get("mapping"), dict):
        is_deepseek = "inserted_at" in item or any("fragments" in (n.get("message") or {}) for n in item["mapping"].values())
        return deepseek(item) if is_deepseek else chatgpt(item)
    if isinstance(item.get("messages"), list) and "inserted_at" in item:
        return deepseek(item)
    if "conversation" in item and "responses" in item:
        return grok(item)
    if "time" in item and "title" in item and "Gemini" in f"{item.get('header')}{item.get('products')}":
        return gemini(item)
    if "prompt_template" in item and "docs" in item:
        return claude_project(item)
    if "conversations_memory" in item or "memory_files" in item:
        return claude_memory(item)
    raise Unknown


def stream_array(stream):
    decoder, buffer, size, eof = json.JSONDecoder(), "", 1 << 20, False
    while True:
        buffer = buffer.lstrip(" \t\r\n,")
        if buffer.startswith("]"):
            return
        try:
            item, end = decoder.raw_decode(buffer)
            if end == len(buffer) and not eof:
                raise ValueError
            yield item
            buffer = buffer[end:]
        except ValueError:
            if eof:
                raise ValueError("file is truncated or not valid JSON")
            chunk = stream.read(max(size, len(buffer)))
            eof = not chunk
            buffer += chunk


def lines(stream, path, skipped):
    broken = None
    for number, line in enumerate(stream, 1):
        if broken:
            skipped.append(f"{path}: line {broken} is not valid JSON")
            broken = None
        try:
            row = json.loads(line)
        except ValueError:
            broken = number if line.strip() else None
            continue
        if isinstance(row, dict):
            yield row


def parse_transcript(stream, path, skipped):
    stem = TRANSCRIPT.sub("", path.rsplit("/", 1)[-1])
    rows, head = lines(stream, path, skipped), []
    for row in rows:
        head.append(row)
        if row.get("type") == "session_meta":
            yield codex(chain(head, rows), stem)
        elif row.get("type") == "session":
            yield pi(chain(head, rows), stem)
        elif "sessionId" in row:
            yield claude_code(chain(head, rows), stem, path)
        else:
            continue
        return


def items_in(stream):
    head = stream.read(1)
    while head and head in " \t\r\n\ufeff":
        head = stream.read(1)
    if head == "[":
        yield from stream_array(stream)
        return
    data = json.loads(head + stream.read())
    if isinstance(data.get("conversations"), list):
        yield from data["conversations"]
    elif isinstance(data.get("claude_code_cloud"), list) and any("session_title" in r for r in data["claude_code_cloud"]):
        yield {"cloud": data["claude_code_cloud"]}
    else:
        yield data


def parse(stream, path, skipped):
    text = io.TextIOWrapper(stream, encoding="utf-8", errors="replace")
    if path.lower().endswith((".jsonl", ".jsonl.zst")):
        yield from parse_transcript(text, path, skipped)
        return
    unknown = 0
    for item in items_in(text):
        try:
            if isinstance(item, dict) and "cloud" in item:
                yield from claude_cloud(item["cloud"])
            else:
                yield from_item(item)
        except Unknown:
            unknown += 1
        except TEMPORARY:
            raise
        except Exception as error:
            skipped.append(f"{path}: {type(error).__name__} {error}")
    if unknown and path.rsplit("/", 1)[-1].startswith(("conversations", "prod-grok")):
        skipped.append(f"{path}: {unknown} conversations in an unknown format")


def open_all(source, path, skipped, depth=0):
    if path.lower().endswith(".zip"):
        with zipfile.ZipFile(source) as archive:
            for name in archive.namelist():
                if name.lower().endswith((".json", ".jsonl", ".jsonl.zst")) or (name.lower().endswith(".zip") and depth < 2):
                    try:
                        with archive.open(name) as entry:
                            yield from open_all(entry, f"{path}/{name}", skipped, depth + 1)
                    except TEMPORARY:
                        raise
                    except Exception as error:
                        skipped.append(f"{path}/{name}: {type(error).__name__} {error}")
    elif path.lower().endswith(".zst"):
        with zstd.open(source) as stream:
            yield stream, path
    else:
        yield source, path


def read(path, skipped):
    with Path(path).open("rb") as source:
        for stream, name in open_all(source, str(path), skipped):
            try:
                yield from parse(stream, name, skipped)
            except TEMPORARY:
                raise
            except Exception as error:
                skipped.append(f"{name}: {type(error).__name__} {error}")
