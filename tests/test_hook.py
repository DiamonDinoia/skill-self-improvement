"""Tests for the si.py session-end hook."""

import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

SI = Path(
    os.environ.get(
        "SI_PATH",
        Path(__file__).resolve().parent.parent / "skills" / "self-improvement" / "scripts" / "si.py",
    )
)

SESSION_ID = "local-testsession-0001"


def load_si():
    spec = importlib.util.spec_from_file_location("si_hook_mod", SI)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run_si(*args, **kwargs):
    return subprocess.run(
        [sys.executable, str(SI), *args], capture_output=True, text=True, **kwargs
    )


def make_repo(tmp_path, name="manager", origin="git@github.com:DiamonDinoia/skill-orchestration.git"):
    repo = tmp_path / "repos" / ("skill-" + name)
    skill = repo / "skills" / name
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: %s\n---\n# %s\n" % (name, name))
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "remote", "add", "origin", origin], check=True
    )
    return repo


def skill_view_calls(*names):
    items = []
    for name in names:
        items.append(
            {
                "id": "call_%s" % name,
                "function": {
                    "name": "skill_view",
                    "arguments": json.dumps({"name": name}),
                },
            }
        )
    return json.dumps(items)


def make_db(tmp_path, source="tui", parent=None, created_source=None, tool_calls=None, content="hello"):
    db = tmp_path / "state.db"
    con = sqlite3.connect(db)
    con.execute(
        "CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT, created_source TEXT,"
        " parent_session_id TEXT, started_at REAL)"
    )
    con.execute(
        "CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT,"
        " role TEXT, content TEXT, tool_calls TEXT, timestamp REAL)"
    )
    con.execute(
        "INSERT INTO sessions VALUES (?,?,?,?,?)",
        (SESSION_ID, source, created_source, parent, 1.0),
    )
    con.execute(
        "INSERT INTO messages (session_id, role, content, tool_calls, timestamp) VALUES (?,?,?,?,?)",
        (SESSION_ID, "user", content, None, 1.0),
    )
    if tool_calls:
        con.execute(
            "INSERT INTO messages (session_id, role, content, tool_calls, timestamp) VALUES (?,?,?,?,?)",
            (SESSION_ID, "assistant", "", tool_calls, 2.0),
        )
    con.commit()
    con.close()
    return db


def hermes_env(monkeypatch, tmp_path, db, skill_root=None, stub=None):
    proposals = tmp_path / "proposals-dir"
    proposals.mkdir(exist_ok=True)
    monkeypatch.setenv("SI_STATE_DB", str(db))
    monkeypatch.setenv("SI_SKILL_ROOTS", str(skill_root or tmp_path / "repos"))
    monkeypatch.setenv("SI_PROPOSALS_DIR", str(proposals))
    monkeypatch.setenv("SI_HOOK_LOG", str(tmp_path / "hook.log"))
    if stub:
        monkeypatch.setenv("SI_HERMES", str(stub))
    return proposals


def payload():
    return {"session_id": SESSION_ID, "model": "test", "platform": "cli"}


def test_guard_exits_without_work(tmp_path):
    log = tmp_path / "hook.log"
    env = dict(os.environ, SI_HOOK_ACTIVE="1", SI_HOOK_LOG=str(log))
    res = run_si("hook", "--harness", "hermes", input="{}", env=env)
    assert res.returncode == 0
    assert not log.exists()


def test_non_github_skill_session_skipped(tmp_path, monkeypatch):
    mod = load_si()
    make_repo(tmp_path, origin="git@github.com:acme/tools.git")
    proposals = hermes_env(monkeypatch, tmp_path, make_db(tmp_path, tool_calls=skill_view_calls("manager")))

    def boom(prompt, model):
        raise AssertionError("model must not be called")

    monkeypatch.setattr(mod, "model_call", boom)
    assert mod.run_worker(payload(), "hermes") == 0
    assert not (proposals / "proposals.md").exists()
    log = (tmp_path / "hook.log").read_text()
    assert "skip" in log


def test_child_session_skipped(tmp_path, monkeypatch):
    mod = load_si()
    make_repo(tmp_path)
    proposals = hermes_env(
        monkeypatch,
        tmp_path,
        make_db(tmp_path, parent="local-parent-1", tool_calls=skill_view_calls("manager")),
    )

    def boom(prompt, model):
        raise AssertionError("model must not be called")

    monkeypatch.setattr(mod, "model_call", boom)
    assert mod.run_worker(payload(), "hermes") == 0
    assert not (proposals / "proposals.md").exists()


