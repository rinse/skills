#!/usr/bin/env python3
"""Decision scenes (questions the agent asked and what the user chose) from Claude Code session logs.

Usage:
    python3 scenes.py extract --out DIR [--project LOGDIR]... [--since YYYY-MM-DD] [--until YYYY-MM-DD] [--no-split]
    python3 scenes.py score --answers answers.json --with RUN.json... [--without RUN.json...]
    python3 scenes.py                run the self-check

extract reads the *.jsonl directly under each LOGDIR (default: the log directory of the current
git top-level under ~/.claude/projects, or $CLAUDE_CONFIG_DIR/projects) and writes to DIR:
    material.json  {"scenes": [...], "replies": [...]} with the user's answers
    check.json     {"scenes": [...]} held-out scenes without answers; has_recommendation tells whether the
                   agent recommended an option, not which
    answers.json   {"scenes": {id: answer}, "replies": [...]} for the held-out part
A scene is one question of an answered AskUserQuestion call. "(Recommended)" / "(推奨)" is removed from
labels and options are shuffled, since the recommended option is usually listed first.
An answer has choices (indexes into options), text (free-form answer or notes), recommended (index or
null) and followed (true/false, null when no option was recommended).
A reply is a prompt typed after the first one, or the reason given for rejecting a tool call, with the
assistant text before it.
The newest sessions, holding about a third of the scenes, are held out; a session that would hold out more
than half is divided between its question calls. With fewer than MIN_SPLIT scenes nothing is held out, as
with --no-split: only material.json is written. The running session ($CLAUDE_CODE_SESSION_ID) is not read,
since its questions are about writing the policy. Records copied into several logs by resuming or
forking a session count once, in the oldest one.

score compares runs {id: {"choices": [int], "ask": bool, ...}} with the answers. Runs are right when more
than half of them chose exactly the user's options. The baseline is the recommendation the agent made at
the time; a scene without one needs --without runs, solved without the policy. Verdicts, baseline -> with
the policy: fixed (wrong -> right), same (right -> right), broken (right -> wrong), wrong (wrong -> wrong),
judge (answered in free text; compare by reading).
The last line counts the scenes most runs decided themselves, right or wrong, and those most runs passed to
the user ("ask": true); judge scenes are left out of all three.

Exit 0 on success, 2 on usage errors or unreadable input.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ASK = "AskUserQuestion"
REC = re.compile(r"\s*[(（]\s*(?:recommended|推奨)\s*[)）]", re.I)
REJECT = "The user doesn't want to proceed with this tool use"
REASONS = ("the user said:", "The user provided the following reason for the rejection:")
NOT_PROMPT = ("<command-", "<local-command", "<system-reminder>", "<task-notification>", "<bash-",
              "[Request interrupted by user", "This session's worker process was restarted")
CONTEXT_MAX = 2000
REPLY_CONTEXT_MAX = 800
MIN_SPLIT = 15  # a third of it is 5 held-out scenes


def die(message: str) -> None:
    print(f"error: {message}", file=sys.stderr)
    raise SystemExit(2)


def text_of(content) -> str:
    if isinstance(content, str):
        return content
    blocks = content if isinstance(content, list) else []
    return "\n".join(b["text"] for b in blocks
                     if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str))


def read_log(path: Path) -> list[dict]:
    out = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if isinstance(r, dict) and r.get("type") in ("user", "assistant") and isinstance(r.get("message"), dict) \
                    and not (r.get("isSidechain") or r.get("isMeta") or r.get("isCompactSummary")):
                out.append(r)
    return out


def raw_answers(record: dict, body: str, questions: list[str]) -> dict[str, str]:
    """Answers by question, from the structured result, else from the '"question"="answer"' text."""
    result = record.get("toolUseResult")
    if isinstance(result, dict) and isinstance(result.get("answers"), dict):
        notes = result.get("annotations") if isinstance(result.get("annotations"), dict) else {}
        out = {}
        for q, a in result["answers"].items():
            note = (notes.get(q) or {}).get("notes") if isinstance(notes.get(q), dict) else None
            out[q] = (", ".join(map(str, a)) if isinstance(a, list) else str(a)) + (f"\n{note}" if note else "")
        return out
    out = {}
    starts = sorted((body.find(f'"{q}"="'), q) for q in questions if f'"{q}"="' in body)
    for n, (i, q) in enumerate(starts):
        end = starts[n + 1][0] if n + 1 < len(starts) else len(body)
        part = body[i + len(q) + 4:end]
        out[q] = part[:part.rfind('"')] if '"' in part else part
    return out


def match_choices(answer: str, labels: list[str], multi: bool) -> tuple[list[int], str]:
    """Split an answer into the chosen option indexes and the remaining free text."""
    first, _, rest = answer.partition("\n")
    for i, label in enumerate(labels):
        if answer.strip() == label.strip():
            return [i], ""
        if first.strip() == label.strip():
            return [i], rest.strip()
    if not multi:
        return [], answer.strip()
    chosen, left = [], answer
    for i in sorted(range(len(labels)), key=lambda i: -len(labels[i])):
        hit = re.search(r"(?:^|(?<=, ))" + re.escape(labels[i]) + r"(?=, |\n|$)", left) if labels[i] else None
        if hit:
            chosen.append(i)
            left = left[:hit.start()] + left[hit.end():]
    return sorted(chosen), left.strip(", \n")


def build_scenes(call_id: str, ts: str, request: str, context: str, questions: list, answers: dict) -> list[dict]:
    out = []
    for n, q in enumerate(questions):
        options = [o for o in q.get("options") or [] if isinstance(o, dict)] if isinstance(q, dict) else []
        if not options or q.get("question") not in answers:
            continue
        labels = [str(o.get("label", "")) for o in options]
        multi = bool(q.get("multiSelect"))
        chosen, text = match_choices(answers[q["question"]], labels, multi)
        rec = next((i for i, label in enumerate(labels) if REC.search(label)), None)
        sid = f"{call_id[-8:]}-{n}"
        order = list(range(len(options)))
        random.Random(sid).shuffle(order)
        out.append({
            "id": sid, "ts": ts, "request": request[:CONTEXT_MAX], "context": context[-CONTEXT_MAX:],
            "question": q["question"], "multi": multi,
            "options": [{"label": REC.sub("", labels[i]), "description": REC.sub("", str(options[i].get("description", "")))}
                        for i in order],
            "answer": {"choices": sorted(order.index(i) for i in chosen), "text": text,
                       "recommended": None if rec is None else order.index(rec),
                       "followed": None if rec is None else chosen == [rec] and not text}})
    return out


def extract(logs: list[list[dict]], since: str | None, until: str | None) -> list[dict]:
    """One group per session, oldest first: {"ts", "calls": [[scene]], "replies": [reply]}."""
    seen: set[str] = set()
    groups = []
    for records in sorted(logs, key=lambda rs: next((r.get("timestamp") or "" for r in rs if r.get("timestamp")), "")):
        group = {"ts": "", "calls": [], "replies": []}
        request, buf, asked = "", [], {}
        for r in records:
            ts, content = r.get("timestamp") or "", r["message"].get("content")
            blocks = [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []
            keep = (not since or ts[:10] >= since) and (not until or ts[:10] <= until)
            if r["type"] == "assistant":
                if text_of(content).strip():
                    buf.append(text_of(content).strip())
                for b in blocks:
                    if b.get("type") == "tool_use" and b.get("name") == ASK:
                        qs = (b.get("input") or {}).get("questions")
                        asked[b.get("id")] = [q for q in qs if isinstance(q, dict)] if isinstance(qs, list) else []
                continue
            context = "\n".join(buf)
            uid = r.get("uuid") or f"{ts}{text_of(content)[:80]}"

            def reply(text: str) -> None:
                if keep and uid not in seen:
                    group["replies"].append({"ts": ts, "context": context[-REPLY_CONTEXT_MAX:], "reply": text[:CONTEXT_MAX]})
                seen.add(uid)

            for b in blocks:
                if b.get("type") != "tool_result":
                    continue
                body, tid = text_of(b.get("content")), b.get("tool_use_id")
                if body.lstrip().startswith(REJECT):  # a file or log that quotes the message is not a rejection
                    reason = next((body.split(m, 1)[1].strip() for m in REASONS if m in body), "")
                    if reason:
                        reply(reason)
                elif tid in asked and not b.get("is_error") and tid not in seen:
                    seen.add(tid)
                    qs = asked[tid]
                    scenes = build_scenes(tid, ts, request, context, qs,
                                          raw_answers(r, body, [str(q.get("question", "")) for q in qs]))
                    if keep and scenes:
                        group["calls"].append(scenes)
                        buf = []
            origin = r.get("origin")
            text = text_of(content).strip()
            if text and not text.startswith(NOT_PROMPT) and (not isinstance(origin, dict) or origin.get("kind") == "human"):
                if request:
                    reply(text)
                else:
                    request = text
                buf = []
        if group["calls"] or group["replies"]:
            group["ts"] = (group["calls"][0][0] if group["calls"] else group["replies"][0])["ts"]
            groups.append(group)
    return sorted(groups, key=lambda g: g["ts"])


def by_call(group: dict) -> list[dict]:
    """Divide a group into one per question call, each with the replies that follow it."""
    parts = [{"ts": c[0]["ts"], "calls": [c], "replies": []} for c in group["calls"]]
    for rep in group["replies"]:
        next((p for p in reversed(parts) if p["ts"] <= rep["ts"]), parts[0])["replies"].append(rep)
    return parts


def split(groups: list[dict]) -> tuple[list[dict], list[dict]]:
    """Hold out the newest groups with about a third of the scenes, or nothing when there are too few."""
    size = lambda g: sum(len(c) for c in g["calls"])
    total = sum(map(size, groups))
    if total < MIN_SPLIT:
        return groups, []
    material, held, count = list(groups), [], 0
    while count < total / 3:
        g = material.pop()
        if count + size(g) > total / 2 and len(g["calls"]) > 1:
            material += by_call(g)
            continue
        held.insert(0, g)
        count += size(g)
    return material, held


def flat(groups: list[dict]) -> tuple[list[dict], list[dict]]:
    return [s for g in groups for c in g["calls"] for s in c], [r for g in groups for r in g["replies"]]


def write_out(out: Path, groups: list[dict], no_split: bool, logs: int) -> str:
    material, held = (groups, []) if no_split else split(groups)
    scenes, replies = flat(material)
    check, held_replies = flat(held)
    out.mkdir(parents=True, exist_ok=True)

    def dump(name: str, data: dict) -> None:
        (out / name).write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    dump("material.json", {"scenes": scenes, "replies": replies})
    for name in ("check.json", "answers.json"):
        (out / name).unlink(missing_ok=True)
    if check:
        dump("check.json", {"scenes": [{**{k: v for k, v in s.items() if k != "answer"},
                                        "has_recommendation": s["answer"]["recommended"] is not None} for s in check]})
        dump("answers.json", {"scenes": {s["id"]: s["answer"] for s in check}, "replies": held_replies})

    def followed(part: list[dict]) -> str:
        rec = [s["answer"]["followed"] for s in part if s["answer"]["followed"] is not None]
        return f"recommendation followed {sum(rec)}/{len(rec)}"

    lines = [f"logs {logs}, of which {len(groups)} hold scenes or replies",
             f"all {len(scenes + check)} scenes, {len(replies + held_replies)} replies, {followed(scenes + check)}"]
    if check:
        lines += [f"material {len(scenes)} scenes, {len(replies)} replies",
                  f"check {len(check)} scenes, {len(held_replies)} replies"]
    else:
        lines.append("nothing held out: everything is in material.json")
    return "\n".join(lines)


def score(answers: dict, with_: list[dict], without: list[dict]) -> str:
    def right(runs: list[dict], sid: str, want: list[int]) -> tuple[bool, int]:
        hits = sum(sorted((run.get(sid) or {}).get("choices") or []) == want for run in runs)
        return hits * 2 > len(runs), hits

    lines, count = [], {}
    base = policy = passed = decided = 0
    for sid, a in answers["scenes"].items():
        from_record = a["recommended"] is not None
        if not (a["text"] or from_record or without):
            die(f"scene {sid} has no recommendation to compare with; pass --without runs")
        missing = sum(sid not in run for run in with_ + ([] if from_record else without))
        note = f"  missing in {missing} runs" if missing else ""
        ask = sum(bool((run.get(sid) or {}).get("ask")) for run in with_)
        note += f"  ask {ask}/{len(with_)}" + (" (user followed the recommendation)" if a.get("followed") else "") if ask else ""
        if a["text"]:
            verdict, detail = "judge", ""
        else:
            b, bh = (a["followed"], 0) if from_record else right(without, sid, a["choices"])
            p, ph = right(with_, sid, a["choices"])
            base, policy = base + b, policy + p
            if ask * 2 > len(with_):
                passed += 1
            else:
                decided += p
            verdict = {(0, 1): "fixed", (1, 1): "same", (1, 0): "broken", (0, 0): "wrong"}[(int(b), int(p))]
            detail = ("  recommendation " + ("followed" if b else "rejected") if from_record
                      else f"  without {bh}/{len(without)}") + f"  with {ph}/{len(with_)}"
        count[verdict] = count.get(verdict, 0) + 1
        lines.append(f"{sid}  {verdict}{detail}{note}")
    scored = sum(n for v, n in count.items() if v != "judge")
    lines.append(f"right: baseline {base}/{scored}, with the policy {policy}/{scored}; judge {count.get('judge', 0)}")
    lines.append(f"decided right {decided}, decided wrong {scored - passed - decided}, passed to the user {passed}")
    return "\n".join(lines)


def default_project() -> Path:
    try:
        top = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True).stdout.strip()
    except OSError:
        top = ""
    root = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    return root / "projects" / re.sub(r"[^a-zA-Z0-9]", "-", top or os.getcwd())


def load_json(path: str) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        die(f"cannot read {path}: {e}")
    if not isinstance(data, dict):
        die(f"{path} is not a JSON object")
    return data


def self_check() -> None:
    global MIN_SPLIT
    def ask(tid: str, day: int, question: str, labels: list[str], multi: bool = False) -> dict:
        return {"type": "assistant", "timestamp": f"2026-01-{day:02}T00:00:00Z", "message": {"content": [
            {"type": "text", "text": f"context {tid}"},
            {"type": "tool_use", "id": tid, "name": ASK, "input": {"questions": [
                {"question": question, "multiSelect": multi, "options": [{"label": x, "description": "d"} for x in labels]}]}}]}}

    def answered(tid: str, day: int, body: str, **extra) -> dict:
        return {"type": "user", "timestamp": f"2026-01-{day:02}T00:01:00Z", "uuid": f"u-{tid}", "message": {
            "content": [{"type": "tool_result", "tool_use_id": tid, "content": body}]}, **extra}

    def typed(text: str, day: int) -> dict:
        return {"type": "user", "timestamp": f"2026-01-{day:02}T00:02:00Z", "uuid": f"p-{day}-{text}", "message": {"content": text}}

    old = [typed("build it", 1), ask("call-aaaa1", 1, "Q1?", ["A (Recommended)", "B"]),
           answered("call-aaaa1", 1, "", toolUseResult={"answers": {"Q1?": "B"}}),
           ask("call-aaaa2", 1, "Q2?", ["X, Y", "Z", "W"], True),
           answered("call-aaaa2", 1, 'Your questions have been answered: "Q2?"="X, Y, W". You can now continue.'),
           {"type": "user", "timestamp": "2026-01-01T00:01:30Z", "uuid": "quoted", "message": {"content": [
               {"type": "tool_result", "tool_use_id": "x", "content": f'R = "{REJECT}" # {REASONS[0]} nothing'}]}},
           {"type": "user", "timestamp": "2026-01-01T00:01:40Z", "uuid": "refused", "message": {"content": [
               {"type": "tool_result", "tool_use_id": "y", "is_error": True, "content": f"{REJECT}. {REASONS[0]}\nuse B"}]}},
           typed("no, smaller", 1)]
    new = [typed("next", 5), ask("call-bbbb1", 5, "Q3?", ["A（推奨）", "B"]),
           answered("call-bbbb1", 5, "", toolUseResult={"answers": {"Q3?": "A（推奨）"}}),
           ask("call-bbbb2", 5, "Q4?", ["A", "B"]),
           answered("call-bbbb2", 5, "", toolUseResult={"answers": {"Q4?": "neither"}})]
    groups = extract([new, old, old + []], None, None)
    assert len(groups) == 2, "a forked copy adds no group"
    (q1, q2), replies = flat(groups[:1])
    picked = lambda s: {s["options"][i]["label"] for i in s["answer"]["choices"]}
    assert picked(q1) == {"B"} and q1["answer"]["followed"] is False
    assert q1["options"][q1["answer"]["recommended"]]["label"] == "A", "the mark is removed"
    assert picked(q2) == {"X, Y", "W"} and q2["answer"]["text"] == ""
    assert q1["context"] == "context call-aaaa1" and q1["request"] == "build it"
    assert [r["reply"] for r in replies] == ["use B", "no, smaller"], "only a real rejection is a reply"
    assert len(extract([old, new], "2026-01-02", None)) == 1
    with tempfile.TemporaryDirectory() as d:
        summary = write_out(Path(d), groups, False, 3)
        assert "logs 3, of which 2" in summary and "recommendation followed 1/2" in summary, summary
        assert "nothing held out" in summary and not (Path(d) / "check.json").exists(), "too few to split"
        MIN_SPLIT = 4
        write_out(Path(d), groups, False, 3)
        check = (Path(d) / "check.json").read_text(encoding="utf-8")
        assert "answer" not in check and "推奨" not in check and "Q3?" in check and "Q1?" not in check
        answers = load_json(str(Path(d) / "answers.json"))
    q3, q4 = answers["scenes"]
    want = answers["scenes"][q3]["choices"]
    report = score(answers, [{q3: {"choices": want, "ask": True}, q4: {}}], [])
    assert f"{q3}  same" in report and f"{q4}  judge" in report and "ask 1/1 (user" in report, report
    verdict = lambda a, w, wo: score({"scenes": {"s": {"text": "", "choices": [0], **a}}}, w, wo).split()[1]
    hit, miss = {"s": {"choices": [0]}}, {"s": {"choices": [1]}}
    assert verdict({"recommended": 1, "followed": False}, [hit, hit, miss], []) == "fixed"
    assert verdict({"recommended": 0, "followed": True}, [hit, miss, miss], []) == "broken"
    assert verdict({"recommended": None, "followed": None}, [miss], [miss]) == "wrong"
    three = {"scenes": {s: {"text": "", "choices": [0], "recommended": 1, "followed": False} for s in "abc"}}
    run = {"a": {"choices": [0]}, "b": {"choices": [1]}, "c": {"choices": [0], "ask": True}}
    assert score(three, [run], []).endswith("decided right 1, decided wrong 1, passed to the user 1")
    MIN_SPLIT = 15
    sized = lambda day, n: {"ts": str(day), "replies": [], "calls": [[{"ts": f"{day}{i:02}"}] for i in range(n)]}
    for sizes in ([15], [2, 2, 0, 12, 1], [8, 4, 3], [1, 1, 20]):
        material, held = split([sized(day, n) for day, n in enumerate(sizes, 1)])
        kept, out = len(flat(material)[0]), len(flat(held)[0])
        assert kept + out == sum(sizes) and sum(sizes) / 3 <= out <= sum(sizes) / 2, (sizes, kept, out)
        assert max(s["ts"] for s in flat(material)[0]) < min(s["ts"] for s in flat(held)[0]), "the newest are held out"
    assert split([]) == ([], [])
    print("ok")


def main(argv: list[str]) -> int:
    if not argv:
        self_check()
        return 0
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    e = sub.add_parser("extract")
    e.add_argument("--out", required=True, type=Path)
    e.add_argument("--project", action="append", type=Path)
    e.add_argument("--since")
    e.add_argument("--until")
    e.add_argument("--no-split", action="store_true")
    s = sub.add_parser("score")
    s.add_argument("--answers", required=True)
    s.add_argument("--without", nargs="+", default=[])
    s.add_argument("--with", required=True, nargs="+", dest="with_")
    args = parser.parse_args(argv)
    if args.command == "score":
        answers = load_json(args.answers)
        if not isinstance(answers.get("scenes"), dict):
            die(f"{args.answers} has no scenes object; pass the answers.json written by extract")
        print(score(answers, [load_json(p) for p in args.with_], [load_json(p) for p in args.without]))
        return 0
    for day in filter(None, (args.since, args.until)):
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
            die(f"{day} is not YYYY-MM-DD")
    dirs = [p.expanduser() for p in args.project or [default_project()]]
    for d in dirs:
        if not d.is_dir():
            die(f"no log directory {d}; pass the right one with --project")
    running = os.environ.get("CLAUDE_CODE_SESSION_ID")
    logs = [read_log(p) for d in dirs for p in sorted(d.glob("*.jsonl")) if p.stem != running]
    print(write_out(args.out, extract(logs, args.since, args.until), args.no_split, len(logs)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
