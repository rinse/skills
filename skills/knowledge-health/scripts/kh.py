#!/usr/bin/env python3
"""Check that knowledge files still match the code their claims cite.

A claim in AGENTS.md, CLAUDE.md or knowledge/**/*.md ends with a footnote reference
`[^kh-<label>]`. The definition line names the code it rests on:

    [^kh-<label>]: `<anchor>` [`<anchor>` ...] [expect "<text>"]... [reject "<text>"]... [verified <sha12> <digest>]

    `path`          the whole file (`path/` is the directory's file list)
    `path#Heading`  a Markdown section, up to the next heading of the same or a shallower level
    `path::symbol`  a definition, up to the next non-empty line indented the same or less

Knowledge is read from the working tree; anchors are read at --rev (default HEAD).

Usage:
    python3 kh.py scan [--rev REV] [--since REV] [--json] [PATH ...]
        judge each claim VALID, SUSPECT, INVALID or UNVERIFIED, and list orphan and
        undefined footnotes, inline code and links whose target left the code (dead refs),
        and lines that repeat README*.md, docs/**/*.md or other knowledge (duplicates).
        --since REV keeps the claims whose anchor files or knowledge file changed in
        REV..rev, and takes REV as the baseline for dead refs.
        Exits 1 if a claim is INVALID or a dead ref is found, else 0.
    python3 kh.py stamp [--rev REV] FILE LABEL [LABEL ...]
        record `verified <sha12> <digest>` at REV on each label's definition line;
        every other byte of FILE stays. Exits 1 if a label could not be stamped.
    python3 kh.py diff [--rev REV] FILE LABEL
        show each anchor of LABEL, its range at REV, and its changes since the recorded sha
    python3 kh.py
        run the self-check

LABEL is the part after `kh-`. PATH and FILE are relative to the current directory.
Usage errors exit 2.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import os
import posixpath
import re
import subprocess
import sys
import tempfile
from urllib.parse import unquote

SUMMARY_KEYS = ("files", "claims", "VALID", "SUSPECT", "INVALID", "UNVERIFIED",
                "orphan", "undefined", "dead_refs", "duplicates")


def _sh(root: str, *args: str) -> subprocess.CompletedProcess:
    cmd = ["git", "-c", "core.quotepath=off", args[0]]
    if args[0] in ("log", "diff", "show"):
        cmd += ["--no-color", "--no-ext-diff"]
    elif args[0] == "grep":
        cmd.append("--no-color")
    return subprocess.run(cmd + list(args[1:]), cwd=root, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


def git(root: str, *args: str) -> str:
    """Run `git <args>` in root and return stdout; on failure raise with git's stderr.
    Pass --no-color, --no-ext-diff and -c core.quotepath=off so user config does not change the output."""
    p = _sh(root, *args)
    if p.returncode:
        raise RuntimeError(f"git {' '.join(args)} failed: {p.stderr.strip()}")
    return p.stdout


def _lines(text: str) -> list[str]:
    """Lines split on \\n only, a trailing \\r dropped, so line numbers match what editors show."""
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return [line[:-1] if line.endswith("\r") else line for line in lines]


def _slurp(root: str, rel: str) -> str:
    with open(os.path.join(root, rel), encoding="utf-8", newline="") as f:
        return f.read()


_REF = re.compile(r"\[\^kh-([A-Za-z0-9_-]+)\]")
_DEF = re.compile(r"^\[\^kh-([A-Za-z0-9_-]+)\]:(.*)$")
_FENCE = re.compile(r"^\s*(```|~~~)")
_HEAD = re.compile(r"^\s{0,3}#{1,6}\s")
_LIST = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
_TOKEN = re.compile(r'`([^`]*)`|\b(expect|reject)\s+"((?:[^"\\]|\\.)*)"|\bverified\s+([0-9a-f]{12})\s+([0-9a-f]{8}\.[0-9a-f]{6})')


def _content_lines(text: str):
    """(1-based line, line) outside a leading YAML frontmatter, fenced code and definition lines."""
    fence = False
    lines = _lines(text)
    front = 0
    if lines and lines[0].strip() == "---":
        front = next((i for i, line in enumerate(lines[1:], 2) if line.strip() == "---"), 0)
    for no, line in enumerate(lines, 1):
        if no <= front:
            continue
        if _FENCE.match(line):
            fence = not fence
        elif not fence and not _DEF.match(line):
            yield no, line


# --- footnotes and claims -------------------------------------------------------------


def parse_definition(line: str) -> dict | None:
    """`[^kh-...]:` line -> {"label", "anchors": [spec], "expect": [text], "reject": [text], "verified": (sha12, digest) | None}, else None.
    label excludes `kh-`; anchors are the backquoted specs; `\\"` inside a quoted text is a quote."""
    m = _DEF.match(line.rstrip("\r\n"))
    if not m:
        return None
    d = {"label": m.group(1), "anchors": [], "expect": [], "reject": [], "verified": None}
    for t in _TOKEN.finditer(m.group(2)):
        if t.group(1) is not None:
            d["anchors"].append(t.group(1))
        elif t.group(2):
            d[t.group(2)].append(t.group(3).replace('\\"', '"'))
        else:
            d["verified"] = (t.group(4), t.group(5))
    return d


def claim_sentence(block: str, end: int) -> str:
    """The sentence of a one-line block that ends where a reference starts (index `end`), every `[^kh-...]` removed, stripped.
    It starts after the last 。！？, or . ! ? followed by whitespace, before it (punctuation right before `end` and
    other references do not count, so `A.[^kh-a] B.[^kh-b]` gives `B.`), else at the start of the block."""
    prefix = _REF.sub("", block[:end])
    # closing emphasis, brackets and quotes after the full stop belong to the sentence: **A。**[^kh-a] gives **A。**
    core = prefix.rstrip("。！？.!? \t*_」』）)\"'")
    start = 0
    for m in re.finditer(r"[。！？]|[.!?](?=\s)", core):
        start = m.end()
    # the closing marker of a bold sentence before this one is not part of this sentence
    return re.sub(r"^(\*\*|__)\s+", "", prefix[start:].strip())


def extract_claims(text: str) -> list[dict]:
    """Each `[^kh-label]` reference outside fenced code and definition lines -> [{"label", "line", "claim"}] in text order.
    line is the 1-based line of the reference; its block (a paragraph, or a list item without its marker) is joined into
    one line with runs of whitespace collapsed to one space, then cut by claim_sentence."""
    claims: list[dict] = []
    block: list[tuple[int, str]] = []

    def flush() -> None:
        parts, starts, n = [], [], 0
        for no, t in block:
            t = re.sub(r"\s+", " ", t).strip()
            starts.append((n, no))
            parts.append(t)
            n += len(t) + 1
        joined = " ".join(parts)
        for m in _REF.finditer(joined):
            line = [no for off, no in starts if off <= m.start()][-1]
            claims.append({"label": m.group(1), "line": line, "claim": claim_sentence(joined, m.start())})
        block.clear()

    fence = False
    for no, line in enumerate(_lines(text), 1):
        if _FENCE.match(line):
            flush()
            fence = not fence
        elif fence or _DEF.match(line) or not line.strip():
            flush()
        elif _HEAD.match(line):
            flush()
            block.append((no, line))
            flush()
        else:
            m = _LIST.match(line)
            if m:
                flush()
                block.append((no, line[m.end():]))
            else:
                block.append((no, line))
    flush()
    return claims


# --- anchors -----------------------------------------------------------------------


def parse_anchor(spec: str) -> tuple[str, str, str | None]:
    """spec -> (kind, path, key): split at the first `#` ("heading") or `::` ("symbol"), else ("dir", path, None) when it
    ends with `/`, else ("file", path, None)."""
    cuts = [(i, kind, n) for kind, sep, n in (("heading", "#", 1), ("symbol", "::", 2)) if (i := spec.find(sep)) >= 0]
    if cuts:
        i, kind, n = min(cuts)
        return kind, spec[:i], spec[i + n:]
    return ("dir" if spec.endswith("/") else "file"), spec, None


def heading_range(text: str, heading: str) -> tuple[int, int] | None:
    """1-based inclusive lines of the ATX heading whose text equals `heading` (any number of `#`), up to the line before
    the next heading of the same or a shallower level, or the last line; None if there is no such heading."""
    lines = _lines(text)
    fence, found = False, None
    for no, line in enumerate(lines, 1):
        if _FENCE.match(line):
            fence = not fence
            continue
        m = None if fence else re.match(r"^ {0,3}(#{1,6})\s+(.*?)(?:\s+#+)?\s*$", line)
        if not m:
            continue
        if found is None:
            # inline code marks in a heading are not part of its text: `a.md#use .wt/` finds "## use `.wt/`"
            if m.group(2).replace("`", "") == heading.strip().replace("`", ""):
                found = (no, len(m.group(1)))
        elif len(m.group(1)) <= found[1]:
            return found[0], no - 1
    return (found[0], len(lines)) if found else None


def symbol_range(text: str, symbol: str) -> tuple[int, int] | None:
    """1-based inclusive lines of the first line defining `symbol` as a whole word (after
    def|class|function|func|fn|sub|interface|struct|type|const|let|var, or `symbol =` / `symbol:` after the indentation),
    up to the line before the next non-empty line indented the same or less; that line is included when it is only
    `}`, `)`, `]` or `end`. None if there is no such line.
    ponytail: lexical approximation, no language server or ctags; add a parser per language if anchors misfire."""
    s = re.escape(symbol)
    keyword = re.compile(rf"\b(?:def|class|function|func|fn|sub|interface|struct|type|const|let|var)\s+{s}(?!\w)")
    assign = re.compile(rf"^\s*{s}\s*(?:=(?!=)|:(?!:))")
    lines = _lines(text)

    def indent(line: str) -> int:
        return len(line) - len(line.lstrip())

    for i, line in enumerate(lines):
        if keyword.search(line) or assign.match(line):
            for j in range(i + 1, len(lines)):
                if lines[j].strip() and indent(lines[j]) <= indent(line):
                    return i + 1, j + 1 if lines[j].strip() in ("}", ")", "]", "end") else j
            return i + 1, len(lines)
    return None


def resolve_anchor(root: str, rev: str, spec: str) -> dict | None:
    """spec at rev -> {"spec", "kind", "path", "range": (start, end) | None, "content"}, or None when the file, directory,
    heading or symbol is missing. A file's content is `git show rev:path`, a directory's is
    `git ls-tree -r --name-only rev path`; range is set for headings and symbols only."""
    kind, path, key = parse_anchor(spec)
    out = {"spec": spec, "kind": kind, "path": path, "range": None, "content": ""}
    if kind == "dir":
        out["content"] = git(root, "ls-tree", "-r", "--name-only", rev, path)
        return out if out["content"].strip() else None
    p = _sh(root, "cat-file", "blob", f"{rev}:{path}")
    if p.returncode:
        return None
    out["content"] = p.stdout
    if kind != "file":
        rng = (heading_range if kind == "heading" else symbol_range)(p.stdout, key)
        if rng is None:
            return None
        out["range"] = rng
        out["content"] = "\n".join(_lines(p.stdout)[rng[0] - 1:rng[1]])
    return out


# --- digests and states ------------------------------------------------------------


def normalize(content: str) -> str:
    """Trailing whitespace removed from each line, runs of blank lines squeezed to one, leading and trailing blank lines dropped."""
    out: list[str] = []
    for line in _lines(content):
        line = line.rstrip()
        if not line and (not out or not out[-1]):
            continue
        out.append(line)
    while out and not out[-1]:
        out.pop()
    return "\n".join(out)


def anchor_digest(parts: list[tuple[str, str]]) -> str:
    """First 8 hex digits of sha256 (UTF-8) of the concatenation of `spec + "\\n" + normalize(content)` over (spec, content)."""
    data = "".join(spec + "\n" + normalize(content) for spec, content in parts)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()[:8]


def claim_digest(claim: str) -> str:
    """First 6 hex digits of sha256 (UTF-8) of the claim."""
    return hashlib.sha256(claim.encode("utf-8")).hexdigest()[:6]


def judge(defn: dict, claim: str, contents: list[str | None]) -> tuple[str, list[str]]:
    """(state, reasons) of one claim; contents align with defn["anchors"], None where the anchor did not resolve.
    INVALID with "unresolved:<spec>", "expect:<text>", "reject:<text>" (expect and reject test the contents joined
    by "\\n"); else UNVERIFIED [] without verified; else VALID [] when anchor_digest + "." + claim_digest equals the
    recorded digest; else SUSPECT with "anchor_changed" and/or "claim_edited", in that order."""
    reasons = [f"unresolved:{spec}" for spec, c in zip(defn["anchors"], contents) if c is None]
    if not reasons:
        joined = "\n".join(contents)
        reasons = [f"expect:{t}" for t in defn["expect"] if t not in joined]
        reasons += [f"reject:{t}" for t in defn["reject"] if t in joined]
    if reasons:
        return "INVALID", reasons
    if not defn["verified"]:
        return "UNVERIFIED", []
    want_anchor, _, want_claim = defn["verified"][1].partition(".")
    reasons = []
    if anchor_digest(list(zip(defn["anchors"], contents))) != want_anchor:
        reasons.append("anchor_changed")
    if claim_digest(claim) != want_claim:
        reasons.append("claim_edited")
    return ("SUSPECT", reasons) if reasons else ("VALID", [])


def drift(root: str, sha: str, rev: str, path: str, line_range: tuple[int, int] | None = None) -> dict | None:
    """Changes to an anchor in sha..rev -> {"commits", "lines"} (lines = added + deleted), None when sha is not an
    ancestor of rev. With line_range (lines at rev) count the patches of `git log -L start,end:path sha..rev`;
    without, count `git log --format=%H sha..rev -- path` and `git diff --numstat sha rev -- path`."""
    if _sh(root, "merge-base", "--is-ancestor", sha, rev).returncode:
        return None
    if line_range:
        p = _sh(root, "log", "-L", f"{line_range[0]},{line_range[1]}:{path}", "--format=COMMIT %H", f"{sha}..{rev}")
        if p.returncode == 0:
            commits = lines = 0
            hunk = False
            for line in p.stdout.split("\n"):
                if line.startswith("COMMIT "):
                    commits, hunk = commits + 1, False
                elif line.startswith("diff --git"):
                    hunk = False
                elif line.startswith("@@"):
                    hunk = True
                elif hunk and line and line[0] in "+-":
                    lines += 1
            return {"commits": commits, "lines": lines}
    commits = len(git(root, "log", "--format=%H", f"{sha}..{rev}", "--", path).split())
    lines = 0
    for row in git(root, "diff", "--numstat", sha, rev, "--", path).splitlines():
        a, d, _ = row.split("\t", 2)
        lines += (int(a) if a.isdigit() else 0) + (int(d) if d.isdigit() else 0)
    return {"commits": commits, "lines": lines}


# --- dead refs and duplicates ------------------------------------------------------


def extract_refs(text: str) -> list[dict]:
    """Inline code without whitespace, 3+ characters and no `<` `>`, and relative link targets (not http, `#` or mailto:),
    outside fenced code and definition lines -> [{"line", "token", "kind": "code" | "link"}] in text order, token as written."""
    refs = []
    for no, line in _content_lines(text):
        found = []
        for m in re.finditer(r"`([^`]+)`", line):
            t = m.group(1)
            if len(t) >= 3 and not re.search(r"[\s<>]", t):
                found.append((m.start(), t, "code"))
        for m in re.finditer(r"\[[^\]]*\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)", line):
            t = m.group(1)
            if not t.startswith(("http", "#", "mailto:")) and "://" not in t:
                found.append((m.start(), t, "link"))
        refs += [{"line": no, "token": t, "kind": k} for _, t, k in sorted(found)]
    return refs


def link_target(file: str, target: str) -> str:
    """Repo-relative path that a link in `file` points to: relative to the file's directory, `/...` rooted at knowledge/,
    the `#fragment` dropped."""
    t = unquote(target.split("#", 1)[0].split("?", 1)[0])
    base = "knowledge" if t.startswith("/") else posixpath.dirname(file)
    return posixpath.normpath(posixpath.join(base, t.lstrip("/")))


def _tracked_names(root: str, rev: str) -> set[str]:
    """Every tracked file and directory path at rev and each trailing part of them."""
    names: set[str] = set()
    for path in git(root, "ls-tree", "-r", "--name-only", rev).splitlines():
        parts = path.split("/")
        for end in range(1, len(parts) + 1):
            for start in range(end):
                names.add("/".join(parts[start:end]))
    return names


def count_tokens(root: str, rev: str, tokens: list[str], exclude: list[str]) -> dict[str, int]:
    """Matches of each code token at rev from `git grep -o -h -I -F -w -f <tokens> rev -- . ':(exclude)<path>'...`, plus 1
    when the token equals a tracked file or directory path, a trailing part of one (b.py, a/b.py), or one of these with a leading `/`."""
    tokens = list(dict.fromkeys(tokens))
    counts = dict.fromkeys(tokens, 0)
    if not tokens:
        return counts
    names = _tracked_names(root, rev)
    with tempfile.TemporaryDirectory() as tmp:
        pattern = os.path.join(tmp, "tokens")
        with open(pattern, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(tokens) + "\n")
        p = _sh(root, "grep", "-o", "-h", "-I", "-F", "-w", "-f", pattern, rev, "--", ".",
                *[f":(exclude,literal){path}" for path in exclude])
    if p.returncode > 1:
        raise RuntimeError(f"git grep failed: {p.stderr.strip()}")
    for hit in p.stdout.split("\n"):
        if hit in counts:
            counts[hit] += 1
    for t in tokens:
        if (t[1:] if t.startswith("/") else t).rstrip("/") in names:
            counts[t] += 1
    return counts


def dead_refs(root: str, files: list[str], rev: str = "HEAD", since: str | None = None) -> list[dict]:
    """Refs of each file counted > 0 at snap and 0 at rev -> [{"file", "line", "token", "snap", "snap_count"}].
    snap is since, or `git log -1 --format=%H rev -- file`; a file without snap is skipped. Code tokens use count_tokens
    with every one of `files` excluded; a link counts 1 when its link_target exists at that revision, else 0."""
    per_file = []
    for f in files:
        if not os.path.isfile(os.path.join(root, f)):
            continue
        snap = since or git(root, "log", "-1", "--format=%H", rev, "--", f).strip()
        if snap:
            per_file.append((f, snap, extract_refs(_slurp(root, f))))
    codes = [r["token"] for _, _, refs in per_file for r in refs if r["kind"] == "code"]
    at_rev = count_tokens(root, rev, codes, files)
    at_snap: dict[str, dict[str, int]] = {}
    for snap in {s for _, s, _ in per_file}:
        at_snap[snap] = count_tokens(
            root, snap, [r["token"] for _, s, refs in per_file if s == snap for r in refs if r["kind"] == "code"], files)

    def exists(r: str, path: str) -> int:
        return int(_sh(root, "cat-file", "-e", f"{r}:{path}").returncode == 0)

    out = []
    for f, snap, refs in per_file:
        for r in refs:
            if r["kind"] == "code":
                before, now = at_snap[snap][r["token"]], at_rev[r["token"]]
            else:
                path = link_target(f, r["token"])
                before, now = exists(snap, path), exists(rev, path)
            if before > 0 and now == 0:
                out.append({"file": f, "line": r["line"], "token": r["token"], "snap": snap, "snap_count": before})
    return out


def find_duplicates(targets: dict[str, str], others: dict[str, str]) -> list[dict]:
    """Lines of each target outside fenced code and definition lines, with list and heading markers and surrounding
    whitespace stripped and 20+ characters long, equal to a stripped line of another target or of others
    -> [{"file", "line", "other_file", "other_line"}]."""
    def keyed(text: str):
        for no, line in _content_lines(text):
            line = _HEAD.sub("", _LIST.sub("", line, 1), 1).strip()
            if len(line) >= 20:
                yield no, line

    # OKF index.md and log.md repeat concept descriptions by design, so they are left out.
    def listed(items):
        return [(f, t) for f, t in items if os.path.basename(f) not in ("index.md", "log.md")]

    index: dict[str, list[tuple[str, int]]] = {}
    for file, text in listed([*others.items(), *targets.items()]):
        for no, line in keyed(text):
            index.setdefault(line, []).append((file, no))
    out = []
    for file, text in listed(targets.items()):
        for no, line in keyed(text):
            # a line shared by two targets is reported once, from the later file
            hit = next(((f, n) for f, n in index[line] if f != file and not (f in targets and f > file)), None)
            if hit:
                out.append({"file": file, "line": no, "other_file": hit[0], "other_line": hit[1]})
    return out


# --- subcommands -------------------------------------------------------------------


def target_files(root: str, paths: list[str] | None = None) -> list[str]:
    """paths as given, a directory standing for its **/*.md, else the existing AGENTS.md, CLAUDE.md and knowledge/**/*.md
    of the working tree, sorted, repo-relative."""
    def markdown_under(rel: str) -> set[str]:
        return {os.path.relpath(os.path.join(base, n), root).replace(os.sep, "/")
                for base, _, names in os.walk(os.path.join(root, rel)) for n in names if n.endswith(".md")}

    if paths:
        out: list[str] = []
        for p in paths:
            out += sorted(markdown_under(p)) if os.path.isdir(os.path.join(root, p)) else [p]
        return out
    found = {n for n in ("AGENTS.md", "CLAUDE.md") if os.path.isfile(os.path.join(root, n))}
    return sorted(found | markdown_under("knowledge"))


def scan(root: str, paths: list[str] | None = None, rev: str = "HEAD", since: str | None = None) -> dict:
    """{"rev", "since", "summary": {key: int for SUMMARY_KEYS}, "claims", "orphan", "undefined", "dead_refs", "duplicates"}.
    claims holds every claim, VALID included, as {"file", "line", "label", "claim", "state", "reasons", "drift"}, judged from the
    first reference of each defined label; drift maps each anchor spec to drift() for SUSPECT and INVALID claims that
    have a verified sha (an unresolved heading or symbol counts its whole file), else {}. orphan and undefined are
    [{"file", "line", "label"}] at the definition and the reference. Duplicates compare the targets with the working
    tree's README*.md and docs/**/*.md."""
    files = target_files(root, paths)
    texts = {f: _slurp(root, f) for f in files}
    changed = set(git(root, "diff", "--name-only", since, rev).split("\n")) if since else None
    claims, orphan, undefined = [], [], []
    resolved: dict[str, dict | None] = {}
    for f in files:
        defs = {}
        for no, line in enumerate(_lines(texts[f]), 1):
            d = parse_definition(line)
            if d and d["label"] not in defs:
                defs[d["label"]] = (no, d)
        seen = set()
        for c in extract_claims(texts[f]):
            if c["label"] in seen:
                continue
            seen.add(c["label"])
            if c["label"] not in defs:
                undefined.append({"file": f, "line": c["line"], "label": c["label"]})
                continue
            d = defs[c["label"]][1]
            anchors = []
            for spec in d["anchors"]:
                if (rev, spec) not in resolved:
                    resolved[(rev, spec)] = resolve_anchor(root, rev, spec)
                anchors.append(resolved[(rev, spec)])
            if changed is not None and f not in changed and not any(
                    any(p.startswith(parse_anchor(s)[1]) if s.endswith("/") else p == parse_anchor(s)[1] for p in changed)
                    for s in d["anchors"]):
                continue
            state, reasons = judge(d, c["claim"], [a["content"] if a else None for a in anchors])
            dr = {}
            if state in ("SUSPECT", "INVALID") and d["verified"]:
                for spec, a in zip(d["anchors"], anchors):
                    dr[spec] = drift(root, d["verified"][0], rev, parse_anchor(spec)[1], a["range"] if a else None)
            claims.append({"file": f, "line": c["line"], "label": c["label"], "claim": c["claim"], "state": state,
                           "reasons": reasons, "drift": dr})
        orphan += [{"file": f, "line": no, "label": label} for label, (no, _) in defs.items() if label not in seen]
    others = {}
    # ponytail: README*.md at the top level only; walk deeper if per-directory READMEs hold knowledge too.
    for name in sorted(os.listdir(root)):
        if name.startswith("README") and name.endswith(".md") and os.path.isfile(os.path.join(root, name)):
            others[name] = _slurp(root, name)
    for base, _, names in os.walk(os.path.join(root, "docs")):
        for n in sorted(names):
            if n.endswith(".md"):
                rel = os.path.relpath(os.path.join(base, n), root).replace(os.sep, "/")
                others[rel] = _slurp(root, rel)
    dead = dead_refs(root, files, rev, since)
    dups = find_duplicates(texts, others)
    summary = {"files": len(files), "claims": len(claims),
               **{s: sum(c["state"] == s for c in claims) for s in ("VALID", "SUSPECT", "INVALID", "UNVERIFIED")},
               "orphan": len(orphan), "undefined": len(undefined), "dead_refs": len(dead), "duplicates": len(dups)}
    return {"rev": rev, "since": since, "summary": summary, "claims": claims, "orphan": orphan,
            "undefined": undefined, "dead_refs": dead, "duplicates": dups}


