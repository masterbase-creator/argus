"""Connectors: GitHub, Stripe, Slack and Calendar for the Argus team, set up from the web UI (Team > Company >
Connections) and stored encrypted like everything else.

Safety model (SECURITY.md, rows 17-19):
  * Tokens never reach a model. Tools call fixed API hosts (api.github.com, api.stripe.com, slack.com) with the
    stored token; the calendar's private iCal link goes through the egress guard. All stored credentials are
    registered with the redactor, so they are scrubbed from tool output and blocked in tool arguments.
  * Reads are fenced as untrusted (issues, Slack messages, Stripe customer fields and calendar invites are all
    written by outsiders). Anything that writes (issue, comment, Slack message, meeting invite, pull request)
    becomes an outbox item and happens only when you approve it.
  * Allow-lists: agents can only touch the repos and Slack channels you listed, even if the token can see more.
  * Coding: an agent works in a throwaway clone. Its git metadata lives outside the folder the sandbox can see,
    so code run by `repo_run` can't plant git hooks or config that would run on your Mac. Your credential helpers
    and git config are never used. A PR is pushed to a new `argus/...` branch only after you approve it. Argus
    never pushes to an existing branch, never force-pushes and never merges.

Uses httpx (already an Argus dependency), git, and the open-source icalendar + recurring-ical-events libraries.
"""

from __future__ import annotations

import base64
import os
import re
import shutil
import subprocess
import time
import uuid
from datetime import datetime, timedelta, timezone
from email.utils import parseaddr
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from . import business, sandbox, security
from .skills import _cfg, skill, store

SPEC = {
    "github": {"title": "GitHub", "fields": ["token", "repos", "git_name", "git_email"], "secret": ["token"]},
    "stripe": {"title": "Stripe", "fields": ["key"], "secret": ["key"]},
    "slack": {"title": "Slack", "fields": ["token", "channels", "notify_channel"], "secret": ["token"]},
    "calendar": {"title": "Calendar", "fields": ["ics_url", "timezone"], "secret": ["ics_url"]},
    "reddit": {"title": "Reddit", "fields": ["client_id", "client_secret", "daily_replies"], "secret": ["client_secret", "refresh_token"],
               "private": ["refresh_token", "username"], "oauth": True},
    "x": {"title": "X", "fields": ["api_key", "api_secret", "access_token", "access_secret", "daily_posts"],
          "secret": ["api_secret", "access_token", "access_secret"]},
    "meta": {"title": "Facebook & Instagram", "fields": ["page_token", "page_id", "daily_posts"], "secret": ["page_token"],
             "private": ["page_name", "ig_id", "ig_username"]},
}
READY_KEY = {"github": "token", "stripe": "key", "slack": "token", "calendar": "ics_url", "reddit": "refresh_token",
             "x": "access_secret", "meta": "page_token"}
KINDS = {"github", "pr", "slack", "event", "reddit", "x", "meta", "payment"}  # outbox kinds carried out here
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
GH = "https://api.github.com"
CLONE_URL = "https://github.com/{repo}.git"  # tests point this at a local repo
_FILE_PROTOCOL = "never"                      # tests only; local file:// remotes are otherwise refused
MAX_FILE = 1_000_000
MAX_DIFF = 400_000
HTTP_TIMEOUT = 30


class ConnectorError(business.BusinessError):
    pass


# --------------------------------------------------------------------------- settings

def _all() -> dict:
    data = store().get("connectors", {}) or {}
    for name, conf in data.items():
        for k in SPEC.get(name, {}).get("secret", []):
            security.register_secret(conf.get(k))
    return data


def conf(name: str) -> dict:
    return _all().get(name, {}) or {}


def ready(name: str) -> bool:
    c = conf(name)
    return bool(c.get(READY_KEY[name]))


def _lines(value: str) -> list[str]:
    return [x.strip().lstrip("#") for x in re.split(r"[\s,]+", value or "") if x.strip()]


def public() -> dict:
    """What the browser may see: everything except the secrets themselves."""
    out = {}
    for name, spec in SPEC.items():
        c = conf(name)
        out[name] = {"title": spec["title"], "connected": ready(name), "checked": c.get("checked"),
                     **{k: c.get(k, "") for k in spec["fields"] if k not in spec["secret"]},
                     **{k: c.get(k, "") for k in spec.get("private", []) if k not in spec["secret"]},
                     **{f"{k}_set": bool(c.get(k)) for k in spec["secret"]}}
    return out


def save_private(name: str, data: dict) -> None:
    """Values Argus itself finds out (a sign-in token, the account name), never typed by an agent."""
    for k in SPEC[name]["secret"]:
        security.register_secret(data.get(k))

    def upd(allc):
        allc.setdefault(name, {}).update({k: v for k, v in data.items() if v is not None})

    store().update("connectors", upd, {})


def save(name: str, data: dict) -> dict:
    if name not in SPEC:
        raise ConnectorError("unknown connector")
    spec = SPEC[name]

    def upd(allc):
        c = allc.setdefault(name, {})
        for k in spec["fields"]:
            if k not in data:
                continue
            v = str(data[k] or "").strip()
            if k in spec["secret"]:
                if v:  # blank = keep the saved one
                    c[k] = _validate_secret(name, k, v)
                continue
            if len(v) > 4000 or "\r" in v:
                raise ConnectorError(f"invalid {k}")
            if k == "repos":
                bad = [r for r in _lines(v) if not REPO_RE.match(r)]
                if bad:
                    raise ConnectorError(f"repos must look like owner/name (not {bad[0]!r})")
                v = "\n".join(dict.fromkeys(_lines(v)))
            elif k in ("channels", "notify_channel"):
                v = "\n".join(dict.fromkeys(_lines(v))) if k == "channels" else (_lines(v) or [""])[0]
            elif k == "timezone" and v:
                try:
                    ZoneInfo(v)
                except Exception:
                    raise ConnectorError(f"unknown timezone {v!r} (use a name like Asia/Dhaka or Europe/London)")
            elif k == "git_email" and v and not business.EMAIL_RE.match(v):
                raise ConnectorError("git email is not a valid email address")
            elif k in ("daily_replies", "daily_posts") and v and not (v.isdigit() and int(v) <= 200):
                raise ConnectorError(f"{k.replace('_', ' ')} must be a number up to 200")
            elif k in ("client_id", "api_key", "page_id") and v and not re.fullmatch(r"[A-Za-z0-9_\-]{3,100}", v):
                raise ConnectorError(f"{k.replace('_', ' ')} doesn't look right")
            elif "\n" in v:
                raise ConnectorError(f"invalid {k}")
            c[k] = v
        c.pop("checked", None)
        if name == "reddit" and ("client_id" in data and data.get("client_id") != c.get("_client")):
            c.pop("refresh_token", None)  # a different app: sign in again
            c["_client"] = data.get("client_id")
        return allc

    store().update("connectors", upd, {})
    return public()[name]


