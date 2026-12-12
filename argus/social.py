"""Finding clients online and talking to them: Reddit, Hacker News, X and Facebook/Instagram, plus Stripe payment links.

Reddit works with no account at all for finding posts (Reddit's public JSON, with its RSS feed as a fallback), so
you don't need F5Bot: the Community Scout runs your watch list (Team > Company > "Watch for") every couple of hours,
remembers what it has seen, and ranks new posts by buying intent before a model reads them. Connect a Reddit app
to reply from your account.

Hard limits (whatever the authority level, see SECURITY.md row 20):
  * Reddit: at most `daily_replies` replies a day (default 5), at most 2 per subreddit a day, never twice in one
    thread, at most one link per reply. Replies that contain a link always wait for you.
  * X: at most `daily_posts` posts a day (default 15). Replies go out automatically only to people who mentioned
    you or are in your conversation; replies to anyone else wait for you. DMs only to people who wrote to you first.
  * Facebook/Instagram: Messenger replies only within 24 hours of the person's last message (Meta's rule), at most
    `daily_posts` actions a day.
  * Stripe payment links always wait for you: money is never automatic.
  * Everything read from these sites was written by strangers and is fenced as untrusted ("net" tools).

Tokens never reach a model; the calls go only to fixed hosts (reddit.com, oauth.reddit.com, hn.algolia.com,
api.x.com, graph.facebook.com, api.stripe.com).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import re
import secrets
import time
import urllib.parse
from datetime import date, datetime, timedelta

from . import business, connectors, security
from .connectors import ConnectorError, _err, _http, conf
from .skills import skill, store

UA = "macos:argus-team:1.0 (personal assistant; by /u/{user})"
REDDIT = "https://www.reddit.com"
REDDIT_OAUTH = "https://oauth.reddit.com"
X_API = "https://api.x.com"
GRAPH = "https://graph.facebook.com/v23.0"
INTENT_PHRASES = {
    "looking for": 18, "recommend": 14, "recommendation": 14, "suggestions": 10, "any suggestions": 12, "alternative to": 16,
    "alternatives": 10, "anyone know": 10, "anyone used": 10, "best way to": 8, "best tool": 14, "best app": 12,
    "what do you use": 12, "need help": 10, "help me": 6, "hire": 14, "hiring": 12, "freelancer": 14, "agency": 10,
    "consultant": 14, "developer for": 12, "who can": 10, "budget": 12, "willing to pay": 22, "pay for": 14, "quote": 10,
    "struggling": 10, "frustrated": 8, "fed up": 8, "switching from": 14, "replace": 8, "how do i": 6, "how do you": 6,
    "is there a": 10, "is there any": 10, "tool for": 12, "software for": 12, "service for": 12, "dm me": 12,
}


def _flat(text) -> str:
    return re.sub(r"\s+", " ", text or "")


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _count_today(key: str, extra: str = "") -> int:
    today = date.today().isoformat()
    return sum(1 for e in (store().get(key, []) or []) if e.get("day") == today and (not extra or e.get("tag") == extra))


def _log(key: str, **entry) -> None:
    def upd(items):
        items.append({"day": date.today().isoformat(), "ts": _now(), **entry})
        cutoff = (date.today() - timedelta(days=40)).isoformat()
        items[:] = [e for e in items if e.get("day", "") >= cutoff]

    store().update(key, upd, [])


def _limit(name: str, key: str, default: int) -> int:
    try:
        return max(0, min(int(conf(name).get(key) or default), 200))
    except ValueError:
        return default


def intent_score(title: str, body: str = "") -> int:
    """A cheap first pass (no model): how much does this read like someone looking for a solution?"""
    t = f"{title} {body}".lower()
    score = sum(w for p, w in INTENT_PHRASES.items() if p in t)
    if "?" in title:
        score += 10
    if re.search(r"\$\s?\d|\d+\s?(usd|eur|€|£)|per month|/mo\b", t):
        score += 10
    return max(0, min(100, score))


STOP = {"the", "and", "for", "with", "you", "your", "are", "any", "can", "how", "what", "who", "that", "this", "from", "have",
        "has", "was", "not", "but", "out", "get", "need", "want", "looking", "anyone", "some", "best", "good", "into", "about"}


def relevant(phrase: str, title: str, body: str = "") -> bool:
    """Reddit's newest-first search matches loosely; keep posts that contain most of the phrase's real words."""
    words = [w for w in re.findall(r"[a-z0-9]+", phrase.lower().replace("\"", " ")) if len(w) > 2 and w not in STOP
             and w not in ("or", "and")]
    if not words:
        return True
    text = f"{title} {body}".lower()
    hits = sum(1 for w in words if re.search(r"\b" + re.escape(w[:max(4, len(w) - 2)]), text))  # "consultants" ~ "consultant"
    return hits >= max(1, round(len(words) * 0.6))


def _watch_terms() -> tuple[list[str], list[str]]:
    c = business.company()
    kws = [k.strip() for k in re.split(r"[\n;]+", c.get("watch_keywords", "")) if k.strip()][:20]
    subs = [s.strip().removeprefix("r/").removeprefix("/r/") for s in re.split(r"[\s,]+", c.get("watch_subreddits", ""))
            if re.fullmatch(r"(/?r/)?[A-Za-z0-9_]{2,21}", s.strip())][:30]
    return kws, subs


# =========================================================================== Reddit

_tokens: dict[str, tuple[str, float]] = {}


def _reddit_user() -> str:
    return conf("reddit").get("username") or "argus-user"


def reddit_token() -> str | None:
    """An OAuth token: your account's (after Sign in with Reddit) or app-only (read) if only the app is set."""
    c = conf("reddit")
    if not (c.get("client_id") and c.get("client_secret")):
        return None
    mode = "user" if c.get("refresh_token") else "app"
    cached = _tokens.get(mode)
    if cached and cached[1] > time.time() + 60:
        return cached[0]
    data = ({"grant_type": "refresh_token", "refresh_token": c["refresh_token"]} if mode == "user"
            else {"grant_type": "client_credentials"})
    r = _http("POST", REDDIT + "/api/v1/access_token", {"User-Agent": UA.format(user=_reddit_user())},
              auth=(c["client_id"], c["client_secret"]), data=data)
    if r.status_code >= 400 or "access_token" not in r.json():
        raise ConnectorError(f"Reddit sign-in failed: {_err(r)}")
    j = r.json()
    security.register_secret(j["access_token"])
    _tokens[mode] = (j["access_token"], time.time() + int(j.get("expires_in", 3600)))
    return j["access_token"]