def format_report(report: dict) -> str:
    """Text for scan: the summary counts, then `file:line label STATE reasons drift` for each claim that is not VALID,
    then orphan, undefined, dead refs and duplicates."""
    out = ["  ".join(f"{k}={report['summary'][k]}" for k in SUMMARY_KEYS)]
    for c in report["claims"]:
        if c["state"] == "VALID":
            continue
        d = "  ".join(f"{spec}: " + ("not an ancestor" if v is None else f"{v['commits']} commits, {v['lines']} lines")
                      for spec, v in c["drift"].items())
        out.append(f"{c['file']}:{c['line']} {c['label']} {c['state']} {','.join(c['reasons'])} {d}".rstrip())
    out += [f"orphan {o['file']}:{o['line']} {o['label']}" for o in report["orphan"]]
    out += [f"undefined {u['file']}:{u['line']} {u['label']}" for u in report["undefined"]]
    out += [f"dead_ref {d['file']}:{d['line']} {d['token']} (at {d['snap'][:12]}: {d['snap_count']})" for d in report["dead_refs"]]
    out += [f"duplicate {d['file']}:{d['line']} = {d['other_file']}:{d['other_line']}" for d in report["duplicates"]]
    return "\n".join(out)


def stamp_text(text: str, label: str, sha12: str, digest: str) -> str:
    """text with the label's definition carrying `verified <sha12> <digest>`, replacing the recorded one or appended
    after one space; every other character, line endings included, unchanged. KeyError if the label has no definition."""
    m = re.search(rf"^\[\^kh-{re.escape(label)}\]:[^\r\n]*", text, re.M)
    if not m:
        raise KeyError(label)
    line, new = m.group(0), f"verified {sha12} {digest}"
    old = [t for t in _TOKEN.finditer(line) if t.group(4)]
    line = line[:old[-1].start()] + new + line[old[-1].end():] if old else f"{line} {new}"
    return text[:m.start()] + line + text[m.end():]


