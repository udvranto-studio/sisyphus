import argparse
import os
import sys

import pytest

import agent.main as main
from agent.main import load_config


@pytest.fixture
def setup_calls(monkeypatch):
    for name in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    calls = []
    monkeypatch.setattr(main, "run_setup", lambda *a: calls.append(a))
    return calls


def tty(monkeypatch, value):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: value)


def args(provider=None, model=None):
    return argparse.Namespace(provider=provider, model=model)


def test_no_tty_prints_error_no_prompt(setup_calls, monkeypatch, capsys):
    tty(monkeypatch, False)
    assert load_config(args()) is None and setup_calls == []
    assert "ANTHROPIC_API_KEY is not set" in capsys.readouterr().out


def test_tty_runs_setup_then_config(setup_calls, monkeypatch):
    tty(monkeypatch, True)
    monkeypatch.setattr(main, "run_setup", lambda *a: (setup_calls.append(a), os.environ.update(ANTHROPIC_API_KEY="k")))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")   # so monkeypatch restores it after the fake setup writes it
    cfg = load_config(args())
    assert cfg.provider == "anthropic" and len(setup_calls) == 1


def test_local_without_model_runs_setup(setup_calls, monkeypatch):
    tty(monkeypatch, True)
    monkeypatch.setenv("LLM_PROVIDER", "local")
    monkeypatch.setattr(main, "run_setup", lambda *a: os.environ.update(LLM_MODEL="m"))
    monkeypatch.setenv("LLM_MODEL", "")
    assert load_config(args()).model == "m"


def test_flag_overrides_saved(setup_calls, monkeypatch):
    tty(monkeypatch, True)
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    cfg = load_config(args(provider="local", model="m"))
    assert cfg.provider == "local" and setup_calls == []


def test_solve_setup_cancelled(setup_calls, monkeypatch, capsys):
    tty(monkeypatch, True)

    def cancel(*a):
        raise KeyboardInterrupt
    monkeypatch.setattr(main, "run_setup", cancel)
    assert load_config(args()) is None
    assert "Setup cancelled." in capsys.readouterr().out


def test_cli_config_subcommand(setup_calls, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["sisyphus", "config"])
    with pytest.raises(SystemExit) as exit_:
        main.cli()
    assert exit_.value.code == 0 and len(setup_calls) == 1


def test_flag_problem_skips_setup(setup_calls, monkeypatch, capsys):
    tty(monkeypatch, True)
    assert load_config(args(provider="gemini")) is None and setup_calls == []
    assert "GEMINI_API_KEY is not set" in capsys.readouterr().out
