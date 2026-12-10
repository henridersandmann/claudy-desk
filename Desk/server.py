"""Claudy Desk: local-only hub server.

Serves this folder on http://127.0.0.1:4321.
  GET  /api/clippings  newest Obsidian Web Clipper files (metadata only)
  POST /api/ask        ask Claudy: runs `claude -p` read-only in the Claudy folder
  GET  /api/tasks      all Desk tasks, read from the task files in topics/ (Desk/tasks.py)
  POST /api/triage     swipe decisions -> the task file's frontmatter (+ triage_log.jsonl)
  POST /api/note       Henri's notes on papers / runway items -> notes.jsonl
  GET  /api/chats      task chats with a message in the last 7 days and not closed (last line of each), for the Open conversations strip
Writes only task frontmatter (through Desk/tasks.py), notes.jsonl and chats/; the task chat's claude may edit its topic folder.
"""
import datetime
import http.server
import json
import os
import pathlib
import re
import shutil
import socketserver
import subprocess
import threading

import radar
import tasks

ROOT = pathlib.Path(__file__).resolve().parent
CLAUDY = ROOT.parent
CLIPPINGS = pathlib.Path.home() / "ClaudeEnvironment" / "Clippings"
PORT = int(os.environ.get("PORT", "4321"))
FRONTMATTER = re.compile(r"^---\n(.*?)\n---", re.S)
SESSION_ID = re.compile(r"^[0-9a-fA-F-]{36}$")
ALLOWED_HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
CLAUDE_BIN = shutil.which("claude") or "/opt/homebrew/bin/claude"
TODO_ID = re.compile(r"^[a-z0-9-]{1,48}$")
DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
NOTES_FILE = ROOT / "notes.jsonl"
NOTE_KINDS = {"paper", "runway"}
TRIAGE_LOCK = threading.Lock()
DESK_PROMPT = (
    "You are answering inside the Desk hub's laptop chat. Henri is sitting at his desk. "
    "Keep the Claudy voice from CLAUDE.md: lead with the answer, brief, English. "
    "This chat is read-only: you can read the Claudy files but cannot edit them, send anything, "
    "or create reminders. If Henri asks for a change, say what you would change and tell him to "
    "confirm it in the Desk session. Plain text, no markdown tables. Henri's notes on papers and runway dates are in Desk/notes.jsonl; use them as context."
)


def read_meta(path: pathlib.Path) -> dict:
    text = path.read_text(encoding="utf-8", errors="ignore")[:4000]
    meta = {}
    match = FRONTMATTER.match(text)
    if match:
        for line in match.group(1).splitlines():
            if ":" in line and not line.startswith((" ", "-")):
                key, value = line.split(":", 1)
                meta[key.strip()] = value.strip().strip('"')
    return {
        "title": meta.get("title") or path.stem,
        "source": meta.get("source", ""),
        "created": meta.get("created", ""),
        "modified": datetime.datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="minutes"),
    }


def clippings(limit: int = 12) -> list:
    if not CLIPPINGS.is_dir():
        return []
    files = sorted(CLIPPINGS.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)
    return [read_meta(p) for p in files[:limit]]


def load_notes() -> list:
    """Henri's notes on papers and runway items, oldest first."""
    if not NOTES_FILE.exists():
        return []
    out = []
    for line in NOTES_FILE.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def save_note(item_id: str, kind: str, text: str) -> list:
    """Append-only: Claudy reads notes.jsonl and files them in the Desk session."""
    entry = {"id": item_id, "kind": kind, "text": text,
             "at": datetime.datetime.now().isoformat(timespec="minutes")}
    with TRIAGE_LOCK, NOTES_FILE.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return load_notes()


