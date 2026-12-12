#!/usr/bin/env python3
"""Run Claude Code in a throwaway Docker container that sees only what a config file names.

The container gets a copy of a git repository (HEAD's tree minus excluded paths, committed as the only commit of a
new repository), the named skills under its own empty config directory, and outbound traffic to the allowed hosts
only. Nothing from the host's ~/.claude is mounted. After the session, the output directory keeps the copy as the
session left it and the session transcripts; the rest of the config directory is discarded.

Usage:
    python3 sandbox.py run CONFIG               run `claude -p PROMPT` to the end and print its final text
    python3 sandbox.py start CONFIG             start interactive claude in tmux, detached; print the container name
    python3 sandbox.py send NAME TEXT           type TEXT into the session and press Enter
    python3 sandbox.py keys NAME KEY [KEY ...]  press tmux keys (Enter, Down, Escape, C-c, ...)
    python3 sandbox.py screen NAME              print the visible screen
    python3 sandbox.py stop NAME                keep the transcripts and the copy, and remove the container
    python3 sandbox.py                          run the self-check (needs no Docker)

CONFIG is a JSON object:
    repo        required. A git repository; the tree at its HEAD is copied.
    out         required. Output directory; it must be absent or empty.
    prompt      required for run.
    exclude     paths left out of the copy; a trailing / means a directory. Default: none.
    skills      skill directories, installed as <config dir>/skills/<directory name>. Default: none.
    allow       hosts the container may reach. Default: ["api.anthropic.com"].
    timeout     seconds before run stops claude. Default: 1800.
    args        extra arguments for claude, such as ["--model", "opus"]. Default: none.
    token_file  an env file holding CLAUDE_CODE_OAUTH_TOKEN=<token from `claude setup-token`>. Without it, the
                variable is passed on from this process's environment.
Relative paths are relative to the config file. The token is never written into the image, the copy or out.

out after a session:
    work/          the copy, with whatever the session wrote
    transcripts/   the config directory's projects/ (session logs)
    events.jsonl   run only: claude's stream-json output
    result.md      run only: the final text

Exit codes: 0 done, 1 claude failed or timed out, 2 usage or config error, 3 Docker is not available.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

DOCKERFILE = """\
FROM node:20-slim
RUN apt-get update && apt-get install -y --no-install-recommends git tmux iptables ca-certificates procps curl \\
    && rm -rf /var/lib/apt/lists/*
RUN npm install -g @anthropic-ai/claude-code
ENV DISABLE_TELEMETRY=1 DISABLE_ERROR_REPORTING=1 CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 \\
    CLAUDE_CONFIG_DIR=/cfg HOME=/home/node
"""

# Runs as root: allow loopback, DNS, replies and the allowed hosts, drop the rest, then hand over to the node user.
# ponytail: hosts are resolved once at start; a host whose addresses rotate mid-session gets cut off.
PRELUDE = """\
set -e
iptables -A OUTPUT -o lo -j ACCEPT
iptables -A OUTPUT -m state --state ESTABLISHED,RELATED -j ACCEPT
iptables -A OUTPUT -p udp --dport 53 -j ACCEPT
iptables -A OUTPUT -p tcp --dport 53 -j ACCEPT
for host in $SANDBOX_ALLOW; do
  for ip in $(getent ahostsv4 "$host" | awk '{print $1}' | sort -u); do iptables -A OUTPUT -d "$ip" -j ACCEPT; done
done
iptables -P OUTPUT DROP
ip6tables -P OUTPUT DROP 2>/dev/null || true
as_node() { setpriv --reuid=node --regid=node --init-groups "$@"; }
set +e
"""

RUN_SCRIPT = PRELUDE + """\
cd /work && as_node timeout "$SANDBOX_TIMEOUT" claude -p "$SANDBOX_PROMPT" --output-format stream-json --verbose "$@"
code=$?
chmod -R a+rwX /work /cfg
exit $code
"""

START_SCRIPT = PRELUDE + """\
cd /work && as_node tmux new-session -d -s claude -x 200 -y 50 \\
  "claude $*; echo; echo \\"[claude exited: \\$?]\\"; sleep infinity"
exec sleep infinity
"""

HOST = re.compile(r"^[A-Za-z0-9.-]+$")
LABEL = "skill-sandbox"


class ConfigError(Exception):
    pass


def load_config(path: str, need_prompt: bool) -> dict:
    """Read and check CONFIG; return it with defaults filled and paths made absolute against its directory."""
    try:
        with open(path, encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError) as e:
        raise ConfigError(f"{path}: {e}")
    if not isinstance(cfg, dict):
        raise ConfigError(f"{path}: not a JSON object")
    base = os.path.dirname(os.path.abspath(path))

    def resolve(p: str) -> str:
        return os.path.abspath(os.path.join(base, os.path.expanduser(p)))

    known = {"repo", "out", "prompt", "exclude", "skills", "allow", "timeout", "args", "token_file"}
    unknown = sorted(set(cfg) - known)
    if unknown:
        raise ConfigError(f"{path}: unknown keys {unknown}")
    for key in ("repo", "out") + (("prompt",) if need_prompt else ()):
        if not isinstance(cfg.get(key), str) or not cfg[key]:
            raise ConfigError(f"{path}: {key} is required")
    out = {
        "repo": resolve(cfg["repo"]), "out": resolve(cfg["out"]), "prompt": cfg.get("prompt", ""),
        "exclude": cfg.get("exclude", []), "skills": [resolve(s) for s in cfg.get("skills", [])],
        "allow": cfg.get("allow", ["api.anthropic.com"]), "timeout": cfg.get("timeout", 1800),
        "args": cfg.get("args", []), "token_file": resolve(cfg["token_file"]) if cfg.get("token_file") else None,
    }
    if not os.path.isdir(os.path.join(out["repo"], ".git")) and not os.path.isfile(os.path.join(out["repo"], ".git")):
        raise ConfigError(f"{out['repo']}: not a git repository")
    if os.path.exists(out["out"]) and os.listdir(out["out"]):
        raise ConfigError(f"{out['out']}: not empty")
    for s in out["skills"]:
        if not os.path.isfile(os.path.join(s, "SKILL.md")):
            raise ConfigError(f"{s}: no SKILL.md")
    bad = [h for h in out["allow"] if not isinstance(h, str) or not HOST.match(h)]
    if bad:
        raise ConfigError(f"{path}: allow holds something other than host names: {bad}")
    if not all(isinstance(a, str) for a in out["args"]) or not all(isinstance(e, str) for e in out["exclude"]):
        raise ConfigError(f"{path}: args and exclude must be lists of strings")
    if not isinstance(out["timeout"], int) or out["timeout"] <= 0:
        raise ConfigError(f"{path}: timeout must be a positive integer")
    if out["token_file"] and not os.path.isfile(out["token_file"]):
        raise ConfigError(f"{out['token_file']}: no such token file")
    if not out["token_file"] and not os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"):
        raise ConfigError("no token: set token_file, or CLAUDE_CODE_OAUTH_TOKEN, to a token from `claude setup-token`")
    return out


def excluded(path: str, exclude: list[str]) -> bool:
    """Whether path is one of exclude, or lies under one that ends with /."""
    return any(path == e or (e.endswith("/") and path.startswith(e)) for e in exclude)


def make_copy(repo: str, dest: str, exclude: list[str]) -> list[str]:
    """Write HEAD's regular files of repo, minus exclude, into dest and commit them as a new repository's only commit.
    Symbolic links and emptied directories are left out, since both can point back at what was excluded.
    Returns the excluded paths that existed."""
    tar = subprocess.run(["git", "archive", "--format=tar", "HEAD"], cwd=repo, capture_output=True, check=True).stdout
    left_out, members = [], []
    with tarfile.open(fileobj=io.BytesIO(tar)) as t:
        for m in t.getmembers():
            name = m.name
            if not m.isfile() or name.startswith("/") or ".." in name.split("/"):
                continue
            if excluded(name, exclude):
                left_out.append(name)
            else:
                members.append(m)
        os.makedirs(dest, exist_ok=True)
        t.extractall(dest, members, **({"filter": "data"} if hasattr(tarfile, "data_filter") else {}))
    git = ["git", "-c", "user.name=sandbox", "-c", "user.email=sandbox@example.invalid", "-c", "commit.gpgsign=false",
           "-c", "core.hooksPath=/dev/null"]
    for args in (["init", "-q"], ["add", "."], ["commit", "-q", "--allow-empty", "-m", "snapshot"]):
        subprocess.run(git + args, cwd=dest, check=True, capture_output=True)
    return sorted(left_out)


def seed_config(cfg_dir: str, skills: list[str]) -> None:
    """An empty config directory that skips the first-run screens (theme, security notes, folder trust for /work)
    and holds the named skills."""
    os.makedirs(os.path.join(cfg_dir, "skills"), exist_ok=True)
    state = {"hasCompletedOnboarding": True, "theme": "dark",
             "projects": {"/work": {"hasTrustDialogAccepted": True, "hasCompletedProjectOnboarding": True}}}
    with open(os.path.join(cfg_dir, ".claude.json"), "w", encoding="utf-8") as f:
        json.dump(state, f)
    for s in skills:
        shutil.copytree(s, os.path.join(cfg_dir, "skills", os.path.basename(s.rstrip("/"))))


def image_tag() -> str:
    return "skill-sandbox:" + hashlib.sha256(DOCKERFILE.encode()).hexdigest()[:12]


def docker_args(cfg: dict, work: str, cfg_dir: str) -> list[str]:
    """`docker run` options shared by run and start. The token goes by --env-file or by name only (-e VAR), so its
    value never appears in the argument list."""
    token = ["--env-file", cfg["token_file"]] if cfg["token_file"] else ["-e", "CLAUDE_CODE_OAUTH_TOKEN"]
    return ["--cap-add", "NET_ADMIN", "--cap-add", "NET_RAW", *token,
            "-e", "SANDBOX_ALLOW=" + " ".join(cfg["allow"]), "-e", f"SANDBOX_TIMEOUT={cfg['timeout']}",
            "-v", f"{work}:/work", "-v", f"{cfg_dir}:/cfg",
            "--label", f"{LABEL}.out={cfg['out']}", "--label", f"{LABEL}.cfg={cfg_dir}"]


def docker(*args: str, **kw) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], **kw)


def ensure_image() -> None:
    tag = image_tag()
    if docker("image", "inspect", tag, capture_output=True).returncode:
        print(f"building {tag} ...", file=sys.stderr)
        docker("build", "-q", "-t", tag, "-", input=DOCKERFILE.encode(), check=True, stdout=subprocess.DEVNULL)


def prepare(cfg: dict) -> tuple[str, str]:
    """out/work with the copy, and a fresh seeded config directory; returns both paths."""
    work = os.path.join(cfg["out"], "work")
    left_out = make_copy(cfg["repo"], work, cfg["exclude"])
    print(f"copy: {work} ({len(left_out)} paths left out)", file=sys.stderr)
    cfg_dir = tempfile.mkdtemp(prefix="skill-sandbox-cfg-")
    seed_config(cfg_dir, cfg["skills"])
    return work, cfg_dir


def collect(cfg_dir: str, out: str) -> None:
    """Move the config directory's projects/ to out/transcripts and delete the rest of it."""
    src = os.path.join(cfg_dir, "projects")
    if os.path.isdir(src):
        shutil.copytree(src, os.path.join(out, "transcripts"))
    shutil.rmtree(cfg_dir, ignore_errors=True)


def run(cfg: dict) -> int:
    ensure_image()
    work, cfg_dir = prepare(cfg)
    events = os.path.join(cfg["out"], "events.jsonl")
    try:
        with open(events, "wb") as f:
            p = docker("run", "--rm", *docker_args(cfg, work, cfg_dir), "-e", "SANDBOX_PROMPT",
                       image_tag(), "bash", "-c", RUN_SCRIPT, "sandbox", *cfg["args"],
                       stdout=f, env={**os.environ, "SANDBOX_PROMPT": cfg["prompt"]})
    finally:
        collect(cfg_dir, cfg["out"])
    result = None
    with open(events, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if isinstance(e, dict) and e.get("type") == "result":
                result = e.get("result")
    if result is not None:
        with open(os.path.join(cfg["out"], "result.md"), "w", encoding="utf-8") as f:
            f.write(result)
        print(result)
    print(f"out: {cfg['out']} (exit {p.returncode})", file=sys.stderr)
    return 0 if p.returncode == 0 and result is not None else 1


def start(cfg: dict) -> int:
    ensure_image()
    work, cfg_dir = prepare(cfg)
    name = f"{LABEL}-{os.getpid()}-{hashlib.sha256(cfg['out'].encode()).hexdigest()[:6]}"
    p = docker("run", "-d", "--name", name, *docker_args(cfg, work, cfg_dir), image_tag(),
               "bash", "-c", START_SCRIPT, "sandbox", *cfg["args"], capture_output=True, text=True)
    if p.returncode:
        collect(cfg_dir, cfg["out"])
        print(p.stderr.strip(), file=sys.stderr)
        return 1
    print(name)
    return 0


def tmux(name: str, *args: str) -> subprocess.CompletedProcess:
    return docker("exec", "-u", "node", name, "tmux", *args, capture_output=True, text=True)


def stop(name: str) -> int:
    p = docker("inspect", "-f", "{{json .Config.Labels}}", name, capture_output=True, text=True)
    if p.returncode:
        print(p.stderr.strip(), file=sys.stderr)
        return 2
    labels = json.loads(p.stdout)
    docker("exec", name, "chmod", "-R", "a+rwX", "/work", "/cfg", capture_output=True)
    docker("rm", "-f", name, capture_output=True)
    collect(labels[f"{LABEL}.cfg"], labels[f"{LABEL}.out"])
    print(f"out: {labels[f'{LABEL}.out']}", file=sys.stderr)
    return 0


# --- self-check ----------------------------------------------------------------------


def _self_check() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        repo = os.path.join(tmp, "repo")
        for rel, text in {"src/a.py": "A = 1\n", "docs/guide.md": "# Guide\n", "docs/sub/x.md": "x\n",
                          "AGENTS.md": "# Agents\n", "README.md": "# R\n"}.items():
            os.makedirs(os.path.dirname(os.path.join(repo, rel)), exist_ok=True)
            with open(os.path.join(repo, rel), "w", encoding="utf-8") as f:
                f.write(text)
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
        for args in (["init", "-q"], ["add", "."], ["commit", "-q", "-m", "c1"]):
            subprocess.run(git + args, cwd=repo, check=True, capture_output=True)
        os.symlink("docs/guide.md", os.path.join(repo, "link.md"))
        subprocess.run(git + ["add", "link.md"], cwd=repo, check=True)
        subprocess.run(git + ["commit", "-q", "-m", "c2"], cwd=repo, check=True)

        assert excluded("docs/sub/x.md", ["docs/"]) and excluded("AGENTS.md", ["AGENTS.md"]), "excluded"
        assert not excluded("docsx/a.md", ["docs/"]) and not excluded("AGENTS.md.bak", ["AGENTS.md"]), "excluded is exact"

        dest = os.path.join(tmp, "copy")
        left = make_copy(repo, dest, ["docs/", "AGENTS.md"])
        assert left == ["AGENTS.md", "docs/guide.md", "docs/sub/x.md"], f"make_copy left out: {left}"
        files = sorted(os.path.relpath(os.path.join(b, n), dest) for b, d, ns in os.walk(dest)
                       if ".git" not in b.split(os.sep) for n in ns)
        assert files == ["README.md", os.path.join("src", "a.py")], f"the copy holds the rest, no link: {files}"
        assert not os.path.exists(os.path.join(dest, "docs")), "no emptied directory is left"
        count = subprocess.run(["git", "rev-list", "--count", "HEAD"], cwd=dest, capture_output=True, text=True)
        assert count.stdout.strip() == "1", "the copy has one commit"

        skill = os.path.join(tmp, "skills", "demo")
        os.makedirs(skill)
        with open(os.path.join(skill, "SKILL.md"), "w", encoding="utf-8") as f:
            f.write("---\nname: demo\ndescription: d\n---\n")
        cfg_dir = os.path.join(tmp, "cfg")
        seed_config(cfg_dir, [skill])
        with open(os.path.join(cfg_dir, ".claude.json"), encoding="utf-8") as f:
            state = json.load(f)
        assert state["hasCompletedOnboarding"] and state["projects"]["/work"]["hasTrustDialogAccepted"], state
        assert os.path.isfile(os.path.join(cfg_dir, "skills", "demo", "SKILL.md")), "skills are installed"

        token = os.path.join(tmp, "token.env")
        with open(token, "w", encoding="utf-8") as f:
            f.write("CLAUDE_CODE_OAUTH_TOKEN=sk-ant-oat01-secret\n")
        conf = os.path.join(tmp, "sandbox.json")

        def write(obj: dict) -> None:
            with open(conf, "w", encoding="utf-8") as f:
                json.dump(obj, f)

        write({"repo": "repo", "out": "out", "prompt": "hi", "skills": ["skills/demo"], "token_file": "token.env"})
        cfg = load_config(conf, need_prompt=True)
        assert cfg["repo"] == repo and cfg["allow"] == ["api.anthropic.com"] and cfg["timeout"] == 1800, cfg
        argv = docker_args(cfg, "/w", "/c")
        assert "--env-file" in argv and not any("secret" in a for a in argv), f"the token stays out of argv: {argv}"
        saved = os.environ.pop("CLAUDE_CODE_OAUTH_TOKEN", None)
        try:
            os.environ["CLAUDE_CODE_OAUTH_TOKEN"] = "sk-ant-oat01-secret"
            write({"repo": "repo", "out": "out", "prompt": "hi"})
            argv = docker_args(load_config(conf, need_prompt=True), "/w", "/c")
            assert argv[argv.index("-e") + 1] == "CLAUDE_CODE_OAUTH_TOKEN" and not any("secret" in a for a in argv), \
                f"without token_file the variable is passed by name: {argv}"
            del os.environ["CLAUDE_CODE_OAUTH_TOKEN"]
            for obj, needle in [
                ({"repo": "repo", "out": "out"}, "prompt is required"),
                ({"repo": "repo", "out": "out", "prompt": "p"}, "no token"),
                ({"repo": "repo", "out": "out", "prompt": "p", "token_file": "token.env", "allow": ["a b"]}, "host"),
                ({"repo": "repo", "out": "out", "prompt": "p", "token_file": "token.env", "colour": 1}, "unknown"),
                ({"repo": "skills", "out": "out", "prompt": "p", "token_file": "token.env"}, "not a git repository"),
                ({"repo": "repo", "out": "repo", "prompt": "p", "token_file": "token.env"}, "not empty"),
            ]:
                write(obj)
                try:
                    load_config(conf, need_prompt=True)
                    raise AssertionError(f"load_config accepted {obj}")
                except ConfigError as e:
                    assert needle in str(e), f"{obj}: {e}"
        finally:
            os.environ.pop("CLAUDE_CODE_OAUTH_TOKEN", None)
            if saved is not None:
                os.environ["CLAUDE_CODE_OAUTH_TOKEN"] = saved
    assert "$SANDBOX_PROMPT" in RUN_SCRIPT and "iptables -P OUTPUT DROP" in PRELUDE, "scripts"
    print("self-check passed")


def main(argv: list[str]) -> int:
    if not argv:
        _self_check()
        return 0
    cmd, rest = argv[0], argv[1:]
    usage = {"run": 1, "start": 1, "screen": 1, "stop": 1}
    if cmd in usage and len(rest) != 1 or cmd == "send" and len(rest) != 2 or cmd == "keys" and len(rest) < 2 \
            or cmd not in ("run", "start", "send", "keys", "screen", "stop"):
        print(__doc__, file=sys.stderr)
        return 2
    if shutil.which("docker") is None or docker("info", capture_output=True).returncode:
        print("Docker is not available (the docker command is missing or cannot reach its daemon)", file=sys.stderr)
        return 3
    if cmd in ("run", "start"):
        try:
            cfg = load_config(rest[0], need_prompt=cmd == "run")
        except ConfigError as e:
            print(e, file=sys.stderr)
            return 2
        return run(cfg) if cmd == "run" else start(cfg)
    if cmd == "stop":
        return stop(rest[0])
    if cmd == "screen":
        p = tmux(rest[0], "capture-pane", "-p", "-t", "claude")
    elif cmd == "send":
        p = tmux(rest[0], "send-keys", "-t", "claude", "-l", rest[1])
        if p.returncode == 0:
            p = tmux(rest[0], "send-keys", "-t", "claude", "Enter")
    else:
        p = tmux(rest[0], "send-keys", "-t", "claude", *rest[1:])
    sys.stdout.write(p.stdout)
    if p.returncode:
        print(p.stderr.strip(), file=sys.stderr)
    return 0 if p.returncode == 0 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