def _validate_secret(name: str, key: str, v: str) -> str:
    if "\n" in v or " " in v or len(v) > 2000:
        raise ConnectorError("paste the token on its own, with no spaces")
    if name == "stripe" and not v.startswith(("rk_", "sk_")):
        raise ConnectorError("a Stripe key starts with rk_ (restricted, recommended) or sk_")
    if name == "slack" and not v.startswith("xoxb-"):
        raise ConnectorError("use the Slack bot token (it starts with xoxb-)")
    if name == "meta" and len(v) < 50:
        raise ConnectorError("that doesn't look like a Facebook access token")
    if name == "calendar":
        v = re.sub(r"^webcal://", "https://", v)
        if not v.startswith("https://"):
            raise ConnectorError("use the calendar's private iCal (.ics) link, starting with https://")
    return v


def remove(name: str) -> None:
    def upd(allc):
        allc.pop(name, None)

    store().update("connectors", upd, {})
    if name == "github":
        shutil.rmtree(_code_root(), ignore_errors=True)


def test(name: str) -> dict:
    try:
        from . import social

        detail = {"github": _test_github, "stripe": _test_stripe, "slack": _test_slack, "calendar": _test_calendar,
                  **social.TESTS}[name]()
        ok = True
    except Exception as e:
        ok, detail = False, security.redact(f"{e}")[:300]

    def upd(allc):
        if name in allc:
            allc[name]["checked"] = {"ok": ok, "detail": detail, "at": datetime.now().isoformat(timespec="seconds")}

    store().update("connectors", upd, {})
    return {"ok": ok, "detail": detail}


def _need(name: str) -> dict:
    if not ready(name):
        raise ConnectorError(f"{SPEC[name]['title']} isn't connected yet. Ask the owner to connect it "
                             "(Team > Company > Connections).")
    return conf(name)


def _http(method: str, url: str, headers: dict, **kw) -> httpx.Response:
    r = httpx.request(method, url, headers={"User-Agent": "Argus", **headers}, timeout=HTTP_TIMEOUT,
                      follow_redirects=False, **kw)
    return r


def _err(r: httpx.Response) -> str:
    try:
        j = r.json()
        e = j.get("error")
        msg = j.get("message") or (e.get("message") if isinstance(e, dict) else e)
    except Exception:
        msg = r.text[:200]
    return security.redact(f"HTTP {r.status_code}: {msg}")[:300]


# --------------------------------------------------------------------------- GitHub (API)

def repos() -> list[str]:
    return _lines(conf("github").get("repos", ""))


def _repo(repo: str) -> str:
    repo = (repo or "").strip().removeprefix("https://github.com/").removesuffix(".git").strip("/")
    allowed = repos()
    if not REPO_RE.match(repo):
        raise ConnectorError("repo must look like owner/name")
    match = next((r for r in allowed if r.lower() == repo.lower()), None)
    if not match:
        raise ConnectorError(f"{repo} is not one of the owner's connected repos: {', '.join(allowed) or 'none listed'}")
    return match


def gh(method: str, path: str, **kw):
    token = _need("github")["token"]
    r = _http(method, GH + path, {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                                  "X-GitHub-Api-Version": "2022-11-28"}, **kw)
    if r.status_code >= 400:
        raise ConnectorError(f"GitHub {_err(r)}")
    return r.json() if r.content else {}


def _test_github() -> str:
    me = gh("GET", "/user")
    bits = []
    for r in repos():
        try:
            info = gh("GET", f"/repos/{r}")
            perm = info.get("permissions") or {}
            bits.append(f"{r} ({'can push' if perm.get('push') else 'read only'})")
        except ConnectorError as e:
            bits.append(f"{r} (not reachable: {e})")
    return f"Signed in as {me.get('login')}." + (f" Repos: {'; '.join(bits)}." if bits else " Add the repos agents may use.")


@skill
def gh_issues(repo: str, kind: str = "issues", state: str = "open", label: str = "", limit: int = 20) -> str:
    """List issues or pull requests in one of the owner's GitHub repos.

    Args:
        repo: owner/name, one of the connected repos
        kind: "issues" or "prs"
        state: open | closed | all
        label: only issues with this label (issues only)
        limit: maximum results (max 50)
    """
    try:
        repo = _repo(repo)
        state = state if state in ("open", "closed", "all") else "open"
        n = max(1, min(int(limit), 50))
        if kind == "prs":
            items = gh("GET", f"/repos/{repo}/pulls", params={"state": state, "per_page": n})
        else:
            params = {"state": state, "per_page": n, **({"labels": label} if label else {})}
            items = [i for i in gh("GET", f"/repos/{repo}/issues", params=params) if "pull_request" not in i]
    except ConnectorError as e:
        return str(e)
    if not items:
        return f"No {state} {'pull requests' if kind == 'prs' else 'issues'} in {repo}."
    return "\n".join(f"#{i['number']} {i['title']} · by {i['user']['login']} · updated {i['updated_at'][:10]}" +
                     (f" · labels: {', '.join(l['name'] for l in i.get('labels', []))}" if i.get("labels") else "") +
                     (f" · {i['head']['ref']} → {i['base']['ref']}" if kind == "prs" else "") for i in items)