def stamp(root: str, file: str, labels: list[str], rev: str = "HEAD") -> list[str]:
    """Stamp each label at rev (sha12 = full sha[:12]) and write file back, every byte outside those lines kept.
    Returns one message per label left unwritten (no definition, unresolved anchor, expect or reject failing).
    A label without a reference is stamped with an empty claim."""
    text = _slurp(root, file)
    sha12 = git(root, "rev-parse", "--verify", f"{rev}^{{commit}}").strip()[:12]
    defs = {d["label"]: d for d in map(parse_definition, _lines(text)) if d}
    claims = {}
    for c in extract_claims(text):
        claims.setdefault(c["label"], c["claim"])
    errors = []
    for label in labels:
        d = defs.get(label)
        if d is None:
            errors.append(f"{file}: {label}: no definition")
            continue
        contents = [(a["content"] if a else None) for a in (resolve_anchor(root, rev, s) for s in d["anchors"])]
        state, reasons = judge(d, claims.get(label, ""), contents)
        if state == "INVALID":
            errors.append(f"{file}: {label}: not stamped ({', '.join(reasons)})")
            continue
        digest = anchor_digest(list(zip(d["anchors"], contents))) + "." + claim_digest(claims.get(label, ""))
        text = stamp_text(text, label, sha12, digest)
    with open(os.path.join(root, file), "w", encoding="utf-8", newline="") as f:
        f.write(text)
    return errors


