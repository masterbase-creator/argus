"""The Personal Intelligence Graph: identity, provenance, syncing what Argus knows, your corrections winning,
connections, the agent tools and the Graph page's API."""
import json

import pytest

from argus import business, graph, skills, team
from argus.business import add_lead

from test_webapp import H, login, web  # noqa: F401  (fixture)


def you(kind="you"):
    return graph.source(kind, "test", "test")


def test_one_entity_per_real_thing():
    a = graph.add("company", "Acme Inc.", {"website": "https://www.acme.io"}, you())
    assert graph.add("company", "acme", {}, you()) == a                          # same name, minus "Inc."
    assert graph.add("company", "Acme Labs", {"website": "acme.io"}, you()) == a  # same domain
    p = graph.add("person", "Ada Lovelace", {"email": "ada@acme.io"}, you())
    assert graph.add("person", "A. Lovelace", {"email": "ADA@acme.io"}, you()) == p  # same email
    n = graph.load()["nodes"][a]
    assert "Acme Labs" in n["aliases"] and n["props"]["domain"] == "acme.io"
    assert graph.add("person", "Acme", {}, you()) != a  # different kinds stay apart


def test_every_piece_keeps_its_sources():
    a = graph.add("person", "Grace Hopper", {}, graph.source("chat", "conv:1", "A chat", "I met Grace"))
    graph.add("person", "Grace Hopper", {}, graph.source("browse", "bip:x", "Browser session"))
    srcs = graph.load()["nodes"][a]["sources"]
    assert [s["kind"] for s in srcs] == ["chat", "browse"]
    assert srcs[0]["quote"] == "I met Grace" and not srcs[0]["untrusted"] and srcs[1]["untrusted"]


def test_sync_brings_in_crm_memories_and_is_idempotent():
    skills.personal().set_profile("name", "Sam")
    add_lead({"name": "Linus T", "company": "Kernel Co", "email": "linus@kernel.example", "website": "kernel.example",
              "role": "CTO"}, by="leadgen", tainted=True)
    skills.personal().add_memory("I am launching Project Atlas with Kernel Co in March")
    r = graph.sync(chats=False)
    assert r["added_entities"] >= 4
    g = graph.load()
    me = g["nodes"]["me"]
    assert me["name"] == "Sam"
    about = graph.about("Linus T")
    assert any(x["rel"] == "works_at" and x["other_name"] == "Kernel Co" for x in about["relations"])
    assert about["props"]["role"] == "CTO" and about["sources"][0]["kind"] == "crm"
    fact = graph.about("Kernel Co")
    assert any(x["rel"] == "mentions" and x["other_type"] == "fact" for x in fact["relations"])  # memory mentions the company
    assert graph.sync(chats=False)["added_entities"] == 0  # nothing new, nothing added


def test_chat_mentions_link_you_to_known_entities(web):
    login(web)
    graph.add("company", "Initech", {}, you())
    skills.store().put("conv-0123456789abcdef", {"id": "0123456789abcdef", "title": "Planning",
                                                  "display": [{"role": "user", "text": "Draft a reply to Initech about pricing"}]})
    skills.store().put("conversations", [{"id": "0123456789abcdef", "title": "Planning", "updated": "2026-12-12T10:00:00"}])
    graph.sync()
    rel = graph.about("Initech")["relations"]
    assert any(r["rel"] == "mentions" and r["other"] == "me" and r["sources"][0]["kind"] == "chat" for r in rel)


def test_your_corrections_win():
    add_lead({"name": "Wrong Name", "company": "Globex"}, by="leadgen")
    graph.sync(chats=False)
    g = graph.load()
    pid = graph.resolve(g, "Wrong Name")
    graph.edit(pid, name="Right Name", props={"role": "CEO"})
    graph.delete(graph.resolve(graph.load(), "Globex"))
    business.update_lead(business.leads()[0]["id"], {"notes": "changed"}, by="leadgen")  # a new version of the lead
    graph.sync(chats=False)
    g = graph.load()
    assert graph.resolve(g, "Globex") is None                 # deleted: never re-added
    n = g["nodes"][pid]
    assert n["name"] == "Right Name" and "Wrong Name" in n["aliases"] and n["props"]["role"] == "CEO"


def test_unlinked_relations_stay_gone():
    a, b = graph.add("person", "Ann", {}, you()), graph.add("company", "Hooli", {}, you())
    eid = graph.link(a, "works_at", b, you())
    assert graph.unlink(eid)
    assert graph.link(a, "works_at", b, you()) is None


def test_merge_moves_names_relations_and_sources():
    a = graph.add("person", "Bob Smith", {}, you())
    b = graph.add("person", "Robert Smith", {"email": "bob@x.example"}, graph.source("chat", "c1", "chat"))
    c = graph.add("company", "Pied Piper", {}, you())
    graph.link(b, "works_at", c, you())
    graph.merge(a, b)
    n = graph.about("Bob Smith")
    assert "Robert Smith" in n["aliases"] and n["props"]["email"] == "bob@x.example"
    assert [r["other_name"] for r in n["relations"]] == ["Pied Piper"]
    assert graph.resolve(graph.load(), "Robert Smith") == a


