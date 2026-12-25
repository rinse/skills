#!/usr/bin/env python3
"""Candidate human corrections and answers in Claude Code session logs, for measuring knowledge coverage and use.

Usage:
    python3 sessions.py [--project DIR] [--since YYYY-MM-DD] [--until YYYY-MM-DD] [--json]
    python3 sessions.py                run the self-check

DIR defaults to ~/.claude/projects/<the git top-level's absolute path, every non-alphanumeric
character replaced by "-">. If that directory does not exist, pass --project.
Only *.jsonl directly under DIR are read (subagent transcripts in subdirectories are not).
Broken lines are counted and skipped.

Events per session (one file), in log order:
    request      the first prompt the human typed in the session
    prompt       every later prompt the human typed
    interrupt    a user message containing "[Request interrupted by user"
    tool_reject  a tool result beginning with "The user doesn't want to proceed with this tool use";
                 reason is the text after "the user said:" or
                 "The user provided the following reason for the rejection:"
    question     an AskUserQuestion call the human answered; text is its questions joined by " / ",
                 reason the tool result with each echoed `"<question>"=` removed, so the answers remain
    loop         the same tool with the same input 4 times in a row, or 3 failed (is_error) tool
                 results in a row; one event per run, and every human event starts a new run
A prompt is a user message with text, from no non-human origin, whose text is not an interrupt and
does not start with a command, local-command, bash, system-reminder or task-notification tag.
Meta, compact-summary and sidechain records yield no event of any kind.
"Permission to use ... has been denied" results come from permission rules, not the human: they
yield no tool_reject but count as failed results.

Each event has session (file stem), ts, kind, text (first 500 chars), reason, prev (the assistant's
text and "[Tool]" names since the previous human event, last 300 chars), turn (the number of
prompts so far in the session; the request is turn 1) and read_before (the Markdown files the
session read with the Read tool before the event, in first-read order). Turns and the request are
numbered over the whole session; --since and --until then keep the events whose UTC date lies in
the range, both ends inclusive.

reads counts, per Markdown file, the Read calls in the period and the sessions that made them.
Paths under the git top-level are shown relative to it.

Output goes to stdout only. Text: sessions, period, counts per kind and reads, then every event
except requests. --json: the same report, requests and read_before included, as one JSON object.
Exit 0 on success, 2 on usage errors.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import subprocess
import sys
from pathlib import Path

KINDS = ("request", "prompt", "interrupt", "tool_reject", "question", "loop")
ASK = "AskUserQuestion"
INTERRUPT = "[Request interrupted by user"
REJECT = "The user doesn't want to proceed with this tool use"
REASON_MARKERS = ("the user said:", "The user provided the following reason for the rejection:")
DENIED = ("Permission to use", "has been denied")
NOT_PROMPT = ("<command-name>", "<command-message>", "<command-args>", "<local-command-stdout>",
              "<local-command-caveat>", "<system-reminder>", "<task-notification>",
              "<bash-input>", "<bash-stdout>", "<bash-stderr>")
TEXT_MAX = 500
PREV_MAX = 300
REPEAT_RUN = 4
ERROR_RUN = 3


def read_jsonl(path: Path) -> tuple[list[dict], int]:
    """Parse one JSONL file into its JSON-object records and the number of broken lines (blank lines are neither)."""
    records, bad = [], 0
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                bad += 1
                continue
            if isinstance(obj, dict):
                records.append(obj)
            else:
                bad += 1
    return records, bad


def prompt_text(record: dict) -> str | None:
    """Return the text of a prompt the human typed, or None for every other record."""
    if record.get("type") != "user" or record.get("isMeta") or record.get("isCompactSummary") or record.get("isSidechain"):
        return None
    origin = record.get("origin")
    if isinstance(origin, dict) and origin.get("kind") != "human":
        return None
    message = record.get("message")
    text = _text(message.get("content") if isinstance(message, dict) else None).strip()
    if not text or INTERRUPT in text or text.startswith(NOT_PROMPT):
        return None
    return text


def rejection_reason(result: str) -> str | None:
    """Return the stripped text after the first reason marker of a tool rejection, or None if there is none."""
    found = [(result.find(m), m) for m in REASON_MARKERS if m in result]
    if not found:
        return None
    i, marker = min(found)
    return result[i + len(marker):].strip() or None


def summarize_prev(records: list[dict]) -> str:
    """Join the assistant text blocks (whitespace collapsed) and "[Name]" per tool_use with spaces; keep the last PREV_MAX chars."""
    parts = []
    for r in records:
        content = (r.get("message") or {}).get("content") if r.get("type") == "assistant" else None
        for b in content if isinstance(content, list) else []:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "text" and isinstance(b.get("text"), str) and b["text"].split():
                parts.append(" ".join(b["text"].split()))
            elif b.get("type") == "tool_use":
                parts.append(f"[{b.get('name')}]")
    return " ".join(parts)[-PREV_MAX:]


def markdown_read(block) -> str | None:
    """The file_path of a Read tool_use block whose path ends in .md, else None.
    ponytail: Read calls only; a file shown with cat or matched by Grep is not counted."""
    if isinstance(block, dict) and block.get("type") == "tool_use" and block.get("name") == "Read":
        path = (block.get("input") or {}).get("file_path")
        if isinstance(path, str) and path.endswith(".md"):
            return path
    return None


def extract_reads(records: list[dict]) -> list[tuple[str, str]]:
    """(ts, path) of every markdown_read in one session's main-thread assistant records, in order."""
    out = []
    for r in records:
        if r.get("type") == "assistant" and not r.get("isSidechain"):
            content = (r.get("message") or {}).get("content")
            out += [(r.get("timestamp") or "", p) for p in map(markdown_read, content if isinstance(content, list) else []) if p]
    return out