def diff(root: str, file: str, label: str, rev: str = "HEAD") -> str:
    """Per anchor of label: the spec, its range at rev or that it does not resolve, and the patch from the recorded
    sha to rev (`git log -L` for headings and symbols, `git diff sha rev -- path` for files and directories)."""
    d = next((d for d in map(parse_definition, _lines(_slurp(root, file))) if d and d["label"] == label), None)
    if d is None:
        raise KeyError(f"{file}: no definition of [^kh-{label}]")
    sha = d["verified"][0] if d["verified"] else None
    out = []
    for spec in d["anchors"]:
        a = resolve_anchor(root, rev, spec)
        kind, path, _ = parse_anchor(spec)
        out.append(f"== {spec}: " + ("does not resolve at " + rev if a is None else
                                     f"lines {a['range'][0]}-{a['range'][1]} at {rev}" if a["range"] else f"resolves at {rev}"))
        if sha is None:
            out.append("(no recorded sha)")
        elif a and a["range"]:
            out.append(git(root, "log", "-L", f"{a['range'][0]},{a['range'][1]}:{path}", "--format=commit %h %s", f"{sha}..{rev}"))
        else:
            out.append(git(root, "diff", sha, rev, "--", path))
    return "\n".join(out)


# --- self-check --------------------------------------------------------------------