@skill
def gh_read(repo: str, number: int) -> str:
    """Read one GitHub issue or pull request with its latest comments (and changed files for a PR).

    Args:
        repo: owner/name
        number: the issue or PR number
    """
    try:
        repo = _repo(repo)
        i = gh("GET", f"/repos/{repo}/issues/{int(number)}")
        out = [f"#{i['number']} {i['title']} ({i['state']}) by {i['user']['login']}, {i['created_at'][:10]}",
               f"Labels: {', '.join(l['name'] for l in i.get('labels', [])) or 'none'}", "", (i.get("body") or "")[:12000]]
        if "pull_request" in i:
            files = gh("GET", f"/repos/{repo}/pulls/{int(number)}/files", params={"per_page": 100})
            out += ["", "Changed files:"] + [f"- {f['filename']} (+{f['additions']} -{f['deletions']})" for f in files]
        comments = gh("GET", f"/repos/{repo}/issues/{int(number)}/comments", params={"per_page": 100})
        for c in comments[-10:]:
            out += ["", f"--- {c['user']['login']}, {c['created_at'][:10]}:", (c.get("body") or "")[:3000]]
    except (ConnectorError, ValueError) as e:
        return str(e)
    return "\n".join(out)


@skill
def gh_draft_issue(repo: str, title: str, body: str, labels: str = "") -> str:
    """Draft a new GitHub issue (bug report, task, feature request) for the owner to approve.

    Args:
        repo: owner/name
        title: short, specific title
        body: markdown body (steps to reproduce, expected vs actual, context)
        labels: comma-separated labels, optional
    """
    try:
        repo = _repo(repo)
        item = business.outbox_add("github", f"New issue in {repo}: {business._one_line(title, 150)}",
                                   {"action": "issue", "repo": repo, "title": business._one_line(title, 250),
                                    "body": business._clean(body, 30000),
                                    "labels": [l.strip()[:50] for l in labels.split(",") if l.strip()][:10]})
    except business.BusinessError as e:
        return f"Not drafted: {e}"
    return business.queued(item, f"Drafted as outbox item #{item['id']}. It is created only when the owner approves it.")


@skill
def gh_draft_comment(repo: str, number: int, body: str) -> str:
    """Draft a comment on a GitHub issue or pull request for the owner to approve.

    Args:
        repo: owner/name
        number: issue or PR number
        body: the comment (markdown)
    """
    try:
        repo = _repo(repo)
        item = business.outbox_add("github", f"Comment on {repo}#{int(number)}",
                                   {"action": "comment", "repo": repo, "number": int(number),
                                    "body": business._clean(body, 30000)})
    except (business.BusinessError, ValueError) as e:
        return f"Not drafted: {e}"
    return business.queued(item, f"Drafted as outbox item #{item['id']} for the owner's review.")


# --------------------------------------------------------------------------- GitHub (coding in a sandboxed clone)
#
# Layout per run:  <data>/workspace/code/<run>/<owner>__<repo>/src   the working tree (the only thing the sandbox sees)
#                                                                /git   git metadata (never mounted, never writable by code)

def _code_root() -> Path:
    return Path(_cfg()["data_dir"]) / "workspace" / "code"


def _run_dir() -> Path:
    key = re.sub(r"[^A-Za-z0-9_-]", "", str(business.ctx().get("run_id") or "chat"))[:40] or "chat"
    return _code_root() / key


def _checkout() -> tuple[str, Path, Path]:
    d = _run_dir()
    found = sorted(p for p in d.glob("*__*") if (p / "src").is_dir() and (p / "git").is_dir()) if d.is_dir() else []
    if not found:
        raise ConnectorError("no checkout yet: call repo_checkout first")
    meta = (found[-1] / "repo.txt").read_text().split()
    return meta[0], found[-1] / "src", found[-1] / "git"


def git(args: list[str], src: Path | None, gitdir: Path | None, *, auth: bool = False, timeout: int = 180,
        extra: dict | None = None, ok: tuple[int, ...] = (0,)) -> str:
    """Run git with none of your own config or credential helpers, hooks disabled, and (when given) an explicit
    git dir, so nothing in the working tree can change how git behaves."""
    home = _code_root() / ".home"
    home.mkdir(parents=True, exist_ok=True)
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(home), "LANG": "C", "GIT_TERMINAL_PROMPT": "0",
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_ATTR_NOSYSTEM": "1", "GIT_ASKPASS": "",
           "SSH_ASKPASS": "", "GIT_OPTIONAL_LOCKS": "0"}
    cfg = [("core.hooksPath", os.devnull), ("core.fsmonitor", "false"), ("core.symlinks", "false"),
           ("protocol.file.allow", _FILE_PROTOCOL), ("protocol.ext.allow", "never"), ("submodule.recurse", "false"),
           ("credential.helper", ""), ("core.pager", "cat"), ("advice.detachedHead", "false"),
           *((extra or {}).items())]
    if auth:
        raw = base64.b64encode(f"x-access-token:{_need('github')['token']}".encode()).decode()
        cfg.append(("http.https://github.com/.extraheader", f"AUTHORIZATION: basic {raw}"))
    env["GIT_CONFIG_COUNT"] = str(len(cfg))
    for i, (k, v) in enumerate(cfg):
        env[f"GIT_CONFIG_KEY_{i}"], env[f"GIT_CONFIG_VALUE_{i}"] = k, v
    cmd = ["git"] + ([f"--git-dir={gitdir}"] if gitdir else []) + ([f"--work-tree={src}"] if src and gitdir else []) + args
    p = subprocess.run(cmd, cwd=src if src and src.exists() else None, env=env, capture_output=True, text=True,
                       timeout=timeout)
    if p.returncode not in ok:
        raise ConnectorError(security.redact(f"git {args[0]} failed: {(p.stderr or p.stdout).strip()[-600:]}"))
    return p.stdout


def _cleanup_old(days: int = 7) -> None:
    root = _code_root()
    if not root.is_dir():
        return
    cutoff = time.time() - days * 86400
    for d in root.iterdir():
        if d.name != ".home" and d.is_dir() and d.stat().st_mtime < cutoff:
            shutil.rmtree(d, ignore_errors=True)