def reddit_get(path: str, params: dict | None = None) -> dict | list:
    """GET from Reddit: OAuth if an app is set up, otherwise the public JSON (no account needed)."""
    params = {**(params or {}), "raw_json": 1}
    token = None
    try:
        token = reddit_token()
    except ConnectorError:
        token = None
    if token:
        r = _http("GET", REDDIT_OAUTH + path, {"Authorization": f"bearer {token}", "User-Agent": UA.format(user=_reddit_user())},
                  params=params)
    else:
        r = _http("GET", REDDIT + path.rstrip("/") + ".json", {"User-Agent": UA.format(user=_reddit_user())}, params=params)
    if r.status_code == 429:
        raise ConnectorError("Reddit is rate-limiting us right now; try again in a few minutes. (Connecting a Reddit app "
                             "in Connections gives a much higher limit.)")
    if r.status_code >= 400:
        raise ConnectorError(f"Reddit {_err(r)}")
    return r.json()


NO_ANON = ("Reddit refused to answer without an account (since 2025 it blocks most apps that don't sign in). Connect a "
           "free Reddit app in Connections (two minutes) for reliable search and replies.")


def _rss_search(query: str, subs: list[str]) -> list[dict]:
    """Fallback when Reddit's JSON refuses us: the public RSS search feed."""
    from defusedxml import ElementTree

    path = (f"/r/{'+'.join(subs)}/search.rss" if subs else "/search.rss")
    r = _http("GET", REDDIT + path, {"User-Agent": UA.format(user=_reddit_user())},
              params={"q": query, "sort": "new", "t": "week", **({"restrict_sr": "on"} if subs else {})})
    if r.status_code >= 400:
        raise ConnectorError(f"Reddit {_err(r)}")
    ns = {"a": "http://www.w3.org/2005/Atom"}
    out = []
    for e in ElementTree.fromstring(r.content).findall("a:entry", ns):
        link = (e.find("a:link", ns).get("href") if e.find("a:link", ns) is not None else "")
        m = re.search(r"/r/([^/]+)/comments/([a-z0-9]+)/", link)
        if not m:
            continue
        body = re.sub(r"<[^>]+>", " ", html.unescape((e.findtext("a:content", "", ns) or "")))
        out.append({"id": m[2], "subreddit": m[1], "title": e.findtext("a:title", "", ns), "author":
                    (e.findtext("a:author/a:name", "", ns) or "").removeprefix("/u/"), "selftext": re.sub(r"\s+", " ", body)[:3000],
                    "permalink": urllib.parse.urlparse(link).path, "created_utc": _iso_ts(e.findtext("a:updated", "", ns)),
                    "num_comments": None, "score": None})
    return out


def _iso_ts(s: str) -> float:
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return time.time()


def _posts(listing) -> list[dict]:
    children = (listing or {}).get("data", {}).get("children", []) if isinstance(listing, dict) else []
    return [c["data"] for c in children if c.get("kind") == "t3"]


def search_posts(query: str, subs: list[str] | None = None, days: int = 7, limit: int = 25) -> list[dict]:
    subs = subs or []
    t = "day" if days <= 1 else "week" if days <= 7 else "month" if days <= 31 else "year"
    params = {"q": query, "sort": "new", "t": t, "limit": max(1, min(limit, 100)), "type": "link"}
    try:
        if subs:
            posts = _posts(reddit_get(f"/r/{'+'.join(subs)}/search", {**params, "restrict_sr": 1}))
        else:
            posts = _posts(reddit_get("/search", params))
    except ConnectorError as e:
        if "rate-limiting" in str(e) or "403" in str(e):
            try:
                posts = _rss_search(query, subs)
            except ConnectorError:
                raise ConnectorError(NO_ANON) from None
        else:
            raise
    cutoff = time.time() - days * 86400
    return [p for p in posts if (p.get("created_utc") or 0) >= cutoff and not p.get("over_18")]


def _post_line(p: dict, intent: int | None = None) -> str:
    age_h = max(0, int((time.time() - (p.get("created_utc") or time.time())) / 3600))
    age = f"{age_h}h" if age_h < 48 else f"{age_h // 24}d"
    body = re.sub(r"\s+", " ", p.get("selftext") or "").strip()
    stats = " · ".join(x for x in [f"{p['score']} pts" if p.get("score") is not None else "",
                                    f"{p['num_comments']} comments" if p.get("num_comments") is not None else ""] if x)
    return (f"- [{p.get('id')}] r/{p.get('subreddit')} · u/{p.get('author')} · {age} ago" + (f" · {stats}" if stats else "")
            + (f" · intent≈{intent}" if intent is not None else "") + f"\n  {p.get('title', '')}\n  "
            + (f"{body[:400]}{'…' if len(body) > 400 else ''}\n  " if body else "") + f"https://www.reddit.com{p.get('permalink', '')}")


@skill
def reddit_search(query: str, subreddits: str = "", days: int = 7, limit: int = 20) -> str:
    """Search recent Reddit posts (no account needed). Use Reddit search syntax: quotes for phrases, OR, title:word.

    Args:
        query: what people would write, e.g. "looking for" (crm OR "client management") clinic
        subreddits: optional, comma separated, e.g. "smallbusiness, Entrepreneur"
        days: how far back (1-365)
        limit: maximum posts (max 50)
    """
    subs = [s.strip().removeprefix("r/") for s in subreddits.split(",") if s.strip()]
    try:
        posts = search_posts(query, subs, max(1, min(int(days), 365)), 100)
    except ConnectorError as e:
        if str(e) != NO_ANON:
            return str(e)
        return _reddit_via_web(query, subs, days, str(e))
    if not re.search(r'\bOR\b|"|title:|selftext:', query):  # plain words: drop loose matches
        posts = [p for p in posts if relevant(query, p.get("title", ""), p.get("selftext", ""))]
    posts = posts[:max(1, min(int(limit), 50))]
    if not posts:
        return "No matching posts in that period."
    return "\n".join(_post_line(p, intent_score(p.get("title", ""), p.get("selftext", ""))) for p in posts)


def _reddit_via_web(query: str, subs: list[str], days: int, why: str) -> str:
    """Without a Reddit account: find Reddit threads through web search instead (fewer and less fresh, but real)."""
    from . import skills

    q = re.sub(r'title:|selftext:|"', "", query)
    t = "d" if days <= 1 else "w" if days <= 7 else "m" if days <= 31 else "y"
    blocks = []
    for extra in ([" ".join(f"r/{x}" for x in subs[:3])] if subs else []) + ["reddit"]:
        found = skills.web_search(f"{q} {extra}", max_results=20, timelimit=t)
        blocks += [b.strip() for b in re.split(r"\n(?=\[\d+\])", found) if "reddit.com/r/" in b]
        if blocks:
            break
    if not blocks:
        return f"{why} A web search found no Reddit threads for that either."
    return f"({why} Meanwhile, these Reddit threads came from a web search:)\n" + "\n".join(dict.fromkeys(blocks))