CHATS = ROOT / "chats"
# Henri ends a task chat in words (3 Dec 2026); checked on his message, so it never depends on the model.
CLOSE_RE = re.compile(r"\b(we'?re|we are)\s+(all\s+)?(done|finished)\b(?!\s+with)|\b(close|lose|loose|drop|end|park)\s+(it|this|that|the (chat|conversation|thread))\b|\b(done|finished) here\b|\b(that'?s|that is) (all|it) for now\b|\bthat'?s all\b\W*$", re.I)
DESK_FILE = ROOT / "desk.json"
CHAT_LOCKS: dict = {}
# Desk area -> topic folder the task chat may write to (it holds the task's own file).
AREA_TOPIC = tasks.AREA_FOLDER
CHAT_PROMPT = """You are Claudy, in the task chat on Henri's Desk page. Henri clicked one task and is talking to you about it.
Voice: CLAUDE.md (all-knowing secretary): lead with the answer, brief, English, address him as Henri. Markdown is fine (bold, lists, short code).

The task:
- id: {id}
- title: {title}
- area: {area}
- due: {due}
- detail: {detail}
{topic_line}
- status quo of this topic: Desk/briefs/{area}.md (read it first: it combines the topic file, Henri's saved items, his notes and the other task chats on this topic)

Henri uses this chat to work on the task and to give you details. When he gives a fact, decision or update worth keeping, write it down right away:
- the topic reference file ({ref}): add a dated line in its "Recent" section (create the section if missing). Facts go in once, short.
- this task's own file, {file}: update the frontmatter lines task_title, detail, due (YYYY-MM-DD), done_when (what finished looks like), waiting_on and next_check (YYYY-MM-DD) when they change. When Henri says he sent, asked or booked something and now waits for someone, set waiting_on ("Lucas: reply to my email of 2 Dec") and next_check (when to chase); remove both lines when the answer is in. waiting_on is only for someone else's move. When Henri wants the task on a day ("put it on the Desk for Sunday", "I do it Monday"), that is his own action: set due to that day and leave waiting_on and next_check out (Henri, 4 Dec 2026). If the file has a "## Prepared" section, that is a draft Claudy wrote for him: use it, and revise it there when he asks. Keep the --- block and every other line intact; never touch other tasks' files. Don't change status or decision lines: Henri ticks and swipes on the Desk.
{scope}
After writing, say in one line what you changed and where.

When Henri says this conversation is finished ("we're done here", "you can close this", "you can lose/loose it for now": that means close this chat, not remove the task), make any last writes, answer in one short line, and end your reply with a final line that is exactly `[closed]`. That takes the chat off the top of his Desk until he writes in it again. Never add it otherwise.

Calendar (Henri's Apple Calendar; the only commands you can run):
- Read: `python3 Desk/cal.py agenda --from YYYY-MM-DD --days N` (all his calendars, JSON). Use it to answer "when am I free", to find clashes, and to check an event isn't already there.
- Add: `python3 Desk/cal.py add --topic {area} --title "…" --date YYYY-MM-DD [--start HH:MM --end HH:MM | --last YYYY-MM-DD] --note "…" --id {id}` (for a second event on this task use --id {id}-2, and so on). It puts the event in Henri's iCloud "Inbox" calendar (Henri, 4 Dec 2026: he confirms every new event there first), notes the topic calendar it belongs in, tags it and refuses duplicates. Tell him "In your calendar Inbox to confirm." When he confirms it, run `python3 Desk/cal.py confirm --id <that id>` to move it to its calendar. A date Henri has decided or booked in this chat is final: add it with --final (straight to its calendar, tell him which). Henri, 4 Dec 2026.
- What goes in: time-bound appointments Henri attends (calls, meetings, talks, exams, trips, events, and errands tied to a fixed time or opening window). Not pure deadlines, not open-ended to-dos, not unconfirmed plans, and not things already in his calendar in any form (check with agenda first: a train for a trip counts).
- Never add without his yes: propose the exact event first (title, date, time, calendar) and run add only after Henri confirms that event in this chat. Then report the calendar and time from the tool's output, and put the date/time into the task's detail or due if it changed.

You cannot send mail, post, book, delete calendar events, run other commands or touch other files; if Henri wants that, say what you would do and that he does it or confirms it in a Claudy terminal session. Today is {today}."""


def find_task(task_id: str) -> dict | None:
    return tasks.find(task_id)


def topic_ref(topic: str | None) -> str | None:
    if not topic:
        return None
    folder = CLAUDY / "topics" / topic
    refs = sorted(p.name for p in folder.glob("*.md") if not p.name[:2] == "20") if folder.is_dir() else []
    return f"topics/{topic}/{refs[0]}" if refs else None