def _tree(src: Path, gitdir: Path, limit: int = 300) -> str:
    files = git(["ls-files"], src, gitdir).splitlines()
    shown = files[:limit]
    return "\n".join(shown) + (f"\n... and {len(files) - limit} more files" if len(files) > limit else "")


@skill
def repo_checkout(repo: str, base: str = "") -> str:
    """Clone one of the owner's GitHub repos into your private, throwaway workspace so you can change code.
    Then use repo_files / repo_read / repo_search / repo_edit / repo_write / repo_run, and finish with propose_pr.

    Args:
        repo: owner/name, one of the connected repos
        base: branch to start from (default: the repo's default branch)
    """
    try:
        repo = _repo(repo)
        _need("github")
        if base and (base.startswith("-") or not re.fullmatch(r"[A-Za-z0-9._/-]{1,200}", base)):
            raise ConnectorError("invalid branch name")
        info = gh("GET", f"/repos/{repo}")
        base = base or info.get("default_branch") or "main"
        _cleanup_old()
        d = _run_dir() / repo.replace("/", "__")
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True)
        src, gitdir = d / "src", d / "git"
        git(["clone", "--depth", "50", "--no-tags", "--single-branch", "--branch", base, f"--separate-git-dir={gitdir}",
             CLONE_URL.format(repo=repo), str(src)], None, None, auth=True, timeout=300)
        (src / ".git").unlink(missing_ok=True)  # git is always run with an explicit --git-dir instead
        (gitdir / "info").mkdir(exist_ok=True)
        with open(gitdir / "info" / "exclude", "a") as f:
            f.write("\n/.tmp/\n/.argus-mount\n")  # the sandbox's scratch folder and visibility marker
        (src / ".argus-mount").write_text("1")
        git(["checkout", "-q", "-b", f"argus/work-{uuid.uuid4().hex[:6]}"], src, gitdir)
        (d / "repo.txt").write_text(f"{repo} {base}\n")
    except (ConnectorError, subprocess.TimeoutExpired) as e:
        return f"Checkout failed: {e}"
    readme = next((p for p in ("README.md", "README.rst", "README.txt", "README") if (src / p).is_file()), None)
    head = (src / readme).read_text(errors="replace")[:3000] if readme else ""
    return (f"Checked out {repo} at {base} into your workspace.\n\nFiles:\n{_tree(src, gitdir)}" +
            (f"\n\n{readme} (start):\n{head}" if head else ""))


def _path(rel: str, must_exist: bool = True) -> Path:
    _, src, _ = _checkout()
    rel = (rel or "").strip().lstrip("/")
    parts = Path(rel).parts
    if not rel or ".." in parts or any(p.lower() == ".git" for p in parts):
        raise ConnectorError("give a path inside the repo, e.g. src/app.py")
    cur = src
    for part in parts:
        cur = cur / part
        if cur.is_symlink():
            raise ConnectorError(f"{rel} goes through a symlink; edit the real file instead")
    real = cur.resolve()
    if src.resolve() not in real.parents:
        raise ConnectorError("path escapes the repo")
    if must_exist and not real.is_file():
        raise ConnectorError(f"{rel} doesn't exist (use repo_files to see what's there)")
    return real


@skill
def repo_files(pattern: str = "") -> str:
    """List files in your checkout, optionally filtered by a glob such as "src/**/*.py" or "*.ts".

    Args:
        pattern: glob filter (optional)
    """
    try:
        _, src, gitdir = _checkout()
        files = git(["ls-files", "--others", "--cached", "--exclude-standard"] + (["--", pattern] if pattern else []), src, gitdir).splitlines()
    except ConnectorError as e:
        return str(e)
    return "\n".join(files[:800]) + (f"\n... {len(files) - 800} more" if len(files) > 800 else "") if files else "No matching files."


@skill
def repo_read(path: str, start: int = 1, lines: int = 400) -> str:
    """Read a file from your checkout, with line numbers.

    Args:
        path: path inside the repo
        start: first line (1-based)
        lines: how many lines (max 1500)
    """
    try:
        p = _path(path)
        if p.stat().st_size > MAX_FILE * 3:
            return f"{path} is too large to read."
        text = p.read_text(errors="replace").splitlines()
    except ConnectorError as e:
        return str(e)
    a = max(1, int(start))
    chunk = text[a - 1: a - 1 + max(1, min(int(lines), 1500))]
    return f"{path} ({len(text)} lines)\n" + "\n".join(f"{a + i:>5}  {l}" for i, l in enumerate(chunk))


@skill
def repo_search(query: str, pattern: str = "") -> str:
    """Search your checkout for text (fixed string, case-insensitive). Returns file:line: match.

    Args:
        query: the text to find
        pattern: optional glob to limit the search, e.g. "*.py"
    """
    if not query.strip():
        return "Give some text to search for."
    try:
        _, src, gitdir = _checkout()
        out = git(["grep", "-n", "-I", "-i", "-F", "--untracked", "-e", query] + (["--", pattern] if pattern else []),
                  src, gitdir, ok=(0, 1))  # 1 = no matches
    except ConnectorError as e:
        return str(e)
    hits = out.splitlines()
    return "\n".join(h[:300] for h in hits[:200]) + (f"\n... {len(hits) - 200} more" if len(hits) > 200 else "") if hits else "No matches."


@skill
def repo_write(path: str, content: str) -> str:
    """Create or overwrite a file in your checkout (only there; nothing leaves until the owner approves a PR).

    Args:
        path: path inside the repo
        content: the complete new file content
    """
    try:
        if len(content) > MAX_FILE:
            raise ConnectorError("file too large")
        p = _path(path, must_exist=False)
        p.parent.mkdir(parents=True, exist_ok=True)
        _path(path, must_exist=False)  # re-check now the folders exist
        p.write_text(content)
    except ConnectorError as e:
        return f"Not written: {e}"
    return f"Wrote {path} ({len(content.splitlines())} lines)."


@skill
def repo_edit(path: str, old: str, new: str) -> str:
    """Replace one exact snippet in a file in your checkout. `old` must appear exactly once; include enough
    surrounding lines to make it unique.

    Args:
        path: path inside the repo
        old: the exact text to replace
        new: the replacement text
    """
    try:
        p = _path(path)
        text = p.read_text()
        n = text.count(old) if old else 0
        if n != 1:
            return f"Not edited: the snippet appears {n} times in {path}; it must appear exactly once."
        p.write_text(text.replace(old, new, 1))
    except (ConnectorError, UnicodeDecodeError) as e:
        return f"Not edited: {e}"
    return f"Edited {path}."


