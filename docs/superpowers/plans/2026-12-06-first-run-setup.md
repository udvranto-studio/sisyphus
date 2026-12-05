# First-Run Provider Setup Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** When no model provider is configured, `sisyphus` asks Anthropic / Gemini / local (Ollama) on first run, saves the answer, and continues; `sisyphus config` reopens the menu.

**Architecture:** New `agent/setup.py` holds the interactive menu and writes answers to the existing `.env` file (path moved into one `ENV_FILE` constant in `agent/config.py`). `agent/main.py` calls it from a new `config` subcommand and from `solve()` when the provider is unusable and stdin is a TTY.

**Tech Stack:** Python 3.11+, `rich.prompt` (Prompt, Confirm), `python-dotenv` `set_key`, `requests`, pytest.

**Spec:** `docs/superpowers/specs/2026-12-06-first-run-setup-design.md`

## Global Constraints

- No new dependency for the menu; only `google-genai` moves from the `gemini` extra into `dependencies`.
- The `gemini` extra stays as an empty list so `pip install "sisyphus-agent[gemini]"` still works.
- No TTY on stdin → never prompt; print today's error message and return 1.
- `--provider` / `--model` flags override saved values.
- Keys are entered with hidden input (`Prompt.ask(..., password=True)`); empty input keeps the existing key.
- Choosing anthropic or gemini sets `LLM_MODEL` to empty in `.env` and `os.environ`.

## Review Focus

- Ollama not running / unreachable at the given URL → message saying so, then a free-text model prompt (test: `test_local_ollama_unreachable`).
- Ollama running but no models pulled → same free-text prompt, with a hint to `ollama pull` (test: `test_local_no_models`).
- `.env` and its folder (`~/.sisyphus`) don't exist yet → created, not a crash (test: `test_creates_env_file`).
- Re-running setup with a key already saved and pressing Enter → old key kept (test: `test_empty_key_keeps_existing`).
- Ctrl+C / Ctrl+D inside the menu → exits cleanly with "Setup cancelled." and code 1, nothing half-written (test: `test_solve_setup_cancelled`).

---

### Task 1: `agent/setup.py` — the menu

**Files:**
- Modify: `agent/config.py:10` (add `ENV_FILE`)
- Create: `agent/setup.py`
- Test: `tests/test_setup.py`

**Interfaces:**
- Produces: `agent.config.ENV_FILE: Path` — `ROOT / ".env"` in a checkout, else `DATA / ".env"`; line 10 becomes `load_dotenv(ENV_FILE)`.
- Produces: `agent.setup.run_setup(env_file: Path = ENV_FILE) -> None` — prompts, writes to `env_file` with `dotenv.set_key` and to `os.environ`; creates `env_file.parent` if missing. Raises `KeyboardInterrupt`/`EOFError` untouched.
- Produces: `agent.setup.ollama_models(base_url: str) -> list[str] | None` — `GET {base_url without trailing /v1}/api/tags`, timeout 3 s, returns `[m["name"] for m in models]`; `None` on any `requests` error.

Menu choices: `1` anthropic (key `ANTHROPIC_API_KEY`), `2` gemini (key `GEMINI_API_KEY`), `3` local. Default choice = index of current `LLM_PROVIDER`, else `1`. Local asks `LOCAL_BASE_URL` (default current value or `http://localhost:11434/v1`), then model: `Prompt.ask` with `choices=models, default=models[0]` when models were found, otherwise free text. Saves `LLM_PROVIDER`, `LOCAL_BASE_URL`, `LLM_MODEL`. Ends by printing `Saved to {env_file}. Change it any time with: sisyphus config`.

- [ ] **Step 1: Write the failing tests** in `tests/test_setup.py`. Feed answers by monkeypatching `rich.prompt.Prompt.ask` with an iterator of answers (`lambda *a, **k: next(answers)`); monkeypatch `agent.setup.ollama_models`; clear `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `GOOGLE_API_KEY` with `monkeypatch.delenv` and also `monkeypatch.setenv` each var setup writes so `os.environ` is restored. Read results with `dotenv.dotenv_values(env)`.

```python
def test_anthropic_saves_key(tmp_path, ...):       # answers "1", "sk-test"
    assert vals["LLM_PROVIDER"] == "anthropic" and vals["ANTHROPIC_API_KEY"] == "sk-test"
    assert vals["LLM_MODEL"] == "" and os.environ["LLM_PROVIDER"] == "anthropic"

def test_gemini_saves_key(...):                    # "2", "g-key" -> GEMINI_API_KEY == "g-key"

def test_empty_key_keeps_existing(...):            # .env pre-holds ANTHROPIC_API_KEY=old; answers "1", ""
    assert vals["ANTHROPIC_API_KEY"] == "old"

def test_local_picks_listed_model(...):            # ollama_models -> ["qwen:7b"]; answers "3", "http://localhost:11434/v1", "qwen:7b"
    assert vals["LLM_PROVIDER"] == "local" and vals["LLM_MODEL"] == "qwen:7b"
    assert vals["LOCAL_BASE_URL"] == "http://localhost:11434/v1"

def test_local_ollama_unreachable(...):            # ollama_models -> None; answers "3", url, "mymodel"
    assert vals["LLM_MODEL"] == "mymodel"  # and captured output contains "Could not reach"

def test_local_no_models(...):                     # ollama_models -> []; output contains "ollama pull"

def test_creates_env_file(tmp_path, ...):          # env = tmp_path / "new" / ".env"; answers "1", "k"
    assert env.is_file()

