"""Terminal interface.

  argus                         interactive chat
  argus "question"              one-shot
  argus learn <folder|file|url> teach Argus your documents (encrypted knowledge base)
  argus unlearn <source> | notes      manage the knowledge base
  argus profile [set <field> <value>] your personal profile
  argus memory [query] | forget <id>  long-term memories
  argus brief                   personal daily briefing
  argus doctor                  security self-check
  argus audit [--verify] [-n N] tool-call audit log
  argus team [list|start|run <agent> [task]|assign <agent> <task>|install|uninstall|stop|logs]
                                your AI company: department agents working 24/7
  argus outbox [approve|reject <id>]  drafts and requests waiting for your approval
  argus leads [query]           the CRM
  argus rotate-key              re-encrypt all personal data with a fresh key
  argus wipe                    delete ALL personal data (asks first)
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.prompt import Confirm
from rich.table import Table

from . import sandbox, security, skills
from .agent import Agent
from .config import config_path, load_config
from .personal import PROFILE_FIELDS, iter_documents
from .personas import list_personas

console = Console()

HELP = """\
**Chat commands**
- `/model <name>` switch model (`claude-code`, `chatgpt/gpt-5.4`, `anthropic/claude-sonnet-5-5`, `xai/grok-4`, `ollama_chat/qwen3:4b`)
- `/persona <name>` witty · fun · regular · researcher · coder · teacher (+ your own)
- `/think` Think mode · `/deep <q>` DeepSearch · `/imagine <prompt>` image · `/x <q>` search X
- **Personal:** `/profile [field value]` · `/memory [q]` · `/forget <id>` · `/notes <q>` · `/learn <path>`
- **Teach it your taste:** `/good [why]` · `/bad <why>` rate the last answer
- `/speak` read answers aloud · `/tools` · `/new` · `/save` · `/quit`
- Attach files or images with `@path/to/file`.
"""


def _attachments(text: str) -> tuple[str, list[str]]:
    paths = []
    for m in re.findall(r"@(\S+)", text):
        if Path(m).expanduser().exists() or m.startswith("http"):
            paths.append(m)
    for p in paths:
        text = text.replace("@" + p, Path(p).name)
    return text, paths


def _speak(text: str) -> None:
    clean = re.sub(r"[`*#>\[\]()_]|https?://\S+", "", text)[:4000]
    if shutil.which("say"):
        subprocess.Popen(["say", "--", clean])
    elif shutil.which("espeak"):
        subprocess.Popen(["espeak", "--", clean])


def tty_approver(tool: str, args: str, reason: str) -> bool:
    """Ask on the terminal. Works even when stdin is piped, by reading /dev/tty."""
    console.print(Panel(f"[bold]{tool}[/]\n[dim]{args[:1500]}[/]\n\n[yellow]{reason}[/]",
                        title="Argus wants to run a tool", border_style="yellow"))
    try:
        if sys.stdin.isatty():
            return Confirm.ask("Allow?", default=False)
        with open("/dev/tty") as tty:
            console.print("Allow? [y/N] ", end="")
            return tty.readline().strip().lower() in ("y", "yes")
    except Exception:
        return False


def _preview(result: str) -> str:
    body = re.sub(r"^<untrusted_content[^>]*>\n?", "", result.strip())
    first = body.strip().splitlines()[0] if body.strip() else ""
    return first[:150]


def run_turn(agent: Agent, text: str, attachments: list[str] | None = None, speak: bool = False, show_tools: bool = True) -> str:
    answer, reasoning_open = [], False
    for ev in agent.chat(text, attachments):
        t = ev["type"]
        if t == "reasoning":
            if not reasoning_open:
                console.print("[dim italic]thinking…[/]")
                reasoning_open = True
            if agent.cfg.get("think"):
                console.print(ev["text"], end="", style="dim", markup=False, highlight=False)
        elif t == "text":
            if reasoning_open:
                console.print()
                reasoning_open = False
            answer.append(ev["text"])
            console.print(ev["text"], end="", markup=False, highlight=False)
        elif t == "tool_call" and show_tools:
            args = ev["args"] if len(ev["args"]) < 160 else ev["args"][:157] + "..."
            console.print(f"\n[cyan]⚙ {ev['name']}[/] [dim]{args}[/]", highlight=False)
        elif t == "tool_result" and show_tools:
            console.print(f"[dim]  ↳ {_preview(ev['result'])}[/]", markup=True, highlight=False)
        elif t == "blocked":
            console.print(f"[yellow]  ⛔ {ev['name']}: {ev['reason']}[/]")
        elif t == "error":
            console.print(f"\n[red]{ev['text']}[/]", markup=False)
    console.print()
    final = "".join(answer).strip()
    if speak and final:
        _speak(final)
    return final


# --------------------------------------------------------------------------- personal commands

def cmd_learn(target: str) -> None:
    p = skills.personal()
    cfg = skills._cfg()
    if target.startswith("http"):
        text = skills.fetch_url(target, max_chars=2_000_000)
        if text.startswith(("fetch_url blocked", "fetch_url failed")):
            console.print(f"[red]{text}[/]")
            return
        console.print(f"learned {target}: {p.kb_add(target, security.redact(text))} passages")
        return
    root = Path(target).expanduser()
    if not root.exists():
        console.print(f"[red]{target} not found[/]")
        return
    total = files = skipped = 0
    for f in iter_documents(root):
        try:
            security.check_path(str(f), cfg.get("file_roots") or ["~"], cfg["data_dir"])
        except security.SecurityError as e:
            skipped += 1
            console.print(f"[yellow]skip {f}: {e}[/]")
            continue
        text = skills.read_file(str(f), max_chars=2_000_000)
        if text.startswith(("read_file failed", "read_file blocked")) or not text.strip():
            skipped += 1
            continue
        n = p.kb_add(str(f.resolve()), security.redact(text))
        total += n
        files += 1
        console.print(f"[dim]+ {f} ({n})[/]")
    console.print(f"[green]Learned {files} files, {total} passages[/] (skipped {skipped}). Stored encrypted.")


def cmd_profile(args: list[str]) -> None:
    p = skills.personal()
    if len(args) >= 2 and args[0] == "set":
        field, value = args[1], " ".join(args[2:])
        p.set_profile(field, value)
        console.print(f"{field} = {value or '(cleared)'}")
        return
    if args and args[0] == "setup":
        console.print("Fill in what you like; press Enter to skip. Everything is stored encrypted.")
        for field in PROFILE_FIELDS:
            cur = p.profile().get(field, "")
            val = console.input(f"[cyan]{field}[/]{f' [{cur}]' if cur else ''}: ").strip()
            if val:
                p.set_profile(field, val)
        return
    prof = p.profile()
    if not prof:
        console.print("Profile is empty. Run [bold]argus profile setup[/] or `argus profile set name Sadad`.")
    for k, v in prof.items():
        console.print(f"[cyan]{k}[/]: {v}")


def brief_prompt() -> str:
    prof = skills.personal().profile()
    loc = prof.get("location", "")
    parts = ["Prepare my personal briefing for today. Keep it skimmable with short headers."]
    if loc:
        parts.append(f"1. Weather for {loc}: fetch https://wttr.in/{loc.replace(' ', '+')}?format=3 and give today's outlook.")
    parts.append(f"2. Top news on my interests ({prof.get('interests', 'technology, science, world news')}): use news_search "
                 "with timelimit d, 2-3 stories each, with links.")
    if prof.get("goals") or prof.get("projects"):
        parts.append(f"3. Anything new that matters for my goals/projects: {prof.get('goals', '')} {prof.get('projects', '')}.")
    parts.append("4. One thing worth learning today, tailored to me. End with today's date in my timezone.")
    return "\n".join(parts)


# --------------------------------------------------------------------------- security commands

def cmd_doctor() -> int:
    cfg = skills._cfg()
    st = skills.store()
    t = Table(title="Argus security check", show_lines=False)
    t.add_column("Check")
    t.add_column("Status")
    t.add_column("Detail", overflow="fold")
    bad = 0

    def row(name, ok, detail, warn=False):
        nonlocal bad
        if not ok and not warn:
            bad += 1
        t.add_row(name, "[green]PASS[/]" if ok else ("[yellow]WARN[/]" if warn else "[red]FAIL[/]"), detail)

    backend = sandbox.pick_backend(cfg)
    detail = f"backend: {backend}"
    if backend == "docker":
        detail += f" ({' '.join(sandbox.docker_base(cfg)[1:]) or 'default context'})"
    elif backend == "seatbelt":
        detail += " (run `argus sandbox start` for the stronger Docker VM)"
    row("Code sandbox", backend != "none", detail)
    if backend != "none":
        rc, out, _ = sandbox.run("import urllib.request\ntry:\n urllib.request.urlopen('https://example.com', timeout=4); print('NET')\nexcept Exception: print('BLOCKED')",
                                 "python", Path(cfg["data_dir"]) / "workspace", cfg)
        row("Sandbox blocks network", "BLOCKED" in out, out.strip().splitlines()[-1] if out.strip() else str(rc))
        rc, out, _ = sandbox.run(f"open({str(Path.home() / '.zshrc')!r}).read(); print('READ')", "python",
                                 Path(cfg["data_dir"]) / "workspace", cfg)
        row("Sandbox blocks home folder", "READ" not in out, "home files unreadable" if "READ" not in out else "home readable!")
    row("Unsandboxed execution", not cfg.get("allow_unsandboxed"), "disabled" if not cfg.get("allow_unsandboxed") else "ENABLED")
    row("Encryption key storage", st.key_backend == "keyring", f"{st.key_backend}" + ("" if st.key_backend == "keyring" else " (0600 file; a keychain is safer)"), warn=st.key_backend != "keyring")
    insecure = st.insecure_files()
    row("Data file permissions", not insecure, "all 0600, dir 0700" if not insecure else ", ".join(insecure))
    plain = [p.name for p in Path(cfg["data_dir"]).glob("*.json")] + [p.name for p in Path(cfg["data_dir"]).glob("history.txt")]
    row("No plaintext personal data", not plain, "memory/profile/kb/sessions encrypted" if not plain else ", ".join(plain), warn=bool(plain))
    ok, detail = security.AuditLog(st).verify()
    row("Audit log integrity", ok, detail)
    exec_policy = {**security.DEFAULT_POLICY, **(cfg.get("policy") or {})}["exec"]
    row("Code needs approval", exec_policy != "allow", f"exec policy: {exec_policy}", warn=exec_policy == "allow")
    row("Prompt-injection taint escalation", cfg.get("taint_escalation", True), "on" if cfg.get("taint_escalation", True) else "off")
    row("Shell tool", not cfg.get("allow_shell"), "disabled" if not cfg.get("allow_shell") else "enabled (sandboxed)", warn=bool(cfg.get("allow_shell")))
    row("Third-party image fallback", not cfg.get("pollinations_fallback"), "off" if not cfg.get("pollinations_fallback") else "on: prompts go to pollinations.ai", warn=bool(cfg.get("pollinations_fallback")))
    builtins = (cfg.get("claude_code") or {}).get("allow_builtin_tools") or []
    row("Claude Code built-ins bypassing guards", not builtins, ", ".join(builtins) or "none", warn=bool(builtins))
    from . import team

    trusted = [a["id"] for a in team.roster() if a["enabled"] and a.get("autonomy") == "trusted"]
    row("Team agents with trusted autonomy", not trusted, ", ".join(trusted) or "none (all supervised)", warn=bool(trusted))
    if team.service_installed():
        import plistlib

        exe = next((a for a in plistlib.loads(team.plist_path().read_bytes())["ProgramArguments"] if a.endswith("/argus")), "")
        row("24/7 team service", Path(exe).exists(), exe if Path(exe).exists() else f"points to a missing {exe}: run argus team install again")
    cp = config_path()
    if cp:
        mode = cp.stat().st_mode & 0o777
        row("Config file not writable by others", not (mode & 0o022), f"{cp} ({oct(mode)})")
    if shutil.which("pip-audit") or (Path(sys.prefix) / "bin" / "pip-audit").exists():
        exe = shutil.which("pip-audit") or str(Path(sys.prefix) / "bin" / "pip-audit")
        r = subprocess.run([exe, "--progress-spinner", "off", "--skip-editable"], capture_output=True, text=True, timeout=300)
        row("Known-vulnerable dependencies", r.returncode == 0, (r.stdout or r.stderr).strip()[-300:] or "none found")
    else:
        row("Known-vulnerable dependencies", False, "install pip-audit to check: .venv/bin/pip install pip-audit", warn=True)
    console.print(t)
    console.print("[green]All critical checks passed.[/]" if not bad else f"[red]{bad} critical check(s) failed.[/]")
    return 1 if bad else 0


def cmd_audit(verify: bool, n: int) -> None:
    log = security.AuditLog(skills.store())
    if verify:
        ok, detail = log.verify()
        console.print(("[green]✓ " if ok else "[red]✗ ") + detail + "[/]")
        return
    for e in log.entries()[-n:]:
        flag = "[green]✓[/]" if e.get("approved") else ("[red]✗[/]" if "approved" in e else "·")
        console.print(f"{e['ts']} {flag} [cyan]{e.get('tool', e['event'])}[/] [dim]{e.get('decision', '')} "
                      f"{'tainted ' if e.get('tainted') else ''}{e.get('args', '')[:100]}[/]", highlight=False)


def cmd_wipe() -> None:
    d = Path(skills._cfg()["data_dir"])
    if not Confirm.ask(f"[red]Permanently delete ALL Argus personal data in {d} (memories, profile, notes, sessions, audit log)?[/]", default=False):
        return
    for f in list(d.glob("*.enc")) + list(d.glob("audit.log")) + list((d / "sessions").glob("*")):
        f.unlink(missing_ok=True)
    skills.store()._keyring_forget()  # both the old and the current keychain item
    (d / ".key").unlink(missing_ok=True)
    console.print("Wiped. The encryption key was destroyed too, so any copies of the old files are unreadable.")


# --------------------------------------------------------------------------- interactive

def interactive(agent: Agent) -> None:
    from prompt_toolkit import PromptSession
    from prompt_toolkit.history import FileHistory, InMemoryHistory

    hist = FileHistory(str(Path(agent.cfg["data_dir"]) / "history.txt")) if agent.cfg.get("cli_history") else InMemoryHistory()
    session = PromptSession(history=hist)
    speak = False
    name = skills.personal().profile().get("name")
    console.print(Panel.fit(
        f"[bold]👁  Argus[/]{f' · hi {name}' if name else ''} · model [green]{agent.model}[/] · persona [magenta]{agent.cfg['persona']}[/] · "
        f"sandbox [blue]{sandbox.pick_backend(agent.cfg)}[/]\n/help for commands", border_style="cyan"))
    if not name:
        console.print("[dim]Tip: run /profile setup so Argus can tailor everything to you.[/]")
    while True:
        try:
            line = session.prompt("\n› ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not line:
            continue
        if line.startswith("/"):
            cmd, _, arg = line[1:].partition(" ")
            arg = arg.strip()
            if cmd in ("quit", "exit", "q"):
                break
            elif cmd == "help":
                console.print(Markdown(HELP))
            elif cmd == "model":
                if arg:
                    agent.set("model", arg)
                console.print(f"model: [green]{agent.model}[/]")
            elif cmd == "persona":
                if arg:
                    agent.set("persona", arg)
                console.print(f"persona: [magenta]{agent.cfg['persona']}[/]  options: {', '.join(list_personas(agent.cfg.get('personas')))}")
            elif cmd == "think":
                agent.set("think", not agent.cfg.get("think"))
                console.print(f"Think mode {'on' if agent.cfg['think'] else 'off'}")
            elif cmd == "speak":
                speak = not speak
                console.print(f"speak {'on' if speak else 'off'}")
            elif cmd == "deep":
                run_turn(agent, f"Use deep_search to research this thoroughly, then give a well-structured, cited answer: {arg}", speak=speak)
            elif cmd == "imagine":
                console.print(skills.generate_image(arg))
            elif cmd == "x":
                run_turn(agent, f"Use x_search to find what people on X are saying about: {arg}. Summarise with links.", speak=speak)
            elif cmd == "profile":
                cmd_profile(["setup"] if arg == "setup" else (["set", *arg.split(" ", 1)] if arg else []))
            elif cmd == "memory":
                console.print(skills.recall(arg))
            elif cmd == "forget":
                console.print(skills.forget(int(arg)) if arg.isdigit() else "usage: /forget <id>")
            elif cmd == "notes":
                console.print(skills.search_my_notes(arg) if arg else "\n".join(skills.personal().kb_sources()) or "No notes yet.")
            elif cmd == "learn":
                cmd_learn(arg)
            elif cmd in ("good", "bad"):
                last = agent.last_answer()
                if not last:
                    console.print("Nothing to rate yet.")
                else:
                    skills.personal().add_feedback(cmd == "good", last, arg)
                    console.print("Noted. I'll adapt future answers." if cmd == "bad" else "Glad that worked. Noted.")
            elif cmd == "tools":
                for n in skills.enabled_skills(agent.cfg):
                    risk = security.TOOL_RISK.get(n, "exec")
                    console.print(f"[cyan]{n}[/] [dim]({risk})[/] — {skills._parse_doc(skills.SKILLS[n])[0][:100]}")
            elif cmd in ("new", "clear"):
                agent.save()
                agent.reset()
                console.print("New conversation.")
            elif cmd == "save":
                console.print(f"Saved (encrypted) to {agent.save()}")
            else:
                console.print("Unknown command. /help")
            continue
        text, files = _attachments(line)
        try:
            run_turn(agent, text, files, speak=speak)
        except KeyboardInterrupt:
            console.print("\n[yellow]interrupted[/]")
    agent.save()


COLIMA_ARGS = ["--profile", "argus", "--cpu", "2", "--memory", "2", "--disk", "20"]


def cmd_browser(rest: list[str]) -> None:
    """argus browser login [url] | install | status"""
    from . import browser

    action = rest[0] if rest else "status"
    if action == "login":  # argus browser login [url] [--profile NAME]
        args = [a for a in rest[1:] if not a.startswith("--profile")]
        prof = next((a.split("=", 1)[1] for a in rest if a.startswith("--profile=")), "default")
        browser.login(args[0] if args else "https://accounts.google.com", profile=prof)
    elif action == "install":
        sys.exit(browser.install())
    else:
        st = browser.status()
        console.print(f"Playwright: {'installed' if st['installed'] else 'missing (pip install playwright)'}. "
                      "Argus uses your Chrome or Edge, or Chromium after `argus browser install`. "
                      "Sign in to sites for Argus: `argus browser login`.")


def cmd_bip(rest: list[str]) -> None:
    """argus bip serve | status | stop | sessions | usage"""
    import json as _json

    from .bip import client, host

    action = rest[0] if rest else "status"
    if action == "serve":
        host.serve()
        return
    bip = client.BIP(autostart=False)
    conn = bip._read()
    if not (conn and bip._alive(conn)):
        console.print("BIP host: not running (it starts by itself when an agent opens a browser).")
        return
    if action == "stop":
        pid = _json.loads(host.host_file(bip.data).read_text())["pid"]
        from . import runtime

        if runtime.is_our_process(pid, "bip"):
            import signal

            os.kill(pid, signal.SIGTERM)
            console.print(f"Stopped the BIP host (pid {pid}).")
        return
    if action == "sessions":
        for s in bip.sessions():
            console.print(f"{s['id']}  {s['status']:<10} {s['owner']:<12} {s['task'] or s['name']}  {s['url'][:80]}")
        return
    if action == "usage":
        console.print_json(_json.dumps(bip.usage()))
        return
    console.print_json(_json.dumps(bip.metrics()))


def cmd_sandbox(action: str) -> None:
    """Manage Argus' private Colima VM. Only ~/.argus/workspace is shared into it."""
    if not shutil.which("colima"):
        console.print("Colima not installed: brew install colima docker")
        return
    ws = Path(skills._cfg()["data_dir"]) / "workspace"
    before = subprocess.run(["docker", "context", "show"], capture_output=True, text=True).stdout.strip()
    if action == "start":
        subprocess.run(["colima", "start", *COLIMA_ARGS, "--mount", f"{ws}:w"])
        if before:  # colima switches the global docker context; put the user's back
            subprocess.run(["docker", "context", "use", before], capture_output=True)
        base = ["docker", "--context", sandbox.ARGUS_CONTEXT]
        ctx_dir = Path(__file__).parent.parent / "sandbox"
        want = hashlib.sha256((ctx_dir / "Dockerfile").read_bytes()).hexdigest()[:16]
        have = subprocess.run([*base, "image", "inspect", "-f", '{{ index .Config.Labels "argus.dockerfile" }}', "argus-sandbox:latest"],
                              capture_output=True, text=True).stdout.strip()
        if have != want:  # missing, or the Dockerfile changed since it was built
            console.print("Building the sandbox image…")
            subprocess.run([*base, "build", "-q", "--label", f"argus.dockerfile={want}", "-t", "argus-sandbox:latest", str(ctx_dir)])
        sandbox._context_ok.cache_clear()
        console.print(f"Sandbox VM up. Backend: {sandbox.pick_backend(skills._cfg())}")
    elif action == "stop":
        subprocess.run(["colima", "stop", "--profile", "argus"])
    else:
        subprocess.run(["colima", "status", "--profile", "argus"])


