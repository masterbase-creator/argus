"""Self-Improving Skill Factory: Argus writes, tests and improves its own skills, always as drafts you approve.

Where a skill comes from:
- a finished run ("Save as skill" on a report): the job, the tools it used and the result become a reusable
  procedure;
- a browser recording (BIP): the recorded steps become a procedure with the steps saved alongside;
- a description you type, with examples;
- an existing skill plus feedback (your 👎 notes, a failure): a new version that fixes it.

Every draft is an Agent Skill (a SKILL.md, plus a Python helper and a test when the job has logic to check). The
test runs in the offline sandbox, then the draft waits in Approvals. Approving installs it as one of your own skills
(Agent Skills on the Team page); every version is kept, so an improvement can be compared or rolled back. Repeated
jobs are spotted and suggested.
"""

from __future__ import annotations

import json
import re
from datetime import datetime

from . import agentskills, business, reports, sandbox, security, skills

KEY = "skill_drafts"
MAX_DRAFTS = 100
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")

SKILL_PROMPT = """Write an Agent Skill: a reusable procedure an AI assistant follows to do this kind of job again.
Reply with JSON only:
{{"name": "lowercase-hyphenated-name",
  "description": "one sentence: what it does and WHEN to use it (this is how the assistant finds it)",
  "instructions": "markdown: when to use it, inputs to ask for, numbered steps (name the tools to use), what a good result looks like, pitfalls",
  "script": "optional Python helper with pure functions for any calculation, parsing or formatting the job needs; empty if none",
  "test": "Python test code that calls the script's functions with realistic examples and asserts the results; empty if no script"}}

Rules: the script must not use the network or files outside its folder; the test is appended after the script and
run with plain python (no pytest), so use assert statements. Never include secrets, personal data or email
addresses from the examples. Keep instructions under 500 words.

{source}
"""


class FactoryError(ValueError):
    pass


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _data() -> dict:
    return skills.store().get(KEY, {}) or {}


def drafts() -> list[dict]:
    return sorted(_data().get("items", {}).values(), key=lambda d: -d["id"])


def get(did) -> dict:
    d = _data().get("items", {}).get(str(did))
    if not d:
        raise FactoryError(f"no skill draft #{did}")
    return d


def _update(did, fn):
    def upd(data):
        d = data.get("items", {}).get(str(did))
        if not d:
            raise FactoryError(f"no skill draft #{did}")
        fn(d)
        d["updated"] = _now()
        return dict(d)

    return skills.store().update(KEY, upd, {})


# --------------------------------------------------------------------------- generating

def _slug(s: str) -> str:
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", str(s or "").lower())).strip("-")[:60] or "my-skill"


def _files(spec: dict, extra: dict | None = None) -> dict:
    name, desc = _slug(spec.get("name")), business._one_line(spec.get("description") or "", 300)
    if not desc:
        raise FactoryError("the draft has no description")
    body = str(spec.get("instructions") or "").strip()
    script, test = str(spec.get("script") or "").strip(), str(spec.get("test") or "").strip()
    if script:
        body += "\n\n## Helper\n\n`scripts/helper.py` has tested functions for this job; run it with run_python " \
                "(read it first with read_skill_file)."
    files = {"SKILL.md": f"---\nname: {name}\ndescription: {json.dumps(desc)}\n---\n\n# {name}\n\n{body}\n"}
    if script:
        files["scripts/helper.py"] = script + "\n"
    if test:
        files["tests/test_helper.py"] = test + "\n"
    for k, v in (extra or {}).items():
        files[k] = v
    for path, text in files.items():
        if security.find_secret(text):
            raise FactoryError(f"the draft's {path} contains something that looks like a secret; not saved")
    return files


def _generate(source: str) -> dict:
    raw = skills.helper_llm(SKILL_PROMPT.format(source=source[:14000]), kind="write", max_tokens=3500)
    if not raw:
        raise FactoryError("no model available to write the skill (connect a brain or set a helper model)")
    m = re.search(r"\{.*\}", raw, re.S)
    try:
        spec = json.loads(m.group(0)) if m else {}
    except ValueError:
        spec = {}
    if not spec.get("instructions"):
        raise FactoryError("the model didn't return a usable skill; try again or describe the job more")
    return spec


def _new(spec: dict, origin: dict, reason: str, extra: dict | None = None, name: str = "") -> dict:
    files = _files({**spec, "name": name or spec.get("name")}, extra)
    sk_name = _slug(name or spec.get("name"))

    def add(data):
        data.setdefault("next", 1)
        items = data.setdefault("items", {})
        if len(items) >= MAX_DRAFTS:
            for k in sorted(items, key=lambda k: items[k]["updated"])[:10]:
                if items[k]["status"] != "waiting":
                    items.pop(k)
        did = data["next"]
        data["next"] += 1
        d = {"id": did, "name": sk_name, "description": business._one_line(spec.get("description"), 300),
             "origin": origin, "status": "draft", "versions": [], "created": _now(), "updated": _now()}
        d["versions"].append({"v": 1, "files": files, "reason": reason[:300], "created": _now(), "test": None})
        items[str(did)] = d
        return d

    d = skills.store().update(KEY, add, {})
    test(d["id"])
    return get(d["id"])


