#!/usr/bin/env python3
"""Check that knowledge files still match the code their claims cite.

A claim in the knowledge (by default AGENTS.md, CLAUDE.md, knowledge/**/*.md and docs/**/*.md) ends with a footnote
reference `[^kh-<label>]`. The definition, written on one line, names the code it rests on:

    [^kh-<label>]: `<anchor>` [`<anchor>` ...] [expect "<text>"]... [reject "<text>"]... [premise] [edge] [derived]
        [external] [verified <sha12> <digest>]

premise marks the premise that a decision's stated reason rests on; premises are counted apart from the other claims.
edge marks a relation between its anchored nodes that the code does not express. A comment in each anchored file carries the
same `[^kh-<label>]`, so whoever edits one node sees the other. Files that hold no comments (.json, .ipynb, .csv, .tsv) are exempt.
derived marks a result computed from the code; its anchors are the inputs of that computation.
external marks knowledge whose ground lies outside the repository; its anchors are the code to review when it changes.

    `path`          the whole file (`path/` is the directory's file list)
    `path#Heading`  a Markdown section, up to the next heading of the same or a shallower level
    `path::symbol`  a definition, up to the next non-empty line indented the same or less

Knowledge is read from the working tree. scan, stamp and diff read anchors from the working tree too, uncommitted and
untracked files included, unless --rev names a revision; coupling, signals and strip read --rev (default HEAD).

Usage:
    python3 knowledge-health.py scan [--rev REV] [--since REV] [--json] [PATH ...]
        judge each claim VALID, SUSPECT, INVALID or UNVERIFIED, and list orphan and
        undefined footnotes, inline code and links whose target left the code (dead refs),
        and lines that repeat README*.md, docs/**/*.md or other knowledge (duplicates).
        Also list nodes of an edge without its comment (unmarked), comments whose edge does not
        anchor that file (stray), and labels defined in several files (label_clash).
        --since REV keeps the claims whose anchor files or knowledge file changed since REV,
        takes REV as the baseline for dead refs, and lists the sections that cite a changed
        file without a claim anchored to it (cites_changed). `scan --since HEAD` shows the
        knowledge that uncommitted changes touch.
        Exits 1 if a claim or premise is INVALID or a dead ref, unmarked or stray is found, else 0.
    python3 knowledge-health.py stamp [--rev REV] FILE LABEL [LABEL ...]
        record `verified <sha12> <digest>` on each label's definition line (sha12 is REV, or HEAD
        when the working tree is read); every other byte of FILE stays. Exits 1 if a label could not be stamped.
    python3 knowledge-health.py diff [--rev REV] FILE LABEL
        show each anchor of LABEL, its range, and its changes since the recorded sha
    python3 knowledge-health.py coupling [--rev REV | --since REV] [--json] [PATH ...]
        read the last 2000 non-merge commits up to REV and list the implicit couplings: pairs of files changed together,
        where neither file names the other and no claim anchors both. A pair is listed when 3+ commits changed both with
        confidence 0.5+, when 2+ commits did and made 2+ of the same edits in both, or when even one did and made 4+.
        A same edit replaces the same words by the same words on a line of each file (30 -> 60 here and there); one that
        reached more than 3 files in its commit is a sweep and does not count. A SKILL.md names another skill by that
        skill's name.
        A commit weighs 1 when it touches one or two files and 1/log2(n) when it touches n; commits touching more than 30
        are skipped. score adds the weights of the joint commits, twice for those with a same edit; support counts them;
        same_edits counts the same edits; confidence is the joint commits' share of the weights of all commits of the
        less changed file; commits names up to 3 joint commits, those with a same edit first.
        Highest score first. In a shallow clone it says so first: pairs are missed.
        --since REV reads the history up to REV and keeps the pairs with a file changed since REV, uncommitted changes
        included; unchanged=FILE marks the partner left as it was, and these pairs come first.
    python3 knowledge-health.py signals [--rev REV] [--json] [PATH ...]
        read the same commits and report: the truck factor and the directories one author owns that the knowledge does
        not name, lines added and deleted per knowledge file, and the knowledge sections ranked by the commits since
        their file last changed that touched a path they cite (1 each) or a file coupled with one (its confidence).
        In a shallow clone it says so first: the counts then cover the fetched commits only.
    python3 knowledge-health.py strip [--rev REV] DEST [PATH ...]
        write the tree at REV without the knowledge files into DEST (absent or empty) as the only commit of a
        new repository, so that nothing reachable from DEST holds the knowledge.
    python3 knowledge-health.py
        run the self-check

LABEL is the part after `kh-`; a leading `kh-` is dropped. PATH and FILE are relative to the current directory.
Usage errors exit 2.
"""

from __future__ import annotations

import argparse
import atexit
import contextlib
import hashlib
import io
import itertools
import json
import math
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from urllib.parse import unquote

SUMMARY_KEYS = ("files", "claims", "derived", "external", "VALID", "SUSPECT", "INVALID", "UNVERIFIED", "premises", "premises_flagged",
                "orphan", "undefined", "dead_refs", "duplicates", "unmarked", "stray", "label_clash")
WORKTREE = "WORKTREE"  # the --rev default of scan, stamp and diff
NO_COMMENTS = (".json", ".ipynb", ".csv", ".tsv")
_ENV: dict[str, str] = {}  # added to git's environment once snapshot() keeps objects outside the repository