def extract_events(session: str, records: list[dict]) -> list[dict]:
    """Classify one session's records, in order, into events of KINDS with text, reason, prev, turn and read_before filled in."""
    events: list[dict] = []
    buf: list[dict] = []
    read: list[str] = []
    asked: dict[str, list[str]] = {}
    st = {"turn": 0, "key": None, "rep": 0, "errs": 0}

    def emit(kind: str, ts: str, text: str, reason: str | None = None, human: bool = True) -> None:
        events.append({"session": session, "ts": ts, "kind": kind, "text": text[:TEXT_MAX], "reason": reason,
                       "prev": summarize_prev(buf), "turn": st["turn"], "read_before": list(read)})
        if human:
            buf.clear()
            st.update(key=None, rep=0, errs=0)

    for r in records:
        if r.get("type") not in ("user", "assistant") or r.get("isSidechain") or r.get("isMeta") or r.get("isCompactSummary"):
            continue
        message = r.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        ts = r.get("timestamp") or ""
        if r["type"] == "assistant":
            buf.append(r)
            for b in content if isinstance(content, list) else []:
                path = markdown_read(b)
                if path and path not in read:
                    read.append(path)
                if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") == ASK:
                    questions = (b.get("input") or {}).get("questions")
                    asked[b.get("id")] = [str(q.get("question", "")) for q in questions if isinstance(q, dict)] \
                        if isinstance(questions, list) else []
                if isinstance(b, dict) and b.get("type") == "tool_use":
                    key = (b.get("name"), json.dumps(b.get("input"), sort_keys=True, ensure_ascii=False))
                    st["rep"] = st["rep"] + 1 if key == st["key"] else 1
                    st["key"] = key
                    if st["rep"] == REPEAT_RUN:
                        emit("loop", ts, f"{b.get('name')} called {REPEAT_RUN} times in a row with the same input: {key[1]}", human=False)
            continue
        for b in content if isinstance(content, list) else []:
            if not (isinstance(b, dict) and b.get("type") == "tool_result"):
                continue
            body = _text(b.get("content"))
            if body.lstrip().startswith(REJECT):
                emit("tool_reject", ts, body, rejection_reason(body))
            elif b.get("tool_use_id") in asked and not b.get("is_error"):
                answers = body
                for q in asked[b["tool_use_id"]]:
                    answers = answers.replace(f'"{q}"=', "")
                emit("question", ts, " / ".join(asked[b["tool_use_id"]]), answers.strip()[:TEXT_MAX])
            elif b.get("is_error") or all(m in body for m in DENIED):
                st["errs"] += 1
                if st["errs"] == ERROR_RUN:
                    emit("loop", ts, f"{ERROR_RUN} failed tool results in a row, the last: {body}", human=False)
            else:
                st["errs"] = 0
        text = prompt_text(r)
        if text is not None:
            st["turn"] += 1
            emit("request" if st["turn"] == 1 else "prompt", ts, text)
        elif not isinstance(r.get("origin"), dict) or r["origin"].get("kind") == "human":
            plain = _text(content)
            if INTERRUPT in plain:
                emit("interrupt", ts, plain.strip())
    return events


