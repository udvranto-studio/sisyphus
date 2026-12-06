<p align="center">
  <img src="assets/banners/readme/sisyphus-1280x320.svg" alt="sisyphus: an autonomous GitHub issue resolver. Reproduce, fix, verify." width="100%">
</p>

# sisyphus

[![CI](https://github.com/udvranto-studio/sisyphus/actions/workflows/ci.yml/badge.svg)](https://github.com/udvranto-studio/sisyphus/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/sisyphus-agent)](https://pypi.org/project/sisyphus-agent/)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue)](https://www.python.org/downloads/)
[![Downloads](https://img.shields.io/pypi/dm/sisyphus-agent)](https://pypistats.org/packages/sisyphus-agent)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Providers](https://img.shields.io/badge/LLM-Claude%20%7C%20Gemini%20%7C%20Ollama-8A2BE2)](#configuration)

An autonomous agent that turns a GitHub issue into a verified pull request. It reproduces the bug with a failing test, fixes it in a Docker sandbox, and only calls an issue resolved when the tests pass with no new failures.

- **Reproduce first.** Before it touches source code, the agent writes a `repro_<name>.py` test that actually fails because of the bug. An import error or "file not found" does not count.
- **Verified, not claimed.** A run is `resolved` only if, after the last edit, every repro test passes and the full suite shows no failures beyond those that existed before the fix.
- **Sandboxed.** Code runs in a Docker container with no network, all capabilities dropped and nothing mounted from the host.
- **Can't game the tests.** Test files, pytest configuration and any repro test that has already failed are read-only, and the final patch is checked again after the run.

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/architecture/architecture-dark.svg">
  <img src="docs/architecture/architecture-light.svg" alt="Run lifecycle: setup (fetch issue, clone, build image, start sandbox), agent loop (LLM picks a tool; host tools edit the repo, sandbox tools search and test; test output updates state, nudges and stop checks), output (patch validation, status, optional PR, trajectory log)." width="100%">
</picture>

1. **Setup.** `issue_fetcher` pulls the issue and its comments, `repo_cloner` clones the repo (optionally at a given commit), `env_builder` builds an image with a copy of the repo and its dependencies installed, and `docker_manager` starts the container. The full test suite then runs once on the unmodified code, so failures that existed before the fix are known as the baseline even if the model never runs the suite itself.
2. **Agent loop.** Each step, the model (Claude by default, Gemini, or a local model) sees the issue, a repo map, recent tool results and any nudges, then calls tools:
   - Host tools (`view_file`, `repo_map`, `str_replace`, `create_file`, `revert_changes`) work on the host checkout, which is the source of truth.
   - Sandbox tools (`search_code`, `find_symbol`, `run_tests`, `run_shell`) run in the container. Host edits are synced in before every command, and test runs first discard anything changed inside the container.
   - Test output is parsed into failing test ids, `state` tracks edits, repro and baseline failures, `strategy_manager` injects nudges (stuck, no repro, low budget) and `stopping_criteria` decides whether to continue.
3. **Output.** `patch_validator` builds the final diff (repro files excluded) and rejects patches that touch tests, change pytest config, have syntax errors or exceed 400 changed lines. The run gets a status, a PR is opened only if it is `resolved`, and the full trajectory is saved as JSON.

The run stops when the fix is verified, the agent calls `finish`, the same failure repeats too often, or a budget runs out (steps, cost or time).

## Quick start

Requirements: Python 3.11+, Docker (the daemon running and usable by your user), and one of: an Anthropic API key, a Google Gemini API key (see [Using Gemini](#using-gemini)), or a model running on your own machine (see [Using a local model](#using-a-local-model)). You don't need to set anything up beforehand: the first run asks.

```bash
pip install sisyphus-agent
sisyphus
```

On the first run it asks which model to use, takes what that provider needs, and saves the answer in `~/.sisyphus/.env`:

```
Which model should Sisyphus use?
  1) Anthropic (Claude)  – needs an API key
  2) Gemini              – needs an API key (free tier available)
  3) Local model (Ollama) – runs on your machine, no key
Choice [1/2/3] (1): 3
Server address (http://localhost:11434/v1):
Model [qwen2.5-coder:32b/llama3.1:8b] (qwen2.5-coder:32b):
Saved to ~/.sisyphus/.env. Change it any time with: sisyphus config
```

API keys are typed hidden; pressing Enter at the key prompt keeps a key that is already saved. For a local model it lists the models Ollama has installed; if Ollama can't be reached it says so and asks for the model name. Run `sisyphus config` to switch provider, key or model later. Flags (`--provider`, `--model`) always override the saved choice for that run.

Scripts and CI get no prompt: export the settings instead, or put them in `~/.sisyphus/.env`, one `NAME=value` per line:

```bash
export ANTHROPIC_API_KEY=sk-ant-...
export GITHUB_TOKEN=ghp_...        # optional: higher API rate limits, private repos, --open-pr
```

Runs are saved under `~/.sisyphus/` too. `pipx install sisyphus-agent` installs the command in its own environment.

To work on the code, install from a checkout instead. Settings then go in `.env` at the project root and runs under `data/`:

```bash
git clone https://github.com/udvranto-studio/sisyphus.git
cd sisyphus
pip install -e ".[dev]"
```

Installing works without Git or Docker, but solving an issue needs both: Git clones the repository and Docker runs its code in the sandbox, so Docker must be running.

### Installing on Arch Linux

Arch blocks `pip install` outside a virtual environment, so install the command with pipx:

```bash
sudo pacman -S --needed python python-pipx git docker
sudo systemctl enable --now docker
sudo usermod -aG docker $USER     # use Docker without sudo; log out and back in afterwards
pipx ensurepath                   # then open a new terminal
pipx install sisyphus-agent
sisyphus
```

Upgrade later with `pipx upgrade sisyphus-agent`. Debian and Ubuntu work the same way, with `sudo apt install pipx git docker.io` in place of the pacman line.

### Installing on Windows

1. Install [Python 3.11+](https://www.python.org/downloads/) (tick **Add python.exe to PATH**), [Git for Windows](https://git-scm.com/download/win) and [Docker Desktop](https://www.docker.com/products/docker-desktop/) (keep the default Linux containers with WSL 2). Start Docker Desktop before a run.
2. Turn on long file paths once, in **PowerShell as Administrator**. Without it the install fails with `OSError: [Errno 2] No such file or directory` on a long file inside the `anthropic` package, especially with Python from the Microsoft Store, which installs packages in a very deep folder:

   ```powershell
   New-ItemProperty -Path "HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem" -Name "LongPathsEnabled" -Value 1 -PropertyType DWORD -Force
   ```

   Without administrator rights, install into a short folder instead: `python -m venv C:\sis`, then `C:\sis\Scripts\pip install sisyphus-agent`, and run `C:\sis\Scripts\sisyphus`.
3. In a normal terminal:

   ```powershell
   python -m pip install sisyphus-agent
   python -m agent.main
   ```

   `python -m agent.main` is the same as `sisyphus`. Use it when pip warns that its `Scripts` folder "is not on PATH", which makes `sisyphus` unknown to the terminal.
4. On the first run it asks which model to use and saves the answer in `%USERPROFILE%\.sisyphus\.env`. `python -m agent.main config` changes it later.

Run `sisyphus` (or `./run.sh` in a checkout) with no link to start an interactive session: it shows the agent's name with the provider and model in use, then asks for the issue link:

```
╭──────────────────────────────────╮
│  ✻ Sisyphus                      │
│  autonomous GitHub issue solver  │
│                                  │
│  provider  anthropic             │
│  model     claude-...            │
╰──────────────────────────────────╯
GitHub issue link › https://github.com/owner/repo/issues/123
```

The session stays open: after each run it asks for the next link. Ctrl+C cancels a running issue and returns to the prompt; Ctrl+C at the prompt exits. With a link on the command line (`sisyphus solve <url>`) it solves that one issue and exits with the run's exit code, for scripts and CI. Options work the same way without `solve` (`sisyphus --provider local --max-steps 20`). The older command name `agent` still works. A run ends with one line saying how it went, followed by the details:

```
✓ PASSED: issue resolved, fix verified by tests
! NOT VERIFIED: a patch was made but no test proves it
✗ FAILED: max_steps; empty patch
```

Setup errors, such as a link that is not an issue, an issue that does not exist, the GitHub rate limit or a failed clone, end with `✗ FAILED` and the reason instead of a traceback.

In a terminal, the run shows a live panel: step, cost and time budgets, whether the bug is reproduced and the fix verified, recent tool calls with their results, and what the agent is doing right now. To see it without Docker or an API key, run `python scripts/demo_ui.py` (a scripted model fixing a bug in a throwaway repo). In a checkout, `./run.sh` does the same without installing the package (activate the virtualenv first so it finds the dependencies). The base sandbox image (`agent/sandbox/Dockerfile.base`, shipped with the package) is built automatically on first use.

### Options

| Flag | Default | Meaning |
|------|---------|---------|
| `--commit SHA` | default branch HEAD | Check out this commit before solving |
| `--max-steps N` | `40` | Maximum agent steps |
| `--max-cost USD` | `2.0` | Stop once the estimated API cost reaches this |
| `--timeout SEC` | `1800` | Wall-clock limit for the run |
| `--open-pr` | off | Push a branch and open a PR if the run is `resolved` (needs `GITHUB_TOKEN` with push access) |
| `--no-reproduce` | off | Skip the reproduce-first requirement |
| `--provider NAME` | `anthropic` | `anthropic`, `gemini` or `local` (or set `LLM_PROVIDER`) |
| `--model ID` | provider default | Model to use (or set `LLM_MODEL`) |
| `--sandbox NAME` | `docker` | `docker`, or `bwrap` to run without Docker on Linux (or set `SISYPHUS_SANDBOX`); see [Running without Docker](#running-without-docker) |
| `--plain` | off | One line per step instead of the live view (used automatically when output is not a terminal) |

`sisyphus config` opens the provider menu again and saves the new choice.

### Results

| Status | Meaning | Exit code |
|--------|---------|-----------|
| `resolved` | Patch is valid and verified by repro and full-suite test runs after the last edit | `0` |
| `unverified` | Patch is valid and the agent says it is done, but test evidence is missing. Usually correct, but review the patch | `2` |
| `unresolved` | No valid patch, the agent gave up, or a budget ran out | `2` |

Everything a run produces goes under `~/.sisyphus/` (`data/` in a checkout):

```
data/
├── repos/                # cloned repositories
├── patches/              # <run-id>.diff, the final patch
├── envs/                 # --sandbox bwrap: one environment per repository commit
├── trajectories/         # <run-id>.json, every step, tool call, test run and cost (<run-id>.events.jsonl while running)
└── benchmark_results/    # SWE-bench runs
```

### Running without Docker

On Linux, `--sandbox bwrap` runs the repository's code under [bubblewrap](https://github.com/containers/bubblewrap) instead of Docker:

```bash
sudo pacman -S bubblewrap ripgrep     # Debian/Ubuntu: sudo apt install bubblewrap ripgrep
sisyphus solve https://github.com/owner/repo/issues/123 --sandbox bwrap
```

The code sees a read-only view of the system (`/usr`, `/etc`), its own copy of the repository and its own virtualenv, with no network and no access to your home folder. Dependencies are installed with your own Python (3.11+) and cached in `~/.sisyphus/envs/`. This is weaker than Docker: it shares your system's tools and Python, and only memory is limited, not CPU or the number of processes. Use Docker for repositories you don't trust. Bubblewrap needs unprivileged user namespaces, which most distributions allow.

### Using Gemini

Gemini works as a drop-in alternative to Claude, including on Google's free tier:

```bash
sisyphus config                    # pick 2) Gemini and paste the key from Google AI Studio
sisyphus solve https://github.com/owner/repo/issues/123
```

The default model is `gemini-3.8-flash`. Two things to know about the free tier: Google may use what you send (here, the repository's code) to improve its products, so use it for public code; and its per-minute limits are low, so the client waits and retries when it hits them. Cost is shown as $0 because free-tier prices are used; set the `price_*` fields if you are on the paid tier. The prompts were written for Claude, so results with Gemini can differ.

### Using a local model

The `local` provider runs the agent on a model served from your own machine, with no API key, no per-token cost, and no code leaving the machine. It works with any server that offers an OpenAI-compatible API: Ollama, LM Studio, the llama.cpp server or vLLM. Docker is still needed, as with every provider, because the repository's code runs in the sandbox.

#### Which hardware you need

The agent takes many tool-calling steps per issue, so the model has to be fairly capable:

| Model size | Example | Memory needed | What to expect |
|------------|---------|---------------|----------------|
| ~3B | `qwen2.5-coder:3b` | ~4 GB RAM | Checks that the setup works; rarely solves real issues |
| 7–14B | `qwen2.5-coder:14b` | 8–16 GB RAM or GPU memory | Sometimes works on simple issues; often loses track |
| ~30B+ | `qwen2.5-coder:32b` | 24 GB+ GPU memory | Recommended for real use |

Models run without a GPU too, but much more slowly. If your machine is too small for a 30B model, run the model on another machine (see below) or use Gemini's free tier instead.

#### Setup with Ollama

1. Install [Docker](https://docs.docker.com/engine/install/) and [Ollama](https://ollama.com/download).
2. Download a model:

   ```bash
   ollama pull qwen2.5-coder:32b
   ```

3. Start Ollama with a larger context window and leave it running. Ollama's default window is too small for the agent's history:

   ```bash
   OLLAMA_CONTEXT_LENGTH=32768 ollama serve
   ```

   If Ollama already runs as a system service, stop it first (`sudo systemctl stop ollama`), or set the variable in the service (`sudo systemctl edit ollama`, then add `Environment="OLLAMA_CONTEXT_LENGTH=32768"`).

4. In another terminal, install the project and run it. Pick 3) Local model when it asks; it lists the models Ollama has installed:

   ```bash
   python -m venv .venv && source .venv/bin/activate
   pip install sisyphus-agent
   sisyphus
   ```

   For a one-off run without changing the saved choice: `sisyphus solve <url> --provider local --model qwen2.5-coder:32b`.

#### Tuning a model for the agent

Most failures with local models come from the model's settings, not its size. Bake these into a model of your own with an Ollama Modelfile:

```bash
cat > Modelfile <<'MF'
FROM qwen2.5-coder:14b
PARAMETER num_ctx 32768
PARAMETER temperature 0.6
PARAMETER presence_penalty 0
MF
ollama create coder-agent -f Modelfile
sisyphus --provider local --model coder-agent --max-steps 20
```

- **`presence_penalty 0`.** Some models ship with a presence penalty (Qwen 3.5 uses 1.5) that discourages repeating words. Code must repeat names and copy lines exactly, so with it the edits come out garbled and `str_replace` keeps reporting `old_str not found`.
- **Context.** The history is never trimmed, and a run needs about 7k tokens plus 1k per step. With 32k, keep `--max-steps` near 20; past that Ollama silently drops the start of the conversation, including the issue.
- **Keep it on the GPU.** `ollama ps` shows the CPU/GPU split; any CPU share makes replies several times slower. Start the server with `OLLAMA_FLASH_ATTENTION=1 OLLAMA_KV_CACHE_TYPE=q8_0` to halve the context's memory. If Ollama still leaves layers on the CPU while GPU memory is free, add `PARAMETER num_gpu 99` to load them all (on an 8 GB card this took a 9.7B model from 24 to 69 tokens/s).

#### Running the model on another machine

If a stronger machine (a desktop with a GPU, or a cloud server) is available, run the model there and the agent on your own computer:

```bash
# on the GPU machine
ollama pull qwen2.5-coder:32b
OLLAMA_HOST=0.0.0.0 OLLAMA_CONTEXT_LENGTH=32768 ollama serve

# on your computer: pick 3) Local model and enter http://<gpu-machine-ip>:11434/v1 as the server address
sisyphus config
```

Ollama has no authentication, so keep it reachable only from your own network or over a VPN, never from the open internet.

#### Other servers

Enter the server's address in `sisyphus config` (or set `LOCAL_BASE_URL`): LM Studio `http://localhost:1234/v1`, llama.cpp `http://localhost:8080/v1`, vLLM `http://localhost:8000/v1` (default: Ollama's `http://localhost:11434/v1`). Set `LOCAL_API_KEY` if the server was started with a key, and give the model a context window of 32k tokens or more.

#### What to expect

- **Tool calling is required.** If the model does not support it, the server says so and the run stops with that error.
- **Speed.** Replies can be slow; one reply may take up to `local_timeout` (600 s) before the run stops.
- **Cost.** Shown as $0, so `--max-cost` has no effect; `--max-steps` and `--timeout` still apply.
- **Results.** The prompts were written for Claude, so local models solve fewer issues.

## Configuration

Defaults live in [`agent/config.py`](agent/config.py). Each can be overridden by an environment variable or a line in `.env` (`~/.sisyphus/.env` for a pip install, the project root in a checkout); `sisyphus config` writes `LLM_PROVIDER`, `LLM_MODEL`, `LOCAL_BASE_URL` and the API key there for you. Variables exported in the shell take precedence over `.env`. The main settings:

| Setting | Default | Notes |
|---------|---------|-------|
| `provider` | `anthropic` | `anthropic`, `gemini` or `local`; also `--provider` or `LLM_PROVIDER` |
| `model` | provider default | `claude-sonnet-5-5` or `gemini-3.8-flash`; required for `local`. Also `--model` or `LLM_MODEL`. Set the four `price_*` fields if you change it |
| `local_base_url` | `http://localhost:11434/v1` | OpenAI-compatible server for `local`; also `LOCAL_BASE_URL` |
| `max_output_tokens` | `16000` | Per LLM call |
| `stuck_threshold` | `3` | Nudge after N identical failures, stop after 2N |
| `tool_output_limit` | `8000` | Characters returned from any tool call |
| `sandbox_cpus` / `sandbox_memory` / `sandbox_pids` | `2.0` / `4g` / `512` | Container limits |
| `sandbox_network` | `none` | No network inside the sandbox (dependencies install at image build time) |
| `command_timeout` | `300` | Seconds per command; full test runs get 3× |

## Safety model

- **Secrets stay on the host.** API keys are never passed into the container, and the GitHub token is removed from the clone's `.git/config` and redacted from error messages.
- **`.git` is off limits.** File tools reject any path that resolves into `.git` or outside the repo, including through symlinks. Host git calls run with hooks and fsmonitor disabled.
- **Disposable shell.** `run_shell` runs bash inside the container, which is the security boundary: no network, no capabilities, its own copy of the repo. Its changes are discarded before each test run and never reach the patch.
- **Edits are checked.** `str_replace` must match exactly one place, Python edits that would not compile are rejected, and CRLF line endings are kept.
- **Patch validation at the end.** The patch is checked again whatever the tools allowed, so a bad patch is caught even if a guard was bypassed.

## Evaluation (SWE-bench)

```bash
pip install -e ".[bench]"

# run the agent on 25 SWE-bench Lite instances (resumable)
python -m evaluation.benchmark_runner --dataset swebench-lite --limit 25 --run-name my-run

# score predictions with the official harness (printed by the runner), then summarize
python -m evaluation.metrics data/benchmark_results/my-run --report <harness-report.json>

# group failed runs by cause: stuck_loop, out_of_budget, never_reproduced, regression, ...
python -m evaluation.trajectory_analyzer data/trajectories --prefix my-run
```

The agent sees only the problem statement, never the hidden tests. `--dataset swebench-verified` is also supported. Older SWE-bench repos often need specific Python versions that the generic image builder may not handle; for serious runs use SWE-bench's prebuilt per-instance images.

## Development

```bash
pip install -e ".[dev]"
python -m pytest
```

The tests cover the agent loop, stopping rules, the pytest output parser, the file editor, sandbox sync, the security guards and the first-run setup, and run without Docker or an API key.

### CI and releases

- **CI** ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs the tests on Python 3.11 to 3.14 for every pull request and every push to `main`.
- **Releases** ([`.github/workflows/release.yml`](.github/workflows/release.yml)): to publish a version, set `version` in `pyproject.toml`, commit it, then push a matching tag. The workflow runs the tests, builds the package, publishes it to [PyPI](https://pypi.org/project/sisyphus-agent/) and creates a GitHub Release with the wheel and source archive attached:

  ```bash
  git tag v0.2.0
  git push origin v0.2.0
  ```

  PyPI accepts the upload through [trusted publishing](https://docs.pypi.org/trusted-publishers/), so no token is stored in the repository. Set it up once before the first release: on PyPI, under *Your projects → Publishing → Add a new pending publisher*, enter project `sisyphus-agent`, owner `udvranto-studio`, repository `sisyphus` and workflow `release.yml`. A version can be uploaded to PyPI only once, so bump `version` for every release.

```
agent/
├── main.py            # CLI (solve, config) and run_task()
├── setup.py           # first-run provider menu, writes .env
├── config.py          # settings, budgets, pricing
├── core/              # agent loop, state, stopping criteria, nudges
├── llm/               # Anthropic, Gemini and local-model clients, prompts
├── tools/             # tool schemas and handlers
├── analysis/          # context building, test output parsing, patch validation
├── sandbox/           # base image Dockerfile, image builder, container manager, resource limits
├── github/            # issue fetcher, repo cloner, PR creator
└── utils/             # cost tracker, trajectory logger, hardened git
evaluation/            # SWE-bench runner, metrics, trajectory analysis
docs/architecture/     # design tokens and the diagram builder
assets/banners/readme/ # README banner builder
tests/
```

The diagram and the banner are generated from one set of design tokens, [`docs/architecture/tokens.json`](docs/architecture/tokens.json), in three layers: primitive → semantic (light/dark) → component. After editing the tokens, rebuild both:

```bash
python docs/architecture/build_diagram.py
python assets/banners/readme/build_banner.py
```

## Limitations

- Only Python repositories with pytest are supported.
- `--open-pr` pushes to the issue's repository, so it needs push access there (no fork workflow yet).
- Repos whose dependencies fail to install in the generic image may not run correctly.

## License

[MIT](LICENSE)