def test_oneshot_session_skipped(tmp_path, monkeypatch):
    mod = load_si()
    make_repo(tmp_path)
    proposals = hermes_env(
        monkeypatch,
        tmp_path,
        make_db(tmp_path, source="oneshot", tool_calls=skill_view_calls("manager")),
    )

    def boom(prompt, model):
        raise AssertionError("model must not be called")

    monkeypatch.setattr(mod, "model_call", boom)
    assert mod.run_worker(payload(), "hermes") == 0
    assert not (proposals / "proposals.md").exists()


def test_accepted_written_rejected_not(tmp_path, monkeypatch):
    mod = load_si()
    make_repo(tmp_path)
    proposals = hermes_env(
        monkeypatch, tmp_path, make_db(tmp_path, tool_calls=skill_view_calls("manager"))
    )
    replies = [
        json.dumps(
            [
                {
                    "skill": "manager",
                    "finding": "good finding",
                    "proposed_change": "do the thing",
                    "evidence": "quote a",
                },
                {
                    "skill": "manager",
                    "finding": "bad finding",
                    "proposed_change": "undo the thing",
                    "evidence": "quote b",
                },
            ]
        ),
        json.dumps(
            [
                {"verdict": "accept", "reason": "evidence supports it"},
                {"verdict": "reject", "reason": "evidence does not support it"},
            ]
        ),
    ]
    calls = []

    def fake(prompt, model):
        calls.append((prompt, model))
        return replies[len(calls) - 1]

    monkeypatch.setattr(mod, "model_call", fake)
    assert mod.run_worker(payload(), "hermes") == 0
    assert len(calls) == 2
    text = (proposals / "proposals.md").read_text()
    assert "good finding" in text
    assert "bad finding" not in text
    assert SESSION_ID in text
    assert "Qwen/Qwen3.8-27B-FP8" in text
    assert "moonshotai/Kimi-K3" in text
    # the header marks every entry as an untested lead, written once per file
    assert text.startswith(mod.PROPOSALS_HEADER)
    mod.append_proposals(str(proposals), {"date": "d", "harness": "h", "session": "s",
                                          "drafter": "m", "judge": "j"}, [{"skill": "x"}])
    assert (proposals / "proposals.md").read_text().count("# Proposals") == 1


def test_hook_returns_under_two_seconds(tmp_path, monkeypatch):
    mod = load_si()
    make_repo(tmp_path)
    db = make_db(tmp_path, tool_calls=skill_view_calls("manager"))
    mark = tmp_path / "stub-ran"
    stub = tmp_path / "hermes-stub"
    stub.write_text("#!/bin/sh\ntouch %s\nsleep 3\nexit 0\n" % mark)
    stub.chmod(0o755)
    hermes_env(monkeypatch, tmp_path, db, stub=stub)
    env = {k: v for k, v in os.environ.items() if k != "SI_HOOK_ACTIVE"}
    env.update(
        {
            "SI_STATE_DB": str(db),
            "SI_SKILL_ROOTS": str(tmp_path / "repos"),
            "SI_PROPOSALS_DIR": str(tmp_path / "proposals-dir"),
            "SI_HOOK_LOG": str(tmp_path / "hook.log"),
            "SI_HERMES": str(stub),
        }
    )
    start = time.monotonic()
    res = run_si("hook", "--harness", "hermes", input=json.dumps(payload()), env=env)
    elapsed = time.monotonic() - start
    assert res.returncode == 0
    assert elapsed < 2.0, "hook took %.2fs" % elapsed
    # the detached worker keeps running after the hook returns
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline and not mark.exists():
        time.sleep(0.2)
    assert mark.exists(), "detached worker never reached the model call"


def test_redacts_secrets_in_drafter_prompt(tmp_path, monkeypatch):
    mod = load_si()
    make_repo(tmp_path)
    secret = "Authorization: Bearer sk-test123456789"
    hermes_env(
        monkeypatch,
        tmp_path,
        make_db(tmp_path, tool_calls=skill_view_calls("manager"), content="header %s end" % secret),
    )
    prompts = []

    def fake(prompt, model):
        prompts.append(prompt)
        if len(prompts) == 1:
            return "[]"
        return "[]"

    monkeypatch.setattr(mod, "model_call", fake)
    assert mod.run_worker(payload(), "hermes") == 0
    assert prompts, "no model call was made"
    for prompt in prompts:
        assert "sk-test123456789" not in prompt
        assert "Bearer sk-" not in prompt