def filter_period(events: list[dict], since: str | None, until: str | None) -> list[dict]:
    """Keep the events whose ts date (its first 10 chars, UTC) lies in since..until, both inclusive and optional."""
    return [e for e in events if (since is None or e["ts"][:10] >= since) and (until is None or e["ts"][:10] <= until)]


def build_report(sessions: dict[str, list[dict]], bad_lines: int, since: str | None, until: str | None,
                 root: str | None = None) -> dict:
    """Extract and filter every session's events and reads into {sessions, first, last, counts, reads, bad_lines, events}.
    reads is [{"path", "reads", "sessions"}], most read first; paths under root are made relative to it."""
    def rel(path: str) -> str:
        return path[len(root) + 1:] if root and path.startswith(root.rstrip("/") + "/") else path

    events: list[dict] = []
    seen: set[tuple] = set()
    per_session = [filter_period(extract_events(name, recs), since, until) for name, recs in sessions.items()]
    for evs in sorted((e for e in per_session if e), key=lambda e: e[0]["ts"]):
        for e in evs:
            # a forked or resumed session copies earlier records; the same ts, kind and text is one event
            key = (e["ts"], e["kind"], e["text"])
            if key not in seen:
                seen.add(key)
                e["read_before"] = [rel(p) for p in e["read_before"]]
                events.append(e)
    reads: dict[str, dict] = {}
    seen_reads: set[tuple[str, str]] = set()
    for name, recs in sessions.items():
        for ts, path in extract_reads(recs):
            if (ts, path) in seen_reads or not filter_period([{"ts": ts}], since, until):
                continue
            seen_reads.add((ts, path))
            entry = reads.setdefault(rel(path), {"path": rel(path), "reads": 0, "sessions": set()})
            entry["reads"] += 1
            entry["sessions"].add(name)
    read_list = sorted(({**e, "sessions": len(e["sessions"])} for e in reads.values()), key=lambda e: (-e["reads"], e["path"]))
    stamps = sorted(e["ts"] for e in events)
    return {"sessions": len({e["session"] for e in events}), "first": stamps[0] if stamps else None,
            "last": stamps[-1] if stamps else None, "counts": {k: sum(e["kind"] == k for e in events) for k in KINDS},
            "reads": read_list, "bad_lines": bad_lines, "events": events}


def render_text(report: dict) -> str:
    """Render the summary (sessions, period, counts per kind, reads, bad lines), then every event except requests."""
    lines = [f"sessions: {report['sessions']}", f"period: {report['first']} .. {report['last']}",
             "counts: " + ", ".join(f"{k}={report['counts'][k]}" for k in KINDS)]
    lines += [f"read: {r['path']} reads={r['reads']} sessions={r['sessions']}" for r in report["reads"]]
    lines.append(f"bad lines: {report['bad_lines']}")
    for e in report["events"]:
        if e["kind"] == "request":
            continue
        lines.append("")
        lines.append(f"{e['ts']} {e['session']} turn {e['turn']} {e['kind']}: {' '.join(e['text'].split())}")
        if e["reason"]:
            lines.append(f"  reason: {e['reason']}")
        if e["prev"]:
            lines.append(f"  prev: {e['prev']}")
    return "\n".join(lines)


def render_json(report: dict) -> str:
    """Render the whole report, requests included, as one JSON object."""
    return json.dumps(report, ensure_ascii=False, indent=2)


def default_project_dir(toplevel: str, home: str) -> Path:
    """Return home/.claude/projects/<toplevel with every non-alphanumeric char replaced by "-">."""
    return Path(home) / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", toplevel)