A_MD = "# Guide\n\n## Setup\n\nRun `make install` to install.\n\n## Usage\n\nCall greet with a name.\n"
B_PY = 'def greet(name):\n    return "hello " + name\n\n\ndef farewell(name):\n    return "bye " + name\n'
X_MD = """# Project facts

## Setup

Setup installs the tool with make.[^kh-setup]

## Code

- The greeting starts with hello.[^kh-greet]
- The run script calls the Python entry point.[^kh-tool]
- The library folder holds the utilities.[^kh-lib]

[^kh-setup]: `a.md#Setup` expect "make install"
[^kh-greet]: `b.py::greet` expect "hello"
[^kh-tool]: `run.sh` reject "sudo"
[^kh-lib]: `lib/`
"""
Y_MD = """# Conventions

## Notes

Releases are cut from the main branch every Friday.

The default name lives in `DEFAULT_NAME`, and `kh_only_word` appears only here.
Older notes are in [old notes](../docs/old.md).
"""
README = "# Demo\n\n## Notes\n\nA demo repository for the self-check.\n"


def _git(root: str, *args: str) -> str:
    cmd = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false",
           "-c", "core.hooksPath=/dev/null", *args]
    return subprocess.run(cmd, cwd=root, check=True, capture_output=True, text=True).stdout.strip()