def test_ollama_models_parses_tags(monkeypatch):   # fake requests.get returning {"models":[{"name":"a"},{"name":"b"}]}
    assert ollama_models("http://h:11434/v1") == ["a", "b"]  # and the URL called was "http://h:11434/api/tags"

def test_ollama_models_connection_error(monkeypatch):  # requests.get raises requests.ConnectionError
    assert ollama_models("http://h:11434/v1") is None
```

- [ ] **Step 2: Run** `pytest tests/test_setup.py -v` — Expected: FAIL, `ModuleNotFoundError: agent.setup`.
- [ ] **Step 3: Add `ENV_FILE` to `agent/config.py`, implement `agent/setup.py`** per the interfaces above (use a module-level `rich.console.Console()` for output).
- [ ] **Step 4: Run** `pytest tests/test_setup.py -v` — Expected: all PASS. Then `pytest -q` — Expected: no new failures.
- [ ] **Step 5: Commit** `git add agent/config.py agent/setup.py tests/test_setup.py && git commit -m "Add interactive provider setup"`

### Task 2: Wire into the CLI

**Files:**
- Modify: `agent/main.py` (`solve()`, `cli()`)
- Test: `tests/test_main_setup.py`

**Interfaces:**
- Consumes: `run_setup(env_file)`, `ENV_FILE` from Task 1.
- Produces: `agent.main.provider_problem(cfg: Config) -> str` — `""` when usable; else the error text (today's missing-key message using `ENV_FILE`).
- Produces: `agent.main.load_config(args) -> Config | None` — builds `Config(**overrides)`; on `ValueError` or a non-empty `provider_problem`: if `sys.stdin.isatty()`, prints the reason, runs `run_setup()`, and retries once; otherwise prints the reason and returns `None`. `KeyboardInterrupt`/`EOFError` from setup → prints `Setup cancelled.` and returns `None`.

`solve()` uses `load_config(args)` (returns 1 on `None`) instead of its current `Config` construction and key check. `cli()`: add subparser `config` (help "Choose the model provider and save it"); `argv[0]` of `"config"` is not rewritten to `solve`; dispatch `config` → `run_setup()` with Ctrl+C/Ctrl+D → `Setup cancelled.`, exit 1; else exit 0.

Note: the `local` provider without a model raises `ValueError` in `Config.__post_init__` — that path must also trigger setup.

- [ ] **Step 1: Write the failing tests** in `tests/test_main_setup.py` (monkeypatch `agent.main.run_setup`, `sys.stdin.isatty`, env vars; build `args` with `argparse.Namespace(provider=None, model=None)`):

```python
def test_no_tty_prints_error_no_prompt(...):        # no key, isatty False
    assert load_config(args) is None and run_setup_calls == 0
    assert "ANTHROPIC_API_KEY is not set" in capsys.readouterr().out

def test_tty_runs_setup_then_config(...):           # no key, isatty True; fake run_setup sets ANTHROPIC_API_KEY
    cfg = load_config(args); assert cfg.provider == "anthropic" and run_setup_calls == 1

def test_local_without_model_runs_setup(...):       # LLM_PROVIDER=local, no LLM_MODEL; fake setup sets LLM_MODEL
    assert load_config(args).model == "m"

def test_flag_overrides_saved(...):                 # LLM_PROVIDER=gemini + GEMINI_API_KEY set; args.provider="local", args.model="m"
    assert load_config(args).provider == "local" and run_setup_calls == 0

def test_solve_setup_cancelled(...):                # fake run_setup raises KeyboardInterrupt, isatty True
    assert load_config(args) is None and "Setup cancelled." in out

def test_cli_config_subcommand(monkeypatch):        # sys.argv = ["sisyphus", "config"]; pytest.raises(SystemExit) code 0; run_setup called once
```

- [ ] **Step 2: Run** `pytest tests/test_main_setup.py -v` — Expected: FAIL, `ImportError: cannot import name 'load_config'`.
- [ ] **Step 3: Implement** `provider_problem`, `load_config`, and the `config` subcommand in `agent/main.py`.
- [ ] **Step 4: Run** `pytest -q` — Expected: all PASS.
- [ ] **Step 5: Manual check:** `HOME=$(mktemp -d) python -m agent.main config < /dev/null` → prints `Setup cancelled.`, exits 1 (no TTY → EOF). Interactive: run `python -m agent.main config` in a terminal, pick 3, confirm Ollama models are listed (or the unreachable message).
- [ ] **Step 6: Commit** `git add agent/main.py tests/test_main_setup.py && git commit -m "Ask for a provider on first run; add sisyphus config"`

### Task 3: Dependencies and README

**Files:**
- Modify: `pyproject.toml` (dependencies, `gemini` extra, version `0.1.3`)
- Modify: `README.md` (install/first-run section ~lines 34–47, Windows step ~line 90, Gemini section ~lines 154–155, local-model tip ~line 202)

- [ ] **Step 1:** Move `"google-genai>=3.7.0"` into `dependencies`; set `gemini = []   # kept so sisyphus-agent[gemini] still installs`; bump version to `0.1.3`.
- [ ] **Step 2:** README: first run = `pip install sisyphus-agent`, then `sisyphus` — it asks which provider and saves to `~/.sisyphus/.env`; `sisyphus config` to change it. Keep the `export`/`.env` route as the alternative for scripts and CI. Drop `[gemini]` from the Gemini install line. Local-model tip: mention `sisyphus config` instead of hand-editing `.env`.
- [ ] **Step 3: Verify** `pip install -e . && python -c "import google.genai"` — Expected: no error. `pytest -q` — all PASS.
- [ ] **Step 4: Commit** `git add pyproject.toml README.md && git commit -m "Install Gemini support by default; document first-run setup"`