@skill
def repo_run(command: str) -> str:
    """Run a command (tests, linter, build) in your checkout inside the sandbox: no network, nothing else visible.
    Dependencies that aren't already in the sandbox image can't be downloaded; the PR's CI runs the full suite.

    Args:
        command: a shell command, e.g. "python -m pytest -q" or "npm test"
    """
    try:
        _, src, _ = _checkout()
    except ConnectorError as e:
        return str(e)
    cfg = dict(_cfg())
    cfg["exec_timeout"] = int(cfg.get("code_timeout", 300))
    if cfg.get("code_image"):
        cfg["sandbox_image"] = cfg["code_image"]
    guard = ("[ -e .argus-mount ] || { echo \"The sandbox can't see this checkout: the Argus VM only shares "
             "~/.argus/workspace. Ask the owner to run: argus sandbox start\"; exit 125; }\n")
    code, out, backend = sandbox.run(guard + command, "shell", src, cfg)
    return f"[exit {code}, sandbox: {backend}]\n{out[-12000:]}"


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "change"


@skill
def propose_pr(title: str, body: str, test_output: str = "") -> str:
    """Finish your code change: commit it on a new branch and send it to the owner as a pull request draft. The
    branch is pushed and the PR opened only when the owner approves. One PR per checkout.

    Args:
        title: PR title, e.g. "Fix crash when the cart is empty (#42)"
        body: what changed, why, how you tested it, and "Closes #N" if it fixes an issue
        test_output: the relevant part of your last repo_run, if you ran tests
    """
    try:
        repo, src, gitdir = _checkout()
        base = (src.parent / "repo.txt").read_text().split()[1]
        title, body = business._one_line(title, 200), business._clean(body, 20000)
        git(["add", "-A"], src, gitdir)
        stat = git(["diff", "--cached", "--stat"], src, gitdir).strip()
        if not stat:
            return "Nothing to propose: you haven't changed any files."
        diff = git(["diff", "--cached", "--no-color", "--no-ext-diff", "--no-textconv"], src, gitdir)
        if len(diff) > MAX_DIFF:
            return f"Not proposed: the change is too large to review ({len(diff) // 1000} KB). Split it into smaller PRs."
        leak = security.find_secret(diff)
        if leak:
            return f"Not proposed: the change contains something that looks like a secret ({leak}). Remove it first."
        g = conf("github")
        branch = f"argus/{_slug(title)}-{uuid.uuid4().hex[:5]}"
        git(["checkout", "-q", "-b", branch], src, gitdir)
        git(["commit", "-q", "--no-verify", "-m", f"{title}\n\n{body[:3000]}"], src, gitdir,
            extra={"user.name": g.get("git_name") or "Argus", "user.email": g.get("git_email") or "argus@users.noreply.github.com",
                   "commit.gpgsign": "false"})
        sha = git(["rev-parse", "HEAD"], src, gitdir).strip()
        item = business.outbox_add("pr", f"PR for {repo}: {title}",
                                   {"repo": repo, "base": base, "branch": branch, "sha": sha, "title": title, "body": body,
                                    "stat": stat[-3000:], "diff": diff, "tests": business._clean(test_output, 6000),
                                    "dir": str(src.parent)})
    except (business.BusinessError, subprocess.TimeoutExpired) as e:
        return f"Not proposed: {e}"
    return business.queued(item, f"Proposed as outbox item #{item['id']} (branch {branch}). The owner reviews the diff; on "
                           "approval Argus pushes the branch and opens the PR. You're done with this change.")


def _open_pr(p: dict, edits: dict) -> str:
    repo = _repo(p["repo"])
    d = Path(p["dir"])
    src, gitdir = d / "src", d / "git"
    if not gitdir.is_dir():
        raise ConnectorError("the checkout for this PR was cleaned up (older than 7 days); ask the agent to redo it")
    if not p["branch"].startswith("argus/"):
        raise ConnectorError("refused: Argus only pushes argus/... branches")
    if git(["rev-parse", p["branch"]], src, gitdir).strip() != p["sha"]:
        raise ConnectorError("refused: the branch changed after you reviewed it")
    for k in ("title", "body"):
        if isinstance(edits.get(k), str) and edits[k].strip():
            p[k] = business._clean(edits[k], 20000)
    # push exactly the reviewed commit to a new branch; never force, never an existing branch
    git(["push", "--porcelain", CLONE_URL.format(repo=repo), f"{p['sha']}:refs/heads/{p['branch']}"], src, gitdir,
        auth=True, timeout=300)
    pr = gh("POST", f"/repos/{repo}/pulls", json={"title": business._one_line(p["title"], 250), "body":
             p["body"] + "\n\n---\n_Prepared by Argus and approved by the owner._", "head": p["branch"], "base": p["base"]})
    p["url"] = pr.get("html_url", "")
    p["diff"] = p["diff"][:20000]  # keep the history small; the full diff is on GitHub now
    shutil.rmtree(d, ignore_errors=True)
    return f"Opened PR #{pr.get('number')}: {p['url']}"


# --------------------------------------------------------------------------- Stripe (read-only)

ZERO_DECIMAL = {"bif", "clp", "djf", "gnf", "jpy", "kmf", "krw", "mga", "pyg", "rwf", "ugx", "vnd", "vuv", "xaf", "xof", "xpf"}


def stripe(path: str, params: dict | None = None) -> dict:
    key = _need("stripe")["key"]
    r = _http("GET", "https://api.stripe.com" + path, {"Authorization": f"Bearer {key}", "Stripe-Version": "2024-06-20"},
              params=params or {})
    if r.status_code >= 400:
        raise ConnectorError(f"Stripe {_err(r)}")
    return r.json()


def _money(amount: float, cur: str) -> str:
    cur = (cur or "").lower()
    v = amount if cur in ZERO_DECIMAL else amount / 100
    return f"{v:,.2f} {cur.upper()}" if cur not in ZERO_DECIMAL else f"{v:,.0f} {cur.upper()}"


