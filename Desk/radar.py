"""The Opportunities Radar on the Desk (Henri, 4 Dec 2026): a local copy of the open Notion rows.

Henri decides each lead on the Desk: "go" puts it in its calendar (straight in, he decided),
"skip" files it and removes its unconfirmed Inbox event. The Desk server cannot reach Notion, so
the evening filing refreshes this file from Notion and writes Henri's decisions back.

  python3 Desk/radar.py list                 JSON, the Desk's view
  python3 Desk/radar.py put < rows.json      merge Notion rows (keeps Henri's decisions)
  python3 Desk/radar.py pending              decisions not yet written to Notion
  python3 Desk/radar.py synced ID            mark one decision as written to Notion

Row fields: id (Notion page id), notion (url), title, aspect (Notion Life Aspect), link, why,
status (Notion Status), date (YYYY-MM-DD), last (end day), start/end (HH:MM local, timed events),
cal_id (calendar tag id; default radar-<first 12 of id>), and after a decision: decision
(go|skip), decided_on, synced (true once Notion has it), cal (what happened in the calendar).
"""
import datetime
import json
import pathlib
import subprocess
import sys
import threading

ROOT = pathlib.Path(__file__).resolve().parent
FILE = ROOT / "radar.json"
LOCK = threading.Lock()
# Notion Life Aspect -> cal.py topic (calendar)
TOPIC = {"Business": "business", "Academic": "academic", "Exercise": "exercise", "Nutrition": "nutrition",
         "Travel": "travel", "Culture": "culture", "Personal Growth": "growth", "Overlap": "growth"}


def load() -> list:
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []


def _save(rows: list) -> None:
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(rows, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    tmp.replace(FILE)


def _cal(*args: str) -> dict:
    r = subprocess.run([sys.executable, str(ROOT / "cal.py"), *args], capture_output=True, text=True, timeout=60)
    if r.returncode:
        return {"error": (r.stderr or r.stdout).strip()[-300:]}
    return json.loads(r.stdout)


def decide(row_id: str, decision: str) -> dict:
    if decision not in ("go", "skip"):
        raise ValueError("decision must be go or skip")
    with LOCK:
        rows = load()
        row = next((r for r in rows if r["id"] == row_id), None)
        if not row:
            raise KeyError(row_id)
        cal_id = row.get("cal_id") or "radar-" + row_id[:12]
        if decision == "go" and row.get("date"):
            res = _cal("confirm", "--id", cal_id)   # an Inbox proposal exists: move it
            if "error" in res:
                args = ["add", "--final", "--topic", TOPIC.get(row.get("aspect"), "growth"), "--id", cal_id,
                        "--title", row["title"], "--date", row["date"],
                        "--note", (row.get("why") or "") + ("\n" + row["link"] if row.get("link") else "")]
                if row.get("start"):
                    args += ["--start", row["start"]] + (["--end", row["end"]] if row.get("end") else [])
                elif row.get("last"):
                    args += ["--last", row["last"]]
                res = _cal(*args)
            row["cal"] = res.get("error") or f"{res.get('status')} in {res.get('calendar')}"
        elif decision == "go":
            row["cal"] = "no date: Radar only"
        else:
            res = _cal("drop", "--id", cal_id)
            row["cal"] = "Inbox event removed" if res.get("status") == "dropped" else "no Inbox event"
        row.update(decision=decision, decided_on=datetime.date.today().isoformat(), synced=False)
        _save(rows)
        return row


def put(new_rows: list) -> list:
    """Merge Notion rows by id. Henri's unsynced decisions win; rows no longer open in Notion drop out
    unless they carry an unsynced decision."""
    with LOCK:
        old = {r["id"]: r for r in load()}
        keep = ("decision", "decided_on", "synced", "cal", "cal_id")
        out = []
        for r in new_rows:
            prev = old.pop(r["id"], {})
            out.append({**r, **{k: prev[k] for k in keep if k in prev and k not in r}})
        out += [r for r in old.values() if r.get("decision") and not r.get("synced")]
        _save(out)
        return out


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "list"
    if cmd == "list":
        out = load()
    elif cmd == "put":
        out = {"rows": len(put(json.load(sys.stdin)))}
    elif cmd == "pending":
        out = [r for r in load() if r.get("decision") and not r.get("synced")]
    elif cmd == "synced" and len(sys.argv) > 2:
        with LOCK:
            rows = load()
            for r in rows:
                if r["id"] == sys.argv[2]:
                    r["synced"] = True
            _save(rows)
        out = {"synced": sys.argv[2]}
    else:
        sys.exit(__doc__)
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