def cmd_team(rest: list[str]) -> None:
    from . import business, team

    action = rest[0] if rest else "list"
    if action == "start":
        team.serve()
    elif action == "run":
        if len(rest) < 2:
            console.print("usage: argus team run <agent> [task]")
            return
        task = business.queue_task(rest[1], " ".join(rest[2:]), source="owner") if len(rest) > 2 else None
        console.print(f"[dim]running {rest[1]}…[/]")
        r = team.run_task_now(task["id"]) if task else team.run_agent(rest[1], kind="manual")
        console.print(Panel(Markdown(r.get("report") or r.get("error") or "(no report)"), title=f"{rest[1]} · {r['status']}"))
    elif action == "run-task":
        team.run_task_now(int(rest[1]))
    elif action == "drain":
        team.drain()
    elif action == "assign":
        t = business.queue_task(rest[1], " ".join(rest[2:]), source="owner")
        console.print(f"Queued task #{t['id']} for {rest[1]}." + ("" if team.status()["running"] else " Start the team to run it: argus team start"))
    elif action == "install":
        path = team.install_service(keep_awake="--no-keep-awake" not in rest)
        console.print(f"Installed {path}. The team now runs in the background, starts at login and restarts if it crashes.")
    elif action == "uninstall":
        team.uninstall_service()
        console.print("Background service removed.")
    elif action == "stop":
        console.print("Stopped." if team.stop_background() else "The team wasn't running.")
    elif action == "logs":
        log = team._logfile()
        console.print(log.read_text()[-5000:] if log.exists() else "No log yet.")
    else:
        stt = team.status()
        console.print(f"Team: {'[green]running[/]' if stt['running'] else '[yellow]stopped[/]'}"
                      f"{' (24/7 service)' if stt['service'] else ''} · {team.runs_today()} runs today")
        t = Table("agent", "role", "schedule", "next run", "last run", box=None)
        for a in team.roster():
            last = (team.runs(a["id"], 1) or [{}])[0]
            nxt = team.next_run(a["schedule"]) if a["enabled"] else None
            t.add_row(a["id"], a["title"], a["schedule"] if a["enabled"] else "[dim]off[/]",
                      f"{nxt:%a %H:%M}" if nxt else "-", f"{last.get('started', '-')[5:16]} {last.get('status', '')}")
        console.print(t)