def _sh(root: str, *args: str) -> subprocess.CompletedProcess:
    cmd = ["git", "-c", "core.quotepath=off", args[0]]
    if args[0] in ("log", "diff", "show"):
        cmd += ["--no-color", "--no-ext-diff"]
    elif args[0] == "grep":
        cmd.append("--no-color")
    return subprocess.run(cmd + list(args[1:]), cwd=root, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", env={**os.environ, **_ENV})


def git(root: str, *args: str) -> str:
    """Run `git <args>` in root and return stdout; on failure raise with git's stderr.
    Pass --no-color, --no-ext-diff and -c core.quotepath=off so user config does not change the output."""
    p = _sh(root, *args)
    if p.returncode:
        raise RuntimeError(f"git {' '.join(args)} failed: {p.stderr.strip()}")
    return p.stdout


def snapshot(root: str) -> str:
    """The working tree, untracked files that are not ignored included, as a commit on top of HEAD; HEAD's sha when nothing
    differs. The index is a copy and the new objects go to a temporary directory removed at exit, so the repository stays
    as it was."""
    head = git(root, "rev-parse", "--verify", "HEAD^{commit}").strip()
    if not git(root, "status", "--porcelain", "--untracked-files=all").strip():
        return head
    tmp = tempfile.mkdtemp(prefix="kh-")
    atexit.register(shutil.rmtree, tmp, ignore_errors=True)
    path = {k: os.path.join(root, git(root, "rev-parse", "--git-path", k).strip()) for k in ("index", "objects")}
    index = os.path.join(tmp, "index")
    if os.path.exists(path["index"]):
        shutil.copy2(path["index"], index)
    objects = os.path.join(tmp, "objects")
    os.mkdir(objects)
    others = [path["objects"], *filter(None, [os.environ.get("GIT_ALTERNATE_OBJECT_DIRECTORIES")])]
    _ENV.update(GIT_OBJECT_DIRECTORY=objects, GIT_ALTERNATE_OBJECT_DIRECTORIES=os.pathsep.join(others))
    env = {**os.environ, **_ENV, "GIT_INDEX_FILE": index}
    env.update({f"GIT_{who}_{k}": v for who in ("AUTHOR", "COMMITTER") for k, v in (("NAME", "kh"), ("EMAIL", "kh@example.invalid"))})

    def run(*args: str) -> str:
        p = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
        if p.returncode:
            raise RuntimeError(f"git {' '.join(args)} failed: {p.stderr.strip()}")
        return p.stdout.strip()

    run("add", "-A", "--", ".")
    return run("commit-tree", run("write-tree"), "-p", head, "-m", "working tree")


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
_TOKEN = re.compile(r'`([^`]*)`|\b(expect|reject)\s+"((?:[^"\\]|\\.)*)"|\bverified\s+([0-9a-f]{12})\s+([0-9a-f]{8}\.[0-9a-f]{6})'
                    r'|\b(premise|edge|derived|external)\b')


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
    """`[^kh-...]:` line -> {"label", "anchors": [spec], "expect": [text], "reject": [text], "premise": bool, "edge": bool,
    "derived": bool, "external": bool, "verified": (sha12, digest) | None}, else None.
    label excludes `kh-`; anchors are the backquoted specs; `\\"` inside a quoted text is a quote."""
    m = _DEF.match(line.rstrip("\r\n"))
    if not m:
        return None
    d = {"label": m.group(1), "anchors": [], "expect": [], "reject": [], "premise": False, "edge": False, "derived": False,
         "external": False, "verified": None}
    for t in _TOKEN.finditer(m.group(2)):
        if t.group(1) is not None:
            d["anchors"].append(t.group(1))
        elif t.group(2):
            d[t.group(2)].append(t.group(3).replace('\\"', '"'))
        elif t.group(4):
            d["verified"] = (t.group(4), t.group(5))
        else:
            d[t.group(6)] = True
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
    """Changes to an anchor in sha..rev -> {"commits", "lines", "last"} (lines = added + deleted, last = the committer
    date of the newest of those commits, ISO 8601, or None), None when sha is not an ancestor of rev. With line_range
    (lines at rev) count the patches of `git log -L start,end:path sha..rev`; without, count
    `git log sha..rev -- path` and `git diff --numstat sha rev -- path`."""
    if _sh(root, "merge-base", "--is-ancestor", sha, rev).returncode:
        return None
    if line_range:
        p = _sh(root, "log", "-L", f"{line_range[0]},{line_range[1]}:{path}", "--format=COMMIT %cI", f"{sha}..{rev}")
        if p.returncode == 0:
            commits = lines = 0
            hunk, last = False, None
            for line in p.stdout.split("\n"):
                if line.startswith("COMMIT "):
                    commits, hunk = commits + 1, False
                    last = last or line.split()[1]
                elif line.startswith("diff --git"):
                    hunk = False
                elif line.startswith("@@"):
                    hunk = True
                elif hunk and line and line[0] in "+-":
                    lines += 1
            return {"commits": commits, "lines": lines, "last": last}
    dates = git(root, "log", "--format=%cI", f"{sha}..{rev}", "--", path).split()
    lines = 0
    for row in git(root, "diff", "--numstat", sha, rev, "--", path).splitlines():
        a, d, _ = row.split("\t", 2)
        lines += (int(a) if a.isdigit() else 0) + (int(d) if d.isdigit() else 0)
    return {"commits": len(dates), "lines": lines, "last": dates[0] if dates else None}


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


def dead_refs(root: str, files: list[str], rev: str = "HEAD", since: str | None = None, base: str | None = None) -> list[dict]:
    """Refs of each file counted > 0 at snap and 0 at rev -> [{"file", "line", "token", "snap", "snap_count"}].
    snap is since, or `git log -1 --format=%H base -- file` (base defaults to rev; pass HEAD when rev is a snapshot(), which
    would otherwise be the last commit of every edited file); a file without snap is skipped. Code tokens use count_tokens
    with every one of `files`, and at snap the default knowledge files gone by rev (moved or deleted), excluded; a link counts 1 when its link_target exists at that revision, else 0."""
    per_file = []
    for f in files:
        if not os.path.isfile(os.path.join(root, f)):
            continue
        snap = since or git(root, "log", "-1", "--format=%H", base or rev, "--", f).strip()
        if snap:
            per_file.append((f, snap, extract_refs(_slurp(root, f))))
    codes = [r["token"] for _, _, refs in per_file for r in refs if r["kind"] == "code"]
    at_rev = count_tokens(root, rev, codes, files)
    at_snap: dict[str, dict[str, int]] = {}

    def knowledge_at(r: str) -> set[str]:
        return {p for p in git(root, "ls-tree", "-r", "--name-only", r).splitlines()
                if p in ("AGENTS.md", "CLAUDE.md") or p.startswith(("knowledge/", "docs/")) and p.endswith(".md")}

    held = knowledge_at(rev)
    for snap in {s for _, s, _ in per_file}:
        at_snap[snap] = count_tokens(
            root, snap, [r["token"] for _, s, refs in per_file if s == snap for r in refs if r["kind"] == "code"],
            files + sorted(knowledge_at(snap) - held))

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


# --- edges and citations of changed files -------------------------------------------


def definitions(files: dict[str, str]) -> list[dict]:
    """Every definition outside fenced code of {file: text} -> parse_definition()'s dict plus "file" and "line"."""
    out = []
    for f, text in files.items():
        fence = False
        for no, line in enumerate(_lines(text), 1):
            if _FENCE.match(line):
                fence = not fence
            d = None if fence else parse_definition(line)
            if d:
                out.append({**d, "file": f, "line": no})
    return out


def anchored(d: dict, path: str) -> bool:
    """Whether one of the definition's anchors lies in path, or is a directory holding it."""
    paths = [parse_anchor(s)[1] for s in d["anchors"]]
    return any(path == p or (p.endswith("/") and path.startswith(p)) for p in paths)


def check_edges(root: str, rev: str, targets: list[str], defs: list[dict]) -> dict:
    """{"unmarked": [{"file", "line", "label", "path"}], "stray": [{"file", "line", "label"}], "label_clash": [{"label",
    "files"}]} for defs, the definitions of all knowledge. unmarked: an edge in one of targets whose anchored file exists at
    rev, can hold comments and does not contain `[^kh-label]`. stray: a `[^kh-label]` at rev outside the knowledge files that no
    edge definition of that label anchors; in Markdown, a label the file defines itself and fenced and inline code do not count.
    label_clash: a label defined in 2+ files."""
    marks: dict[str, list[tuple[int, str]]] = {}
    known = {d["file"] for d in defs} | set(targets)
    p = _sh(root, "grep", "-n", "-I", "-z", "-E", r"\[\^kh-[A-Za-z0-9_-]+\]", rev, "--", ".")
    if p.returncode > 1:
        raise RuntimeError(f"git grep failed: {p.stderr.strip()}")
    for row in p.stdout.split("\n"):
        if row.count("\0") < 2:
            continue
        name, no, text = row.split("\0", 2)
        path = name[len(rev) + 1:]
        if path not in known:
            marks.setdefault(path, []).extend((int(no), label) for label in _REF.findall(text))
    for path in [f for f in marks if f.endswith(".md")]:
        text = _sh(root, "cat-file", "blob", f"{rev}:{path}").stdout
        content, own = dict(_content_lines(text)), {d["label"] for d in definitions({path: text})}
        marks[path] = [(no, label) for no, label in marks[path] if label not in own
                       and label in _REF.findall(re.sub(r"`[^`]*`", "", content.get(no, "")))]
    edges = [d for d in defs if d["edge"]]
    unmarked = []
    for d in edges:
        for path in dict.fromkeys(parse_anchor(s)[1] for s in d["anchors"]):
            if d["file"] in targets and path not in known and not path.endswith(("/", *NO_COMMENTS)) \
                    and d["label"] not in [label for _, label in marks.get(path, [])] \
                    and _sh(root, "cat-file", "-e", f"{rev}:{path}").returncode == 0:
                unmarked.append({"file": d["file"], "line": d["line"], "label": d["label"], "path": path})
    # this script itself holds footnotes in its self-check, also where a repository carries a copy of the skill
    stray = [{"file": path, "line": no, "label": label} for path, found in sorted(marks.items())
             if posixpath.basename(path) != "knowledge-health.py" for no, label in found
             if not any(d["label"] == label and anchored(d, path) for d in edges)]
    files: dict[str, list[str]] = {}
    for d in defs:
        if d["file"] not in files.setdefault(d["label"], []):
            files[d["label"]].append(d["file"])
    clash = [{"label": label, "files": fs} for label, fs in files.items() if len(fs) > 1]
    return {"unmarked": unmarked, "stray": stray, "label_clash": clash}


def cites_changed(texts: dict[str, str], changed: set[str], tracked: list[str]) -> list[dict]:
    """Sections of {file: text} that cite (cited_paths) a changed file no claim of the section is anchored to
    -> [{"file", "line", "heading", "paths"}]."""
    code = [p for p in tracked if p not in texts]
    out = []
    for f, text in texts.items():
        refs, claims = extract_refs(text), extract_claims(text)
        defs = {d["label"]: d for d in definitions({f: text})}
        for sec in sections(text):
            held = [defs[c["label"]] for c in claims if c["line"] in sec["lines"] and c["label"] in defs]
            cited = cited_paths(f, [r for r in refs if r["line"] in sec["lines"]], code)
            hits = sorted({p for p in changed if p in code for c in cited if p == c or p.startswith(c + "/")})
            hits = [p for p in hits if not any(anchored(d, p) for d in held)]
            if hits:
                out.append({"file": f, "line": sec["line"], "heading": sec["heading"], "paths": hits})
    return out


# --- subcommands -------------------------------------------------------------------


def target_files(root: str, paths: list[str] | None = None) -> list[str]:
    """paths as given, a directory standing for its **/*.md, else the existing AGENTS.md, CLAUDE.md, knowledge/**/*.md and
    docs/**/*.md of the working tree, sorted, repo-relative."""
    def markdown_under(rel: str) -> set[str]:
        return {os.path.relpath(os.path.join(base, n), root).replace(os.sep, "/")
                for base, _, names in os.walk(os.path.join(root, rel)) for n in names if n.endswith(".md")}

    if paths:
        out: list[str] = []
        for p in paths:
            out += sorted(markdown_under(p)) if os.path.isdir(os.path.join(root, p)) else [p]
        return out
    found = {n for n in ("AGENTS.md", "CLAUDE.md") if os.path.isfile(os.path.join(root, n))}
    return sorted(found | markdown_under("knowledge") | markdown_under("docs"))


def scan(root: str, paths: list[str] | None = None, rev: str = "HEAD", since: str | None = None,
         base: str | None = None) -> dict:
    """{"rev", "since", "summary": {key: int for SUMMARY_KEYS}, "claims", "orphan", "undefined", "dead_refs", "duplicates",
    "unmarked", "stray", "label_clash", "cites_changed"}; the last is empty without since, and base is passed to dead_refs.
    claims holds every claim, VALID included, as {"file", "line", "label", "claim", "premise", "edge", "derived", "external", "state",
    "reasons", "drift"},
    judged from the first reference of each defined label; drift maps each anchor spec to drift() for SUSPECT and INVALID
    claims that have a verified sha (an unresolved heading or symbol counts its whole file), else {}. The summary's claims
    and state counts leave premises out; premises counts them and premises_flagged those not VALID; derived
    and external count those among claims. orphan and undefined
    are [{"file", "line", "label"}] at the definition and the reference. Duplicates compare the targets with each other and
    with the working tree's README*.md and docs/**/*.md that are not targets."""
    files = target_files(root, paths)
    texts = {f: _slurp(root, f) for f in files}
    changed = set(git(root, "diff", "--name-only", since, rev).split("\n")) if since else None
    claims, orphan, undefined = [], [], []
    resolved: dict[str, dict | None] = {}
    for f in files:
        defs = {}
        fence = False
        for no, line in enumerate(_lines(texts[f]), 1):
            if _FENCE.match(line):
                fence = not fence
            d = None if fence else parse_definition(line)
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
            claims.append({"file": f, "line": c["line"], "label": c["label"], "claim": c["claim"], "premise": d["premise"],
                           "edge": d["edge"], "derived": d["derived"], "external": d["external"],
                           "state": state, "reasons": reasons, "drift": dr})
        orphan += [{"file": f, "line": no, "label": label} for label, (no, _) in defs.items() if label not in seen]
    others = {}
    # ponytail: README*.md at the top level only; walk deeper if per-directory READMEs hold knowledge too.
    for name in sorted(os.listdir(root)):
        if name.startswith("README") and name.endswith(".md") and os.path.isfile(os.path.join(root, name)):
            others[name] = _slurp(root, name)
    for folder, _, names in os.walk(os.path.join(root, "docs")):
        for n in sorted(names):
            if n.endswith(".md"):
                rel = os.path.relpath(os.path.join(folder, n), root).replace(os.sep, "/")
                if rel not in texts:
                    others[rel] = _slurp(root, rel)
    dead = dead_refs(root, files, rev, since, base)
    everything = {f: _slurp(root, f) for f in target_files(root) if f not in texts} | texts
    edges = check_edges(root, rev, files, definitions(everything))
    cites = cites_changed(texts, changed, git(root, "ls-tree", "-r", "--name-only", rev).splitlines()) if changed else []
    dups = find_duplicates(texts, others)
    plain = [c for c in claims if not c["premise"]]
    premises = [c for c in claims if c["premise"]]
    summary = {"files": len(files), "claims": len(plain), "derived": sum(c["derived"] for c in plain),
               "external": sum(c["external"] for c in plain),
               **{s: sum(c["state"] == s for c in plain) for s in ("VALID", "SUSPECT", "INVALID", "UNVERIFIED")},
               "premises": len(premises), "premises_flagged": sum(c["state"] != "VALID" for c in premises),
               "orphan": len(orphan), "undefined": len(undefined), "dead_refs": len(dead), "duplicates": len(dups),
               **{k: len(v) for k, v in edges.items()}}
    return {"rev": rev, "since": since, "summary": summary, "claims": claims, "orphan": orphan,
            "undefined": undefined, "dead_refs": dead, "duplicates": dups, **edges, "cites_changed": cites}


def format_report(report: dict) -> str:
    """Text for scan: the summary counts, then `file:line label [premise] [edge] [derived] [external] STATE reasons drift` for each claim that is not
    VALID, the newest anchor change first (claims without drift last, in file order), then orphan, undefined, dead refs,
    duplicates, unmarked, stray, label_clash and cites_changed."""
    def newest(c: dict) -> str:
        return max((v["last"] for v in c["drift"].values() if v and v["last"]), default="")

    out = ["  ".join(f"{k}={report['summary'][k]}" for k in SUMMARY_KEYS)]
    for c in sorted((c for c in report["claims"] if c["state"] != "VALID"), key=newest, reverse=True):
        d = "  ".join(f"{spec}: " + ("not an ancestor" if v is None else f"{v['commits']} commits, {v['lines']} lines")
                      for spec, v in c["drift"].items())
        mark = " premise" * c["premise"] + " edge" * c["edge"] + " derived" * c["derived"] + " external" * c["external"]
        out.append(f"{c['file']}:{c['line']} {c['label']}{mark} {c['state']} {','.join(c['reasons'])} {d}".rstrip())
    out += [f"orphan {o['file']}:{o['line']} {o['label']}" for o in report["orphan"]]
    out += [f"undefined {u['file']}:{u['line']} {u['label']}" for u in report["undefined"]]
    out += [f"dead_ref {d['file']}:{d['line']} {d['token']} (at {d['snap'][:12]}: {d['snap_count']})" for d in report["dead_refs"]]
    out += [f"duplicate {d['file']}:{d['line']} = {d['other_file']}:{d['other_line']}" for d in report["duplicates"]]
    out += [f"unmarked {u['file']}:{u['line']} {u['label']} no comment in {u['path']}" for u in report["unmarked"]]
    out += [f"stray {m['file']}:{m['line']} {m['label']}" for m in report["stray"]]
    out += [f"label_clash {c['label']} {' '.join(c['files'])}" for c in report["label_clash"]]
    out += [f"cites_changed {c['file']}:{c['line']} {c['heading'] or '-'}: {' '.join(c['paths'])}" for c in report["cites_changed"]]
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


def stamp(root: str, file: str, labels: list[str], rev: str = "HEAD", record: str | None = None) -> list[str]:
    """Stamp each label against rev, recording sha12 = the full sha[:12] of record (default rev; HEAD for a snapshot(), whose
    own sha is gone after the run), and write file back, every byte outside those lines kept.
    Returns one message per label left unwritten (no definition, unresolved anchor, expect or reject failing).
    A label without a reference is stamped with an empty claim."""
    text = _slurp(root, file)
    sha12 = git(root, "rev-parse", "--verify", f"{record or rev}^{{commit}}").strip()[:12]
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


# --- history signals and the stripped copy ------------------------------------------

SHALLOW = "shallow: older commits are missing; run `git fetch --unshallow`"
HISTORY = 2000  # ponytail: the last 2000 non-merge commits; add a --since if old history misleads
MAX_FILES = 30  # a commit touching more files is a bulk change (rename, reformat) and says nothing about coupling
MIN_SUPPORT = 3
MIN_CONFIDENCE = 0.5
MIN_SAME = 2  # same edits that list a pair changed together in MIN_SAME_SUPPORT commits, whatever its confidence
MIN_SAME_SUPPORT = 2
MIN_SAME_ONCE = 4  # same edits that list a pair after a single commit. ponytail: set on one repository; raise it if renames show up
MAX_SPREAD = 3  # an edit made in more files of one commit is a sweep such as a rename, and ties no two of them
AUTHOR_SHARE = 0.25  # an author of a file made at least this share of its commits
OWNER_SHARE = 0.75  # one author owns a directory with at least this share of its file changes
MAX_DIR = 20  # a cited directory holding more files changes with nearly every commit and ranks nothing


def history(root: str, rev: str, n: int = HISTORY) -> list[tuple[str, str, list[str]]]:
    """The last n non-merge commits up to rev, newest first -> [(sha, author name, [path])]."""
    out = []
    for chunk in git(root, "log", "--no-merges", f"-n{n}", "--format=%x00%H%x09%aN", "--name-only", rev).split("\x00")[1:]:
        head, _, rest = chunk.partition("\n")
        sha, _, author = head.partition("\t")
        out.append((sha, author, [p for p in rest.split("\n") if p]))
    return out


def name_forms(path: str, unique: set[str]) -> list[str]:
    """How a text can name path: the repo path with and without the extension, and the dotted module path; the last two
    parts, the file name, or one of these without the extension only when it is in unique (no other tracked file shares it, and
    a stem has 4+ characters), since a shared name such as SKILL.md or index names nothing.
    ponytail: imports are matched by these forms, not parsed per language; a same-directory import of a shared stem is missed."""
    parts = path.split("/")
    base = parts[-1]
    forms = {path}
    if len(parts) > 1:
        stem, tail = posixpath.splitext(path)[0], "/".join(parts[-2:])
        forms |= {stem, stem.replace("/", ".")} | {f for f in (tail, posixpath.splitext(tail)[0]) if f in unique}
    forms |= {f for f in (base, posixpath.splitext(base)[0]) if f in unique}
    return sorted(forms)


def names(text: str, path: str, unique: set[str]) -> bool:
    """Whether text names path in one of its name_forms, not inside a longer name. The repo path does not count at the end
    of a longer path: `plugins/p/skills/a.md` does not name `skills/a.md`."""
    whole = {path, posixpath.splitext(path)[0]} if "/" in path else set()
    inside = r"(?<![\w-]/)"
    return any(re.search(rf"(?<![\w-]){inside if f in whole else ''}{re.escape(f)}(?![\w-])", text)
               for f in name_forms(path, unique))


def skill_name(path: str) -> str | None:
    """The name of the skill whose SKILL.md path is: its directory, which the Agent Skills spec requires to equal `name`."""
    parts = path.split("/")
    return parts[-2] if len(parts) > 1 and parts[-1] == "SKILL.md" else None


def calls_skill(text: str, path: str, other: str) -> bool:
    """Whether text, the SKILL.md at path, names the skill at other. A copy of the skill has the same name, so it is not named."""
    a, b = skill_name(path), skill_name(other)
    return a is not None and b is not None and a != b and bool(re.search(rf"(?<![\w-]){re.escape(b)}(?![\w-])", text))


def unique_names(tracked: list[str]) -> set[str]:
    """File names, last two parts, and either without the extension (4+ characters), that only one tracked path has."""
    seen: dict[str, int] = {}
    for p in tracked:
        base, tail = p.rsplit("/", 1)[-1], "/".join(p.split("/")[-2:])
        for n in {base, posixpath.splitext(base)[0], tail, posixpath.splitext(tail)[0]}:
            seen[n] = seen.get(n, 0) + 1
    return {n for n, k in seen.items() if k == 1 and (len(n) >= 4 or "." in n)}


_WORD = re.compile(r"[A-Za-z_][\w./-]*|\d+(?:\.\d+)*|[^\sA-Za-z_\d]+")


def substitutions(removed: list[str], added: list[str]) -> set[tuple[str, str]]:
    """The (old, new) words of a hunk that rewrites its lines one for one, from the lines where one or two words changed.
    ponytail: hunks that change the number of lines, and one-character words (1 -> 2 is made everywhere by chance), are
    missed; align the lines with difflib if real ties slip through."""
    out: set[tuple[str, str]] = set()
    if len(removed) == len(added):
        for old, new in zip(map(_WORD.findall, removed), map(_WORD.findall, added)):
            changed = [(a, b) for a, b in zip(old, new) if a != b]
            if len(old) == len(new) and len(changed) <= 2:
                out |= {(a, b) for a, b in changed if re.search(r"\w", a + b) and max(len(a), len(b)) > 1}
    return out


def same_edits(root: str, commits, keep: set[str], touching: set[str] | None = None) -> dict[tuple[str, str], dict[str, int]]:
    """{(a, b): {sha: substitutions made in both}} for the paths in keep, over the commits that couplings() weighs; one made
    in more than MAX_SPREAD files of its commit is left out. With touching, only commits that change one of its paths are read."""
    shas = [sha for sha, _, files in commits if len(set(files)) <= MAX_FILES and len(set(files) & keep) >= 2
            and (touching is None or touching & set(files))]
    out: dict[tuple[str, str], dict[str, int]] = {}
    if not shas:
        return out
    where: dict[tuple[str, str], set[str]] = {}
    sha, path, in_hunk = "", "", False
    removed: list[str] = []
    added: list[str] = []

    def end_hunk() -> None:
        if path in keep:
            for sub in substitutions(removed, added):
                where.setdefault(sub, set()).add(path)
        removed.clear()
        added.clear()

    def end_commit() -> None:
        for files in where.values():
            if len(files) <= MAX_SPREAD:
                for pair in itertools.combinations(sorted(files), 2):
                    per = out.setdefault(pair, {})
                    per[sha] = per.get(sha, 0) + 1
        where.clear()

    cmd = ["git", "-c", "core.quotepath=off", "log", "--stdin", "--no-walk=unsorted", "-p", "-U0", "--format=%x00%H", "--no-color",
           "--no-ext-diff", "--no-textconv", "--no-renames", "--src-prefix=a/", "--dst-prefix=b/"]
    with subprocess.Popen(cmd, cwd=root, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8",
                          errors="replace") as p:
        p.stdin.write("\n".join(shas) + "\n")
        p.stdin.close()
        for line in p.stdout:  # one line at a time: the patches of 2000 commits can be large
            line = line.rstrip("\n")
            if line.startswith("\0"):
                end_hunk()
                end_commit()
                sha, path = line[1:], ""
            elif line.startswith("diff --git "):
                end_hunk()
                path, in_hunk = "", False
            elif line.startswith("@@"):
                end_hunk()
                in_hunk = True
            elif not in_hunk:
                if line.startswith("+++ b/"):
                    path = line[6:].rstrip("\t")
            elif line.startswith("-"):
                removed.append(line[1:])
            elif line.startswith("+"):
                added.append(line[1:])
        end_hunk()
        end_commit()
    if p.returncode:
        raise RuntimeError(f"git log -p failed with exit code {p.returncode}")
    return out


def couplings(commits, keep: set[str], same: dict[tuple[str, str], dict[str, int]] | None = None) -> list[dict]:
    """Pairs of paths in keep changed together -> [{"a", "b", "score", "support", "same_edits", "confidence",
    "commits"}], score descending; commits holds the shas of the joint commits, those in same first, then newest first.
    A commit touching n files weighs 1/log2(n), and 1 for n below 2: the more files change at once, the less it says about any
    two of them. Commits with n above MAX_FILES are skipped. n counts the files outside keep too, such as those deleted since. support counts the commits that touch both, and
    confidence is the sum of their weights over that of the commits of the less changed path. score is the same sum with the
    commits in same (same_edits()) added twice. A pair needs MIN_SUPPORT and MIN_CONFIDENCE,
    MIN_SAME_SUPPORT and MIN_SAME, or MIN_SAME_ONCE."""
    changes: dict[str, float] = {}
    pairs: dict[tuple[str, str], dict[str, float]] = {}
    for sha, _, files in commits:
        n = len(set(files))
        if n > MAX_FILES:
            continue
        files = sorted(set(files) & keep)
        weight = 1 / math.log2(max(2, n))
        for f in files:
            changes[f] = changes.get(f, 0.0) + weight
        for pair in itertools.combinations(files, 2):
            pairs.setdefault(pair, {})[sha] = weight
    out = []
    for (a, b), weights in pairs.items():
        joint = sum(weights.values())
        edits = (same or {}).get((a, b), {})
        same_count = sum(edits.values())
        confidence = joint / min(changes[a], changes[b])
        if len(weights) >= MIN_SUPPORT and confidence >= MIN_CONFIDENCE or \
                len(weights) >= MIN_SAME_SUPPORT and same_count >= MIN_SAME or same_count >= MIN_SAME_ONCE:
            out.append({"a": a, "b": b, "score": round(joint + sum(weights[sha] for sha in edits), 2), "support": len(weights),
                        "same_edits": same_count, "confidence": round(confidence, 2),
                        "commits": sorted(weights, key=lambda sha: sha not in edits)})
    return sorted(out, key=lambda c: (-c["score"], c["a"], c["b"]))


def is_shallow(root: str) -> bool:
    return git(root, "rev-parse", "--is-shallow-repository").strip() == "true"


def coupling(root: str, paths: list[str] | None = None, rev: str = "HEAD", since: str | None = None) -> dict:
    """{"rev", "since", "shallow", "pairs"}: couplings() over history(root, since or rev) of the files that are not knowledge
    targets, without the pairs where one file names the other or a definition is anchored to both.
    With since, only pairs with a file that differs between since and the working tree, each with "unchanged" (the partner
    that does not, or None); those with one come first. The history stops at since, so a change is no evidence for itself."""
    rev = since or rev
    targets = target_files(root, paths)
    defs = definitions({f: _slurp(root, f) for f in targets})
    tracked = git(root, "ls-tree", "-r", "--name-only", rev).splitlines()
    unique = unique_names(tracked)
    code = set(tracked) - set(targets)
    commits = history(root, rev)
    changed = set(git(root, "diff", "--no-renames", "--name-only", since).splitlines()) if since else None
    pairs = couplings(commits, code, same_edits(root, commits, code, changed))
    if changed is not None:
        pairs = [{**c, "unchanged": next((p for p in (c["a"], c["b"]) if p not in changed), None)}
                 for c in pairs if c["a"] in changed or c["b"] in changed]
        pairs.sort(key=lambda c: c["unchanged"] is None)

    def text_of(p: str) -> str:
        return _sh(root, "cat-file", "blob", f"{rev}:{p}").stdout

    def cites(a: str, b: str) -> bool:
        text = text_of(a)
        return names(text, b, unique) or calls_skill(text, a, b)

    pairs = [c for c in pairs if not any(anchored(d, c["a"]) and anchored(d, c["b"]) for d in defs)
             and not cites(c["a"], c["b"]) and not cites(c["b"], c["a"])]
    return {"rev": rev, "since": since, "shallow": is_shallow(root), "pairs": pairs}


def format_coupling(report: dict) -> str:
    """Text for coupling: a shallow clone, then one line per pair, or that there is none."""
    out = [SHALLOW] if report["shallow"] else []
    out += [f"implicit_coupling {c['a']} {c['b']} score={c['score']} support={c['support']} same_edits={c['same_edits']} "
            f"confidence={c['confidence']} commits={','.join(sha[:10] for sha in c['commits'][:3])}" + (f" unchanged={c['unchanged']}" if c.get("unchanged") else "") for c in report["pairs"]]
    return "\n".join(out if report["pairs"] else out + ["no implicit coupling"])


def ownership(commits, keep: set[str], max_files: int = MAX_FILES) -> dict:
    """{"authors", "truck_factor", "single_owner": [{"module", "author", "share", "changes"}]} over the paths in keep.
    The authors of a file made AUTHOR_SHARE of its commits or more; the truck factor is how many authors, removed greedily
    by the number of files they author, leave more than half the files without an author. A module is a directory; it is
    single-owner when one author made OWNER_SHARE or more of its MIN_SUPPORT or more file changes. Modules are listed only
    with a truck factor above 1: at 1 the whole repository already rests on one author.
    ponytail: commit shares, not Avelino's degree of authorship; switch if first authorship matters."""
    per_file: dict[str, dict[str, int]] = {}
    for _, author, files in commits:
        if len(set(files)) > max_files:
            continue
        for f in set(files) & keep:
            per_file.setdefault(f, {})
            per_file[f][author] = per_file[f].get(author, 0) + 1
    left = {f: {a for a, n in c.items() if n / sum(c.values()) >= AUTHOR_SHARE} for f, c in per_file.items()}
    truck = 0
    while left and sum(not a for a in left.values()) * 2 <= len(left):
        counts: dict[str, int] = {}
        for authors in left.values():
            for a in authors:
                counts[a] = counts.get(a, 0) + 1
        top = min(counts, key=lambda a: (-counts[a], a))
        left = {f: a - {top} for f, a in left.items()}
        truck += 1
    modules: dict[str, dict[str, int]] = {}
    for f, c in per_file.items():
        m = modules.setdefault(posixpath.dirname(f) or ".", {})
        for a, n in c.items():
            m[a] = m.get(a, 0) + n
    everyone = {a for c in per_file.values() for a in c}
    single = []
    for m, c in sorted(modules.items()):
        top = min(c, key=lambda a: (-c[a], a))
        if truck > 1 and sum(c.values()) >= MIN_SUPPORT and c[top] / sum(c.values()) >= OWNER_SHARE:
            single.append({"module": m, "author": top, "share": round(c[top] / sum(c.values()), 2), "changes": sum(c.values())})
    return {"authors": len(everyone), "truck_factor": truck, "single_owner": single}


def sections(text: str) -> list[dict]:
    """Sections of a Markdown text split at headings, outside frontmatter, fenced code and definition lines
    -> [{"line", "heading", "lines": [line number]}]; line is the first of lines, and text before the first heading has
    heading ""."""
    out = [{"line": 0, "heading": "", "lines": []}]
    for no, line in _content_lines(text):
        if _HEAD.match(line):
            out.append({"line": no, "heading": _HEAD.sub("", line).strip().strip("#").strip(), "lines": []})
        out[-1]["lines"].append(no)
    out[0]["line"] = out[0]["lines"][0] if out[0]["lines"] else 0
    return [s for s in out if s["lines"]]


def cited_paths(file: str, refs: list[dict], tracked: list[str]) -> list[str]:
    """Paths in tracked, or directories holding 1 to MAX_DIR of them, that refs of file point to: a link's target; an inline
    code token equal to such a path or directory, ending one to three tracked paths, or naming that many skills by the
    directory of their SKILL.md (more is too ambiguous to count)."""
    def held(t: str) -> int:
        return sum(p.startswith(t + "/") for p in tracked)

    found: list[str] = []
    for r in refs:
        t = link_target(file, r["token"]) if r["kind"] == "link" else r["token"].strip("/")
        if t in tracked or 0 < held(t) <= MAX_DIR:
            hits = [t]
        elif r["kind"] == "link" or held(t):
            hits = []
        else:
            hits = [p for p in tracked if p.endswith("/" + t) or skill_name(p) == t]
            hits = hits if len(hits) <= 3 else []
        found += [h for h in hits if h not in found]
    return found


def signals(root: str, paths: list[str] | None = None, rev: str = "HEAD") -> dict:
    """{"rev", "shallow", "ownership", "bloat", "churn"} from history(root, rev) over the files tracked at rev.
    shallow: whether the clone lacks older commits.
    ownership: ownership() of the files that are not knowledge targets, single-owner modules other than the top level kept when no target names them.
    bloat: per target, {"file", "added", "deleted"} over its whole history up to rev.
    churn: per target section citing tracked files that are not targets, {"file", "line", "heading", "paths", "score"}
    (cited_paths) where score adds, over
    the commits after the target last changed, 1 for a commit touching a cited path, else the highest confidence among the
    files coupled with a cited path that it touches; sorted by score, sections scoring 0 left out."""
    targets = target_files(root, paths)
    texts = {f: _slurp(root, f) for f in targets}
    knowledge = "\n".join(texts.values())
    tracked = git(root, "ls-tree", "-r", "--name-only", rev).splitlines()
    unique = unique_names(tracked)
    code = set(tracked) - set(targets)
    commits = history(root, rev)
    owners = ownership(commits, code)
    owners["single_owner"] = [m for m in owners["single_owner"]
                              if m["module"] != "." and not names(knowledge, m["module"], unique)]
    bloat = []
    for f in targets:
        added = deleted = 0
        for row in _sh(root, "log", "--numstat", "--format=", rev, "--", f).stdout.splitlines():
            a, d, _ = row.split("\t", 2)
            added += int(a) if a.isdigit() else 0
            deleted += int(d) if d.isdigit() else 0
        bloat.append({"file": f, "added": added, "deleted": deleted})
    neighbors: dict[str, list[tuple[str, float]]] = {}
    for c in couplings(commits, code):
        neighbors.setdefault(c["a"], []).append((c["b"], c["confidence"]))
        neighbors.setdefault(c["b"], []).append((c["a"], c["confidence"]))
    def touches(files: list[str], p: str) -> bool:
        return any(x == p or x.startswith(p + "/") for x in files)

    churn = []
    for f in targets:
        snap = _sh(root, "log", "-1", "--format=%H", rev, "--", f).stdout.strip()
        if not snap:
            continue
        after = set(git(root, "rev-list", f"{snap}..{rev}").split())
        refs = extract_refs(texts[f])
        for sec in sections(texts[f]):
            cited = cited_paths(f, [r for r in refs if r["line"] in sec["lines"]], sorted(code))
            if not cited:
                continue
            near = [(n, w) for p in cited for n, w in neighbors.get(p, [])]
            score = 0.0
            for sha, _, files in commits:
                if sha in after:
                    score += 1.0 if any(touches(files, p) for p in cited) else max(
                        [w for n, w in near if n in files], default=0.0)
            if score:
                churn.append({"file": f, "line": sec["line"], "heading": sec["heading"], "paths": cited,
                              "score": round(score, 2)})
    churn.sort(key=lambda c: (-c["score"], c["file"], c["line"]))
    return {"rev": rev, "shallow": is_shallow(root), "ownership": owners, "bloat": bloat, "churn": churn}


def format_signals(report: dict) -> str:
    """Text for signals: a shallow clone, the truck factor and single-owner modules, bloat per file, then churn."""
    out = [SHALLOW] if report["shallow"] else []
    o = report["ownership"]
    out.append(f"truck_factor={o['truck_factor']} authors={o['authors']}")
    out += [f"single_owner {m['module']} {m['author']} share={m['share']} changes={m['changes']}" for m in o["single_owner"]]
    out += [f"bloat {b['file']} +{b['added']} -{b['deleted']}" for b in report["bloat"]]
    out += [f"churn {c['file']}:{c['line']} {c['heading'] or '-'} score={c['score']} {' '.join(c['paths'])}"
            for c in report["churn"]]
    return "\n".join(out)


def strip(root: str, dest: str, paths: list[str] | None = None, rev: str = "HEAD") -> list[str]:
    """Write the tree at rev without the target files into dest (absent or empty) and commit it as the only commit of a
    new repository, so no history reachable from dest holds the knowledge. Only regular files are written: a symbolic link
    can point back into the original, and an emptied directory would still show where the knowledge was. Returns the
    target paths left out; ValueError when dest has files."""
    if os.path.exists(dest) and os.listdir(dest):
        raise ValueError(f"{dest}: not empty")
    leave = set(target_files(root, paths))
    tar = subprocess.run(["git", "archive", "--format=tar", rev], cwd=root, capture_output=True, check=True).stdout
    left_out, members = [], []
    with tarfile.open(fileobj=io.BytesIO(tar)) as t:
        for m in t.getmembers():
            name = m.name.rstrip("/")
            if name in leave:
                left_out.append(name)
            elif m.isfile() and not name.startswith("/") and ".." not in name.split("/"):
                members.append(m)
        os.makedirs(dest, exist_ok=True)
        t.extractall(dest, members, **({"filter": "data"} if hasattr(tarfile, "data_filter") else {}))
    _git(dest, "init", "-q")
    _git(dest, "add", ".")
    _git(dest, "commit", "-q", "--allow-empty", "-m", "snapshot")
    return sorted(left_out)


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
        _ENV.clear()
    return code, out.getvalue(), err.getvalue()


def _check_units() -> None:
    d = parse_definition('[^kh-a_1]: `x.md#Two words` `y.py::f` expect "say \\"hi\\"" reject "no" '
                         'verified 0123456789ab 01234567.89abcd')
    assert d == {"label": "a_1", "anchors": ["x.md#Two words", "y.py::f"], "expect": ['say "hi"'], "reject": ["no"],
                 "premise": False, "edge": False, "derived": False, "external": False,
                 "verified": ("0123456789ab", "01234567.89abcd")}, f"parse_definition, full line: {d}"
    d = parse_definition("[^kh-b]: `lib/`")
    assert d == {"label": "b", "anchors": ["lib/"], "expect": [], "reject": [], "premise": False, "edge": False,
                 "derived": False, "external": False, "verified": None}, \
        f"parse_definition: {d}"
    d = parse_definition('[^kh-p]: `premise.md` expect "premise" premise verified 0123456789ab 01234567.89abcd')
    assert d["premise"] and d["anchors"] == ["premise.md"] and d["expect"] == ["premise"] and d["verified"], \
        f"parse_definition reads the premise keyword, not the word inside an anchor or a quote: {d}"
    assert not parse_definition('[^kh-q]: `premise.md` expect "premise"')["premise"], "premise only as a keyword"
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

    for path, unique, want in [
        ("skills/a/SKILL.md", {"a/SKILL", "a/SKILL.md"}, ["a/SKILL", "a/SKILL.md", "skills.a.SKILL", "skills/a/SKILL", "skills/a/SKILL.md"]),
        ("skills/a/SKILL.md", set(), ["skills.a.SKILL", "skills/a/SKILL", "skills/a/SKILL.md"]),
        ("alpha.py", {"alpha.py", "alpha"}, ["alpha", "alpha.py"]),
        ("index.js", set(), ["index.js"]),
    ]:
        assert name_forms(path, unique) == want, f"name_forms({path!r}): {name_forms(path, unique)}"
    got = unique_names(["s/a/SKILL.md", "p/s/a/SKILL.md", "x/alpha.py", "y.py"])
    assert got == {"alpha.py", "alpha", "x/alpha.py", "x/alpha", "y.py"}, f"unique_names: {got}"
    for text, path, unique, want in [
        ("see ../a/SKILL.md here", "skills/a/SKILL.md", {"a/SKILL.md"}, True),
        ("see `skills/a/SKILL.md`", "skills/a/SKILL.md", set(), True),
        ("see ../skills/a/SKILL.md", "skills/a/SKILL.md", set(), True),
        ("see plugins/p/skills/a/SKILL.md", "skills/a/SKILL.md", set(), False),
        ("every SKILL.md", "skills/a/SKILL.md", set(), False),
        ("from pkg.mod import f", "pkg/mod.py", set(), True),
        ("import alpha", "alpha.py", {"alpha"}, True),
        ("import alphabet", "alpha.py", {"alpha"}, False),
    ]:
        assert names(text, path, unique) == want, f"names({text!r}, {path!r}): {not want}"
    tracked = ["skills/a/SKILL.md", "skills/b/SKILL.md", "lib/u.py", "s/1/x.md", "s/2/x.md", "s/3/x.md", "s/4/x.md"]
    tracked += [f"big/f{i}.py" for i in range(MAX_DIR + 1)]
    refs = [{"line": 1, "token": t, "kind": k} for t, k in
            [("u.py", "code"), ("SKILL.md", "code"), ("lib/", "code"), ("x.md", "code"), ("../lib/u.py", "link"),
             ("big/", "code"), ("../big", "link")]]
    assert cited_paths("docs/d.md", refs, tracked) == ["lib/u.py", "skills/a/SKILL.md", "skills/b/SKILL.md", "lib"], \
        f"cited_paths drops a name ending 4+ paths and a directory of more than MAX_DIR files: " \
        f"{cited_paths('docs/d.md', refs, tracked)}"
    got = cited_paths("docs/d.md", [{"line": 1, "token": "b", "kind": "code"}], tracked)
    assert got == ["skills/b/SKILL.md"], f"cited_paths reads a skill's name as its SKILL.md: {got}"
    secs = sections("---\nt: 1\n---\nintro\n# A\n```\n# not\n```\nx\n## B\ny\n")
    assert [(s["line"], s["heading"], s["lines"]) for s in secs] == [(4, "", [4]), (5, "A", [5, 9]), (10, "B", [10, 11])], \
        f"sections: {secs}"

    crlf = "a\r\n[^kh-p]: `f` verified 000000000000 00000000.000000\r\n[^kh-q]: `g`\r\nend"
    stamped = "a\r\n[^kh-p]: `f` verified aaaaaaaaaaaa 11111111.222222\r\n[^kh-q]: `g`\r\nend"
    assert stamp_text(crlf, "p", "aaaaaaaaaaaa", "11111111.222222") == stamped, "stamp_text replaces verified"
    stamped = crlf.replace("`g`", "`g` verified aaaaaaaaaaaa 11111111.222222")
    assert stamp_text(crlf, "q", "aaaaaaaaaaaa", "11111111.222222") == stamped, "stamp_text appends verified"


def _check_scenario(root: str) -> None:
    x, y = "knowledge/x.md", "knowledge/y.md"
    no_edges = {"derived": 0, "external": 0, "unmarked": 0, "stray": 0, "label_clash": 0}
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
    assert target_files(root) == ["AGENTS.md", "docs/old.md", x, y], f"[1] default targets: {target_files(root)}"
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
    assert r["summary"] == {"files": 4, "claims": 4, "VALID": 4, "SUSPECT": 0, "INVALID": 0, "UNVERIFIED": 0,
                            "premises": 0, "premises_flagged": 0,
                            "orphan": 0, "undefined": 0, "dead_refs": 0, "duplicates": 0, **no_edges}, \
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
    dr = _by_label(r)["setup"]["drift"]["a.md#Setup"]
    assert (dr["commits"], dr["lines"], dr["last"]) == (1, 2, _git(root, "log", "-1", "--format=%cI", c3)), \
        f"[3] drift is 1 commit, 2 lines, last at C3: {_by_label(r)['setup']}"
    code, out, _ = _run(root, ["scan"])
    assert code == 0, f"[11] SUSPECT alone exits 0: {code}\n{out}"
    assert {k: drift(root, c1, c3, "a.md", (3, 6))[k] for k in ("commits", "lines")} == {"commits": 1, "lines": 2}, \
        "drift over a line range"
    assert {k: drift(root, c1, c3, "a.md")[k] for k in ("commits", "lines")} == {"commits": 2, "lines": 4}, \
        f"drift over a file: {drift(root, c1, c3, 'a.md')}"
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
    dr = _by_label(r)["greet"]["drift"]["b.py::greet"]
    assert (dr["commits"], dr["lines"]) == (1, 4) and dr["last"], \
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
    assert r["summary"] == {"files": 4, "claims": 5, "VALID": 0, "SUSPECT": 2, "INVALID": 2, "UNVERIFIED": 1,
                            "premises": 0, "premises_flagged": 0,
                            "orphan": 1, "undefined": 1, "dead_refs": 0, "duplicates": 0, **no_edges}, f"[7] summary: {r['summary']}"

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
                                          "UNVERIFIED": 1, "premises": 0, "premises_flagged": 0, "orphan": 1,
                                          "undefined": 1, "dead_refs": 2, "duplicates": 1, **no_edges}, f"[11] JSON summary: {out}"
    assert {c["label"] for c in json.loads(out)["claims"]} == {"setup", "greet", "tool", "lib", "new"}, \
        f"[11] JSON lists every claim: {out}"
    for argv in (["scan", "--bogus"], ["stamp", w], ["diff", x], ["nope"], ["strip"], ["signals", "missing.md"]):
        code = _run(root, argv)[0]
        assert code == 2, f"[11] usage error {argv} exits 2: {code}"

    # [12] a premise is counted apart from the claims, and an INVALID premise alone exits 1
    x12 = _read(root, x) + ("\nSetup goes through make because the guide installs with it.[^kh-why]\n\n"
                            "[^kh-why]: `a.md#Setup` expect \"make install\" premise\n")
    _write(root, x, x12)
    r = scan(root)
    assert (r["summary"]["claims"], r["summary"]["premises"], r["summary"]["premises_flagged"]) == (5, 1, 1), \
        f"[12] the premise leaves the claim count as it was: {r['summary']}"
    assert _by_label(r)["why"]["premise"] and _by_label(r)["why"]["state"] == "UNVERIFIED", f"[12] {_by_label(r)['why']}"
    code, out, _ = _run(root, ["scan", x])
    assert re.search(r"why premise UNVERIFIED", out), f"[12] text marks the premise:\n{out}"
    assert stamp(root, x, ["why"]) == [] and scan(root)["summary"]["premises_flagged"] == 0, "[12] a stamped premise is VALID"
    _write(root, "notes/p.md", "Only one premise.[^kh-gone]\n\n[^kh-gone]: `gone.md` premise\n\n"
                               "```markdown\nAn example.[^kh-ex]\n\n[^kh-ex]: `a.md`\n```\n")
    code, out, _ = _run(root, ["scan", "notes/p.md"])
    assert code == 1 and "gone premise INVALID" in out, f"[12] an INVALID premise exits 1: {code}\n{out}"
    assert scan(root, ["notes/p.md"])["orphan"] == [], "[12] a definition inside fenced code is no orphan"

    # [13] strip writes HEAD's tree without the knowledge into a new repository
    with tempfile.TemporaryDirectory() as other:
        dest = os.path.join(other, "copy")
        assert strip(root, dest) == ["AGENTS.md", x, y], f"[13] strip leaves out the default targets: {strip}"
        assert os.path.isfile(os.path.join(dest, "a.md")) and not os.path.exists(os.path.join(dest, "knowledge")), \
            "[13] the copy has the code and no knowledge directory left empty"
        assert _git(dest, "rev-list", "--count", "HEAD") == "1", "[13] the copy has one commit"
        assert _git(dest, "log", "--all", "--format=%H", "--", "knowledge", "AGENTS.md") == "", "[13] no knowledge in history"
        code, _, err = _run(root, ["strip", dest])
        assert code == 2 and "not empty" in err, f"[13] strip refuses a directory with files: {code} {err!r}"