def _test_stripe() -> str:
    b = stripe("/v1/balance")
    mode = "live" if b.get("livemode") else "test"
    kind = "restricted key" if conf("stripe")["key"].startswith("rk_") else "secret key (full access: a restricted read-only key is safer)"
    return f"Connected in {mode} mode with a {kind}."


@skill
def stripe_summary(days: int = 30) -> str:
    """Stripe snapshot (read-only): balance, revenue and failed payments in the period, MRR from active
    subscriptions, and open or overdue invoices.

    Args:
        days: period to summarise (default 30, max 365)
    """
    try:
        days = max(1, min(int(days), 365))
        since = int(time.time()) - days * 86400
        bal = stripe("/v1/balance")
        charges = stripe("/v1/charges", {"limit": 100, "created[gte]": since}).get("data", [])
        subs = stripe("/v1/subscriptions", {"limit": 100, "status": "active"}).get("data", [])
        inv = stripe("/v1/invoices", {"limit": 100, "status": "open"}).get("data", [])
    except (ConnectorError, ValueError) as e:
        return str(e)
    rev, fails, refunds = {}, 0, {}
    for c in charges:
        if c.get("status") == "succeeded" and c.get("paid"):
            rev[c["currency"]] = rev.get(c["currency"], 0) + c["amount"]
            if c.get("amount_refunded"):
                refunds[c["currency"]] = refunds.get(c["currency"], 0) + c["amount_refunded"]
        elif c.get("status") == "failed":
            fails += 1
    per_month = {"day": 30.44, "week": 4.345, "month": 1, "year": 1 / 12}
    mrr = {}
    for s in subs:
        for it in (s.get("items") or {}).get("data", []):
            price = it.get("price") or {}
            rec = price.get("recurring") or {}
            if price.get("unit_amount") is None or not rec:
                continue
            m = price["unit_amount"] * (it.get("quantity") or 1) * per_month.get(rec.get("interval"), 1) / (rec.get("interval_count") or 1)
            mrr[price["currency"]] = mrr.get(price["currency"], 0) + m
    now = time.time()
    overdue = [i for i in inv if i.get("due_date") and i["due_date"] < now]
    fmt = lambda d: ", ".join(_money(v, k) for k, v in d.items()) or "0"  # noqa: E731
    lines = [f"Stripe ({'live' if bal.get('livemode') else 'TEST'} mode), last {days} days:",
             f"- Balance available: {fmt({b['currency']: b['amount'] for b in bal.get('available', [])})}; "
             f"pending: {fmt({b['currency']: b['amount'] for b in bal.get('pending', [])})}",
             f"- Revenue (succeeded charges): {fmt(rev)} from {sum(1 for c in charges if c.get('status') == 'succeeded')} payments"
             + (f"; refunded {fmt(refunds)}" if refunds else ""),
             f"- Failed payments: {fails}",
             f"- Active subscriptions: {len(subs)}{'+' if len(subs) == 100 else ''}; MRR ≈ {fmt(mrr)}",
             f"- Open invoices: {len(inv)} ({fmt(_sum_inv(inv))}); overdue: {len(overdue)} ({fmt(_sum_inv(overdue))})"]
    if len(charges) == 100:
        lines.append("(Only the latest 100 charges were counted.)")
    return "\n".join(lines)


def _sum_inv(items: list[dict]) -> dict:
    out = {}
    for i in items:
        out[i["currency"]] = out.get(i["currency"], 0) + (i.get("amount_remaining") or 0)
    return out


@skill
def stripe_invoices(status: str = "open", limit: int = 25) -> str:
    """List Stripe invoices (read-only), e.g. to chase overdue payments.

    Args:
        status: open | paid | uncollectible | draft
        limit: maximum results (max 100)
    """
    try:
        status = status if status in ("open", "paid", "uncollectible", "draft", "void") else "open"
        data = stripe("/v1/invoices", {"limit": max(1, min(int(limit), 100)), "status": status}).get("data", [])
    except (ConnectorError, ValueError) as e:
        return str(e)
    if not data:
        return f"No {status} invoices."
    now = time.time()
    rows = []
    for i in data:
        due = datetime.fromtimestamp(i["due_date"]).date().isoformat() if i.get("due_date") else "no due date"
        late = " OVERDUE" if i.get("due_date") and i["due_date"] < now and status == "open" else ""
        rows.append(f"{i.get('number') or i['id']} · {i.get('customer_name') or '?'} <{i.get('customer_email') or '?'}> · "
                    f"{_money((i.get('amount_remaining') if status == 'open' else i.get('amount_paid')) or 0, i['currency'])} · due {due}{late}"
                    + (f" · {i['hosted_invoice_url']}" if i.get("hosted_invoice_url") else ""))
    return "\n".join(rows)


# --------------------------------------------------------------------------- Slack

def slack(method: str, **params) -> dict:
    token = _need("slack")["token"]
    r = _http("POST", f"https://slack.com/api/{method}", {"Authorization": f"Bearer {token}"}, json=params) \
        if method == "chat.postMessage" else \
        _http("GET", f"https://slack.com/api/{method}", {"Authorization": f"Bearer {token}"}, params=params)
    j = r.json() if r.content else {}
    if r.status_code >= 400 or not j.get("ok"):
        raise ConnectorError(f"Slack error: {j.get('error') or r.status_code}")
    return j


def channels() -> list[str]:
    return _lines(conf("slack").get("channels", ""))