def cmd_outbox(rest: list[str]) -> None:
    from . import business

    if rest and rest[0] in ("approve", "reject") and len(rest) > 1:
        try:
            item = business.approve(int(rest[1])) if rest[0] == "approve" else business.reject(int(rest[1]), " ".join(rest[2:]))
            console.print(f"#{item['id']}: {item['status']} {item.get('result', '')}")
        except Exception as e:
            console.print(f"[red]{e}[/]")
        return
    pending = [i for i in business.outbox() if i["status"] == "pending"]
    if not pending:
        console.print("Nothing waiting for you.")
    for i in pending:
        p = i["payload"]
        body = p.get("body") or p.get("text") or p.get("question") or p.get("args") or p.get("summary") or ""
        console.print(Panel(str(body)[:1500], title=f"#{i['id']} {i['kind']} from {i['agent']}: {i['title']}"
                            + (" [yellow](after external content)[/]" if i["tainted"] else "")))
    if pending:
        console.print("argus outbox approve <id>   ·   argus outbox reject <id> [feedback]")


SUBCOMMANDS = {"bip", "browser", "skills", "mcp", "team", "outbox", "leads", "sandbox", "learn", "unlearn", "notes", "profile", "memory", "forget", "brief", "doctor", "audit", "rotate-key", "wipe"}