def _check_signals(root: str) -> None:
    def commit_as(author: str, files: dict[str, str], message: str) -> None:
        for rel, text in files.items():
            _write(root, rel, text)
        _git(root, "add", "--", *files)
        subprocess.run(["git", "-c", f"user.name={author}", "-c", "user.email=a@example.invalid", "-c",
                        "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", "commit", "-q", "-m", message],
                       cwd=root, check=True, capture_output=True)

    k = "knowledge/k.md"
    k_md = "# K\n\n## Gamma\n\n`gamma.py` builds the report.\n\n## Other\n\nNothing cited here.\n"
    _git(root, "init", "-q")
    commit_as("A", {"alpha.py": "X = 0\n", "beta.py": "Y = 0\n", "gamma.py": "import alpha\n", "README.md": "# R\n",
                    k: k_md}, "init")
    for i in range(1, 4):
        commit_as("A", {"alpha.py": f"X = {i}\n", "beta.py": f"Y = {i}\n"}, f"ab{i}")
    for i in range(1, 4):
        commit_as("B", {"alpha.py": f"X = {i}0\n", "gamma.py": f"import alpha\nZ = {i}\n"}, f"ag{i}")
    for i in range(1, 4):
        commit_as("B", {"tools/run.py": f"R = {i}\n"}, f"t{i}")
    bulk = {f"bulk/f{i}.py": "B = 1\n" for i in range(MAX_FILES - 2)}
    commit_as("B", {**bulk, "alpha.py": "X = 9\n", "beta.py": "Y = 9\n", "gamma.py": "import alpha\nZ = 9\n"}, "bulk")

    r = signals(root)
    pairs = coupling(root)["pairs"]
    joint = pairs[0].pop("commits")
    assert len(joint) == 4 and joint[0] == _git(root, "log", "-1", "--format=%H", "--grep=ab3"), f"newest joint commit first: {joint}"
    assert pairs == [{"a": "alpha.py", "b": "beta.py", "score": 3.43, "support": 4, "same_edits": 0, "confidence": 1.0}], \
        f"coupling skips the bulk commit, weighs the 5-file one 0.43 and sees gamma import alpha: {pairs}"
    assert r["ownership"] == {"authors": 2, "truck_factor": 2,
                              "single_owner": [{"module": "tools", "author": "B", "share": 1.0, "changes": 3}]}, \
        f"ownership: {r['ownership']}"
    assert r["bloat"] == [{"file": k, "added": k_md.count("\n"), "deleted": 0}], f"bloat: {r['bloat']}"
    assert r["churn"] == [{"file": k, "line": 3, "heading": "Gamma", "paths": ["gamma.py"], "score": 7.0}], \
        f"churn: 3 commits touch gamma.py, 1 bulk commit too, 3 touch alpha.py coupled at 1.0: {r['churn']}"
    code, out, _ = _run(root, ["signals"])
    assert code == 0 and "implicit_coupling" not in out and "truck_factor=2 authors=2" in out \
        and "single_owner tools B share=1.0 changes=3" in out and f"bloat {k} +9 -0" in out \
        and f"churn {k}:3 Gamma score=7.0 gamma.py" in out and "shallow" not in out, f"signals text:\n{out}"
    # a change is measured against the history before it, and the partner it leaves alone is marked
    pair = "implicit_coupling alpha.py beta.py score=3.43 support=4 same_edits=0 confidence=1.0 commits=" + ",".join(sha[:10] for sha in joint[:3])
    assert _run(root, ["coupling"])[:2] == (0, pair + "\n"), f"coupling text: {_run(root, ['coupling'])}"
    assert _run(root, ["coupling", "--since", "HEAD"])[1] == "no implicit coupling\n", "nothing changed"
    _write(root, "beta.py", "Y = 10\n")
    assert _run(root, ["coupling", "--since", "HEAD"])[1] == f"{pair} unchanged=alpha.py\n", "one side edited"
    _write(root, "alpha.py", "X = 10\n")
    assert _run(root, ["coupling", "--since", "HEAD"])[1] == pair + "\n", "both sides edited"
    _git(root, "checkout", "-q", "--", "alpha.py", "beta.py")
    # a bulk commit stays one after most of its files are gone
    before = signals(root)["ownership"]
    _git(root, "rm", "-q", "-r", "bulk")
    _git(root, "commit", "-q", "-m", "drop bulk")
    assert _run(root, ["coupling"])[1] == pair + "\n", "files deleted since count towards the size of a commit"
    assert signals(root)["ownership"] == before, "and for the ownership"
    # naming both files does not document the tie; a claim anchored to both does
    _write(root, k, k_md + "\n`alpha.py` and `beta.py` exist.\n")
    assert pair in _run(root, ["coupling"])[1], "files named apart are still implicit"
    _write(root, k, k_md + "\nX and Y move together.[^kh-xy]\n\n[^kh-xy]: `alpha.py::X` `beta.py::Y` edge\n")
    assert "implicit_coupling" not in _run(root, ["coupling"])[1], "a claim anchored to both documents the tie"