@skill
def reddit_watch(limit: int = 25) -> str:
    """Run the company's Reddit watch list (Team > Company > "Watch for") and return only posts you haven't seen
    before, highest buying intent first. This is the F5Bot-style monitor: call it on every scheduled run.

    Args:
        limit: maximum new posts to return (max 50)
    """
    kws, subs = _watch_terms()
    if not kws:
        return ("No watch list yet. Ask the owner to add keywords under Team > Company > \"Watch for\" (one phrase per "
                "line, e.g. \"looking for a bookkeeper\"), and optionally subreddits.")
    seen = set(store().get("reddit_seen", []) or [])
    me = (conf("reddit").get("username") or "").lower()
    found, errors = {}, []
    for kw in kws:
        try:
            for p in search_posts(kw, subs, days=7, limit=50):
                if p["id"] in seen or p["id"] in found or (me and (p.get("author") or "").lower() == me):
                    continue
                if p.get("locked") or p.get("archived") or not relevant(kw, p.get("title", ""), p.get("selftext", "")):
                    continue
                found[p["id"]] = (intent_score(p.get("title", ""), p.get("selftext", "")), kw, p)
        except ConnectorError as e:
            errors.append(f"{kw}: {e}")
        time.sleep(0.6 if conf("reddit").get("client_id") else 7)  # public pages allow ~10 requests a minute
    ranked = sorted(found.values(), key=lambda x: (x[0], x[2].get("created_utc") or 0), reverse=True)[:max(1, min(int(limit), 50))]
    store().put("reddit_seen", (list(seen) + [p["id"] for _, _, p in ranked])[-8000:])
    head = f"{len(found)} new post(s) for {len(kws)} watch phrase(s)" + (f" in {len(subs)} subreddit(s)" if subs else "") + \
        (f"; showing the top {len(ranked)}" if len(found) > len(ranked) else "") + "."
    if errors:
        head += "\nProblems: " + "; ".join(errors[:5])
    return head + ("\n" + "\n".join(f"{_post_line(p, score)}\n  matched: {kw}" for score, kw, p in ranked) if ranked else "")


def _thing(ref: str) -> tuple[str, str, str]:
    """(post id, comment id or "", subreddit) from a URL, t3_/t1_ id or bare id."""
    ref = (ref or "").strip()
    m = re.search(r"/r/([A-Za-z0-9_]+)/comments/([a-z0-9]+)(?:/[^/]*/([a-z0-9]+))?", ref)
    if m:
        return m[2], m[3] or "", m[1]
    m = re.fullmatch(r"(t[13])_([a-z0-9]+)", ref)
    if m:
        return (m[2], "", "") if m[1] == "t3" else ("", m[2], "")
    if re.fullmatch(r"[a-z0-9]{4,10}", ref):
        return ref, "", ""
    raise ConnectorError("give a Reddit post URL, a t3_/t1_ id or a post id")


@skill
def reddit_read(post: str, comments: int = 15) -> str:
    """Read a Reddit post with its top comments, and the subreddit's rules (check them before replying).

    Args:
        post: the post URL or id
        comments: how many top comments (max 40)
    """
    try:
        pid, _, _ = _thing(post)
        if not pid:
            return "Give the post's URL, not a comment id."
        data = reddit_get(f"/comments/{pid}", {"limit": max(1, min(int(comments), 40)), "depth": 2, "sort": "top"})
        p = _posts(data[0])[0]
        lines = [f"r/{p['subreddit']} · u/{p.get('author')} · {p.get('score')} pts · {p.get('num_comments')} comments"
                 + (" · LOCKED" if p.get("locked") else "") + (" · ARCHIVED" if p.get("archived") else ""),
                 f"Title: {p.get('title')}", (p.get("selftext") or "")[:6000], "", "Top comments:"]

        def walk(children, depth=0):
            for c in children:
                if c.get("kind") != "t1":
                    continue
                d = c["data"]
                lines.append(f"{'  ' * depth}- [t1_{d['id']}] u/{d.get('author')} ({d.get('score')}): "
                             f"{_flat(d.get('body') or '')[:700]}")
                if depth < 1 and isinstance(d.get("replies"), dict):
                    walk(d["replies"]["data"]["children"], depth + 1)

        walk(data[1]["data"]["children"])
        try:
            rules = reddit_get(f"/r/{p['subreddit']}/about/rules")
            rl = [f"{i + 1}. {r.get('short_name')}: {_flat(r.get('description') or '')[:200]}"
                  for i, r in enumerate(rules.get("rules", [])[:12])]
            if rl:
                lines += ["", f"r/{p['subreddit']} rules:", *rl]
        except ConnectorError:
            pass
        replied = p["id"] in {e.get("post") for e in store().get("reddit_replies", []) or []}
        if replied:
            lines.append("\nYou have already replied in this thread: don't reply again.")
        return "\n".join(lines)
    except (ConnectorError, IndexError, KeyError, TypeError) as e:
        return f"Could not read that post: {e}"


@skill
def reddit_draft_reply(post: str, text: str, lead_id: int = 0) -> str:
    """Reply to a Reddit post or comment from the owner's account. It waits in Approvals unless the team has full
    authority (replies with a link always wait). Limits: a few replies a day, 2 per subreddit, never twice in a thread.

    Args:
        post: the post URL, or a comment id like t1_abc123 from reddit_read (to reply to that comment)
        text: the reply, in Markdown. Helpful first; disclose that you work for the company if you mention it.
        lead_id: the CRM lead this conversation is with, if any
    """
    try:
        if not connectors.ready("reddit"):
            raise ConnectorError("Reddit isn't connected for posting. Ask the owner to connect it (Connections > Reddit "
                                 "> Sign in with Reddit). You can still record the lead and suggest the reply in your report.")
        pid, cid, sub = _thing(post)
        text = business._clean(text, 6000)
        if len(text) < 20:
            raise ConnectorError("write a real reply (20+ characters)")
        links = re.findall(r"https?://", text)
        if len(links) > 1:
            raise ConnectorError("at most one link per reply")
        replies = store().get("reddit_replies", []) or []
        if pid and pid in {e.get("post") for e in replies}:
            raise ConnectorError("you've already replied in this thread")
        cap = _limit("reddit", "daily_replies", 5)
        today = sum(1 for e in replies if e.get("day") == date.today().isoformat())
        waiting = sum(1 for i in business.outbox() if i["kind"] == "reddit" and i["status"] in ("pending", "working"))
        if today + waiting >= cap:
            raise ConnectorError(f"daily Reddit reply limit reached ({cap}); change it in Connections > Reddit")
        if not sub and pid:
            info = _posts(reddit_get(f"/comments/{pid}", {"limit": 1})[0])[0]
            sub = info["subreddit"]
        in_sub = sum(1 for e in replies if e.get("day") == date.today().isoformat() and (e.get("tag") or "").lower() == (sub or "").lower()) + \
            sum(1 for i in business.outbox() if i["kind"] == "reddit" and i["status"] in ("pending", "working")
                and (i["payload"].get("subreddit") or "").lower() == (sub or "").lower())
        if sub and in_sub >= 2:
            raise ConnectorError(f"already 2 replies in r/{sub} today")
        target = f"t1_{cid}" if cid else f"t3_{pid}"
        item = business.outbox_add("reddit", f"Reddit reply in r/{sub or '?'}: {business._one_line(text.splitlines()[0], 80)}",
                                   {"thing": target, "post": pid, "subreddit": sub, "text": text, "url": post if post.startswith("http") else "",
                                    "lead_id": int(lead_id or 0), "manual": bool(links)})
    except (business.BusinessError, ConnectorError) as e:
        return f"Not drafted: {e}"
    return business.queued(item, f"Drafted as outbox item #{item['id']}. It's posted when the owner approves.")


