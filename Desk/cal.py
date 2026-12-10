#!/usr/bin/env python3
"""Claudy's Apple Calendar tool (EventKit via osascript JavaScript; needs Full Calendar Access).

  python3 Desk/cal.py agenda [--days 7] [--from YYYY-MM-DD]
      Every event in that window from all calendars (repeating events expanded), JSON, by start.
  python3 Desk/cal.py add --topic academic --title "…" --date 2026-12-10 [--start 09:00 --end 12:00] [--last 2026-12-12] [--note "…"] --id desk-id
      Creates one event in the iCloud "Inbox" calendar (Henri, 4 Dec 2026: he confirms first),
      tagged "[Claudy] Desk id: <id>", with "Goes to: <topic calendar>" in its notes.
      Skips (and says so) if that tag already exists around that date. Reads the event back.
      --final: a finalized date (Henri decided or booked it) goes straight to its topic calendar
      (Henri, 4 Dec 2026: "if these dates seem finalized put them into the calendar automatically").
      Proposals and Radar leads stay in the Inbox for his decision.
  python3 Desk/cal.py confirm --id desk-id
      Moves that event from Inbox to its topic calendar (on Henri's "confirm"). Henri can also
      just move it himself in Calendar.app.
  python3 Desk/cal.py drop --id desk-id
      Removes that event only if it is still an unconfirmed proposal in Inbox (Henri skipped it
      on the Desk Radar). Never touches any other calendar.
  python3 Desk/cal.py calendars
      Lists calendars with their account, to check the mapping.

Calendars are matched by name inside the iCloud account only, so the second "Privat"
(another account) is never touched.
"""
import argparse
import datetime
import json
import subprocess
import sys

# Topic (Desk area or topics/<folder>) -> iCloud calendar. Henri, 1 Dec 2026.
TOPIC_CAL = {
    "academic": "School", "exercise": "Hobby", "nutrition": "Nutrition",
    "culture": "Learning", "growth": "Learning", "personal-growth": "Learning",
    "nature": "Learning", "nature-finance": "Learning", "spanish": "Learning",
    "business": "Business", "job": "Income Job",
    "travel": "Privat", "personal": "Privat", "family": "Privat", "admin": "Privat",
}
ACCOUNT = "iCloud"
INBOX = "Inbox"  # every new event lands here until Henri confirms it
GOES = "Goes to: "
SKIP_READ = {"Siri Suggestions", "Scheduled Reminders", "Birthdays", "US Holidays"}
TAG = "[Claudy] Desk id: "

JXA = r"""
ObjC.import('EventKit');
function run(argv) {
  const a = JSON.parse(argv[0]);
  const st = $.EKEventStore.authorizationStatusForEntityType(0);
  if (st != 3) return JSON.stringify({error: 'Calendar access is not "Full Access" (status ' + st + '). System Settings > Privacy & Security > Calendars: set the app running Claudy to Full Access.'});
  const store = $.EKEventStore.alloc.init;
  const cals = store.calendarsForEntityType(0), all = [];
  for (let i = 0; i < cals.count; i++) all.push(cals.objectAtIndex(i));
  const d = s => $.NSDate.dateWithTimeIntervalSince1970(s);
  const t = x => x.timeIntervalSince1970;
  const s = x => (x && !x.isNil()) ? x.js : '';
  const row = e => ({calendar: s(e.calendar.title), account: s(e.calendar.source.title), title: s(e.title),
                     start: t(e.startDate), end: t(e.endDate), allday: !!e.allDay, location: s(e.location),
                     notes: s(e.notes)});
  const find = (from, to, list) => {
    const out = [], evs = store.eventsMatchingPredicate(store.predicateForEventsWithStartDateEndDateCalendars(d(from), d(to), list));
    for (let i = 0; i < evs.count; i++) out.push(evs.objectAtIndex(i));
    return out;
  };
  if (a.cmd === 'calendars')
    return JSON.stringify(all.map(c => ({calendar: s(c.title), account: s(c.source.title), writable: !!c.allowsContentModifications})));
  if (a.cmd === 'agenda')
    return JSON.stringify(find(a.from, a.to, cals).filter(e => a.skip.indexOf(s(e.calendar.title)) < 0).map(row));
  const named = n => all.find(c => s(c.title) === n && s(c.source.title) === a.account);
  const missing = n => JSON.stringify({error: 'No ' + a.account + ' calendar "' + n + '". Create it in Calendar.app (File > New Calendar > ' + a.account + ').'});
  if (a.cmd === 'confirm') {
    const inbox = named(a.calendar);
    if (!inbox) return missing(a.calendar);
    const ev = find(a.from, a.to, $([inbox])).find(e => s(e.notes).indexOf(a.tag) >= 0);
    if (!ev) return JSON.stringify({error: 'No Inbox event tagged ' + a.tag});
    const goes = (s(ev.notes).match(/Goes to: (.+)/) || [])[1];
    const target = goes && named(goes.trim());
    if (!target) return missing(goes || '?');
    ev.calendar = target;
    const err = Ref();
    if (!store.saveEventSpanCommitError(ev, 0, true, err)) return JSON.stringify({error: 'Move failed: ' + (err[0] ? s(err[0].localizedDescription) : 'unknown')});
    return JSON.stringify({status: 'confirmed', event: row(ev)});
  }
  if (a.cmd === 'drop') {   // only a Claudy proposal still waiting in the Inbox calendar
    const inbox = named(a.calendar);
    if (!inbox) return missing(a.calendar);
    const ev = find(a.from, a.to, $([inbox])).find(e => s(e.notes).indexOf(a.tag) >= 0);
    if (!ev) return JSON.stringify({status: 'none'});
    const err = Ref();
    if (!store.removeEventSpanCommitError(ev, 0, true, err)) return JSON.stringify({error: 'Remove failed'});
    return JSON.stringify({status: 'dropped'});
  }
  // add
  const cal = named(a.calendar);
  if (!cal) return missing(a.calendar);
  const homes = [cal].concat(a.target && named(a.target) ? [named(a.target)] : []);
  const dupe = find(a.start - 86400 * 2, a.end + 86400 * 2, $(homes)).find(e => s(e.notes).indexOf(a.tag) >= 0);
  if (dupe) return JSON.stringify({status: 'exists', event: row(dupe)});
  const ev = $.EKEvent.eventWithEventStore(store);
  ev.title = a.title; ev.startDate = d(a.start); ev.endDate = d(a.end); ev.allDay = a.allday;
  ev.notes = a.notes; ev.calendar = cal;
  const err = Ref();
  if (!store.saveEventSpanCommitError(ev, 0, true, err)) return JSON.stringify({error: 'Save failed: ' + (err[0] ? s(err[0].localizedDescription) : 'unknown')});
  const back = store.eventWithIdentifier(ev.eventIdentifier);
  return JSON.stringify({status: 'created', event: row(back)});
}
"""