def _write(root: str, rel: str, text: str) -> None:
    path = os.path.join(root, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def _read(root: str, rel: str) -> str:
    with open(os.path.join(root, rel), encoding="utf-8", newline="") as f:
        return f.read()


def _commit(root: str, message: str, *paths: str) -> str:
    _git(root, "add", "--", *paths)
    _git(root, "commit", "-q", "--allow-empty", "-m", message)
    return _git(root, "rev-parse", "HEAD")


def _line(text: str, needle: str) -> int:
    return next(i for i, line in enumerate(text.splitlines(), 1) if needle in line)


def _by_label(report: dict) -> dict:
    return {c["label"]: c for c in report["claims"]}


def _states(report: dict) -> dict:
    return {c["label"]: c["state"] for c in report["claims"]}


def _run(root: str, argv: list[str]) -> tuple[int, str, str]:
    """main(argv) inside root -> (exit code, stdout, stderr)."""
    out, err, cwd = io.StringIO(), io.StringIO(), os.getcwd()
    os.chdir(root)
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = main(argv)
            except SystemExit as e:
                code = e.code
    finally:
        os.chdir(cwd)
    return code, out.getvalue(), err.getvalue()


def _check_units() -> None:
    d = parse_definition('[^kh-a_1]: `x.md#Two words` `y.py::f` expect "say \\"hi\\"" reject "no" '
                         'verified 0123456789ab 01234567.89abcd')
    assert d == {"label": "a_1", "anchors": ["x.md#Two words", "y.py::f"], "expect": ['say "hi"'], "reject": ["no"],
                 "verified": ("0123456789ab", "01234567.89abcd")}, f"parse_definition, full line: {d}"
    d = parse_definition("[^kh-b]: `lib/`")
    assert d == {"label": "b", "anchors": ["lib/"], "expect": [], "reject": [], "verified": None}, f"parse_definition: {d}"
    assert parse_definition("[^other]: `x.md`") is None, "parse_definition ignores footnotes without kh-"
    assert parse_definition("Text with [^kh-b] inside.") is None, "parse_definition ignores references"

    def claim_at(block: str, label: str) -> str:
        return claim_sentence(block, block.index(f"[^kh-{label}]"))

    for block, label, want in [
        ("Alpha is one. Beta is two.[^kh-b] Gamma.", "b", "Beta is two."),
        ("前の文。これが主張です。[^kh-j]", "j", "これが主張です。"),
        ("First fact.[^kh-a] Second fact.[^kh-b]", "a", "First fact."),
        ("First fact.[^kh-a] Second fact.[^kh-b]", "b", "Second fact."),
        ("Version 1.2 is the floor.[^kh-v]", "v", "Version 1.2 is the floor."),
        ("前置き。**太字の主張。**[^kh-b]", "b", "**太字の主張。**"),
        ("**太字の文。** 次の主張。[^kh-n]", "n", "次の主張。"),
    ]:
        assert claim_at(block, label) == want, f"claim_sentence({block!r}, {label}): {claim_at(block, label)!r}"

    for spec, want in [
        ("a.md#Set up", ("heading", "a.md", "Set up")),
        ("a.md#Foo::bar", ("heading", "a.md", "Foo::bar")),
        ("b.py::greet", ("symbol", "b.py", "greet")),
        ("lib/", ("dir", "lib/", None)),
        ("run.sh", ("file", "run.sh", None)),
    ]:
        assert parse_anchor(spec) == want, f"parse_anchor({spec!r}): {parse_anchor(spec)}"

    assert heading_range("## use `.wt/` here\nx\n", "use .wt/ here") == (1, 2), "heading_range ignores inline code marks"
    for heading, want in [("Setup", (3, 6)), ("Usage", (7, 9)), ("Guide", (1, 9)), ("Set", None)]:
        assert heading_range(A_MD, heading) == want, f"heading_range(a.md, {heading!r}): {heading_range(A_MD, heading)}"
    py = "def f():\n    return 1\nx = 2\n"
    js = "function add(a, b) {\n  return a + b;\n}\nconst x = 1;\n"
    assert symbol_range(py, "f") == (1, 2), f"symbol_range py f: {symbol_range(py, 'f')}"
    assert symbol_range(py, "x") == (3, 3), f"symbol_range py x (`x =`): {symbol_range(py, 'x')}"
    assert symbol_range(js, "add") == (1, 3), f"symbol_range js add keeps the closing brace: {symbol_range(js, 'add')}"
    assert symbol_range("def greeting():\n    pass\n", "greet") is None, "symbol_range matches whole words only"

    assert normalize("\n\na  \nb\n\n\n\nc\t\n\n") == normalize("a\nb\n\nc") != normalize("a\nb\nc"), "normalize"
    sha = lambda s: hashlib.sha256(s.encode("utf-8")).hexdigest()  # noqa: E731
    assert anchor_digest([("a.md#S", "x  \n\n\ny\n")]) == sha("a.md#S\n" + normalize("x\n\ny"))[:8], "anchor_digest"
    assert anchor_digest([("p", "1"), ("q", "2")]) == sha("p\n" + normalize("1") + "q\n" + normalize("2"))[:8], \
        "anchor_digest concatenates the anchors"
    assert claim_digest("Beta is two.") == sha("Beta is two.")[:6], "claim_digest"

    defn = {"label": "p", "anchors": ["f.md#H"], "expect": ["yes"], "reject": ["no"], "verified": None}
    recorded = dict(defn, verified=("0" * 12, anchor_digest([("f.md#H", "yes")]) + "." + claim_digest("C.")))
    for d, claim, contents, want in [
        (defn, "C.", [None], ("INVALID", ["unresolved:f.md#H"])),
        (defn, "C.", ["yes no"], ("INVALID", ["reject:no"])),
        (defn, "C.", ["maybe"], ("INVALID", ["expect:yes"])),
        (defn, "C.", ["yes"], ("UNVERIFIED", [])),
        (recorded, "C.", ["yes"], ("VALID", [])),
        (recorded, "D.", ["yes"], ("SUSPECT", ["claim_edited"])),
        (recorded, "C.", ["yes!"], ("SUSPECT", ["anchor_changed"])),
        (recorded, "D.", ["yes!"], ("SUSPECT", ["anchor_changed", "claim_edited"])),
    ]:
        assert judge(d, claim, contents) == want, f"judge({claim!r}, {contents}): {judge(d, claim, contents)}"

    text = ("Use `foo_bar`, `a b`, `xy` and `List<T>`.\n"
            "```\n`in_fence`\n```\n"
            "[^kh-z]: `anchor.md`\n"
            "See [d](../docs/d.md), [w](https://x.org), [s](#sec) and [m](mailto:a@b.c).\n")
    want = [{"line": 1, "token": "foo_bar", "kind": "code"}, {"line": 6, "token": "../docs/d.md", "kind": "link"}]
    assert extract_refs(text) == want, f"extract_refs: {extract_refs(text)}"
    for file, target, want in [
        ("knowledge/y.md", "../docs/old.md", "docs/old.md"),
        ("knowledge/y.md", "z.md", "knowledge/z.md"),
        ("knowledge/sub/y.md", "/concepts/c.md#part", "knowledge/concepts/c.md"),
    ]:
        assert link_target(file, target) == want, f"link_target({file!r}, {target!r}): {link_target(file, target)}"

    fm = "---\ntype: Design Principle with a long name\n---\nShared body line that is long enough.\n"
    dups = find_duplicates({"k/a.md": fm, "k/b.md": fm, "k/index.md": fm}, {})
    assert dups == [{"file": "k/b.md", "line": 4, "other_file": "k/a.md", "other_line": 4}], \
        f"find_duplicates skips frontmatter and index.md, and reports a pair of targets once: {dups}"

    crlf = "a\r\n[^kh-p]: `f` verified 000000000000 00000000.000000\r\n[^kh-q]: `g`\r\nend"
    stamped = "a\r\n[^kh-p]: `f` verified aaaaaaaaaaaa 11111111.222222\r\n[^kh-q]: `g`\r\nend"
    assert stamp_text(crlf, "p", "aaaaaaaaaaaa", "11111111.222222") == stamped, "stamp_text replaces verified"
    stamped = crlf.replace("`g`", "`g` verified aaaaaaaaaaaa 11111111.222222")
    assert stamp_text(crlf, "q", "aaaaaaaaaaaa", "11111111.222222") == stamped, "stamp_text appends verified"


def _check_scenario(root: str) -> None:
    x, y = "knowledge/x.md", "knowledge/y.md"
    labels = ["setup", "greet", "tool", "lib"]
    line = {label: _line(X_MD, f"[^kh-{label}]") for label in labels}
    _git(root, "init", "-q")
    files = {"a.md": A_MD, "b.py": B_PY, "run.sh": "#!/bin/sh\npython3 b.py\n", "lib/u.py": "X = 1\n",
             "config.py": 'DEFAULT_NAME = "world"\n', "docs/old.md": "Old notes.\n",
             "AGENTS.md": "# Agents\n\nSee the knowledge folder.\n", "README.md": README, x: X_MD, y: Y_MD}
    for rel, text in files.items():
        _write(root, rel, text)
    c1 = _commit(root, "c1", *files)

    # [1] three kinds of anchor (plus a directory), stamped at C1, all VALID
    assert target_files(root) == ["AGENTS.md", x, y], f"[1] default targets: {target_files(root)}"
    assert target_files(root, ["knowledge"]) == [x, y], f"a directory stands for its Markdown: {target_files(root, ['knowledge'])}"
    want = [{"label": label, "line": line[label], "claim": claim} for label, claim in [
        ("setup", "Setup installs the tool with make."), ("greet", "The greeting starts with hello."),
        ("tool", "The run script calls the Python entry point."), ("lib", "The library folder holds the utilities.")]]
    assert extract_claims(X_MD) == want, f"[1] claims of x.md: {extract_claims(X_MD)}"
    assert resolve_anchor(root, c1, "a.md#Setup")["range"] == (3, 6), "[1] a.md#Setup resolves to lines 3-6"
    assert resolve_anchor(root, c1, "lib/")["content"].split() == ["lib/u.py"], "[1] lib/ resolves to its file list"
    assert resolve_anchor(root, c1, "nope.md") is None, "[1] a missing file does not resolve"
    errors = stamp(root, x, labels, c1)
    assert errors == [], f"[1] stamp at C1 writes every label: {errors}"
    stamped = _read(root, x)
    before, after = X_MD.splitlines(True), stamped.splitlines(True)
    assert len(after) == len(before) and all(a == b for a, b in zip(after, before) if not b.startswith("[^kh-")), \
        f"[10] stamp leaves every other line as it was:\n{stamped}"
    assert all(a.startswith(b.rstrip("\n") + f" verified {c1[:12]} ") and re.search(r" [0-9a-f]{8}\.[0-9a-f]{6}\n$", a)
               for a, b in zip(after, before) if b.startswith("[^kh-")), f"[1] each definition records C1:\n{stamped}"
    _commit(root, "stamp", x)
    r = scan(root)
    assert _states(r) == dict.fromkeys(labels, "VALID"), f"[1] every claim is VALID after stamp: {_states(r)}"
    assert r["summary"] == {"files": 3, "claims": 4, "VALID": 4, "SUSPECT": 0, "INVALID": 0, "UNVERIFIED": 0,
                            "orphan": 0, "undefined": 0, "dead_refs": 0, "duplicates": 0}, \
        f"[1][9] summary at C1 (the short `## Notes` repeated in README is no duplicate): {r['summary']}"
    code, out, _ = _run(root, ["scan"])
    assert code == 0, f"[11] scan exits 0 with nothing INVALID or dead: {code}\n{out}"

    # [2] another section of a.md changes
    _write(root, "a.md", _read(root, "a.md").replace("with a name.", "with a name and smile."))
    c2 = _commit(root, "c2", "a.md")
    r = scan(root)
    assert _states(r) == dict.fromkeys(labels, "VALID"), f"[2] a.md#Setup stays VALID: {_states(r)}"

    # [3] the anchored section changes
    _write(root, "a.md", _read(root, "a.md").replace("to install.", "to install the tool."))
    c3 = _commit(root, "c3", "a.md")
    r = scan(root)
    assert _states(r) == {**dict.fromkeys(labels, "VALID"), "setup": "SUSPECT"}, f"[3] only setup is SUSPECT: {_states(r)}"
    assert _by_label(r)["setup"]["reasons"] == ["anchor_changed"], f"[3] reason: {_by_label(r)['setup']}"
    assert _by_label(r)["setup"]["drift"] == {"a.md#Setup": {"commits": 1, "lines": 2}}, \
        f"[3] drift is 1 commit, 2 lines: {_by_label(r)['setup']}"
    code, out, _ = _run(root, ["scan"])
    assert code == 0, f"[11] SUSPECT alone exits 0: {code}\n{out}"
    assert drift(root, c1, c3, "a.md", (3, 6)) == {"commits": 1, "lines": 2}, "drift over a line range"
    assert drift(root, c1, c3, "a.md") == {"commits": 2, "lines": 4}, f"drift over a file: {drift(root, c1, c3, 'a.md')}"
    squashed = _git(root, "commit-tree", "HEAD^{tree}", "-m", "squashed")
    assert drift(root, squashed, "HEAD", "a.md") is None, "drift is None when the recorded sha is not an ancestor"
    assert [c["label"] for c in scan(root, since=c2)["claims"]] == ["setup"], \
        f"--since C2 keeps the claims whose anchor files changed: {scan(root, since=c2)['claims']}"
    shown = diff(root, x, "setup")
    assert "a.md#Setup" in shown and "+Run `make install` to install the tool." in shown, f"diff shows the change:\n{shown}"

    # [4] the claim sentence is edited in the working tree
    _write(root, x, stamped.replace("holds the utilities.", "holds every helper."))
    r = scan(root)
    assert (_by_label(r)["lib"]["state"], _by_label(r)["lib"]["reasons"]) == ("SUSPECT", ["claim_edited"]), \
        f"[4] lib is SUSPECT(claim_edited): {_by_label(r)['lib']}"

    # [5] the anchored function is deleted
    _write(root, "b.py", 'def farewell(name):\n    return "bye " + name\n')
    _commit(root, "c4", "b.py")
    r = scan(root)
    assert (_by_label(r)["greet"]["state"], _by_label(r)["greet"]["reasons"]) == ("INVALID", ["unresolved:b.py::greet"]), \
        f"[5] greet is INVALID: {_by_label(r)['greet']}"
    assert _by_label(r)["greet"]["drift"] == {"b.py::greet": {"commits": 1, "lines": 4}}, \
        f"[5] an unresolved symbol drifts over its whole file: {_by_label(r)['greet']}"
    code, out, _ = _run(root, ["scan"])
    assert code == 1, f"[11] an INVALID claim exits 1: {code}\n{out}"
    assert re.search(rf"{x}:{line['greet']}\s+greet\s+INVALID", out) and f"{x}:{line['tool']}" not in out, \
        f"[5] text lists claims that are not VALID as file:line label STATE:\n{out}"

    # [6] a rejected string enters the anchor
    _write(root, "run.sh", "#!/bin/sh\npython3 b.py\nsudo make install\n")
    _commit(root, "c5", "run.sh")
    r = scan(root)
    assert (_by_label(r)["tool"]["state"], _by_label(r)["tool"]["reasons"]) == ("INVALID", ["reject:sudo"]), \
        f"[6] tool is INVALID by reject: {_by_label(r)['tool']}"

    # [7] unverified, orphan and undefined footnotes
    x7 = _read(root, x) + ("\nFresh fact about usage.[^kh-new]\n\nGhost fact without a definition.[^kh-ghost]\n\n"
                           "[^kh-new]: `a.md#Usage`\n[^kh-lonely]: `a.md`\n")
    _write(root, x, x7)
    r = scan(root)
    assert (_by_label(r)["new"]["state"], _by_label(r)["new"]["reasons"]) == ("UNVERIFIED", []), \
        f"[7] new is UNVERIFIED: {_by_label(r).get('new')}"
    assert r["orphan"] == [{"file": x, "line": _line(x7, "[^kh-lonely]"), "label": "lonely"}], f"[7] orphan: {r['orphan']}"
    assert r["undefined"] == [{"file": x, "line": _line(x7, "[^kh-ghost]"), "label": "ghost"}], \
        f"[7] undefined: {r['undefined']}"
    assert r["summary"] == {"files": 3, "claims": 5, "VALID": 0, "SUSPECT": 2, "INVALID": 2, "UNVERIFIED": 1,
                            "orphan": 1, "undefined": 1, "dead_refs": 0, "duplicates": 0}, f"[7] summary: {r['summary']}"

    # [8] an identifier and a link target cited by knowledge leave the code
    _write(root, "config.py", 'DEFAULT_USER = "world"\n')
    _git(root, "rm", "-q", "docs/old.md")
    _commit(root, "c6", "config.py")
    r = scan(root)
    assert {(d["file"], d["line"], d["token"]) for d in r["dead_refs"]} == {
        (y, _line(Y_MD, "DEFAULT_NAME"), "DEFAULT_NAME"), (y, _line(Y_MD, "old.md"), "../docs/old.md")}, \
        f"[8] dead refs are DEFAULT_NAME and the link, not kh_only_word: {r['dead_refs']}"
    assert all(d["snap"] == c1 and d["snap_count"] >= 1 for d in r["dead_refs"]), f"[8] snap is C1: {r['dead_refs']}"
    code, out, _ = _run(root, ["scan", y])
    assert code == 1, f"[11] dead refs alone exit 1 (y.md has no claims): {code}\n{out}"

    # [9] a line repeated in README
    readme = README + "\n- Releases are cut from the main branch every Friday.\n"
    _write(root, "README.md", readme)
    _commit(root, "c7", "README.md")
    r = scan(root)
    assert r["duplicates"] == [{"file": y, "line": _line(Y_MD, "Releases"), "other_file": "README.md",
                                "other_line": _line(readme, "Releases")}], f"[9] duplicates: {r['duplicates']}"

    # [10] --rev judges against old code; stamp keeps every other byte, CRLF included
    old = scan(root, rev=c1)
    assert {k: _states(old)[k] for k in ("setup", "greet", "tool")} == dict.fromkeys(("setup", "greet", "tool"), "VALID"), \
        f"[10] at C1 the deleted function and the rejected string are not there yet: {_states(old)}"
    code, out, _ = _run(root, ["scan", "--rev", c1])
    assert code == 0, f"[10][11] scan --rev C1 exits 0: {code}\n{out}"
    w = "notes/w.md"
    w_text = ("Usage greets by name.[^kh-w1] Usage is documented.[^kh-w2] A file is missing.[^kh-w3]\r\n"
              "\r\n"
              "[^kh-w1]: `a.md#Usage`\r\n"
              "[^kh-w2]: `a.md#Usage` verified 000000000000 00000000.000000\r\n"
              "[^kh-w3]: `missing.txt`\r\n"
              "tail without newline")
    _write(root, w, w_text)
    code, _, err = _run(root, ["stamp", w, "w1", "w2", "w3"])
    assert code == 1 and "w3" in err, f"[10] stamp exits 1 and names the label it could not write: {code} {err!r}"
    old_lines = w_text.encode().split(b"\r\n")
    with open(os.path.join(root, w), "rb") as f:
        new_lines = f.read().split(b"\r\n")
    head = _git(root, "rev-parse", "HEAD")[:12].encode()
    assert len(new_lines) == len(old_lines) and all(
        a == b for i, (a, b) in enumerate(zip(new_lines, old_lines)) if i not in (2, 3)) and \
        all(b"\n" not in a for a in new_lines), f"[10] stamp keeps every other line and CRLF: {new_lines}"
    for i, label in [(2, b"w1"), (3, b"w2")]:
        assert re.fullmatch(rb"\[\^kh-" + label + rb"\]: `a\.md#Usage` verified " + head + rb" [0-9a-f]{8}\.[0-9a-f]{6}",
                            new_lines[i]), f"[10] {label!r} records HEAD once: {new_lines[i]!r}"
    assert _states(scan(root, [w])) == {"w1": "VALID", "w2": "VALID", "w3": "INVALID"}, \
        f"[10] stamped labels scan VALID: {_states(scan(root, [w]))}"

    # [11] --json and exit codes
    code, out, _ = _run(root, ["scan", "--json"])
    assert code == 1, f"[11] scan --json exits 1 with INVALID claims: {code}"
    assert json.loads(out)["summary"] == {"files": 3, "claims": 5, "VALID": 0, "SUSPECT": 2, "INVALID": 2,
                                          "UNVERIFIED": 1, "orphan": 1, "undefined": 1, "dead_refs": 2,
                                          "duplicates": 1}, f"[11] JSON summary: {out}"
    assert {c["label"] for c in json.loads(out)["claims"]} == {"setup", "greet", "tool", "lib", "new"}, \
        f"[11] JSON lists every claim: {out}"
    for argv in (["scan", "--bogus"], ["stamp", w], ["diff", x], ["nope"]):
        code = _run(root, argv)[0]
        assert code == 2, f"[11] usage error {argv} exits 2: {code}"


def _self_check() -> None:
    _check_units()
    with tempfile.TemporaryDirectory() as tmp:
        _check_scenario(os.path.realpath(tmp))
    print("self-check passed")


def main(argv: list[str]) -> int:
    if not argv:
        _self_check()
        return 0
    parser = argparse.ArgumentParser(prog="kh.py", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("scan")
    p.add_argument("--rev", default="HEAD")
    p.add_argument("--since")
    p.add_argument("--json", action="store_true")
    p.add_argument("paths", nargs="*", metavar="PATH")
    p = sub.add_parser("stamp")
    p.add_argument("--rev", default="HEAD")
    p.add_argument("file", metavar="FILE")
    p.add_argument("labels", nargs="+", metavar="LABEL")
    p = sub.add_parser("diff")
    p.add_argument("--rev", default="HEAD")
    p.add_argument("file", metavar="FILE")
    p.add_argument("label", metavar="LABEL")
    args = parser.parse_args(argv)  # exits 2 on usage errors

    root = git(os.getcwd(), "rev-parse", "--show-toplevel").strip()

    def rel(path: str) -> str:
        return os.path.relpath(os.path.abspath(path), root)

    missing = [p for p in (args.paths if args.cmd == "scan" else [args.file])
               if not (os.path.isfile(p) or args.cmd == "scan" and os.path.isdir(p))]
    if missing:
        print(f"no such file: {', '.join(missing)}", file=sys.stderr)
        return 2
    if args.cmd == "scan":
        report = scan(root, [rel(p) for p in args.paths] or None, args.rev, args.since)
        print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else format_report(report))
        return 1 if report["summary"]["INVALID"] or report["summary"]["dead_refs"] else 0
    if args.cmd == "stamp":
        errors = stamp(root, rel(args.file), args.labels, args.rev)
        for message in errors:
            print(message, file=sys.stderr)
        return 1 if errors else 0
    try:
        print(diff(root, rel(args.file), args.label, args.rev))
    except KeyError as e:
        print(e.args[0], file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