def _reddit_post(p: dict, edits: dict) -> str:
    if isinstance(edits.get("text"), str) and edits["text"].strip():
        p["text"] = business._clean(edits["text"], 6000)
    if security.find_secret(p["text"]):
        raise ConnectorError("refused: the reply contains something that looks like a secret")
    if p.get("post") and p["post"] in {e.get("post") for e in store().get("reddit_replies", []) or []}:
        raise ConnectorError("already replied in this thread")
    token = reddit_token()
    if not token or not conf("reddit").get("refresh_token"):
        raise ConnectorError("sign in with Reddit first (Connections > Reddit)")
    r = _http("POST", REDDIT_OAUTH + "/api/comment", {"Authorization": f"bearer {token}", "User-Agent": UA.format(user=_reddit_user())},
              data={"thing_id": p["thing"], "text": p["text"], "api_type": "json"})
    j = r.json() if r.content else {}
    errs = (j.get("json") or {}).get("errors") if isinstance(j, dict) else None
    if r.status_code >= 400 or errs:
        raise ConnectorError(f"Reddit refused the reply: {errs or _err(r)}")
    things = ((j.get("json") or {}).get("data") or {}).get("things") or [{}]
    link = "https://www.reddit.com" + (things[0].get("data", {}).get("permalink") or "")
    _log("reddit_replies", post=p.get("post"), tag=p.get("subreddit", ""))
    p["url"] = link
    if p.get("lead_id"):
        _lead_note(int(p["lead_id"]), f"Replied on Reddit: {link}")
    return f"Replied on Reddit: {link}"


def _lead_note(lead_id: int, note: str) -> None:
    try:
        lead = next((x for x in business.leads() if x["id"] == lead_id), None)
        if lead:
            business.update_lead(lead_id, {"notes": note, "status": "contacted" if lead["status"] in ("new", "researched", "qualified") else ""},
                                 by="owner")
    except business.BusinessError:
        pass


def reddit_auth_url(redirect: str) -> str:
    c = conf("reddit")
    if not c.get("client_id"):
        raise ConnectorError("save the Reddit app's client id and secret first")
    state = _new_state("reddit")
    return REDDIT + "/api/v1/authorize?" + urllib.parse.urlencode(
        {"client_id": c["client_id"], "response_type": "code", "state": state, "redirect_uri": redirect,
         "duration": "permanent", "scope": "identity read submit history"})


def reddit_finish(code: str, state: str, redirect: str) -> str:
    _check_state("reddit", state)
    c = conf("reddit")
    r = _http("POST", REDDIT + "/api/v1/access_token", {"User-Agent": UA.format(user=_reddit_user())},
              auth=(c["client_id"], c["client_secret"]),
              data={"grant_type": "authorization_code", "code": code, "redirect_uri": redirect})
    j = r.json() if r.content else {}
    if r.status_code >= 400 or not j.get("refresh_token"):
        raise ConnectorError(f"Reddit didn't give a sign-in token: {j.get('error') or _err(r)}")
    security.register_secret(j["access_token"])
    me = _http("GET", REDDIT_OAUTH + "/api/v1/me", {"Authorization": f"bearer {j['access_token']}", "User-Agent": UA.format(user="argus")})
    name = me.json().get("name", "") if me.status_code < 400 else ""
    connectors.save_private("reddit", {"refresh_token": j["refresh_token"], "username": name})
    _tokens.clear()
    return name


def _test_reddit() -> str:
    c = conf("reddit")
    posts = search_posts("help", [], days=1, limit=3)
    bits = [f"Reading works ({len(posts)} test posts found)."]
    if c.get("refresh_token"):
        bits.append(f"Signed in as u/{c.get('username') or '?'}: replies are possible.")
    elif c.get("client_id"):
        bits.append("App saved. Click Sign in with Reddit to allow replies.")
    else:
        bits.append("No app connected: Argus reads Reddit's public pages. Add an app to reply and for higher limits.")
    return " ".join(bits)


# --------------------------------------------------------------------------- OAuth state (CSRF protection)

def _new_state(name: str) -> str:
    state = secrets.token_urlsafe(24)

    def upd(s):
        now = time.time()
        for k in [k for k, v in s.items() if v["ts"] < now - 900]:
            s.pop(k)
        s[state] = {"name": name, "ts": now}

    store().update("oauth_state", upd, {})
    return state


def _check_state(name: str, state: str) -> None:
    def upd(s):
        v = s.pop(state or "", None)
        return v

    v = store().update("oauth_state", upd, {})
    if not v or v["name"] != name or v["ts"] < time.time() - 900:
        raise ConnectorError("this sign-in link expired or wasn't started here; start it again from Connections")


# =========================================================================== Hacker News (read-only, no account)

@skill
def hn_search(query: str, days: int = 7, kind: str = "all", limit: int = 20) -> str:
    """Search recent Hacker News stories and comments (read-only; HN has no reply API, so suggest replies in your report).

    Args:
        query: words to find
        days: how far back (1-365)
        kind: all | story | comment | ask_hn
        limit: maximum results (max 50)
    """
    tags = {"story": "story", "comment": "comment", "ask_hn": "ask_hn"}.get(kind, "(story,comment)")
    since = int(time.time() - max(1, min(int(days), 365)) * 86400)
    r = _http("GET", "https://hn.algolia.com/api/v1/search_by_date", {},
              params={"query": query, "tags": tags, "numericFilters": f"created_at_i>{since}",
                      "hitsPerPage": max(1, min(int(limit), 50))})
    if r.status_code >= 400:
        return f"Hacker News search failed: {_err(r)}"
    hits = r.json().get("hits", [])
    if not hits:
        return "No matching stories or comments."
    out = []
    for h in hits:
        text = re.sub(r"<[^>]+>", " ", html.unescape(h.get("comment_text") or h.get("story_text") or ""))
        text = re.sub(r"\s+", " ", text).strip()
        title = h.get("title") or h.get("story_title") or ""
        out.append(f"- {h.get('created_at', '')[:10]} · {h.get('author')} · {'comment on: ' if h.get('comment_text') else ''}{title}\n"
                   f"  {text[:400]}{'…' if len(text) > 400 else ''}\n  https://news.ycombinator.com/item?id={h.get('objectID')}"
                   + (f" · intent≈{intent_score(title, text)}" if text else ""))
    return "\n".join(out)


# =========================================================================== X (OAuth 1.0a user context)