def test_you_cannot_be_deleted():
    graph.sync(chats=False)
    with pytest.raises(graph.GraphError):
        graph.delete("me")


def test_path_explains_how_things_connect():
    graph.sync(chats=False)
    a = graph.add("person", "Carol", {}, you())
    co = graph.add("company", "Umbrella", {}, you())
    d = graph.add("person", "Dave", {}, you())
    graph.link("me", "knows", a, you())
    graph.link(a, "works_at", co, you())
    graph.link(d, "works_at", co, you())
    steps = graph.path("me", "Dave")
    assert [s["rel"] for s in steps] == ["knows", "works_at", "works_at"]
    assert graph.graph_path("me", "Dave").count("works_at") == 2
    assert "No connection" in graph.graph_path("me", graph.add("topic", "Llamas", {}, you()))


def test_extraction_is_applied_with_provenance():
    data = {"entities": [{"name": "Marie Curie", "type": "person", "props": {"role": "advisor"}},
                         {"name": "Radium Ltd", "type": "company"}, {"name": "", "type": "person"}, "junk"],
            "relations": [{"from": "Marie Curie", "rel": "works at", "to": "Radium Ltd"}, {"from": "me", "rel": "knows", "to": "Marie Curie"},
                          {"from": "nobody", "rel": "knows", "to": "Marie Curie"}],
            "facts": [{"text": "Marie advises on the grant application", "about": ["Marie Curie"]}]}
    r = graph.apply_extraction(data, graph.source("chat", "conv:9", "A chat"))
    assert r == {"entities": 2, "relations": 2, "facts": 1}
    n = graph.about("Marie Curie")
    assert {x["rel"] for x in n["relations"]} == {"works_at", "knows", "about"}


def test_learn_uses_the_helper_model(monkeypatch):
    monkeypatch.setattr(skills, "helper_llm", lambda prompt, **k: 'Sure: {"entities": [{"name": "Zed Corp", "type": "company"}]}')
    assert graph.learn("I signed with Zed Corp", you("chat"))["entities"] == 1
    monkeypatch.setattr(skills, "helper_llm", lambda prompt, **k: None)
    with pytest.raises(graph.GraphError):
        graph.learn("text", you("chat"))


def test_agent_tools(monkeypatch):
    monkeypatch.setitem(skills._cfg(), "team_agent", "research")
    out = graph.graph_remember("Nina Patel", "person", "works_at", "Vandelay", "company", "Nina runs procurement",
                               json.dumps({"role": "Head of Procurement"}))
    assert "Saved" in out and "linked" in out
    about = graph.graph_about("Nina Patel")
    assert "works_at → Vandelay" in about and "Head of Procurement" in about and "agent" in about
    assert "Nina Patel" in graph.graph_search("nina")
    assert "Nothing" in graph.graph_search("zzzz")
    n = graph.load()["nodes"][graph.resolve(graph.load(), "Nina Patel")]
    assert n["sources"][0]["by"] == "research" and n["sources"][0]["untrusted"]


def test_graph_tools_are_registered_and_shared_by_the_team():
    for t in graph.GRAPH_TOOLS:
        assert t in skills.SKILLS
    for role in team.ROLES.values():
        assert set(graph.GRAPH_TOOLS) <= set(role["tools"])
    from argus import security
    assert security.TOOL_RISK["graph_about"] in security.UNTRUSTED_OUTPUT  # may hold text from the web
    assert security.TOOL_RISK["graph_remember"] == "record"


def test_graph_page_api(web):
    login(web)
    assert web.get("/api/graph").json()["stats"]["entities"] >= 1  # you
    r = web.post("/api/graph/node", json={"name": "Wonka Industries", "type": "company"}, headers=H).json()
    nid = r["id"]
    link = web.post("/api/graph/link", json={"src": nid, "rel": "customer_of", "dst": "Slugworth", "dst_type": "company"}, headers=H).json()
    assert link["ok"]
    node = web.get(f"/api/graph/node/{nid}").json()
    assert node["relations"][0]["other_name"] == "Slugworth" and len(node["map"]["nodes"]) == 2
    assert web.patch(f"/api/graph/node/{nid}", json={"name": "Wonka Inc", "type": "nope"}, headers=H).status_code == 400
    assert web.patch(f"/api/graph/node/{nid}", json={"name": "Wonka Inc"}, headers=H).json()["edited"]
    assert [n["name"] for n in web.get("/api/graph?q=wonka").json()["nodes"]] == ["Wonka Inc"]
    assert web.delete(f"/api/graph/edge?id={link['id']}", headers=H).json()["ok"]
    assert web.delete("/api/graph/node/me", headers=H).status_code == 400
    assert web.delete(f"/api/graph/node/{nid}", headers=H).json()["ok"]
    assert web.get(f"/api/graph/node/{nid}").status_code == 404
