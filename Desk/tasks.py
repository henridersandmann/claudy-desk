"""Desk tasks: one record per task (Henri, 1 Dec 2026).

A task is a markdown file in topics/<folder>/ whose frontmatter has `task: <id>`: either a
saved item that became a task, or a task file of its own (YYYY-MM-DD_<id>.md). The Desk,
the task chat and the scheduled jobs all read and write tasks only through this file.

  python3 Desk/tasks.py list [--open] [--area A]          JSON, sorted by due date
  python3 Desk/tasks.py new --area A --id ID --title T [--detail D] [--due YYYY-MM-DD] [--item topics/x/file.md]
  python3 Desk/tasks.py set ID key=value ...              change frontmatter fields; key= removes one
  python3 Desk/tasks.py triage ID now|later|file|claudy|done|reset [--on YYYY-MM-DD] [--by claudy] [--note N]
  python3 Desk/tasks.py missed ID [--due YYYY-MM-DD] [--note N]   overdue: file in reports/Missed.md; --due re-dates, else closes

Fields: task, area, task_title, detail, since, due, rank, week, status (open|done),
decision (now|later|file|claudy), decision_on, decision_at, done_on, and (Henri, 2 Dec 2026)
waiting_on (who or what the task waits for), next_check (YYYY-MM-DD: when to look again),
done_when (what finished looks like). History: Desk/triage_log.jsonl.
Work Claudy prepared for Henri (a draft, call notes, a comparison) goes in the file's body under
"## Prepared (d Mon)"; load() returns that section as "prepared".
"""
import argparse
import datetime
import json
import pathlib
import re
import sys
import threading

ROOT = pathlib.Path(__file__).resolve().parent
TOPICS = ROOT.parent / "topics"
LOG_FILE = ROOT / "triage_log.jsonl"
# Desk area -> folder in topics/
AREA_FOLDER = {"academic": "academic", "business": "business", "culture": "culture",
               "exercise": "exercise", "nutrition": "nutrition", "travel": "travel",
               "growth": "personal-growth", "nature": "nature-finance", "admin": "admin"}
FOLDER_AREA = {v: k for k, v in AREA_FOLDER.items()}
DECISIONS = {"now", "later", "file", "claudy", "done", "reset"}
FM = re.compile(r"\A---\n(.*?)\n---\n?", re.S)
PREPARED = re.compile(r"^## Prepared.*?(?=^## |\Z)", re.S | re.M)
ID_RE = re.compile(r"^[a-z0-9-]{1,48}$")
DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
LOCK = threading.Lock()


def _decode(v: str):
    if v.startswith('"'):
        try:
            return json.loads(v)
        except json.JSONDecodeError:
            return v.strip('"')
    return int(v) if v.isdigit() else v


def _encode(v) -> str:
    if isinstance(v, int) or (isinstance(v, str) and (DAY_RE.match(v) or ID_RE.match(v))):
        return str(v)
    return json.dumps(str(v), ensure_ascii=False)


def _fields(text: str) -> dict | None:
    m = FM.match(text)
    if not m:
        return None
    out = {}
    for line in m.group(1).splitlines():
        if ":" in line and not line.startswith((" ", "-", "\t")):
            k, v = line.split(":", 1)
            out[k.strip()] = _decode(v.strip())
    return out


def _now() -> str:
    return datetime.datetime.now().isoformat(timespec="minutes")


def load(open_only: bool = False, area: str | None = None) -> list:
    tasks = []
    for path in sorted(TOPICS.glob("*/20*.md")):
        text = path.read_text(encoding="utf-8", errors="ignore")
        f = _fields(text)
        if not f or not f.get("task"):
            continue
        t = {"id": str(f["task"]), "area": f.get("area") or FOLDER_AREA.get(path.parent.name, path.parent.name),
             "title": f.get("task_title") or f.get("title") or path.stem, "detail": f.get("detail", ""),
             "since": f.get("since"), "due": f.get("due") or None, "status": f.get("status", "open"),
             "file": str(path.relative_to(TOPICS.parent))}
        for k, name in (("rank", "rank"), ("week", "week"), ("decision", "decision"), ("decision_on", "on"),
                        ("decision_at", "at"), ("done_on", "done_on"), ("waiting_on", "waiting_on"),
                        ("next_check", "next_check"), ("done_when", "done_when"), ("missed", "missed")):
            if f.get(k) not in (None, ""):
                t[name] = f[k]
        prepared = PREPARED.search(text[FM.match(text).end():])
        if prepared:
            t["prepared"] = prepared.group(0).strip()
        if t["status"] not in ("open", "done"):  # a saved item's own lifecycle value
            t["status"] = "open"
        if (open_only and t["status"] == "done") or (area and t["area"] != area):
            continue
        tasks.append(t)
    return sorted(tasks, key=lambda t: (t["due"] or "9999", t["id"]))