def from_text(description: str, examples: str = "", name: str = "") -> dict:
    description = business._clean(description, 4000)
    if len(description) < 15:
        raise FactoryError("describe the job the skill should do")
    src = f"The job:\n{description}\n" + (f"\nExamples (inputs and the results wanted):\n{examples[:4000]}\n" if examples else "")
    return _new(_generate(src), {"kind": "text"}, "Written from your description", name=name)


def from_run(run_id: str) -> dict:
    r = reports.get(run_id)
    if not r:
        raise FactoryError("no such report")
    task = next((t for t in business.tasks() if t["id"] == r.get("task_id")), None)
    steps = "\n".join(f"- {s['name']}({s.get('args', '')[:200]})" for s in (r.get("steps") or [])[:40])
    src = (f"A teammate ({r['agent']}) finished this job; turn it into a skill so it can be done the same way next "
           f"time.\n\nThe job:\n{(task or {}).get('text') or r.get('title') or '(scheduled routine)'}\n\nThe tool calls it made:\n"
           f"{steps or '(none)'}\n\n" + security.wrap_untrusted((r.get("report") or "")[:6000], "its report"))
    return _new(_generate(src), {"kind": "run", "ref": run_id, "agent": r["agent"]}, f"Saved from a run by {r['agent']}")


def from_recording(session_id: str) -> dict:
    from .bip.client import Client

    events = Client("owner").events(session_id)
    steps = []
    for e in events:
        act = str(e.get("action") or "")
        if not e.get("ok", True) or not (act in ("open", "click", "type", "select", "press", "scroll", "back", "wait",
                                                  "click_xy") or act.startswith("human_")):
            continue
        t = e.get("target") or {}
        steps.append({"action": act, "url": e.get("url_after") or (e.get("args") or {}).get("url", ""),
                      "target": {k: t.get(k) for k in ("role", "name", "type") if t.get(k)},
                      "text": "" if t.get("password") else str((e.get("args") or {}).get("text", ""))[:200]})
    if not steps:
        raise FactoryError("that recording has no completed steps")
    lines = "\n".join(f"{i}. {s['action']} {json.dumps(s['target'])} {s['text'] and repr(s['text'])} -> {s['url']}"
                      for i, s in enumerate(steps[:60], 1))
    src = ("Turn this recorded browser session into a skill: a procedure for doing the same thing again with the "
           "browser_session tool (open, snapshot, click, type...), adapting to small page changes. The exact steps are "
           f"also saved as steps.json.\n\nRecorded steps:\n{lines}")
    spec = _generate(src)
    spec["script"], spec["test"] = "", ""  # a browser procedure: nothing to unit test
    extra = {"steps.json": json.dumps({"session": session_id, "steps": steps}, indent=1)}
    return _new(spec, {"kind": "recording", "ref": session_id}, "Saved from a browser recording", extra)


def improve(name: str, feedback: str = "") -> dict:
    """A new version of an installed skill, from your feedback (and recent 👎 notes)."""
    sk = agentskills.get(name)
    if not sk:
        raise FactoryError(f"no installed skill {name!r}")
    try:
        current = agentskills.read_skill_file(name, "SKILL.md")
    except Exception:
        current = ""
    notes = [p for p in skills.personal().preferences() if not p.get("good")][-8:]
    fb = feedback.strip() or "\n".join(f"- {p.get('note') or ''} (on: {p.get('excerpt', '')[:150]})" for p in notes)
    if not fb.strip():
        raise FactoryError("say what should be better (or leave 👎 feedback with a note in chat first)")
    src = (f"Improve this existing skill. Keep its name ({name}) and what works; fix what the feedback says.\n\n"
           f"Current SKILL.md:\n{current[:8000]}\n\nFeedback:\n{fb[:3000]}")
    spec = _generate(src)
    existing = next((d for d in drafts() if d["name"] == name), None)
    if existing:  # another version of the same draft: the history stays together
        files = _files({**spec, "name": name})

        def add(d):
            d["versions"].append({"v": len(d["versions"]) + 1, "files": files, "reason": f"Improved: {fb[:200]}",
                                  "created": _now(), "test": None})
            d["status"] = "draft"

        _update(existing["id"], add)
        test(existing["id"])
        return get(existing["id"])
    return _new(spec, {"kind": "improve", "ref": name}, f"Improved: {fb[:200]}", name=name)


# --------------------------------------------------------------------------- testing, approving, installing