def cmd_skills(rest: list[str]) -> None:
    """argus skills [list|install|update|off <name>|on <name>]"""
    from . import agentskills

    action = rest[0] if rest else "list"
    if action in ("install", "sync", "update"):
        commit = agentskills.latest_commit() if action == "update" else agentskills.PIN
        info = agentskills.sync(commit)
        console.print(f"Installed {len(info['installed'])} skills at {commit[:7]}: {', '.join(info['installed'])}")
        if info["skipped"]:
            console.print("Not installed: " + ", ".join(f"{k} ({v})" for k, v in info["skipped"].items()))
    elif action in ("on", "off") and len(rest) > 1:
        agentskills.set_enabled(rest[1], action == "on")
        console.print(f"{rest[1]}: {action}")
    else:
        items = agentskills.catalog(include_disabled=True)
        if not items:
            console.print("No skills installed. Run: argus skills install")
        for x in items:
            console.print(f"{'●' if x['enabled'] else '○'} {x['name']:<24} {x['source']:<9} {x['description'][:90]}")


def _mcp_login(name: str) -> dict:
    """Sign in to a remote app from the terminal: a one-time listener on this computer receives the callback."""
    import http.server
    import threading
    import urllib.parse
    import webbrowser

    from . import mcpclient

    result: dict = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            u = urllib.parse.urlparse(self.path)
            q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
            if u.path != mcpclient.CALLBACK_PATH or "state" not in q:
                self.send_response(404)
                self.end_headers()
                return
            try:
                result["server"] = mcpclient.finish_sign_in(q["state"], q.get("code", ""), q.get("iss", ""), q.get("error", ""))
                body = "Signed in. You can close this tab and go back to the terminal."
            except ValueError as e:
                result["error"] = str(e)
                body = f"Sign-in didn't work: {e}"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        start = mcpclient.start_sign_in(name, f"http://127.0.0.1:{srv.server_port}{mcpclient.CALLBACK_PATH}")
        if start.get("url"):
            console.print(f"Opening {name}'s sign-in page in your browser. If it doesn't open, visit:\n{start['url']}")
            webbrowser.open(start["url"])
            flow = mcpclient._FLOWS.get(name)
            if flow:
                flow.done.wait(mcpclient.SIGNIN_TIMEOUT + 60)
        if result.get("error"):
            raise ValueError(result["error"])
        return mcpclient.public(mcpclient.get_server(name))
    finally:
        srv.shutdown()