def find(task_id: str) -> dict | None:
    return next((t for t in load() if t["id"] == task_id), None)


def path_of(task_id: str) -> pathlib.Path | None:
    t = find(task_id)
    return TOPICS.parent / t["file"] if t else None


def set_fields(task_id: str, **values) -> dict:
    """Change only the named frontmatter lines; None or "" removes a line."""
    with LOCK:
        path = path_of(task_id)
        if not path:
            raise KeyError(f"No task {task_id!r}")
        text = path.read_text(encoding="utf-8")
        m = FM.match(text)
        lines = m.group(1).splitlines()
        for key, value in values.items():
            idx = next((i for i, l in enumerate(lines) if l.split(":", 1)[0].strip() == key and not l.startswith(" ")), None)
            if value in (None, ""):
                if idx is not None:
                    lines.pop(idx)
            elif idx is None:
                lines.append(f"{key}: {_encode(value)}")
            else:
                lines[idx] = f"{key}: {_encode(value)}"
        new = "---\n" + "\n".join(lines) + "\n---\n" + text[m.end():]
        tmp = path.with_suffix(".tmp")
        tmp.write_text(new, encoding="utf-8")
        tmp.replace(path)
    return find(task_id)


def new(area: str, task_id: str, title: str, detail: str = "", due: str | None = None,
        item: str | None = None, since: str | None = None) -> dict:
    if area not in AREA_FOLDER or not ID_RE.match(task_id):
        raise ValueError(f"Bad area {area!r} or id {task_id!r}. Areas: {', '.join(AREA_FOLDER)}")
    if find(task_id):
        raise ValueError(f"Task {task_id!r} exists already")
    since = since or datetime.date.today().isoformat()
    fields = {"task": task_id, "area": area, "task_title": title, "detail": detail, "since": since,
              "due": due, "status": "open"}
    if item:  # a saved item becomes the task: add the task fields to its own file
        path = TOPICS.parent / item
        text = path.read_text(encoding="utf-8")
        m = FM.match(text)
        if not m or (_fields(text) or {}).get("task"):
            raise ValueError(f"{item} has no frontmatter or is a task already")
        extra = "\n".join(f"{k}: {_encode(v)}" for k, v in fields.items() if v not in (None, "") and k != "status")
        lines = [l for l in m.group(1).splitlines() if not l.startswith("status:")]
        path.write_text("---\n" + "\n".join(lines) + "\nstatus: open\n" + extra + "\n---\n" + text[m.end():], encoding="utf-8")
    else:
        folder = TOPICS / AREA_FOLDER[area]
        folder.mkdir(exist_ok=True)
        head = "\n".join(f"{k}: {_encode(v)}" for k, v in fields.items() if v not in (None, ""))
        (folder / f"{since}_{task_id}.md").write_text(f"---\n{head}\n---\n# {title}\n", encoding="utf-8")
    return find(task_id)


def triage(task_id: str, decision: str, on: str, by: str | None = None, note: str | None = None) -> dict:
    """A swipe or a job's decision: written into the task file, and appended to the log."""
    if decision not in DECISIONS or not DAY_RE.match(on):
        raise ValueError("bad decision or date")
    at = _now()
    if decision == "done":
        set_fields(task_id, status="done", done_on=on, decision=None, decision_on=None, decision_at=None)
    elif decision == "reset":
        set_fields(task_id, status="open", done_on=None, decision=None, decision_on=None, decision_at=None)
    else:
        set_fields(task_id, status="open", done_on=None, decision=decision, decision_on=on, decision_at=at)
    entry = {"id": task_id, "decision": decision, "on": on, "at": at}
    entry.update({k: v for k, v in (("by", by), ("note", note)) if v})
    with LOCK, LOG_FILE.open("a", encoding="utf-8") as log:
        log.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return triage_map()


def log_move(task_id: str, old: str | None, new: str | None, by: str) -> None:
    """A deadline pushed outside a swipe (e.g. in the task chat): logged so pushes count like Laters (Henri, 3 Dec 2026)."""
    entry = {"id": task_id, "decision": "moved", "from": old, "to": new,
             "on": datetime.date.today().isoformat(), "at": _now(), "by": by}
    with LOCK, LOG_FILE.open("a", encoding="utf-8") as log:
        log.write(json.dumps(entry, ensure_ascii=False) + "\n")