def _check_same_edits(root: str) -> None:
    """Two commits are enough for a pair that got the same edits, but not for a rename or a sweep."""
    def edit(message: str, **values: str) -> None:
        for name, value in values.items():
            _write(root, f"{name}.txt", f"-- limit of {name}\n-- {value}\nend\n")
        _commit(root, message, *(f"{name}.txt" for name in values))

    _git(root, "init", "-q")
    _git(root, "config", "diff.noprefix", "true")
    for name in ("ttl", "age", "old", "ref", "w1", "w2", "w3", "w4", "d1", "d2"):
        edit(name, **{name: "30"})
    for new in ("60", "90"):
        edit("same", ttl=new, age=new)
        edit("sweep", w1=new, w2=new, w3=new, w4=new)
    edit("rename", old="renamed", ref="renamed")
    edit("apart", old="first", ref="second")
    edit("digits", d1="1", d2="1")
    for new in ("2", "3"):
        edit("digits", d1=new, d2=new)
    for _ in range(3):
        edit("alone", ttl=f"{_}00")
    pairs = coupling(root)["pairs"]
    assert [(c["a"], c["b"], c["score"], c["support"], c["same_edits"], c["confidence"]) for c in pairs] == [
        ("age.txt", "ttl.txt", 4.0, 2, 2, 0.67), ("d1.txt", "d2.txt", 4.0, 3, 1, 0.75)], f"same edits: {pairs}"
    # one commit is enough when it made many of the same edits in both, as in a copy
    for i, words in enumerate(("a1 b1 c1 d1", "a2 b2 c2 d2")):
        for name in ("copy1", "copy2"):
            _write(root, f"{name}.txt", "\n\n".join(f"{w} of {name}" for w in words.split()) + "\n")
        _commit(root, f"copy{i}", "copy1.txt", *(["copy2.txt"] if i else []))
        if not i:
            _commit(root, "copied", "copy2.txt")
    assert [(c["a"], c["support"], c["same_edits"]) for c in coupling(root)["pairs"] if c["b"] == "copy2.txt"] == [
        ("copy1.txt", 1, 4)], f"one commit with {MIN_SAME_ONCE} same edits: {coupling(root)['pairs']}"
    # a skill that calls another by its name names it, but not its own copy or a README that lists it
    one, two, copy, readme = "skills/one-skill/SKILL.md", "skills/two-skill/SKILL.md", "plugins/p/skills/one-skill/SKILL.md", "README.md"
    for i in range(3):
        _write(root, one, f"name: one-skill\nThen run two-skill.\n{i}\n")
        _write(root, two, f"name: two-skill\n{i}\n")
        _write(root, copy, f"name: one-skill\n{i}\n")
        _write(root, readme, f"one-skill and two-skill\n{i}\n")
        _commit(root, "skills", one, two, copy, readme)
    pairs = [{c["a"], c["b"]} for c in coupling(root)["pairs"]]
    assert {one, two} not in pairs and {one, copy} in pairs and {readme, one} in pairs, f"skill names: {pairs}"
    _write(root, "ttl.txt", "x\n")
    assert _run(root, ["coupling", "--since", "HEAD"])[1].startswith("implicit_coupling age.txt ttl.txt score=4.0 support=2 "
                                                                    "same_edits=2 "), "--since reads the same edits"


