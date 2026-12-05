import os

import pytest
import requests
from dotenv import dotenv_values

import agent.setup as setup
from agent.setup import ollama_models, run_setup

WRITTEN = ("LLM_PROVIDER", "LLM_MODEL", "LOCAL_BASE_URL", "ANTHROPIC_API_KEY", "GEMINI_API_KEY")


@pytest.fixture
def env(tmp_path, monkeypatch):
    for name in (*WRITTEN, "GOOGLE_API_KEY"):
        monkeypatch.setenv(name, "")   # registered with monkeypatch so run_setup's writes are undone
        monkeypatch.delenv(name)
    return tmp_path / ".env"


ENTER = object()   # an empty reply: Rich then returns the prompt's default


def answer(monkeypatch, *answers, models=None):
    it = iter(answers)

    def ask(*a, **k):
        reply = next(it)
        if isinstance(reply, BaseException):
            raise reply
        return k.get("default") if reply is ENTER else reply
    monkeypatch.setattr(setup.Prompt, "ask", ask)
    monkeypatch.setattr(setup, "ollama_models", lambda url: models)


def test_anthropic_saves_key(env, monkeypatch):
    answer(monkeypatch, "1", "sk-test")
    run_setup(env)
    vals = dotenv_values(env)
    assert vals["LLM_PROVIDER"] == "anthropic" and vals["ANTHROPIC_API_KEY"] == "sk-test"
    assert vals["LLM_MODEL"] == "" and os.environ["LLM_PROVIDER"] == "anthropic"


def test_gemini_saves_key(env, monkeypatch):
    answer(monkeypatch, "2", "g-key")
    run_setup(env)
    assert dotenv_values(env)["GEMINI_API_KEY"] == "g-key"


def test_empty_key_keeps_existing(env, monkeypatch):
    env.write_text("ANTHROPIC_API_KEY=old\n")
    answer(monkeypatch, "1", "")
    run_setup(env)
    assert dotenv_values(env)["ANTHROPIC_API_KEY"] == "old"


def test_local_picks_listed_model(env, monkeypatch):
    answer(monkeypatch, "3", "http://localhost:11434/v1", "qwen:7b", models=["qwen:7b"])
    run_setup(env)
    vals = dotenv_values(env)
    assert vals["LLM_PROVIDER"] == "local" and vals["LLM_MODEL"] == "qwen:7b"
    assert vals["LOCAL_BASE_URL"] == "http://localhost:11434/v1"


def test_local_ollama_unreachable(env, monkeypatch, capsys):
    answer(monkeypatch, "3", "http://localhost:11434/v1", "mymodel", models=None)
    run_setup(env)
    assert dotenv_values(env)["LLM_MODEL"] == "mymodel"
    assert "Could not reach" in capsys.readouterr().out


def test_local_no_models(env, monkeypatch, capsys):
    answer(monkeypatch, "3", "http://localhost:11434/v1", "mymodel", models=[])
    run_setup(env)
    assert "ollama pull" in capsys.readouterr().out


def test_creates_env_file(env, monkeypatch):
    env = env.parent / "new" / ".env"
    answer(monkeypatch, "1", "k")
    run_setup(env)
    assert env.is_file()


def test_ollama_models_parses_tags(monkeypatch):
    calls = []

    class Resp:
        def raise_for_status(self): pass
        def json(self): return {"models": [{"name": "a"}, {"name": "b"}]}

    monkeypatch.setattr(requests, "get", lambda url, timeout: calls.append(url) or Resp())
    assert ollama_models("http://h:11434/v1") == ["a", "b"]
    assert calls == ["http://h:11434/api/tags"]


def test_ollama_models_connection_error(monkeypatch):
    def boom(url, timeout):
        raise requests.ConnectionError()
    monkeypatch.setattr(requests, "get", boom)
    assert ollama_models("http://h:11434/v1") is None


def test_local_enter_at_model_name_does_not_crash(env, monkeypatch):
    answer(monkeypatch, "3", "http://localhost:11434/v1", ENTER, models=None)
    run_setup(env)
    assert dotenv_values(env)["LLM_MODEL"] == ""


def test_cancel_midway_writes_nothing(env, monkeypatch):
    answer(monkeypatch, "3", "http://other:11434/v1", KeyboardInterrupt(), models=None)
    with pytest.raises(KeyboardInterrupt):
        run_setup(env)
    assert "LOCAL_BASE_URL" not in dotenv_values(env) and "LOCAL_BASE_URL" not in os.environ