def cmd_mcp(rest: list[str]) -> None:
    """argus mcp [list | add <name> -- <command> [args...] | add <name> <https-url> | import <file.json> |
    check <name> | login <name> | logout <name> | tools <name> | mode <name> ask|auto|read | on|off <name> |
    remove <name>]"""
    from . import mcpclient

    action = rest[0] if rest else "list"
    arg = rest[1] if len(rest) > 1 else ""

    def show(v):
        state = ("sign-in needed" if v.get("needs_signin") else f"error: {v['error']}" if v.get("error")
                 else f"{sum(t['on'] for t in v['tools'])}/{len(v['tools'])} tools")
        where = v.get("url") or " ".join([v.get("command", "")] + v.get("args", []))
        console.print(f"{'●' if v['enabled'] else '○'} {v['name']:<16} {v['mode']:<5} {state:<14} {where[:70]}")

    try:
        if action == "add" and arg:
            more = rest[2:]
            if more and more[0] == "--":
                more = more[1:]
            if not more:
                raise ValueError("Usage: argus mcp add <name> -- <command> [args...]   or   argus mcp add <name> <https-url>")
            spec = {"name": arg, "url": more[0]} if re.match(r"^https?://", more[0]) else {"name": arg, "command": more[0], "args": more[1:]}
            name = mcpclient.save_server(spec)["name"]
            console.print(f"Added {name}; connecting…")
            show(mcpclient.refresh(name))
        elif action == "import" and arg:
            for spec in mcpclient.parse_config(Path(arg).expanduser().read_text()):
                show(mcpclient.refresh(mcpclient.save_server(spec)["name"]))
        elif action in ("check", "refresh") and arg:
            show(mcpclient.refresh(arg))
        elif action == "login" and arg:
            show(_mcp_login(arg))
        elif action == "logout" and arg:
            show(mcpclient.sign_out(arg))
        elif action == "tools" and arg:
            v = mcpclient.public(mcpclient.get_server(arg) or {"name": arg})
            for t in v["tools"]:
                console.print(f"{'●' if t['on'] else '○'} {t['argus_name']:<44} {'reads' if t['read_only'] else 'asks '} {t['description'][:60]}")
        elif action == "mode" and arg and len(rest) > 2:
            if rest[2] not in mcpclient.MODES:
                raise ValueError("mode is one of: ask, auto, read")
            mcpclient.update_server(arg, mode=rest[2])
            console.print(f"{arg}: {rest[2]}")
        elif action in ("on", "off") and arg:
            mcpclient.update_server(arg, enabled=action == "on")
            console.print(f"{arg}: {action}")
        elif action == "remove" and arg:
            console.print(f"Removed {arg}" if mcpclient.remove_server(arg) else f"No server called {arg}")
        else:
            items = mcpclient.servers()
            if not items:
                console.print("No apps connected. Add one: argus mcp add notion -- npx -y @notionhq/notion-mcp-server")
            for x in items:
                show(mcpclient.public(x))
    except (ValueError, OSError) as e:
        console.print(f"[red]{e}[/red]")
    finally:
        mcpclient.close()