def _x_keys() -> dict:
    c = conf("x")
    if not all(c.get(k) for k in ("api_key", "api_secret", "access_token", "access_secret")):
        raise ConnectorError("X isn't connected. Ask the owner to connect it (Connections > X).")
    return c


def _pct(s: str) -> str:
    return urllib.parse.quote(str(s), safe="~")


def oauth1_header(method: str, url: str, params: dict, keys: dict, nonce: str | None = None, ts: str | None = None) -> str:
    """RFC 5849 HMAC-SHA1 signature. Query parameters are signed; JSON bodies are not (X's rule)."""
    oauth = {"oauth_consumer_key": keys["api_key"], "oauth_nonce": nonce or secrets.token_hex(16),
             "oauth_signature_method": "HMAC-SHA1", "oauth_timestamp": ts or str(int(time.time())),
             "oauth_token": keys["access_token"], "oauth_version": "1.0"}
    allp = {**{k: str(v) for k, v in params.items()}, **oauth}
    base_params = "&".join(f"{_pct(k)}={_pct(v)}" for k, v in sorted(allp.items()))
    base = "&".join([method.upper(), _pct(url), _pct(base_params)])
    key = f"{_pct(keys['api_secret'])}&{_pct(keys['access_secret'])}"
    oauth["oauth_signature"] = base64.b64encode(hmac.new(key.encode(), base.encode(), hashlib.sha1).digest()).decode()
    return "OAuth " + ", ".join(f'{_pct(k)}="{_pct(v)}"' for k, v in sorted(oauth.items()))


def x_api(method: str, path: str, params: dict | None = None, body: dict | None = None):
    keys = _x_keys()
    url = X_API + path
    params = params or {}
    r = _http(method, url, {"Authorization": oauth1_header(method, url, params, keys), "Content-Type": "application/json"},
              params=params, **({"json": body} if body is not None else {}))
    if r.status_code == 429:
        raise ConnectorError("X rate limit reached; try again later")
    if r.status_code in (401, 403):
        raise ConnectorError(f"X refused ({r.status_code}): {_err(r)}. Your X API plan may not include this endpoint.")
    if r.status_code >= 400:
        raise ConnectorError(f"X {_err(r)}")
    return r.json() if r.content else {}


def _x_me() -> dict:
    cache = store().get("x_me", {}) or {}
    if cache.get("id"):
        return cache
    me = x_api("GET", "/2/users/me", {"user.fields": "username,name"})["data"]
    store().put("x_me", me)
    return me


def _x_users(j: dict) -> dict:
    return {u["id"]: u for u in (j.get("includes") or {}).get("users", [])}


def _tweet_line(t: dict, users: dict) -> str:
    u = users.get(t.get("author_id"), {})
    return (f"- [{t['id']}] @{u.get('username', '?')} ({u.get('name', '')}) · {t.get('created_at', '')[:16].replace('T', ' ')}\n"
            f"  {_flat(t.get('text', ''))}\n  https://x.com/{u.get('username', 'i')}/status/{t['id']}")


@skill
def x_mentions(limit: int = 20) -> str:
    """Recent posts on X that mention the owner's account (replies to these may go out automatically).

    Args:
        limit: maximum results (5-100)
    """
    try:
        me = _x_me()
        j = x_api("GET", f"/2/users/{me['id']}/mentions", {"max_results": max(5, min(int(limit), 100)),
                  "tweet.fields": "created_at,conversation_id,author_id", "expansions": "author_id",
                  "user.fields": "username,name,description"})
    except ConnectorError as e:
        return str(e)
    tweets = j.get("data", [])
    if not tweets:
        return "No recent mentions."

    def upd(ids):
        ids.extend(t["id"] for t in tweets)
        ids.extend(t.get("conversation_id") for t in tweets if t.get("conversation_id"))
        del ids[:-3000]

    store().update("x_engaged", upd, [])
    users = _x_users(j)
    return f"Mentions of @{me.get('username')}:\n" + "\n".join(_tweet_line(t, users) for t in tweets)


@skill
def x_find(query: str, limit: int = 20) -> str:
    """Find recent posts on X about a need or topic. Uses the X API when connected (and your plan allows search),
    otherwise public search.

    Args:
        query: X search query, e.g. "looking for" (bookkeeper OR accountant) -is:retweet lang:en
        limit: maximum results (10-100)
    """
    if connectors.ready("x"):
        try:
            j = x_api("GET", "/2/tweets/search/recent", {"query": query[:500], "max_results": max(10, min(int(limit), 100)),
                      "tweet.fields": "created_at,author_id,conversation_id", "expansions": "author_id",
                      "user.fields": "username,name,description"})
            tweets = j.get("data", [])
            if not tweets:
                return "No matching posts in the last 7 days."
            users = _x_users(j)
            return "\n".join(_tweet_line(t, users) + f" · intent≈{intent_score(t.get('text', ''))}" for t in tweets)
        except ConnectorError:
            pass  # e.g. the plan has no search: fall back
    from .skills import x_search

    return x_search(query)


def _tweet_id(ref: str) -> str:
    m = re.search(r"/status/(\d+)", ref or "") or re.fullmatch(r"\s*(\d{5,25})\s*", ref or "")
    if not m:
        raise ConnectorError("give the post's URL or numeric id")
    return m[1]


@skill
def x_draft_post(text: str, reply_to: str = "", lead_id: int = 0) -> str:
    """Post on X from the owner's account, or reply to a post. Waits in Approvals unless the team has full
    authority; even then, replies to people who didn't mention the owner wait (X's automation rules).

    Args:
        text: the post (max 280 characters)
        reply_to: URL or id of the post to reply to (empty = a new post)
        lead_id: the CRM lead this is for, if any
    """
    try:
        _x_keys()
        text = business._clean(text, 4000).strip()
        if not text:
            raise ConnectorError("empty post")
        if len(text) > 280:
            raise ConnectorError(f"too long for X ({len(text)} characters; max 280). Shorten it or split it into posts.")
        rid = _tweet_id(reply_to) if reply_to else ""
        cap = _limit("x", "daily_posts", 15)
        waiting = sum(1 for i in business.outbox() if i["kind"] == "x" and i["status"] in ("pending", "working"))
        if _count_today("x_log") + waiting >= cap:
            raise ConnectorError(f"daily X limit reached ({cap}); change it in Connections > X")
        engaged = set(store().get("x_engaged", []) or [])
        manual = bool(rid) and rid not in engaged  # a reply to a stranger: the owner decides
        item = business.outbox_add("x", ("X reply: " if rid else "X post: ") + business._one_line(text.splitlines()[0], 90),
                                   {"action": "reply" if rid else "post", "text": text, "reply_to": rid,
                                    "lead_id": int(lead_id or 0), "manual": manual})
    except (business.BusinessError, ConnectorError) as e:
        return f"Not drafted: {e}"
    return business.queued(item, f"Drafted as outbox item #{item['id']}" + (" (a reply to someone who didn't mention you, "
                                                                           "so the owner decides)" if item["payload"]["manual"] else "") + ".")


