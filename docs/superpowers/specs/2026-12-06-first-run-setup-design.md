# First-run setup: choose a model provider

## Why
After `pip install sisyphus-agent`, the first `sisyphus` run stops with "ANTHROPIC_API_KEY is not set,
edit .env". A new user should instead be asked which model to use and be running a minute later.

## Goals
- No provider configured and running in a terminal → ask: Anthropic, Gemini, or local model (Ollama);
  collect what that provider needs; save; continue into the normal session.
- `sisyphus config` reopens the same menu at any time.
- All three choices work after a plain `pip install sisyphus-agent`.

## Non-goals / anti-goals
- No menu on every launch (picked option A over "ask every time").
- Never block a non-interactive run (script, CI): no TTY → keep today's error message.
- No new dependency for the menu.

## Approaches
1. **Numbered prompts with `rich.prompt` + `dotenv.set_key` (picked)**: both already installed.
2. Arrow-key menu via `questionary`: nicer, but a new dependency and shakier on Windows terminals.
3. Better error only, pointing to `sisyphus config`: least code, but not the asked-for first-run prompt.

## Design
- New `agent/setup.py` with `run_setup(env_file) -> None`:
  - Menu: 1) Anthropic 2) Gemini 3) Local (Ollama). Default: current `LLM_PROVIDER` or 1.
  - Anthropic / Gemini: ask for the key with hidden input; keep the existing one if left empty.
  - Local: ask for the base URL (default `LOCAL_BASE_URL` or `http://localhost:11434/v1`); list
    installed models from Ollama's `GET /api/tags` and offer them; if Ollama can't be reached,
    say so and ask for the model name by hand.
  - Writes `LLM_PROVIDER`, the key / `LOCAL_BASE_URL`, and `LLM_MODEL` (local only; cleared for
    the cloud providers so their default model applies) to the `.env` with `set_key`, and also
    to `os.environ` so the current run picks them up.
- The `.env` path (`ROOT/.env` in a checkout, `~/.sisyphus/.env` when pip-installed) becomes one
  constant `ENV_FILE` in `agent/config.py`, reused by `main.py` and setup.
- `main.py`:
  - New `config` subcommand → `run_setup`.
  - In `solve()`: if the provider is unusable (missing key, or local without a model) and stdin is
    a TTY, run setup and rebuild `Config`; otherwise print today's error.
  - `--provider` / `--model` flags still override saved values.
- `pyproject.toml`: move `google-genai` from the `gemini` extra into `dependencies` (keep the
  extra name as an empty alias so `sisyphus-agent[gemini]` still installs).
- README: replace the "edit .env" first-run step with "run `sisyphus`; it asks" and mention
  `sisyphus config`.

## Left to the builder
Exact prompt wording; test shape (a unit test of `run_setup` with mocked input and a temp `.env`).