def main(argv: list[str] | None = None) -> None:
    from . import runtime

    runtime.utf8_console()
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in SUBCOMMANDS:
        skills.configure(load_config())
        cmd, rest = argv[0], argv[1:]
        if cmd == "team":
            cmd_team(rest)
        elif cmd == "skills":
            cmd_skills(rest)
        elif cmd == "mcp":
            cmd_mcp(rest)
        elif cmd == "outbox":
            cmd_outbox(rest)
        elif cmd == "leads":
            from . import business

            console.print(business.crm_find(" ".join(rest), limit=50))
        elif cmd == "sandbox":
            cmd_sandbox(rest[0] if rest else "status")
        elif cmd == "browser":
            cmd_browser(rest)
        elif cmd == "bip":
            cmd_bip(rest)
        elif cmd == "learn":
            for t in rest or ["."]:
                cmd_learn(t)
        elif cmd == "unlearn":
            console.print(f"removed {skills.personal().kb_remove(str(Path(rest[0]).expanduser().resolve()) if rest and not rest[0].startswith('http') else rest[0])} passages")
        elif cmd == "notes":
            if rest:
                console.print(skills.search_my_notes(" ".join(rest)))
            else:
                for s, n in skills.personal().kb_sources().items():
                    console.print(f"{n:5d}  {s}")
        elif cmd == "profile":
            cmd_profile(rest)
        elif cmd == "memory":
            console.print(skills.recall(" ".join(rest)))
        elif cmd == "forget":
            console.print(skills.forget(int(rest[0])) if rest and rest[0].isdigit() else "usage: argus forget <id>")
        elif cmd == "brief":
            agent = Agent(approver=tty_approver)
            run_turn(agent, brief_prompt())
            agent.save()
        elif cmd == "doctor":
            sys.exit(cmd_doctor())
        elif cmd == "audit":
            n = int(rest[rest.index("-n") + 1]) if "-n" in rest else 30
            cmd_audit("--verify" in rest, n)
        elif cmd == "rotate-key":
            console.print(f"Re-encrypted {skills.store().rotate_key()} files with a new key.")
        elif cmd == "wipe":
            cmd_wipe()
        return

    ap = argparse.ArgumentParser(prog="argus", description="Argus, the all-seeing assistant: runs on Claude Code, any API, or a local LLM.",
                                 epilog="Subcommands: " + ", ".join(sorted(SUBCOMMANDS)))
    ap.add_argument("prompt", nargs="*", help="one-shot question (omit for interactive chat)")
    ap.add_argument("-m", "--model", help="LiteLLM model string or 'claude-code[/model]'")
    ap.add_argument("-p", "--persona")
    ap.add_argument("-t", "--think", action="store_true", default=None, help="enable Think mode")
    ap.add_argument("-f", "--file", action="append", default=[], help="attach file/image (repeatable)")
    ap.add_argument("-q", "--quiet", action="store_true", help="hide tool activity")
    ap.add_argument("-y", "--yes", action="store_true", help="approve 'ask' tools without prompting (still sandboxed)")
    ap.add_argument("--deep", action="store_true", help="answer using DeepSearch")
    args = ap.parse_args(argv)

    approver = (lambda *a: True) if args.yes else tty_approver
    agent = Agent(model=args.model, persona=args.persona, think=args.think, approver=approver)
    if args.prompt or not sys.stdin.isatty():
        q = " ".join(args.prompt) or sys.stdin.read()
        if args.deep:
            q = f"Use deep_search to research this thoroughly, then give a well-structured, cited answer: {q}"
        q, files = _attachments(q)
        run_turn(agent, q, files + args.file, show_tools=not args.quiet)
        agent.save()
    else:
        interactive(agent)


if __name__ == "__main__":
    main()