@skill
def x_dms(limit: int = 30) -> str:
    """Recent direct messages on the owner's X account (needs an X plan with DM access).

    Args:
        limit: maximum messages (1-100)
    """
    try:
        me = _x_me()
        j = x_api("GET", "/2/dm_events", {"max_results": max(1, min(int(limit), 100)), "event_types": "MessageCreate",
                  "dm_event.fields": "created_at,sender_id,text,dm_conversation_id", "expansions": "sender_id",
                  "user.fields": "username,name"})
    except ConnectorError as e:
        return str(e)
    events = j.get("data", [])
    if not events:
        return "No recent direct messages."
    users = _x_users(j)
    senders = [e["sender_id"] for e in events if e.get("sender_id") != me["id"]]

    def upd(ids):
        ids.extend(senders)
        del ids[:-2000]

    store().update("x_dm_partners", upd, [])
    return "\n".join(f"- {e.get('created_at', '')[:16].replace('T', ' ')} · "
                     f"{'you' if e.get('sender_id') == me['id'] else '@' + users.get(e.get('sender_id'), {}).get('username', e.get('sender_id', '?'))}"
                     f" (user id {e.get('sender_id')}): {_flat(e.get('text', ''))[:500]}" for e in events)


@skill
def x_draft_dm(user_id: str, text: str, lead_id: int = 0) -> str:
    """Reply by direct message on X, only to someone who messaged the owner first (see x_dms).

    Args:
        user_id: the person's numeric user id from x_dms
        text: the message
        lead_id: the CRM lead, if any
    """
    try:
        _x_keys()
        if not re.fullmatch(r"\d{2,25}", user_id or ""):
            raise ConnectorError("use the numeric user id shown by x_dms")
        if user_id not in set(store().get("x_dm_partners", []) or []):
            raise ConnectorError("they haven't messaged the owner; unsolicited DMs aren't allowed")
        text = business._clean(text, 9000).strip()
        if not text:
            raise ConnectorError("empty message")
        item = business.outbox_add("x", f"X message: {business._one_line(text.splitlines()[0], 90)}",
                                   {"action": "dm", "to": user_id, "text": text, "lead_id": int(lead_id or 0)})
    except (business.BusinessError, ConnectorError) as e:
        return f"Not drafted: {e}"
    return business.queued(item, f"Drafted as outbox item #{item['id']}.")


def _x_carry(p: dict, edits: dict) -> str:
    if isinstance(edits.get("text"), str) and edits["text"].strip():
        p["text"] = business._clean(edits["text"], 9000)
    if security.find_secret(p["text"]):
        raise ConnectorError("refused: the text contains something that looks like a secret")
    if p["action"] == "dm":
        j = x_api("POST", f"/2/dm_conversations/with/{p['to']}/messages", body={"text": p["text"]})
        result = "Message sent on X."
    else:
        if len(p["text"]) > 280:
            raise ConnectorError("too long for X (max 280 characters)")
        body = {"text": p["text"], **({"reply": {"in_reply_to_tweet_id": p["reply_to"]}} if p.get("reply_to") else {})}
        j = x_api("POST", "/2/tweets", body=body)
        tid = (j.get("data") or {}).get("id")
        user = (store().get("x_me", {}) or {}).get("username", "i")
        p["url"] = f"https://x.com/{user}/status/{tid}"
        result = f"Posted on X: {p['url']}"
    _log("x_log", action=p["action"])
    if p.get("lead_id"):
        _lead_note(int(p["lead_id"]), result)
    return result


def _test_x() -> str:
    store().put("x_me", {})
    me = _x_me()
    return f"Signed in as @{me.get('username')}."


# =========================================================================== Facebook Page + Instagram (Graph API)

def graph(method: str, path: str, params: dict | None = None, data: dict | None = None, token: str | None = None):
    token = token or conf("meta").get("page_token")
    if not token:
        raise ConnectorError("Facebook isn't connected. Ask the owner to connect a Page (Connections > Facebook & Instagram).")
    r = _http(method, GRAPH + path, {"Authorization": f"Bearer {token}"}, params=params or {}, **({"data": data} if data else {}))
    if r.status_code >= 400:
        try:
            e = r.json().get("error", {})
            msg = f"{e.get('message')} (code {e.get('code')})"
        except Exception:
            msg = _err(r)
        raise ConnectorError(f"Facebook: {security.redact(msg)[:300]}")
    return r.json()


def _page() -> str:
    pid = conf("meta").get("page_id")
    if not pid:
        raise ConnectorError("no Facebook Page selected; run Save & test in Connections")
    return pid


def meta_setup(token: str, page_id: str = "") -> dict:
    """Given a Page token or a user/system-user token, find the Page token and the linked Instagram account."""
    me = graph("GET", "/me", {"fields": "id,name"}, token=token)
    page_token, name = token, me.get("name")
    try:
        accounts = graph("GET", "/me/accounts", {"fields": "id,name,access_token", "limit": 100}, token=token).get("data", [])
    except ConnectorError:
        accounts = []
    if accounts:  # a user token: pick the page
        page = next((a for a in accounts if a["id"] == page_id), None) or (accounts[0] if not page_id else None)
        if not page:
            raise ConnectorError(f"that token can't manage page {page_id}; pages it can manage: "
                                 + ", ".join(f"{a['name']} ({a['id']})" for a in accounts))
        page_id, page_token, name = page["id"], page["access_token"], page["name"]
    else:
        page_id = page_id or me["id"]
    ig = graph("GET", f"/{page_id}", {"fields": "instagram_business_account{id,username}"}, token=page_token).get("instagram_business_account") or {}
    return {"page_id": page_id, "page_name": name, "page_token": page_token, "ig_id": ig.get("id", ""), "ig_username": ig.get("username", "")}


def _test_meta() -> str:
    c = conf("meta")
    info = meta_setup(c["page_token"], c.get("page_id", ""))
    connectors.save_private("meta", info)
    return f"Page: {info['page_name']}." + (f" Instagram: @{info['ig_username']}." if info["ig_id"] else
                                            " No Instagram business account linked to this Page.")


@skill
def fb_overview() -> str:
    """The Facebook Page at a glance: followers and the latest posts with comment and reaction counts."""
    try:
        pid = _page()
        info = graph("GET", f"/{pid}", {"fields": "name,fan_count,followers_count,link"})
        posts = graph("GET", f"/{pid}/posts", {"fields": "id,message,created_time,permalink_url,comments.summary(true).limit(0),"
                      "reactions.summary(true).limit(0)", "limit": 10}).get("data", [])
    except ConnectorError as e:
        return str(e)
    lines = [f"{info.get('name')} · {info.get('followers_count', info.get('fan_count', '?'))} followers · {info.get('link', '')}"]
    for p in posts:
        lines.append(f"- [{p['id']}] {p.get('created_time', '')[:10]} · {((p.get('comments') or {}).get('summary') or {}).get('total_count', 0)} comments · "
                     f"{((p.get('reactions') or {}).get('summary') or {}).get('total_count', 0)} reactions\n  {_flat(p.get('message') or '(no text)')[:200]}")
    return "\n".join(lines)