def call(args: dict) -> dict | list:
    r = subprocess.run(["osascript", "-l", "JavaScript", "-e", JXA, json.dumps(args)],
                       capture_output=True, text=True, timeout=60)
    if r.returncode:
        sys.exit(f"osascript failed: {r.stderr.strip()}")
    out = json.loads(r.stdout)
    if isinstance(out, dict) and "error" in out:
        sys.exit(out["error"])
    return out


def local(ts: float) -> str:
    return datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%dT%H:%M")


def clean(e: dict) -> dict:
    return {"calendar": e["calendar"], "account": e["account"], "title": e["title"],
            "start": local(e["start"]), "end": local(e["end"]), "allday": e["allday"],
            "location": e["location"], "claudy": TAG.strip() in e["notes"]}


def stamp(day: datetime.date, hhmm: str = "00:00") -> float:
    return datetime.datetime.combine(day, datetime.time.fromisoformat(hhmm)).timestamp()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("calendars")
    g = sub.add_parser("agenda")
    g.add_argument("--days", type=int, default=7)
    g.add_argument("--from", dest="first", default=datetime.date.today().isoformat())
    w = sub.add_parser("add")
    for name in ("--topic", "--title", "--date", "--id"):
        w.add_argument(name, required=True)
    for name in ("--start", "--end", "--last"):
        w.add_argument(name)
    w.add_argument("--note", default="")
    w.add_argument("--final", action="store_true")
    c = sub.add_parser("confirm")
    c.add_argument("--id", required=True)
    dr = sub.add_parser("drop")
    dr.add_argument("--id", required=True)
    a = ap.parse_args()

    if a.cmd == "calendars":
        out = call({"cmd": "calendars"})
    elif a.cmd == "agenda":
        first = datetime.date.fromisoformat(a.first)
        out = [clean(e) for e in call({"cmd": "agenda", "from": stamp(first),
                                       "to": stamp(first + datetime.timedelta(days=a.days)), "skip": sorted(SKIP_READ)})]
        out.sort(key=lambda e: e["start"])
    elif a.cmd == "confirm":
        today = datetime.date.today()
        res = call({"cmd": "confirm", "calendar": INBOX, "account": ACCOUNT, "tag": TAG + a.id,
                    "from": stamp(today - datetime.timedelta(days=60)), "to": stamp(today + datetime.timedelta(days=400))})
        out = {"status": res["status"], **clean(res["event"])}
    elif a.cmd == "drop":
        today = datetime.date.today()
        out = call({"cmd": "drop", "calendar": INBOX, "account": ACCOUNT, "tag": TAG + a.id,
                    "from": stamp(today - datetime.timedelta(days=60)), "to": stamp(today + datetime.timedelta(days=400))})
    else:
        cal = TOPIC_CAL.get(a.topic)
        if not cal:
            sys.exit(f"Unknown topic {a.topic!r}. Known: {', '.join(sorted(TOPIC_CAL))}")
        day = datetime.date.fromisoformat(a.date)
        if a.start:
            end = a.end or (datetime.datetime.combine(day, datetime.time.fromisoformat(a.start))
                            + datetime.timedelta(hours=1)).strftime("%H:%M")
            start_ts, end_ts, allday = stamp(day, a.start), stamp(day, end), False
        else:
            last = datetime.date.fromisoformat(a.last) if a.last else day
            start_ts, end_ts, allday = stamp(day), stamp(last, "23:59"), True
        res = call({"cmd": "add", "calendar": cal if a.final else INBOX, "target": cal, "account": ACCOUNT, "title": a.title,
                    "start": start_ts, "end": end_ts, "allday": allday, "tag": TAG + a.id,
                    "notes": (a.note + "\n" if a.note else "") + ("" if a.final else GOES + cal + "\n") + TAG + a.id})
        out = {"status": res["status"], **clean(res["event"])}
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