def _channel_id(name: str, check_allowed: bool = True) -> str:
    name = (name or "").strip().lstrip("#")
    allowed = channels()
    if check_allowed and name.lower() not in {c.lower() for c in allowed}:
        raise ConnectorError(f"#{name} isn't one of the owner's Slack channels: {', '.join('#' + c for c in allowed) or 'none listed'}")
    if re.fullmatch(r"[CGD][A-Z0-9]{6,}", name):
        return name
    cache = store().get("slack_channels", {}) or {}
    if name.lower() in cache:
        return cache[name.lower()]
    cursor = ""
    for _ in range(10):
        j = slack("conversations.list", types="public_channel,private_channel", limit=1000, exclude_archived=True,
                  **({"cursor": cursor} if cursor else {}))
        for c in j.get("channels", []):
            cache[c["name"].lower()] = c["id"]
        cursor = (j.get("response_metadata") or {}).get("next_cursor")
        if name.lower() in cache or not cursor:
            break
    store().put("slack_channels", cache)
    if name.lower() not in cache:
        raise ConnectorError(f"#{name} not found. Invite the Argus app to it (/invite @YourApp in the channel).")
    return cache[name.lower()]


def _test_slack() -> str:
    j = slack("auth.test")
    return f"Connected to {j.get('team')} as {j.get('user')}." + ("" if channels() else " Add the channels agents may use.")


@skill
def slack_read(channel: str, limit: int = 30) -> str:
    """Read the latest messages in one of the owner's Slack channels.

    Args:
        channel: channel name, e.g. "sales"
        limit: how many messages (max 100)
    """
    try:
        cid = _channel_id(channel)
        msgs = slack("conversations.history", channel=cid, limit=max(1, min(int(limit), 100))).get("messages", [])
    except (ConnectorError, ValueError) as e:
        return str(e)
    if not msgs:
        return f"No messages in #{channel}."
    return "\n".join(f"[{datetime.fromtimestamp(float(m['ts'])).strftime('%m-%d %H:%M')}] "
                     f"{m.get('user') or m.get('username') or m.get('bot_id') or '?'}: {(m.get('text') or '')[:800]}"
                     for m in reversed(msgs))


@skill
def slack_draft(channel: str, text: str) -> str:
    """Draft a Slack message for the owner to approve before it's posted.

    Args:
        channel: channel name, e.g. "general"
        text: the message (Slack markdown)
    """
    try:
        name = channel.strip().lstrip("#")
        if name.lower() not in {c.lower() for c in channels()}:
            raise ConnectorError(f"#{name} isn't one of the owner's Slack channels")
        item = business.outbox_add("slack", f"Slack #{name}: {business._clean(text, 80)}",
                                   {"channel": name, "text": business._clean(text, 30000)})
    except business.BusinessError as e:
        return f"Not drafted: {e}"
    return business.queued(item, f"Drafted as outbox item #{item['id']}. It's posted only when the owner approves.")


def notify_slack(message: str) -> None:
    """Owner-configured alerts channel (set in Connections, not by agents)."""
    try:
        ch = conf("slack").get("notify_channel")
        if ch and ready("slack"):
            slack("chat.postMessage", channel=_channel_id(ch, check_allowed=False), text=security.redact(message)[:3000])
    except Exception:
        pass


# --------------------------------------------------------------------------- Calendar (private iCal link + invites)

def _tz() -> ZoneInfo | timezone:
    name = conf("calendar").get("timezone")
    if name:
        return ZoneInfo(name)
    return datetime.now().astimezone().tzinfo


def _events(start: datetime, end: datetime) -> list[dict]:
    import icalendar
    import recurring_ical_events

    url = _need("calendar")["ics_url"]
    r = security.safe_get(url, max_bytes=20_000_000, timeout=30)
    if r.status_code >= 400:
        raise ConnectorError(f"calendar link returned HTTP {r.status_code}")
    cal = icalendar.Calendar.from_ical(r.content)
    tz = _tz()
    out = []
    for ev in recurring_ical_events.of(cal).between(start, end):
        s, e = ev.get("DTSTART").dt, (ev.get("DTEND").dt if ev.get("DTEND") else None)
        all_day = not isinstance(s, datetime)
        if not all_day:
            s = (s if s.tzinfo else s.replace(tzinfo=tz)).astimezone(tz)
            e = (e if isinstance(e, datetime) and e.tzinfo else (e.replace(tzinfo=tz) if isinstance(e, datetime) else s + timedelta(hours=1))).astimezone(tz)
        out.append({"start": s, "end": e, "all_day": all_day, "title": str(ev.get("SUMMARY") or "(no title)")[:200],
                    "where": str(ev.get("LOCATION") or "")[:200], "busy": str(ev.get("TRANSP") or "OPAQUE") != "TRANSPARENT"})
    return sorted(out, key=lambda x: (x["start"] if not x["all_day"] else datetime.combine(x["start"], datetime.min.time(), tz)))


def _test_calendar() -> str:
    now = datetime.now(_tz())
    n = len(_events(now, now + timedelta(days=7)))
    return f"Calendar link works: {n} event{'s' if n != 1 else ''} in the next 7 days."


@skill
def calendar_agenda(days: int = 7) -> str:
    """The owner's calendar (read-only) from now for the next N days, including recurring events.

    Args:
        days: how many days ahead (default 7, max 60)
    """
    try:
        now = datetime.now(_tz())
        evs = _events(now, now + timedelta(days=max(1, min(int(days), 60))))
    except Exception as e:
        return f"Calendar unavailable: {security.redact(str(e))[:300]}"
    if not evs:
        return f"Nothing on the calendar in the next {days} days."
    lines, day = [], None
    for e in evs:
        d = e["start"] if e["all_day"] else e["start"].date()
        if d != day:
            day = d
            lines.append(f"\n{d.strftime('%A %d %B')}")
        when = "all day" if e["all_day"] else f"{e['start'].strftime('%H:%M')}-{e['end'].strftime('%H:%M')}"
        lines.append(f"- {when} {e['title']}" + (f" @ {e['where']}" if e["where"] else "") + ("" if e["busy"] else " (free)"))
    return f"Timezone {getattr(_tz(), 'key', _tz())}." + "\n".join(lines)


def _parse_start(start: str) -> datetime:
    try:
        s = datetime.fromisoformat(start.strip().replace(" ", "T", 1))
    except ValueError:
        raise ConnectorError("start must look like 2026-10-20 15:00 (in the owner's timezone)")
    return s.replace(tzinfo=_tz()) if s.tzinfo is None else s.astimezone(_tz())


