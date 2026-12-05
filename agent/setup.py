"""Interactive first-run setup: pick the model provider and save it to the .env file."""
import os
from pathlib import Path

import requests
from dotenv import set_key
from rich.console import Console
from rich.prompt import Prompt

from agent.config import ENV_FILE

console = Console()

# (provider, label, env var of its API key)
CHOICES = [
    ("anthropic", "Anthropic (Claude)  – needs an API key", "ANTHROPIC_API_KEY"),
    ("gemini", "Gemini              – needs an API key (free tier available)", "GEMINI_API_KEY"),
    ("local", "Local model (Ollama) – runs on your machine, no key", None),
]
DEFAULT_LOCAL_URL = "http://localhost:11434/v1"


def ollama_models(base_url: str) -> list[str] | None:
    """Models installed in the Ollama at base_url, or None if it can't be reached."""
    root = base_url.rstrip("/").removesuffix("/v1")
    try:
        resp = requests.get(f"{root}/api/tags", timeout=3)
        resp.raise_for_status()
        return [m["name"] for m in resp.json().get("models", [])]
    except (requests.RequestException, ValueError, KeyError):
        return None


def run_setup(env_file: Path = ENV_FILE) -> None:
    env_file.parent.mkdir(parents=True, exist_ok=True)
    env_file.touch()

    values = {}   # saved together at the end, so cancelling midway writes nothing

    console.print("\n[bold]Which model should Sisyphus use?[/bold]")
    for i, (_, label, _) in enumerate(CHOICES, 1):
        console.print(f"  {i}) {label}")
    names = [c[0] for c in CHOICES]
    current = os.getenv("LLM_PROVIDER", "")
    default = str(names.index(current) + 1) if current in names else "1"
    provider, _, key_env = CHOICES[int(Prompt.ask("Choice", choices=["1", "2", "3"], default=default)) - 1]

    if key_env:
        has_key = bool(os.getenv(key_env))
        hint = " (Enter keeps the saved one)" if has_key else ""
        key = Prompt.ask(f"{key_env}{hint}", password=True, default="", show_default=False).strip()
        if key:
            values[key_env] = key
        elif not has_key:
            console.print(f"[yellow]No key entered; set {key_env} later with: sisyphus config[/yellow]")
        values["LLM_MODEL"] = ""   # the provider's default model
    else:
        url = Prompt.ask("Server address", default=os.getenv("LOCAL_BASE_URL") or DEFAULT_LOCAL_URL).strip()
        values["LOCAL_BASE_URL"] = url
        models = ollama_models(url)
        if models is None:
            console.print(f"[yellow]Could not reach Ollama at {url}. Is `ollama serve` running?[/yellow]")
        elif not models:
            console.print("[yellow]Ollama has no models yet. Download one with e.g. "
                          "`ollama pull qwen2.5-coder:32b`.[/yellow]")
        if models:
            model = Prompt.ask("Model", choices=models, default=models[0])
        else:
            model = Prompt.ask("Model name", default=os.getenv("LLM_MODEL", "")).strip()
        values["LLM_MODEL"] = model

    values["LLM_PROVIDER"] = provider
    for name, value in values.items():
        set_key(env_file, name, value, quote_mode="never")
        os.environ[name] = value
    console.print(f"Saved to {env_file}. Change it any time with: [bold]sisyphus config[/bold]\n")