def _check_worktree(root: str) -> None:
    """Code and knowledge edited together, and the two nodes of an edge."""
    k = "knowledge/k.md"
    claim = "TTL は両方で同じ値にする。[^kh-ttl]\n\n[^kh-ttl]: `a.py::TTL` `web/c.ts::TTL` edge\n"
    _git(root, "init", "-q")
    base = {"a.py": "TTL = 60\n", "web/c.ts": "const TTL = 60\n", "old.py": "def gone():\n    pass\n",
            "knowledge/m.md": "# M\n\n`a.py` holds the TTL, and `gone` is unused.\n", k: claim}
    for rel, text in base.items():
        _write(root, rel, text)
    _commit(root, "init", *base)
    code, out, _ = _run(root, ["scan"])
    assert code == 1 and "no comment in a.py" in out and "no comment in web/c.ts" in out, f"both nodes unmarked:\n{out}"

    # one uncommitted change to the code, its comments and the knowledge can be stamped, and stays VALID once committed
    _write(root, "a.py", "# web/c.ts と同じ値にする。[^kh-ttl]\nTTL = 90\n")
    _write(root, "web/c.ts", "// a.py と同じ値にする。[^kh-ttl]\nconst TTL = 90\n")
    assert _run(root, ["stamp", k, "kh-ttl"])[0] == 0, "stamp reads the working tree, and takes a label with its kh-"
    assert f"verified {_git(root, 'rev-parse', 'HEAD')[:12]} " in _read(root, k), "stamp records HEAD, not the snapshot"
    code, out, _ = _run(root, ["scan", "--since", "HEAD"])
    assert code == 0 and "VALID=1" in out and "cites_changed knowledge/m.md:1 M: a.py" in out, f"--since HEAD:\n{out}"
    assert _git(root, "diff", "--cached", "--name-only") == "", "scan leaves the index as it was"
    _commit(root, "both", "a.py", "web/c.ts", k)
    code, out, _ = _run(root, ["scan"])
    assert code == 0 and "VALID=1" in out, f"VALID after the commit:\n{out}"

    # a derived claim goes SUSPECT when any of its inputs changes
    _write(root, "knowledge/d.md", "The two TTLs add up to 180.[^kh-sum]\n\n[^kh-sum]: `a.py::TTL` `web/c.ts::TTL` derived\n")
    assert _run(root, ["stamp", "knowledge/d.md", "sum"])[0] == 0 and "derived=1" in _run(root, ["scan"])[1], "a derived claim"
    _write(root, "a.py", _read(root, "a.py").replace("90", "95"))
    assert "sum derived SUSPECT anchor_changed" in _run(root, ["scan"])[1], "an input changed"
    _git(root, "checkout", "-q", "--", "a.py")
    os.remove(os.path.join(root, "knowledge/d.md"))

    # an external claim keeps its mark when the code it governs changes
    _write(root, "knowledge/d.md", "The customer asked for 90.[^kh-ask]\n\n[^kh-ask]: `a.py::TTL` external\n")
    assert _run(root, ["stamp", "knowledge/d.md", "ask"])[0] == 0 and "external=1" in _run(root, ["scan"])[1], "an external claim"
    _write(root, "a.py", _read(root, "a.py").replace("90", "95"))
    assert "ask external SUSPECT anchor_changed" in _run(root, ["scan"])[1], "the governed code changed"
    _git(root, "checkout", "-q", "--", "a.py")
    os.remove(os.path.join(root, "knowledge/d.md"))

    # an identifier removed while its knowledge file is edited is still a dead ref
    os.remove(os.path.join(root, "old.py"))
    _write(root, "knowledge/m.md", _read(root, "knowledge/m.md") + "\nMore.\n")
    assert "dead_ref knowledge/m.md:3 gone" in _run(root, ["scan"])[1], "dead refs are measured from HEAD"
    _commit(root, "gone", "old.py", "knowledge/m.md")

    # a moved knowledge file does not count as code that its own words left
    _write(root, "docs/a/w.md", "`only_here` is a term.\n")
    _commit(root, "docs", "docs/a/w.md")
    _git(root, "mv", "docs/a", "docs/b")
    assert "dead_refs=0" in _run(root, ["scan"])[1], "words of a moved knowledge file are not dead refs"
    _commit(root, "moved", "docs")

    # each way an edge breaks: one node gone, a comment lost, the claim deleted, a label used twice
    _write(root, "web/c.ts", "const TTL = 90\n")
    assert "unmarked knowledge/k.md:3 ttl no comment in web/c.ts" in _run(root, ["scan", k])[1], "a lost comment"
    os.remove(os.path.join(root, "web/c.ts"))
    assert "ttl edge INVALID unresolved:web/c.ts::TTL" in _run(root, ["scan", k])[1], "a lost node"
    _git(root, "checkout", "-q", "--", "web/c.ts")
    _write(root, "knowledge/n.md", "A is here.[^kh-ttl]\n\n[^kh-ttl]: `a.py`\n")
    assert "label_clash ttl knowledge/k.md knowledge/n.md" in _run(root, ["scan"])[1], "a label defined twice"
    os.remove(os.path.join(root, "knowledge/n.md"))
    os.remove(os.path.join(root, k))
    _write(root, "guide.md", "An example is `x[^kh-ttl]`.\n\n```\ny[^kh-ttl]\n```\n")
    code, out, _ = _run(root, ["scan"])
    assert code == 1 and [line for line in out.split("\n") if line.startswith("stray")] == [
        "stray a.py:1 ttl", "stray web/c.ts:1 ttl"], f"comments whose claim is gone, not Markdown examples:\n{out}"