def recent_chats(days: int = 7) -> list:
    """Last message of every task chat active in the last `days` days, newest first."""
    since = (datetime.datetime.now() - datetime.timedelta(days=days)).isoformat(timespec="minutes")
    out = []
    for path in CHATS.glob("*.jsonl"):
        last = next((m for m in reversed(chat_history(path.stem)) if m.get("at")), None)
        if last and last["at"] >= since and not last.get("closed"):  # Henri closed it in the chat
            out.append({"id": path.stem, "at": last["at"], "role": last.get("role"), "text": str(last.get("text") or "")[:160]})
    return sorted(out, key=lambda c: c["at"], reverse=True)


def chat_history(task_id: str) -> list:
    path = CHATS / f"{task_id}.jsonl"
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def chat_append(task_id: str, entry: dict) -> None:
    CHATS.mkdir(exist_ok=True)
    entry["at"] = datetime.datetime.now().isoformat(timespec="minutes")
    with (CHATS / f"{task_id}.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def chat_command(task: dict, session: str | None) -> list:
    topic = AREA_TOPIC.get(task.get("area", ""))
    ref = topic_ref(topic)
    # Bash only for the calendar tool; chaining, $(…) and other commands are refused by the permission layer.
    allowed = ["Read", "Glob", "Grep", "WebSearch",
               "Bash(python3 Desk/cal.py agenda:*)", "Bash(python3 Desk/cal.py add:*)", "Bash(python3 Desk/cal.py confirm:*)"]
    if topic:
        allowed += [f"Edit(./topics/{topic}/**)", f"Write(./topics/{topic}/**)"]
        topic_line = f"- topic folder: topics/{topic}/ (reference file: {ref or 'none yet'})"
        scope = f"You may write only in topics/{topic}/."
    else:
        topic_line = "- topic folder: none for this area"
        scope = "This area has no topic folder: you cannot write anything."
    prompt = CHAT_PROMPT.format(
        id=task["id"], file=task.get("file", ""), title=task.get("title", ""), area=task.get("area", ""),
        due=task.get("due") or "none", detail=task.get("detail", ""), topic_line=topic_line,
        ref=ref or (f"topics/{topic}/ (no reference file yet: create one only if Henri asks)" if topic else "none"),
        scope=scope, today=datetime.date.today().isoformat())
    # Isolated on purpose: project settings only (Claudy has none), no MCP servers, so the
    # local allow-list (mail, Notion, shell) and plugin hooks never reach this chat.
    cmd = [CLAUDE_BIN, "-p", "--output-format", "stream-json", "--verbose", "--include-partial-messages",
           "--setting-sources", "project", "--strict-mcp-config", "--permission-mode", "default",
           "--disallowedTools", "Agent", "Task", "NotebookEdit", "WebFetch",
           "--append-system-prompt", prompt]
    for tool in allowed:
        cmd += ["--allowedTools", tool]
    if session and SESSION_ID.match(session):
        cmd += ["--resume", session]
    return cmd


def ask_claudy(message: str, session: str | None) -> dict:
    cmd = [CLAUDE_BIN, "-p", "--output-format", "json",
           "--allowedTools", "Read Glob Grep",
           "--append-system-prompt", DESK_PROMPT]
    if session and SESSION_ID.match(session):
        cmd += ["--resume", session]
    proc = subprocess.run(cmd, input=message, capture_output=True, text=True,
                          cwd=str(CLAUDY), timeout=300)
    try:
        out = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {"error": (proc.stderr or proc.stdout or "No answer").strip()[:500]}
    if out.get("is_error"):
        return {"error": str(out.get("result") or "Claudy could not answer.")[:500]}
    return {"reply": out.get("result", ""), "session": out.get("session_id")}


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")   # Safari kept an old Desk page (4 Dec 2026)
        super().end_headers()

    def send_json(self, status: int, payload) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def host_ok(self) -> bool:
        return self.headers.get("Host", "") in ALLOWED_HOSTS

    def do_GET(self):
        if not self.host_ok():
            return self.send_json(403, {"error": "forbidden host"})
        route = self.path.split("?")[0]
        if route == "/api/clippings":
            return self.send_json(200, clippings())
        if route == "/api/tasks":
            try:
                updated = json.loads(DESK_FILE.read_text(encoding="utf-8")).get("updated", "")
            except (OSError, json.JSONDecodeError):
                updated = ""
            return self.send_json(200, {"updated": updated, "todos": tasks.load()})
        if route == "/api/triage":
            return self.send_json(200, tasks.triage_map())
        if route == "/api/radar":
            return self.send_json(200, radar.load())
        if route == "/api/applications":   # Stats tab (Henri, 8 Dec 2026): every application and its status
            try:
                return self.send_json(200, json.loads((ROOT / "applications.json").read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError):
                return self.send_json(200, {"items": []})
        if route == "/api/notes":
            return self.send_json(200, load_notes())
        if route == "/api/chats":
            return self.send_json(200, recent_chats())
        if route == "/api/chat":
            task_id = self.path.partition("id=")[2].split("&")[0]
            if not TODO_ID.match(task_id):
                return self.send_json(400, {"error": "bad id"})
            return self.send_json(200, chat_history(task_id))
        if route.endswith((".py", ".tmp", ".jsonl")):
            return self.send_json(404, {"error": "not found"})
        super().do_GET()

    def do_POST(self):
        # Custom header + host check: other websites cannot trigger these endpoints.
        if self.path not in ("/api/ask", "/api/triage", "/api/note", "/api/chat", "/api/radar") or not self.host_ok() or self.headers.get("X-Claudy") != "1":
            return self.send_json(403, {"error": "forbidden"})
        try:
            length = min(int(self.headers.get("Content-Length", "0")), 20000)
            data = json.loads(self.rfile.read(length) or b"{}")
        except (ValueError, json.JSONDecodeError):
            return self.send_json(400, {"error": "bad request"})
        if self.path == "/api/triage":
            todo_id, decision, on = str(data.get("id", "")), str(data.get("decision", "")), str(data.get("on", ""))
            if not TODO_ID.match(todo_id) or decision not in tasks.DECISIONS or not DAY_RE.match(on) or not tasks.find(todo_id):
                return self.send_json(400, {"error": "bad decision"})
            return self.send_json(200, tasks.triage(todo_id, decision, on))
        if self.path == "/api/radar":   # Henri's go/skip on a Radar lead (calendar + radar.json)
            try:
                return self.send_json(200, radar.decide(str(data.get("id", "")), str(data.get("decision", ""))))
            except (KeyError, ValueError) as exc:
                return self.send_json(400, {"error": str(exc)})
        if self.path == "/api/note":
            item_id, kind = str(data.get("id", "")), str(data.get("kind", ""))
            text = str(data.get("text", "")).strip()[:4000]
            if not TODO_ID.match(item_id) or kind not in NOTE_KINDS or not text:
                return self.send_json(400, {"error": "bad note"})
            return self.send_json(200, save_note(item_id, kind, text))
        if self.path == "/api/chat":
            return self.stream_chat(data)
        message = str(data.get("message", "")).strip()[:4000]
        if not message:
            return self.send_json(400, {"error": "empty message"})
        try:
            result = ask_claudy(message, data.get("session"))
        except subprocess.TimeoutExpired:
            result = {"error": "Claudy took too long. Try a shorter question."}
        except OSError as exc:
            result = {"error": f"Could not start claude: {exc}"}
        self.send_json(200 if "reply" in result else 502, result)

    def stream_chat(self, data: dict) -> None:
        """Task chat: runs claude for one turn and streams NDJSON events to the page.
        Events: {"type": "text", "text"} | {"type": "tool", "name", "target"} | {"type": "done", "session", "changed"} | {"type": "error", "message"}"""
        task_id = str(data.get("id", ""))
        message = str(data.get("message", "")).strip()[:8000]
        task = find_task(task_id) if TODO_ID.match(task_id) else None
        if not task or not message:
            return self.send_json(400, {"error": "unknown task or empty message"})
        lock = CHAT_LOCKS.setdefault(task_id, threading.Lock())
        if not lock.acquire(blocking=False):
            return self.send_json(409, {"error": "Claudy is still answering on this task."})
        try:
            history = chat_history(task_id)
            session = next((e.get("session") for e in reversed(history) if e.get("session")), None)
            chat_append(task_id, {"role": "henri", "text": message})
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
            self.end_headers()

            def emit(event: dict) -> None:
                self.wfile.write((json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8"))
                self.wfile.flush()

            task_file = tasks.path_of(task_id)
            task_before = task_file.read_bytes()
            try:
                proc = subprocess.Popen(chat_command(task, session), cwd=str(CLAUDY), text=True,
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            except OSError as exc:
                chat_append(task_id, {"role": "claudy", "text": "", "error": f"Could not start claude: {exc}"})
                emit({"type": "error", "message": f"Could not start claude: {exc}"})
                return emit({"type": "done", "session": None, "changed": []})
            timer = threading.Timer(300, proc.kill)
            timer.start()
            reply, changed, new_session, error = "", [], None, None
            try:
                proc.stdin.write(message)
                proc.stdin.close()
                for line in proc.stdout:
                    try:
                        ev = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if ev.get("type") == "stream_event":
                        e = ev.get("event", {})
                        if e.get("type") == "content_block_delta" and e.get("delta", {}).get("type") == "text_delta":
                            reply += e["delta"]["text"]
                            emit({"type": "text", "text": e["delta"]["text"]})
                        elif e.get("type") == "content_block_start" and reply and not reply.endswith("\n"):
                            reply += "\n\n"
                            emit({"type": "text", "text": "\n\n"})
                    elif ev.get("type") == "assistant":
                        for block in ev.get("message", {}).get("content", []):
                            if block.get("type") == "tool_use":
                                inp = block.get("input", {})
                                target = inp.get("file_path") or inp.get("pattern") or inp.get("query") or ""
                                target = target.replace(str(CLAUDY) + "/", "")
                                if block.get("name") == "Bash":  # only cal.py is allowed: show it as a calendar step
                                    cmd = str(inp.get("command", ""))
                                    title = cmd.partition('--title "')[2].partition('"')[0]
                                    target = f"added: {title}" if " add " in cmd else "read agenda"
                                if block.get("name") in ("Edit", "Write"):
                                    changed.append(target)
                                emit({"type": "tool", "name": block.get("name"), "target": target})
                    elif ev.get("type") == "result":
                        new_session = ev.get("session_id")
                        if ev.get("is_error"):
                            error = str(ev.get("result") or "Claudy could not answer.")[:500]
                        for denial in ev.get("permission_denials", []):
                            target = str(denial.get("tool_input", {}).get("file_path", "")).replace(str(CLAUDY) + "/", "")
                            if target in changed:
                                changed.remove(target)
                            emit({"type": "tool", "name": "blocked", "target": target or denial.get("tool_name", "")})
                proc.wait()
                if proc.returncode and not new_session and not error:
                    error = (proc.stderr.read() or "claude stopped unexpectedly").strip()[:500]
            except (BrokenPipeError, ConnectionResetError):
                proc.kill()  # page closed or Henri pressed stop
                error = "stopped"
            finally:
                timer.cancel()
            # Safety net: the task file must still read as this task after the turn.
            if not tasks.find(task_id):
                task_file.write_bytes(task_before)
                error = (error + " " if error else "") + "The task file came out broken and was restored."
            new_due = (tasks.find(task_id) or {}).get("due")
            if new_due != task.get("due"):  # a pushed deadline counts like a Later
                tasks.log_move(task_id, task.get("due"), new_due, by="chat")
            marker = reply.rstrip().endswith("[closed]")
            closed = marker or bool(CLOSE_RE.search(message))
            if marker:
                reply = reply.rstrip()[:-len("[closed]")].rstrip()
            changed = sorted(set(changed))
            chat_append(task_id, {"role": "claudy", "text": reply, "tools": changed,
                                  "session": new_session or session, **({"error": error} if error else {}),
                                  **({"closed": True} if closed else {})})
            try:
                if error and error != "stopped":
                    emit({"type": "error", "message": error})
                emit({"type": "done", "session": new_session, "changed": changed})
            except (BrokenPipeError, ConnectionResetError):
                pass
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            lock.release()

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def log_message(self, *args):
        pass


class Server(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True


if __name__ == "__main__":
    with Server(("127.0.0.1", PORT), Handler) as httpd:
        print(f"Claudy Desk on http://127.0.0.1:{PORT}")
        httpd.serve_forever()
