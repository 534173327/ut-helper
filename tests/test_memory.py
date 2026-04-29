"""Tests for layered memory store."""

from __future__ import annotations

from pathlib import Path

from ut_helper.ga_core.memory import MemoryStore, sanitize_namespace


def test_l0_bootstrapped(tmp_path: Path):
    ms = MemoryStore(tmp_path)
    text = ms.read_l0()
    assert "ut-helper" in text
    assert "Meta Rules" in text


def test_state_roundtrip(tmp_path: Path):
    ms = MemoryStore(tmp_path)
    st = ms.load_state("pallets/flask")
    st.l2_facts["language"] = "Python"
    st.l1_index.append({"topic": "routing", "path": "src/flask/app.py"})
    ms.save_state("pallets/flask", st)

    st2 = ms.load_state("pallets/flask")
    assert st2.l2_facts["language"] == "Python"
    assert st2.l1_index[0]["topic"] == "routing"


def test_namespaces_are_isolated(tmp_path: Path):
    ms = MemoryStore(tmp_path)
    a = ms.load_state("owner-a/repo")
    a.l2_facts["x"] = 1
    ms.save_state("owner-a/repo", a)

    b = ms.load_state("owner-b/repo")
    assert "x" not in b.l2_facts


def test_skill_readwrite(tmp_path: Path):
    ms = MemoryStore(tmp_path)
    ms.write_skill("doc_generate__hello", "# Skill: hello\nbody")
    assert "doc_generate__hello" in ms.list_skills()
    assert ms.read_skill("doc_generate__hello").startswith("# Skill")
    assert ms.read_skill("missing") is None


def test_session_archive(tmp_path: Path):
    ms = MemoryStore(tmp_path)
    p = ms.archive_session("a/b", [{"role": "user", "content": "hi"}], meta={"ended_at": "test"})
    assert p.exists()
    recent = ms.recent_sessions("a/b", limit=5)
    assert recent and recent[0]["transcript"][0]["content"] == "hi"


def test_sanitize_namespace():
    # '/' is unsafe -> replaced with '__'
    assert sanitize_namespace("pallets/flask") == "pallets__flask"
    # '\' likewise
    assert "\\" not in sanitize_namespace("a\\b")
    # '.' is allowed in namespaces (many repo names contain dots)
    assert sanitize_namespace("user/repo.py") == "user__repo.py"
    # Leading traversal-looking input is neutralized (no slashes end up in name)
    ns = sanitize_namespace("../evil")
    assert "/" not in ns and "\\" not in ns