def missed(task_id: str, new_due: str | None = None, note: str | None = None) -> dict:
    """An overdue deadline is marked missed and filed in reports/Missed.md (Henri, 4 Dec 2026).
    With new_due the task stays open on that date; without it the task closes (window gone)."""
    t = find(task_id)
    if not t or not t.get("due") or (new_due and not DAY_RE.match(new_due)):
        raise ValueError(f"No task {task_id!r} with a due date, or bad new date")
    today = datetime.date.today().isoformat()
    if new_due:
        set_fields(task_id, due=new_due, missed=t["due"])
    else:
        set_fields(task_id, status="done", done_on=today, missed=t["due"], decision=None, decision_on=None, decision_at=None)
    title = "Bauantrag-Check (" + task_id + ")" if t["title"].startswith("Bauantrag-Check") else t["title"]  # private: label only
    line = (f"- {today} · {t['area']} · {title} · due {t['due']} missed · "
            + (f"re-dated to {new_due}" if new_due else "closed") + (f" · {note}" if note else "") + "\n")
    missed_file = ROOT.parent / "reports" / "Missed.md"
    with LOCK:
        if not missed_file.exists():
            missed_file.write_text("# Missed deadlines\nEvery task whose deadline passed while open (Henri, 4 Dec 2026). Newest last.\n\n", encoding="utf-8")
        with missed_file.open("a", encoding="utf-8") as f:
            f.write(line)
        with LOG_FILE.open("a", encoding="utf-8") as log:
            log.write(json.dumps({"id": task_id, "decision": "missed", "due": t["due"], "to": new_due,
                                  "on": today, "at": _now(), "by": "claudy"}, ensure_ascii=False) + "\n")
    return find(task_id)


def triage_map() -> dict:
    """{id: {decision, on, at}} as the Desk page expects it (done shown as a decision)."""
    out, closed = {}, {}
    try:   # who closed it (Henri, 4 Dec 2026: Show all lists what was closed without his tick)
        for line in LOG_FILE.read_text(encoding="utf-8").splitlines():
            e = json.loads(line) if line.strip() else {}
            if e.get("decision") in ("done", "missed"):
                closed[e["id"]] = e
            elif e.get("decision") == "reset":
                closed.pop(e.get("id"), None)
    except (OSError, json.JSONDecodeError):
        pass
    for t in load():
        if t["status"] == "done":
            out[t["id"]] = {"decision": "done", "on": t.get("done_on", "")}
            e = closed.get(t["id"], {})
            if e.get("by") == "claudy":
                out[t["id"]].update(by="claudy", note=e.get("note") or ("Missed: due " + t["missed"] if t.get("missed") else ""))
        elif t.get("decision"):
            out[t["id"]] = {"decision": t["decision"], "on": t.get("on", ""), "at": t.get("at", "")}
    return out


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    ls = sub.add_parser("list"); ls.add_argument("--open", action="store_true"); ls.add_argument("--area")
    nw = sub.add_parser("new")
    for a in ("--area", "--id", "--title"):
        nw.add_argument(a, required=True)
    nw.add_argument("--detail", default=""); nw.add_argument("--due"); nw.add_argument("--item")
    st = sub.add_parser("set"); st.add_argument("id"); st.add_argument("pairs", nargs="+")
    tr = sub.add_parser("triage"); tr.add_argument("id"); tr.add_argument("decision", choices=sorted(DECISIONS))
    tr.add_argument("--on", default=datetime.date.today().isoformat()); tr.add_argument("--by"); tr.add_argument("--note")
    ms = sub.add_parser("missed"); ms.add_argument("id"); ms.add_argument("--due"); ms.add_argument("--note")
    a = p.parse_args()
    try:
        if a.cmd == "list":
            out = load(a.open, a.area)
        elif a.cmd == "new":
            out = new(a.area, a.id, a.title, a.detail, a.due, a.item)
        elif a.cmd == "missed":
            out = missed(a.id, a.due, a.note)
        elif a.cmd == "set":
            out = set_fields(a.id, **dict(pair.split("=", 1) for pair in a.pairs))
        else:
            if not find(a.id):
                raise KeyError(f"No task {a.id!r}")
            triage(a.id, a.decision, a.on, a.by, a.note)
            out = find(a.id)
    except (KeyError, ValueError) as exc:
        sys.exit(str(exc))
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