@skill
def propose_meeting(to: str, title: str, start: str, minutes: int = 30, notes: str = "", location: str = "") -> str:
    """Propose a meeting: drafts a calendar invite for the owner to approve. On approval it's emailed to the
    attendee (and a copy to the owner) so it lands in both calendars. Check calendar_agenda first for conflicts.

    Args:
        to: the attendee's email address
        title: meeting title, e.g. "Acme x Beaumont: intro call"
        start: start time in the owner's timezone, "YYYY-MM-DD HH:MM"
        minutes: length in minutes (default 30)
        notes: agenda or description
        location: video link or address (default: the company booking link, if any)
    """
    try:
        addr = parseaddr(to)[1]
        if not business.EMAIL_RE.match(addr):
            raise ConnectorError(f"{to!r} is not a valid email address")
        if business.suppressed(addr):
            raise ConnectorError(f"{addr} asked not to be contacted")
        s = _parse_start(start)
        if s < datetime.now(_tz()):
            raise ConnectorError("that time is in the past")
        mins = max(10, min(int(minutes), 480))
        conflicts = []
        if ready("calendar"):
            try:
                conflicts = [f"{e['start'].strftime('%H:%M')} {e['title']}" for e in _events(s - timedelta(minutes=1), s + timedelta(minutes=mins))
                             if e["busy"] and not e["all_day"]]
            except Exception:
                pass
        item = business.outbox_add("event", f"Meeting with {addr}: {business._one_line(title, 120)}",
                                   {"to": addr, "title": business._one_line(title, 200), "start": s.isoformat(), "minutes": mins,
                                    "notes": business._clean(notes, 4000),
                                    "location": business._one_line(location or business.company().get("booking_link", ""), 500),
                                    "conflicts": conflicts})
    except (business.BusinessError, ValueError) as e:
        return f"Not proposed: {e}"
    return business.queued(item, f"Proposed as outbox item #{item['id']}." + (f" Warning: it overlaps {', '.join(conflicts)}."
                           if conflicts else "") + " The invite is sent only when the owner approves.")


def invite_ics(p: dict, organizer: str, uid: str) -> str:
    import icalendar

    s = datetime.fromisoformat(p["start"])
    cal = icalendar.Calendar()
    cal.add("prodid", "-//Argus//Team//EN")
    cal.add("version", "2.0")
    cal.add("method", "REQUEST")
    ev = icalendar.Event()
    ev.add("uid", uid)
    ev.add("dtstamp", datetime.now(timezone.utc))
    ev.add("dtstart", s.astimezone(timezone.utc))
    ev.add("dtend", (s + timedelta(minutes=int(p["minutes"]))).astimezone(timezone.utc))
    ev.add("summary", p["title"])
    if p.get("notes"):
        ev.add("description", p["notes"])
    if p.get("location"):
        ev.add("location", p["location"])
    org = icalendar.vCalAddress(f"mailto:{organizer}")
    ev.add("organizer", org)
    att = icalendar.vCalAddress(f"mailto:{p['to']}")
    att.params.update({"ROLE": "REQ-PARTICIPANT", "PARTSTAT": "NEEDS-ACTION", "RSVP": "TRUE"})
    ev.add("attendee", att)
    cal.add_component(ev)
    return cal.to_ical().decode()


def _send_invite(p: dict, edits: dict) -> str:
    for k in ("title", "notes", "location"):
        if isinstance(edits.get(k), str):
            p[k] = business._clean(edits[k], 4000)
    if isinstance(edits.get("start"), str) and edits["start"].strip():
        p["start"] = _parse_start(edits["start"]).isoformat()
    m = business.mail_settings()
    if not business.mail_ready():
        raise ConnectorError("connect email first: invites are sent from your mailbox")
    organizer = m.get("from_address") or m["username"]
    ics = invite_ics(p, organizer, f"{uuid.uuid4().hex}@argus")
    when = datetime.fromisoformat(p["start"]).strftime("%A %d %B, %H:%M %Z")
    text = f"{p['title']}\n{when} ({p['minutes']} min)" + (f"\nWhere: {p['location']}" if p.get("location") else "") + \
           (f"\n\n{p['notes']}" if p.get("notes") else "")
    business.send_email(p["to"], f"Invitation: {p['title']} ({when})", text, calendar=ics)
    owner = m.get("owner_email") or organizer
    if owner.lower() != p["to"].lower():
        try:
            business.send_email(owner, f"Invitation: {p['title']} ({when})", text, calendar=ics, bypass_limits=True)
        except Exception:
            pass
    return f"Invite sent to {p['to']} for {when}."


# --------------------------------------------------------------------------- carrying out approved items

def carry_out(item: dict, p: dict, edits: dict) -> str:
    kind = item["kind"]
    if kind == "pr":
        return _open_pr(p, edits)
    if kind == "github":
        repo = _repo(p["repo"])
        if isinstance(edits.get("body"), str):
            p["body"] = business._clean(edits["body"], 30000)
        if p["action"] == "issue":
            if isinstance(edits.get("title"), str) and edits["title"].strip():
                p["title"] = business._one_line(edits["title"], 250)
            r = gh("POST", f"/repos/{repo}/issues", json={"title": p["title"], "body": p["body"], **({"labels": p["labels"]} if p.get("labels") else {})})
            p["url"] = r.get("html_url", "")
            return f"Created issue #{r.get('number')}: {p['url']}"
        r = gh("POST", f"/repos/{repo}/issues/{int(p['number'])}/comments", json={"body": p["body"]})
        p["url"] = r.get("html_url", "")
        return f"Commented: {p['url']}"
    if kind == "slack":
        if isinstance(edits.get("text"), str) and edits["text"].strip():
            p["text"] = business._clean(edits["text"], 30000)
        if security.find_secret(p["text"]):
            raise ConnectorError("refused: the message contains something that looks like a secret")
        j = slack("chat.postMessage", channel=_channel_id(p["channel"]), text=p["text"])
        return f"Posted to #{p['channel']} ({j.get('ts')})."
    if kind == "event":
        return _send_invite(p, edits)
    from . import social

    if kind in social.KINDS:
        return social.carry_out(item, p, edits)
    raise ConnectorError(f"unknown item kind {kind}")


def setup_state() -> dict:
    return {name: ready(name) for name in SPEC}