@skill
def fb_comments(days: int = 7, unanswered_only: bool = True) -> str:
    """Comments on the Page's recent posts, with the ones the Page hasn't answered yet.

    Args:
        days: posts from the last N days (1-60)
        unanswered_only: true = only comments without a reply from the Page
    """
    try:
        pid = _page()
        since = int(time.time() - max(1, min(int(days), 60)) * 86400)
        posts = graph("GET", f"/{pid}/posts", {"fields": "id,message", "since": since, "limit": 25}).get("data", [])
        out = []
        for p in posts:
            cs = graph("GET", f"/{p['id']}/comments", {"fields": "id,from,message,created_time,comments.limit(10){from}",
                       "filter": "toplevel", "limit": 50}).get("data", [])
            for c in cs:
                if (c.get("from") or {}).get("id") == pid:
                    continue
                answered = any((r.get("from") or {}).get("id") == pid for r in (c.get("comments") or {}).get("data", []))
                if unanswered_only and answered:
                    continue
                out.append(f"- [comment {c['id']}] {(c.get('from') or {}).get('name', 'someone')} · {c.get('created_time', '')[:16].replace('T', ' ')}"
                           f"{' · answered' if answered else ''}\n  on: {_flat(p.get('message') or '')[:80]}\n  {c.get('message', '')[:500]}")
    except ConnectorError as e:
        return str(e)
    return "\n".join(out) if out else "No comments waiting for an answer."


@skill
def fb_messages(limit: int = 15) -> str:
    """Recent Messenger conversations with the Page, and whether you can still reply (Meta allows replies within
    24 hours of the person's last message).

    Args:
        limit: maximum conversations (1-50)
    """
    try:
        pid = _page()
        convs = graph("GET", f"/{pid}/conversations", {"platform": "messenger", "limit": max(1, min(int(limit), 50)),
                      "fields": "participants,updated_time,messages.limit(6){message,from,created_time}"}).get("data", [])
    except ConnectorError as e:
        return str(e)
    if not convs:
        return "No Messenger conversations."
    windows, out = {}, []
    for c in convs:
        person = next((p for p in (c.get("participants") or {}).get("data", []) if p["id"] != pid), {})
        msgs = (c.get("messages") or {}).get("data", [])
        last_theirs = next((m["created_time"] for m in msgs if (m.get("from") or {}).get("id") != pid), None)
        open_until = ""
        if last_theirs:
            until = datetime.fromisoformat(last_theirs.replace("+0000", "+00:00")) + timedelta(hours=24)
            windows[person.get("id")] = until.isoformat()
            if until.timestamp() > time.time():
                open_until = f"can reply until {until.astimezone():%a %H:%M}"
        lines = "\n".join(f"    {'Page' if (m.get('from') or {}).get('id') == pid else (m.get('from') or {}).get('name', '?')}: "
                          f"{(m.get('message') or '')[:300]}" for m in reversed(msgs))
        out.append(f"- {person.get('name', '?')} (id {person.get('id')}) · {open_until or 'reply window closed'}\n{lines}")

    def upd(w):
        w.update(windows)

    store().update("meta_windows", upd, {})
    return "\n".join(out)


@skill
def ig_comments(limit: int = 10) -> str:
    """Comments on the linked Instagram account's latest posts, with the ones not answered yet.

    Args:
        limit: how many recent posts to check (1-25)
    """
    c = conf("meta")
    if not c.get("ig_id"):
        return "No Instagram business account is linked to the Facebook Page."
    try:
        media = graph("GET", f"/{c['ig_id']}/media", {"limit": max(1, min(int(limit), 25)),
                      "fields": "id,caption,timestamp,permalink,comments.limit(30){id,text,username,timestamp,replies{username}}"}).get("data", [])
    except ConnectorError as e:
        return str(e)
    me = c.get("ig_username", "")
    out = []
    for m in media:
        for cm in (m.get("comments") or {}).get("data", []):
            if cm.get("username") == me:
                continue
            answered = any(r.get("username") == me for r in (cm.get("replies") or {}).get("data", []))
            if not answered:
                out.append(f"- [comment {cm['id']}] @{cm.get('username')} · {cm.get('timestamp', '')[:16].replace('T', ' ')}\n"
                           f"  on: {_flat(m.get('caption') or '')[:80]} ({m.get('permalink')})\n  {cm.get('text', '')[:500]}")
    return "\n".join(out) if out else "No Instagram comments waiting for an answer."


META_ACTIONS = ("page_post", "comment_reply", "message", "ig_reply", "ig_post")


@skill
def meta_draft(action: str, text: str, target_id: str = "", image_url: str = "", lead_id: int = 0) -> str:
    """Post or reply on the Facebook Page or Instagram. Waits in Approvals unless the team has full authority.

    Args:
        action: page_post | comment_reply (Facebook comment) | message (Messenger reply) | ig_reply (Instagram comment) | ig_post
        text: the post, reply or message
        target_id: the comment id (for replies) or the person's id (for message), from fb_comments, ig_comments or fb_messages
        image_url: a public https image URL (required for ig_post, optional for page_post)
        lead_id: the CRM lead, if any
    """
    try:
        if action not in META_ACTIONS:
            raise ConnectorError(f"action must be one of {', '.join(META_ACTIONS)}")
        _page()
        text = business._clean(text, 8000).strip()
        if not text:
            raise ConnectorError("empty text")
        if action in ("comment_reply", "message", "ig_reply") and not re.fullmatch(r"[0-9_]{3,60}", target_id or ""):
            raise ConnectorError("target_id must be the comment or person id shown by fb_comments, ig_comments or fb_messages")
        if action == "message":
            until = (store().get("meta_windows", {}) or {}).get(target_id, "")
            if not until or until < datetime.now().astimezone().isoformat():
                raise ConnectorError("Meta only allows replies within 24 hours of the person's last message; run fb_messages to check")
        if action in ("ig_post", "ig_reply") and not conf("meta").get("ig_id"):
            raise ConnectorError("no Instagram account is linked to the Page")
        if action == "ig_post" and not image_url.startswith("https://"):
            raise ConnectorError("Instagram posts need a public https image_url")
        if image_url:
            security.check_url(image_url)
        cap = _limit("meta", "daily_posts", 15)
        waiting = sum(1 for i in business.outbox() if i["kind"] == "meta" and i["status"] in ("pending", "working"))
        if _count_today("meta_log") + waiting >= cap:
            raise ConnectorError(f"daily Facebook/Instagram limit reached ({cap}); change it in Connections")
        label = {"page_post": "Facebook post", "comment_reply": "Facebook reply", "message": "Messenger reply",
                 "ig_reply": "Instagram reply", "ig_post": "Instagram post"}[action]
        item = business.outbox_add("meta", f"{label}: {business._one_line(text.splitlines()[0], 90)}",
                                   {"action": action, "text": text, "target": target_id, "image_url": image_url,
                                    "lead_id": int(lead_id or 0)})
    except (business.BusinessError, ConnectorError, security.SecurityError) as e:
        return f"Not drafted: {e}"
    return business.queued(item, f"Drafted as outbox item #{item['id']}.")


