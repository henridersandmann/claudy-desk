# Claudy Desk

**A personal chief of staff built on Claude Code.** Claudy runs my week: it keeps one record per open task, drafts the work behind each one, scouts eight areas of my life for deadlines and opportunities, and puts proposed appointments in my calendar for me to confirm. The Desk is its front end: a small local web page where I triage the pile, talk to Claudy about a single task, and decide on leads.

I use it every day. This repo is the system with **demo data**; my own records stay private.

![Tasks](docs/desk-tasks.png)

## What it does

| | |
|---|---|
| **One record per task** | Every open task is a Markdown file with frontmatter (`due`, `detail`, `waiting_on`, `done_when`). Plain files, so Claude Code can read and edit them, and git keeps the history. |
| **The short pile** | The Desk shows only what matters today: overdue, due within the week, and work Claudy has prepared. Later and handed-off items stay out of sight until they return. |
| **Task chats** | Click a task and talk to Claudy about it. Each chat runs `claude -p` scoped to that task's file and topic, writes facts back into the record, and can propose calendar events. |
| **Radar** | Scout agents find events, programmes and openings. One timeline, soonest first. **Go** puts it in the calendar; **Skip** files it. |
| **Stats** | Every application (universities, jobs, programmes) and its stage, next hard date first. |
| **Calendar, inbox-first** | New events land in an "Inbox" calendar and move to their topic calendar only after I confirm. Apple Calendar via EventKit (`osascript` JXA). |
| **Missed means missed** | An overdue deadline is not silently re-dated: it is marked missed and logged in `reports/Missed.md`. Pushes count like "Later". |

<p float="left">
  <img src="docs/desk-radar.png" width="49%" alt="Radar" />
  <img src="docs/desk-stats.png" width="49%" alt="Stats" />
</p>

## Architecture

```mermaid
flowchart LR
    Me((Me)) -- tick / Later / Go / Skip --> Desk[Desk page<br/>index.html]
    Me -- task chat --> Desk
    Desk -- JSON API --> Server[server.py<br/>localhost only]
    Server -- claude -p --> CC[Claude Code<br/>+ CLAUDE.md voice]
    Server --> Tasks[tasks.py<br/>topics/*/YYYY-MM-DD_id.md]
    Server --> Radar[radar.py<br/>radar.json]
    Radar --> Cal[cal.py<br/>Apple Calendar]
    CC --> Tasks
    CC --> Cal
    Scouts[Scout agents<br/>.claude/agents] -- read-only findings --> CC
```

- **`Desk/server.py`**: a stdlib HTTP server bound to `127.0.0.1`, with a host allow-list and a custom header on every write. It serves the page and a small JSON API (`/api/tasks`, `/api/triage`, `/api/radar`, `/api/applications`, `/api/chat`), and streams task chats from `claude -p`.
- **`Desk/tasks.py`**: the task CLI. `new`, `set`, `list`, `triage`, `missed`. Every decision is appended to `triage_log.jsonl`, so the page and the agent share one history.
- **`Desk/cal.py`**: Apple Calendar through EventKit. `add` (Inbox by default, `--final` for decided dates), `confirm`, `drop` (Inbox only), `agenda`.
- **`Desk/radar.py`**: a local copy of a Notion "Opportunities Radar" database; `decide(id, go|skip)` writes the calendar event and keeps the decision until it syncs back.
- **`Desk/index.html`**: one file, no build step, no framework.
- **`.claude/agents/`**: scout agents, one per life area, read-only by design: they report, I decide.
- **`CLAUDE.md`**: the voice. Claudy talks like an experienced secretary: answer first, brief, direct, keeps raising an issue until it is acted on or dropped.

## Design rules

1. **Nothing goes out in my name without a yes.** Agents draft; I send.
2. **Files over databases.** Markdown with frontmatter is readable by me, by Claude and by git.
3. **One record per task, not one per mention.** Merge true duplicates only; important calls and applications stay separate.
4. **Proposals are visible and reversible.** Calendar inbox, Radar Go/Skip, a log line for every decision.
5. **No build step.** Python stdlib and one HTML file; it starts in under a second.

## Run the demo

Requirements: macOS, Python 3.10+, and [Claude Code](https://claude.com/claude-code) for the task chats.

```bash
git clone https://github.com/henridersandmann/claudy-desk.git
cd claudy-desk/Desk
python3 server.py            # → http://127.0.0.1:4321
```

```bash
python3 Desk/tasks.py list --open
python3 Desk/tasks.py new --area business --id my-task --title "Send the deck" --due 2026-12-12
python3 Desk/tasks.py triage my-task later --on 2026-12-14
```

The calendar commands need Full Calendar Access for the terminal (System Settings → Privacy & Security → Calendars) and calendars named as in `cal.py`.

## Status

A personal tool, built iteratively since September 2026 with Claude Code. The code comments keep the date and reason of each design decision. Not a product; ideas and issues welcome.

## License

MIT