def test(did: int, version: int = 0) -> dict:
    d = get(did)
    v = d["versions"][version - 1] if version else d["versions"][-1]
    script, tst = v["files"].get("scripts/helper.py", ""), v["files"].get("tests/test_helper.py", "")
    if not tst:
        result = {"status": "none", "output": "No test: this skill is a procedure, with no code to check.", "at": _now()}
    else:
        cfg = skills._cfg()
        code = f"{script}\n\n# ---- test ----\n{tst}\n\nprint('ALL TESTS PASSED')\n"
        try:
            rc, out, backend = sandbox.run(code, "python", skills._workspace() / "skill-tests", cfg)
        except Exception as e:
            rc, out, backend = 1, f"{type(e).__name__}: {e}", "?"
        status = "passed" if rc == 0 and "ALL TESTS PASSED" in out else ("not_run" if rc == 126 else "failed")
        result = {"status": status, "output": security.redact(out)[-3000:], "backend": backend, "at": _now()}

    def upd(x):
        x["versions"][(version or len(x["versions"])) - 1]["test"] = result

    return _update(did, upd)


def submit(did: int) -> dict:
    """Send the latest version to Approvals. Approving there installs it."""
    d = get(did)
    v = d["versions"][-1]
    t = (v.get("test") or {}).get("status", "none")
    if t == "failed":
        raise FactoryError("its test fails; fix it (improve it, or edit the draft) before sending it for approval")
    item = business.outbox_add("skill", f"New skill: {d['name']} (v{v['v']})",
                               {"draft": d["id"], "version": v["v"], "name": d["name"], "description": d["description"],
                                "test": t, "files": sorted(v["files"]), "skill_md": v["files"]["SKILL.md"][:6000],
                                "manual": True}, agent="chief", tainted=d["origin"].get("kind") in ("run", "recording"))
    _update(did, lambda x: x.update(status="waiting", outbox=item["id"]))
    return item


def install(did: int, version: int = 0) -> dict:
    """Install a version as one of your own skills (called when you approve it)."""
    d = get(did)
    v = d["versions"][version - 1] if version else d["versions"][-1]
    sk = agentskills.add_custom(d["name"], {k: t.encode() for k, t in v["files"].items()})
    _update(did, lambda x: x.update(status="installed", installed=v["v"], installed_at=_now()))
    return sk


def reject(did: int) -> dict:
    return _update(did, lambda x: x.update(status="rejected"))


def edit(did: int, path: str, text: str) -> dict:
    """You edit a file of the draft: that's a new version, tested again."""
    d = get(did)
    files = dict(d["versions"][-1]["files"])
    if path not in files and path not in ("scripts/helper.py", "tests/test_helper.py"):
        raise FactoryError("you can edit SKILL.md, scripts/helper.py and tests/test_helper.py")
    if security.find_secret(text):
        raise FactoryError("that looks like it contains a secret")
    files[path] = text[:60000]

    def add(x):
        x["versions"].append({"v": len(x["versions"]) + 1, "files": files, "reason": f"You edited {path}",
                              "created": _now(), "test": None})
        x["status"] = "draft"

    _update(did, add)
    return test(did)


def delete(did: int) -> None:
    skills.store().update(KEY, lambda data: data.get("items", {}).pop(str(did), None), {})


# --------------------------------------------------------------------------- suggestions

def _words(t: str) -> set:
    return {w for w in re.findall(r"[a-z]{4,}", t.lower())} - {"this", "that", "with", "from", "your", "have", "please"}


def suggestions(limit: int = 6) -> list[dict]:
    """Jobs you've given the team three or more times: candidates for a skill."""
    done = [t for t in business.tasks() if t["source"] == "owner" and t["status"] == "done" and t.get("run_id")]
    have = {d["origin"].get("ref") for d in drafts()}
    groups: list[list[dict]] = []
    for t in reversed(done[-300:]):
        w = _words(t["text"][:400])
        if len(w) < 3:
            continue
        for g in groups:
            gw = _words(g[0]["text"][:400])
            if len(w & gw) / max(1, len(w | gw)) >= 0.5:
                g.append(t)
                break
        else:
            groups.append([t])
    out = []
    for g in sorted(groups, key=len, reverse=True):
        if len(g) >= 3 and g[0]["run_id"] not in have:
            out.append({"text": g[0]["text"][:200], "times": len(g), "agent": g[0]["agent"], "run_id": g[0]["run_id"]})
    return out[:limit]


# --------------------------------------------------------------------------- agent tool

@skills.skill
def draft_skill(what: str, examples: str = "") -> str:
    """Draft a new reusable Agent Skill for a job the owner wants done the same way again. It's written, tested in the
    sandbox and put in the owner's Approvals; nothing is installed until the owner approves.

    what: the job, step by step if you know it, and when it should be used
    examples: optional inputs and the results wanted, to test it with
    """
    try:
        d = from_text(what, examples)
        submit(d["id"])
    except (FactoryError, business.BusinessError) as e:
        return f"Not drafted: {e}"
    t = (d["versions"][-1].get("test") or {}).get("status")
    return f"Skill draft #{d['id']} \"{d['name']}\" written (test: {t}) and waiting for the owner's approval."


FACTORY_TOOLS = ["draft_skill"]