def _meta_carry(p: dict, edits: dict) -> str:
    if isinstance(edits.get("text"), str) and edits["text"].strip():
        p["text"] = business._clean(edits["text"], 8000)
    if security.find_secret(p["text"]):
        raise ConnectorError("refused: the text contains something that looks like a secret")
    c, pid, a = conf("meta"), _page(), p["action"]
    if a == "page_post":
        j = graph("POST", f"/{pid}/photos", data={"url": p["image_url"], "caption": p["text"]}) if p.get("image_url") else \
            graph("POST", f"/{pid}/feed", data={"message": p["text"]})
        result = f"Posted on the Facebook Page ({j.get('post_id') or j.get('id')})."
    elif a == "comment_reply":
        graph("POST", f"/{p['target']}/comments", data={"message": p["text"]})
        result = "Replied to the Facebook comment."
    elif a == "message":
        until = (store().get("meta_windows", {}) or {}).get(p["target"], "")
        if not until or until < datetime.now().astimezone().isoformat():
            raise ConnectorError("the 24-hour reply window has closed")
        import json as _json

        graph("POST", f"/{pid}/messages", data={"recipient": _json.dumps({"id": p["target"]}), "messaging_type": "RESPONSE",
                                               "message": _json.dumps({"text": p["text"]})})
        result = "Messenger reply sent."
    elif a == "ig_reply":
        graph("POST", f"/{p['target']}/replies", data={"message": p["text"]})
        result = "Replied to the Instagram comment."
    else:
        made = graph("POST", f"/{c['ig_id']}/media", data={"image_url": p["image_url"], "caption": p["text"]})
        j = graph("POST", f"/{c['ig_id']}/media_publish", data={"creation_id": made["id"]})
        result = f"Posted on Instagram ({j.get('id')})."
    _log("meta_log", action=a)
    if p.get("lead_id"):
        _lead_note(int(p["lead_id"]), result)
    return result


# =========================================================================== Stripe payment links (always approved by you)

@skill
def stripe_payment_link(amount: float, currency: str, description: str, lead_id: int = 0, quantity: int = 1) -> str:
    """Prepare a Stripe payment link for a customer who agreed to buy. Always waits for the owner's approval (money
    is never automatic). After approval, the link is in the item's result; email it with draft_email.

    Args:
        amount: price per unit in normal units, e.g. 490 for 490.00
        currency: three-letter code, e.g. "eur", "usd", "bdt"
        description: what they're paying for, e.g. "Website audit, October 2026"
        lead_id: the CRM lead who is buying
        quantity: number of units (default 1)
    """
    try:
        connectors._need("stripe")
        cur = (currency or "").lower().strip()
        if not re.fullmatch(r"[a-z]{3}", cur):
            raise ConnectorError("currency must be a three-letter code like eur or usd")
        amt = round(float(amount), 2)
        if not 0.5 <= amt <= 1_000_000:
            raise ConnectorError("amount must be between 0.50 and 1,000,000")
        qty = max(1, min(int(quantity), 1000))
        desc = business._one_line(description, 200)
        if len(desc) < 3:
            raise ConnectorError("describe what the payment is for")
        lead = next((x for x in business.leads() if x["id"] == int(lead_id or 0)), None)
        who = f" for {lead.get('name') or lead.get('company')}" if lead else ""
        item = business.outbox_add("payment", f"Payment link{who}: {amt:,.2f} {cur.upper()} × {qty} · {desc}",
                                   {"amount": amt, "currency": cur, "quantity": qty, "description": desc,
                                    "lead_id": int(lead_id or 0), "manual": True})
    except (business.BusinessError, ConnectorError, ValueError, TypeError) as e:
        return f"Not prepared: {e}"
    return f"Prepared as outbox item #{item['id']}. The owner approves payment links personally; you'll get the link after."


def _payment_carry(item: dict, p: dict, edits: dict) -> str:
    key = connectors._need("stripe")["key"]
    if isinstance(edits.get("amount"), (int, float, str)) and str(edits["amount"]).strip():
        p["amount"] = round(float(edits["amount"]), 2)
    zero_decimal = {"bif", "clp", "djf", "gnf", "jpy", "kmf", "krw", "mga", "pyg", "rwf", "ugx", "vnd", "vuv", "xaf", "xof", "xpf"}
    unit = int(round(p["amount"] * (1 if p["currency"] in zero_decimal else 100)))
    hdr = {"Authorization": f"Bearer {key}", "Stripe-Version": "2024-06-20"}
    r = _http("POST", "https://api.stripe.com/v1/prices", hdr, data={"unit_amount": unit, "currency": p["currency"],
              "product_data[name]": p["description"]})
    if r.status_code >= 400:
        raise ConnectorError(f"Stripe {_err(r)} (the key needs write access to Prices, Products and Payment Links)")
    price = r.json()["id"]
    r = _http("POST", "https://api.stripe.com/v1/payment_links", hdr, data={"line_items[0][price]": price,
              "line_items[0][quantity]": p["quantity"], "metadata[argus_lead]": str(p.get("lead_id") or ""),
              "metadata[argus_item]": str(item["id"])})
    if r.status_code >= 400:
        raise ConnectorError(f"Stripe {_err(r)}")
    p["url"] = r.json().get("url", "")
    if p.get("lead_id"):
        _lead_note(int(p["lead_id"]), f"Payment link created: {p['url']}")
        business.queue_task(item["agent"], f"The owner approved payment link #{item['id']} ({p['description']}, "
                            f"{p['amount']:,.2f} {p['currency'].upper()}): {p['url']}\nSend it to lead #{p['lead_id']} on the channel "
                            "you've been talking on (draft_email, reddit_draft_reply, x_draft_dm or meta_draft), with a short, "
                            "warm note and what happens after payment.", source="owner", tainted=item["tainted"], depth=0)
    return f"Payment link: {p['url']}"


def carry_out(item: dict, p: dict, edits: dict) -> str:
    kind = item["kind"]
    if kind == "reddit":
        return _reddit_post(p, edits)
    if kind == "x":
        return _x_carry(p, edits)
    if kind == "meta":
        return _meta_carry(p, edits)
    if kind == "payment":
        return _payment_carry(item, p, edits)
    raise ConnectorError(f"unknown item kind {kind}")


KINDS = {"reddit", "x", "meta", "payment"}
TESTS = {"reddit": _test_reddit, "x": _test_x, "meta": _test_meta}