def _self_check() -> None:
    _check_units()
    small, large = [(f"s{i}", "", ["a", "b"]) for i in range(3)], [(f"l{i}", "", list("cdefghij")) for i in range(3)]
    assert [(c["a"], c["b"], c["score"]) for c in couplings(small + large, set("abcdefghij"))][:2] == [
        ("a", "b", 3.0), ("c", "d", 1.0)], "two files changed alone outrank a pair from 8-file commits"
    with tempfile.TemporaryDirectory() as tmp:
        _check_scenario(os.path.realpath(tmp))
    with tempfile.TemporaryDirectory() as tmp:
        _check_signals(os.path.realpath(tmp))
    with tempfile.TemporaryDirectory() as tmp:
        _check_same_edits(os.path.realpath(tmp))
    with tempfile.TemporaryDirectory() as tmp:
        _check_worktree(os.path.realpath(tmp))
    print("self-check passed")


def bare(label: str) -> str:
    return label[3:] if label.startswith("kh-") else label


def main(argv: list[str]) -> int:
    if not argv:
        _self_check()
        return 0
    parser = argparse.ArgumentParser(prog="knowledge-health.py", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("scan")
    p.add_argument("--rev", default=WORKTREE)
    p.add_argument("--since")
    p.add_argument("--json", action="store_true")
    p.add_argument("paths", nargs="*", metavar="PATH")
    p = sub.add_parser("stamp")
    p.add_argument("--rev", default=WORKTREE)
    p.add_argument("file", metavar="FILE")
    p.add_argument("labels", nargs="+", metavar="LABEL")
    p = sub.add_parser("diff")
    p.add_argument("--rev", default=WORKTREE)
    p.add_argument("file", metavar="FILE")
    p.add_argument("label", metavar="LABEL")
    p = sub.add_parser("coupling")
    end = p.add_mutually_exclusive_group()
    end.add_argument("--rev", default="HEAD")
    end.add_argument("--since")
    p.add_argument("--json", action="store_true")
    p.add_argument("paths", nargs="*", metavar="PATH")
    p = sub.add_parser("signals")
    p.add_argument("--rev", default="HEAD")
    p.add_argument("--json", action="store_true")
    p.add_argument("paths", nargs="*", metavar="PATH")
    p = sub.add_parser("strip")
    p.add_argument("--rev", default="HEAD")
    p.add_argument("dest", metavar="DEST")
    p.add_argument("paths", nargs="*", metavar="PATH")
    args = parser.parse_args(argv)  # exits 2 on usage errors

    root = git(os.getcwd(), "rev-parse", "--show-toplevel").strip()

    def rel(path: str) -> str:
        return os.path.relpath(os.path.abspath(path), root)

    many = args.cmd in ("scan", "coupling", "signals", "strip")
    missing = [p for p in (args.paths if many else [args.file]) if not (os.path.isfile(p) or many and os.path.isdir(p))]
    if missing:
        print(f"no such file: {', '.join(missing)}", file=sys.stderr)
        return 2
    record = "HEAD" if args.rev == WORKTREE else None
    if record:
        args.rev = snapshot(root)
    if args.cmd == "scan":
        report = scan(root, [rel(p) for p in args.paths] or None, args.rev, args.since, record)
        print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else format_report(report))
        return 1 if any(c["state"] == "INVALID" for c in report["claims"]) or any(
            report["summary"][k] for k in ("dead_refs", "unmarked", "stray")) else 0
    if args.cmd == "coupling":
        report = coupling(root, [rel(p) for p in args.paths] or None, args.rev, args.since)
        print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else format_coupling(report))
        return 0
    if args.cmd == "signals":
        report = signals(root, [rel(p) for p in args.paths] or None, args.rev)
        print(json.dumps(report, ensure_ascii=False, indent=2) if args.json else format_signals(report))
        return 0
    if args.cmd == "strip":
        dest = os.path.abspath(args.dest)
        try:
            left_out = strip(root, dest, [rel(p) for p in args.paths] or None, args.rev)
        except ValueError as e:
            print(e.args[0], file=sys.stderr)
            return 2
        print(f"{dest}: the tree at {args.rev} without {len(left_out)} knowledge files")
        print("\n".join(left_out))
        return 0
    if args.cmd == "stamp":
        errors = stamp(root, rel(args.file), [bare(label) for label in args.labels], args.rev, record)
        for message in errors:
            print(message, file=sys.stderr)
        return 1 if errors else 0
    try:
        print(diff(root, rel(args.file), bare(args.label), args.rev))
    except KeyError as e:
        print(e.args[0], file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