def load_project(project_dir: Path, since: str | None = None) -> tuple[dict[str, list[dict]], int]:
    """Read every *.jsonl directly under project_dir into records per session (file stem) and the total of broken lines.
    With since, a file last modified before that UTC date is not opened: it cannot hold a later event, and the user's
    permission covers the period only."""
    sessions: dict[str, list[dict]] = {}
    bad_total = 0
    for path in sorted(project_dir.glob("*.jsonl")):
        if since and _mtime_date(path) < since:
            continue
        if path.is_file():
            sessions[path.stem], bad = read_jsonl(path)
            bad_total += bad
    return sessions, bad_total


def _mtime_date(path: Path) -> str:
    return datetime.datetime.fromtimestamp(path.stat().st_mtime, datetime.timezone.utc).date().isoformat()


def _text(content) -> str:
    """Join the text of a message content: a string, or the text blocks of a list."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    return "\n".join(b["text"] for b in content if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str))


def _date(text: str) -> str:
    return datetime.datetime.strptime(text, "%Y-%m-%d").date().isoformat()


def _self_check() -> None:
    import collections
    import contextlib
    import io
    import tempfile

    tick = iter(range(100_000))
    tool_ids: list[str] = []

    def rec(role: str, content, day: str = "2026-12-01", **extra) -> dict:
        n = next(tick)
        r = {"parentUuid": None, "isSidechain": False, "userType": "external", "cwd": "/repo",
             "sessionId": "s", "version": "2.0.0", "gitBranch": "main", "type": role, "uuid": f"u{n}",
             "timestamp": f"{day}T{n // 3600:02d}:{n // 60 % 60:02d}:{n % 60:02d}.000Z",
             "message": {"role": role, "content": content}}
        if role == "assistant":
            r["message"].update(id=f"msg_{n}", type="message", model="claude-x", stop_reason=None)
        r.update(extra)
        return r

    def user(text: str, **kw) -> dict:  # string content
        return rec("user", text, **kw)

    def typed(text: str, **kw) -> dict:  # list-of-blocks content
        return rec("user", [{"type": "text", "text": text}], **kw)

    def say(text: str) -> dict:
        return rec("assistant", [{"type": "text", "text": text}])

    def think(text: str) -> dict:
        return rec("assistant", [{"type": "thinking", "thinking": text, "signature": "sig"}])

    def call(name: str, tool_input: dict, **kw) -> dict:
        tool_ids.append(f"toolu_{len(tool_ids)}")
        return rec("assistant", [{"type": "tool_use", "id": tool_ids[-1], "name": name, "input": tool_input}], **kw)

    def result(body, error: bool = False) -> dict:
        block = {"type": "tool_result", "tool_use_id": tool_ids[-1] if tool_ids else "toolu_x", "content": body}
        if error:
            block["is_error"] = True
        # the top-level toolUseResult repeats the body, as real logs do; it must not count twice
        return rec("user", [block], toolUseResult=body)

    tags = ["<command-name>", "<command-message>", "<command-args>", "<local-command-stdout>",
            "<local-command-caveat>", "<system-reminder>", "<task-notification>",
            "<bash-input>", "<bash-stdout>", "<bash-stderr>"]
    said = (REJECT + ". The tool use was rejected (eg. if it was a file edit, the new_string was NOT written"
            " to the file). To tell you how to proceed, the user said:\nuse tabs here\n")
    gave = REJECT + ". The tool use was rejected. The user provided the following reason for the rejection:  too broad"
    bare = (REJECT + ". The tool use was rejected (eg. if it was a file edit, the new_string was NOT written"
            " to the file). STOP what you are doing and wait for the user to tell you how to proceed.")
    denied = "Permission to use Bash with command rm -rf build has been denied."

    # Records that are never prompts. Only type user/assistant with message.content may feed events.
    noise = [
        {"type": "file-history-snapshot", "messageId": "m0", "snapshot": {}, "isSnapshotUpdate": False},
        {"type": "permission-mode", "permissionMode": "default", "sessionId": "s"},
        {"type": "queue-operation", "operation": "enqueue", "timestamp": "2026-12-01T00:00:00.000Z",
         "sessionId": "s", "content": "QUEUED-TEXT"},
        {"type": "last-prompt", "lastPrompt": "LAST-PROMPT-TEXT", "sessionId": "s"},
        {"type": "api-request-blob", "hash": "h0", "sessionId": "s",
         "message": {"role": "user", "content": [{"type": "text", "text": "BLOB-TEXT"}]}},
        {"type": "system", "subtype": "local_command", "content": "SYSTEM-TEXT",
         "timestamp": "2026-12-01T00:00:00.000Z", "isMeta": False},
    ]
    not_prompts = noise + [
        user("META-TEXT", isMeta=True),
        user("COMPACT-TEXT", isCompactSummary=True),
        user("SIDE-TEXT", isSidechain=True),
        user("HANDBACK-TEXT", origin={"kind": "agent-handback"}),
        result("RESULT-TEXT"),
        say("ASSISTANT-TEXT"),
        typed("[Request interrupted by user]"),
        user("[Request interrupted by user for tool use]"),
    ] + [user(tag + "TAGGED-TEXT") for tag in tags]

    # Session "main": exclusions, prompt numbering, interrupts, rejections, truncation.
    long_prompt = "長" * 600
    long_reply = "詳" * 1000
    s_main = noise + [user("META-TEXT", isMeta=True)] + [user(tag + "x") for tag in tags] + [
        user("REQ-1 add a parser"),
        think("SECRET-THOUGHT"), say("I will read   the file\nfirst."), call("Read", {"file_path": "a.py"}),
        result("1\tprint()\n2\t# " + said), say("Done."),  # a file that quotes a rejection is not one
        typed("PROMPT-2 keep the old API"),
        user("COMPACT-TEXT", isCompactSummary=True),
        user("SIDE-TEXT", isSidechain=True), call("SideTool", {}, isSidechain=True),
        user("HANDBACK-TEXT", origin={"kind": "agent-handback"}),
        user("PROMPT-3 now the tests", origin={"kind": "human"}, promptSource="typed"),
        call("Edit", {"file_path": "a.py"}), result(said, error=True),
        call("Bash", {"command": "rm -rf build"}), result(denied, error=True),
        call("Bash", {"command": "make"}), result("[Request interrupted by user for tool use]", error=True),
        typed("[Request interrupted by user for tool use]"),
        typed("[Request interrupted by user]"),
        call("Write", {"file_path": "b.py"}), result(gave, error=True),
        call("Write", {"file_path": "c.py"}), result([{"type": "text", "text": bare}], error=True),
        user(long_prompt),
        say(long_reply), call("Bash", {"command": "make"}),
        user("PROMPT-5 thanks"),
        call("Read", {"file_path": "/repo/knowledge/k.md"}), result("1\tk"),
        call("Read", {"file_path": "/repo/knowledge/k.md"}), result("1\tk"),
        call(ASK, {"questions": [{"question": "Which DB does prod use?", "options": []}, {"question": "Region?"}]}),
        result('Your questions have been answered: "Which DB does prod use?"="Postgres"'),
        call(ASK, {"questions": [{"question": "Skip the tests?"}]}), result(said, error=True),
    ]
    answer = 'Your questions have been answered: "Postgres"'
    main_kinds = ["request", "prompt", "prompt", "tool_reject", "interrupt", "interrupt", "tool_reject",
                  "tool_reject", "prompt", "prompt", "question", "tool_reject"]
    main_turns = [1, 2, 3, 3, 3, 3, 3, 3, 4, 5, 5, 5]
    main_reasons = [None, None, None, "use tabs here", None, None, "too broad", None, None, None, answer, "use tabs here"]
    main_prevs = ["", "I will read the file first. [Read] Done.", "", "[Edit]", "[Bash] [Bash]", "",
                  "[Write]", "[Write]", "", (long_reply + " [Bash]")[-PREV_MAX:], "[Read] [Read] [AskUserQuestion]",
                  "[AskUserQuestion]"]
    main_read = [[]] * 10 + [["/repo/knowledge/k.md"]] * 2

    # Session "loop": repeated calls and failed results.
    s_loop = [user("LOOP-REQ")]
    for _ in range(4):
        s_loop += [call("Bash", {"command": "make test"}), result("ok")]  # loop: 4 identical calls
    bash4_ts = s_loop[-2]["timestamp"]
    s_loop += [call("Read", {"file_path": "a.py"}), result("ok")]
    for i in range(6):  # one loop for a run of 6; key order does not make the inputs differ
        s_loop += [call("Grep", {"pattern": "x", "path": "."} if i % 2 else {"path": ".", "pattern": "x"}), result("ok")]
    for _ in range(3):
        s_loop += [call("Glob", {"pattern": "*.py"}), result("ok")]  # 3 identical calls: no loop
    for i in range(4):
        s_loop += [call("Bash", {"command": f"echo {i}"}), result("ok")]  # same tool, other input: no loop
    s_loop += [call("Ls", {}), result("ok"), call("Ls", {}), result("ok"), user("LOOP-P2"),
               call("Ls", {}), result("ok"), call("Ls", {}), result("ok")]  # a prompt starts a new run
    s_loop += [call("Bash", {"command": "a"}), result("boom", error=True),
               call("Bash", {"command": "b"}), result("boom", error=True),
               call("Read", {"file_path": "x"}), result("ok")]  # 2 failures: no loop
    for i in range(5):
        s_loop += [call("Bash", {"command": f"c{i}"}), result("boom", error=True)]  # one loop for a run of 5
    s_loop += [call("Read", {"file_path": "y"}), result("ok")]
    for i in range(3):
        s_loop += [call("Bash", {"command": f"d{i}"}), result("boom", error=True)]  # loop: 3 failures
    s_loop += [call("Read", {"file_path": "z"}), result("ok")]
    for i in range(3):
        s_loop += [call("Bash", {"command": f"rm {i}"}), result(denied, error=True)]  # denials are failures
    s_loop += [call("Read", {"file_path": "w"}), result("ok")]
    for i in range(3):
        s_loop += [call("Edit", {"file_path": f"e{i}"}), result(said, error=True)]  # rejections are human events
    s_loop += [  # request blobs repeat calls and results; they must yield nothing
        {"type": "api-request-blob", "hash": "h1", "sessionId": "s", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "id": "toolu_b", "name": "Bash", "input": {"command": "make test"}}] * 4}},
        {"type": "api-request-blob", "hash": "h2", "sessionId": "s", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "toolu_b", "content": said, "is_error": True}] * 3}},
    ]
    loop_kinds = ["request", "loop", "loop", "prompt", "loop", "loop", "loop", "tool_reject", "tool_reject",
                  "tool_reject"]
    loop_turns = [1, 1, 1, 2, 2, 2, 2, 2, 2, 2]

    s_period = [user("P-0", day="2026-11-30"), user("P-1", day="2026-12-01"), user("P-2", day="2026-12-02"),
                user("P-3", day="2026-12-03")]
    s_old = [user("OLD-REQ", day="2026-11-01")]
    all_kinds = collections.Counter(main_kinds + loop_kinds + ["request", "prompt", "prompt", "prompt", "request"])

    def write(path: Path, records: list[dict], broken: tuple[str, ...] = ()) -> None:
        lines = [json.dumps(r, ensure_ascii=False) for r in records]
        lines[1:1] = broken
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        proj = root / "proj"
        (proj / "sub").mkdir(parents=True)
        write(proj / "main.jsonl", s_main, ("{broken json", '{"type": "user", "message":', "[1, 2]", ""))
        write(proj / "loop.jsonl", s_loop)
        write(proj / "period.jsonl", s_period)
        write(proj / "old.jsonl", s_old)
        write(proj / "sub" / "hidden.jsonl", [user("HIDDEN-REQ")])
        (proj / "notes.txt").write_text("not a session\n", encoding="utf-8")
        repo = root / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        home, empty_home = root / "home", root / "empty"
        empty_home.mkdir()
        default_dir = home / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", os.path.realpath(repo))
        default_dir.mkdir(parents=True)
        write(default_dir / "x.jsonl", [user("DEFAULT-REQ")])
        before = sorted(map(str, root.rglob("*")))

        def run(*argv: str) -> tuple[int, str, str]:
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                try:
                    code = main(list(argv))
                except SystemExit as e:
                    code = e.code
            return code, out.getvalue(), err.getvalue()

        # Reading: broken and non-object lines are counted and skipped, blank lines ignored.
        records, bad = read_jsonl(proj / "main.jsonl")
        assert (len(records), bad) == (len(s_main), 3), (len(records), bad)

        # Prompts: only text the human typed.
        for r in not_prompts:
            assert prompt_text(r) is None, r
        assert prompt_text(user("plain")) == "plain"
        assert prompt_text(typed("blocks")) == "blocks"
        assert prompt_text(user("human", origin={"kind": "human"}, promptSource="typed")) == "human"

        assert rejection_reason(said) == "use tabs here"
        assert rejection_reason(gave) == "too broad"
        assert rejection_reason(bare) is None

        assert summarize_prev([think("hidden"), say("a  b\n c"), call("Grep", {"pattern": "x"}), result("ok")]) == "a b c [Grep]"
        assert summarize_prev([]) == ""

        events = extract_events("main", records)
        assert [e["kind"] for e in events] == main_kinds, [e["kind"] for e in events]
        assert [e["turn"] for e in events] == main_turns, [e["turn"] for e in events]
        assert [e["reason"] for e in events] == main_reasons, [e["reason"] for e in events]
        assert [e["prev"] for e in events] == main_prevs, [e["prev"] for e in events]
        assert [e["read_before"] for e in events] == main_read, [e["read_before"] for e in events]
        assert events[10]["text"] == "Which DB does prod use? / Region?", events[10]["text"]
        assert {e["session"] for e in events} == {"main"}
        assert events[0]["text"] == "REQ-1 add a parser" and events[1]["text"] == "PROMPT-2 keep the old API"
        assert events[0]["ts"] == s_main[len(noise) + 1 + len(tags)]["timestamp"]
        assert events[8]["text"] == long_prompt[:TEXT_MAX] and len(events[8]["text"]) == 500
        assert len(events[9]["prev"]) == 300

        events = extract_events("loop", s_loop)
        assert [e["kind"] for e in events] == loop_kinds, [e["kind"] for e in events]
        assert [e["turn"] for e in events] == loop_turns, [e["turn"] for e in events]
        assert "Bash" in events[1]["text"] and "Grep" in events[2]["text"]
        assert events[1]["ts"] == bash4_ts  # the call that completes the run

        evs = [{"ts": t} for t in ("2026-11-30T23:59:59.999Z", "2026-12-01T00:00:00.000Z",
                                   "2026-12-02T23:59:59.999Z", "2026-12-03T00:00:00.000Z")]
        assert filter_period(evs, "2026-12-01", "2026-12-02") == evs[1:3]
        assert filter_period(evs, "2026-12-02", None) == evs[2:]
        assert filter_period(evs, None, "2026-11-30") == evs[:1]
        assert filter_period(evs, None, None) == evs

        assert default_project_dir("/home/u/w/skills/.wt/kh_sessions", "/home/u") == \
            Path("/home/u/.claude/projects/-home-u-w-skills--wt-kh-sessions")

        # Only *.jsonl directly under DIR; with since, files last modified before it stay unopened.
        sessions, bad = load_project(proj)
        assert sorted(sessions) == ["loop", "main", "old", "period"] and bad == 3, (sorted(sessions), bad)
        old_mtime = datetime.datetime(2026, 11, 1, 12, tzinfo=datetime.timezone.utc).timestamp()
        os.utime(proj / "old.jsonl", (old_mtime, old_mtime))
        assert "old" not in load_project(proj, "2026-11-15")[0] and "old" in load_project(proj, "2026-11-01")[0]

        # A forked session repeats records of its parent; each event is counted once.
        period = [r for r in s_period]
        one = build_report({"period": period}, 0, None, None)
        two = build_report({"period": period, "fork": period}, 0, None, None)
        assert two["events"] == one["events"] and two["sessions"] == 1, two

        # Reads: Markdown Read calls per file, a fork counted once, paths relative to the top-level.
        mine = build_report({"main": records, "fork": records}, 0, None, None, "/repo")
        assert mine["reads"] == [{"path": "knowledge/k.md", "reads": 2, "sessions": 1}], mine["reads"]
        assert mine["events"][-1]["read_before"] == ["knowledge/k.md"], mine["events"][-1]
        assert build_report({"main": records}, 0, "2026-12-02", None)["reads"] == [], "reads outside the period"

        code, out, _ = run("--project", str(proj), "--json")
        data = json.loads(out)
        assert code == 0 and data["bad_lines"] == 3 and data["sessions"] == 4, data
        assert data["counts"] == {k: all_kinds[k] for k in KINDS}, data["counts"]
        assert all(set(e) == {"session", "ts", "kind", "text", "reason", "prev", "turn", "read_before"}
                   for e in data["events"])
        assert data["reads"] == [{"path": "/repo/knowledge/k.md", "reads": 2, "sessions": 1}], data["reads"]
        assert {e["session"] for e in data["events"]} == {"main", "loop", "period", "old"}
        assert [e["reason"] for e in data["events"] if e["session"] == "main"] == main_reasons
        assert data["first"][:10] == "2026-11-01" and data["last"][:10] == "2026-12-03"

        # The period filters events numbered over the whole session.
        code, out, _ = run("--project", str(proj), "--since", "2026-12-01", "--until", "2026-12-02", "--json")
        data = json.loads(out)
        assert code == 0 and all("2026-12-01" <= e["ts"][:10] <= "2026-12-02" for e in data["events"])
        period = [(e["kind"], e["turn"], e["text"]) for e in data["events"] if e["session"] == "period"]
        assert period == [("prompt", 2, "P-1"), ("prompt", 3, "P-2")], period
        assert data["sessions"] == 3 and data["first"][:10] == "2026-12-01" and data["last"][:10] == "2026-12-02"

        code, out, _ = run("--project", str(proj))
        assert code == 0 and "PROMPT-2" in out and "use tabs here" in out and "Postgres" in out, out
        assert "read: /repo/knowledge/k.md reads=2 sessions=1" in out, out
        assert "REQ-1" not in out and "LOOP-REQ" not in out, out
        assert all(kind in out for kind in KINDS), out

        assert run("--project", str(proj), "--since", "2026/12/01")[0] == 2
        assert run("--project", str(root / "missing"))[0] == 2

        # The default DIR comes from the git top-level and HOME; a missing one asks for --project.
        me = [sys.executable, str(Path(__file__).resolve()), "--json"]
        done = subprocess.run(me, cwd=repo, env=dict(os.environ, HOME=str(empty_home)), capture_output=True, text=True)
        assert done.returncode == 2 and "--project" in done.stderr, (done.returncode, done.stderr)
        done = subprocess.run(me, cwd=repo, env=dict(os.environ, HOME=str(home)), capture_output=True, text=True)
        assert done.returncode == 0, (done.returncode, done.stderr)
        assert [e["text"] for e in json.loads(done.stdout)["events"]] == ["DEFAULT-REQ"]

        assert sorted(map(str, root.rglob("*"))) == before  # writes nothing
    print("self-check passed")


def main(argv: list[str]) -> int:
    if not argv:
        _self_check()
        return 0
    parser = argparse.ArgumentParser(prog="sessions.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--project", type=Path, help="session log directory (default: derived from the git top-level)")
    parser.add_argument("--since", type=_date, help="first UTC date to keep, YYYY-MM-DD")
    parser.add_argument("--until", type=_date, help="last UTC date to keep, YYYY-MM-DD")
    parser.add_argument("--json", action="store_true", help="print one JSON object")
    args = parser.parse_args(argv)
    project = args.project
    if project is None:
        top = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True)
        if top.returncode != 0:
            print("not inside a git repository; pass --project DIR (a directory under ~/.claude/projects)", file=sys.stderr)
            return 2
        project = default_project_dir(top.stdout.strip(), str(Path.home()))
    if not project.is_dir():
        print(f"{project}: no such session log directory; pass --project DIR (a directory under ~/.claude/projects)",
              file=sys.stderr)
        return 2
    top = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    sessions, bad_lines = load_project(project, args.since)
    report = build_report(sessions, bad_lines, args.since, args.until, top.stdout.strip() if top.returncode == 0 else None)
    print(render_json(report) if args.json else render_text(report))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
