import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"


# Per provider: default model and its prices in USD per million tokens
# (input, output, cache write, cache read).
PROVIDERS = {
    # Anthropic first-party API rates for claude-sonnet-5-5 (checked 2026-11). Cache writes are for
    # the default 5-minute cache TTL. Bedrock and Vertex AI have their own pricing.
    "anthropic": ("claude-sonnet-5-5", (2.00, 10.00, 2.50, 0.10)),
    # Gemini API free tier: no charge, but prompts may be used by Google to improve its products
    # and per-minute limits are low. Paid tier for gemini-3.8-flash (checked 2026-12) is
    # 0.75 / 3.75 / - / 0.075, rising to 1.50 / 7.50 / - / 0.15 on 2027-01-01.
    "gemini": ("gemini-3.8-flash", (0.0, 0.0, 0.0, 0.0)),
}


@dataclass
class Config:
    # model: provider is "anthropic" or "gemini" (env LLM_PROVIDER). An empty model or price
    # takes the provider's default from PROVIDERS.
    provider: str = field(default_factory=lambda: os.getenv("LLM_PROVIDER", "anthropic"))
    model: str = field(default_factory=lambda: os.getenv("LLM_MODEL", ""))
    max_output_tokens: int = 16000   # thinking counts toward this

    # budgets
    max_steps: int = 40
    max_cost_usd: float = 2.00
    timeout_seconds: int = 1800
    stuck_threshold: int = 3          # nudge at N identical failures, stop at 2N

    # context management
    tool_output_limit: int = 8000     # max chars returned from any tool call

    # Pricing, USD per million tokens, for the cost display and --max-cost. None = the provider's
    # default model's prices (see PROVIDERS). Set all four if you change `model`.
    price_input_per_mtok: float | None = None
    price_output_per_mtok: float | None = None
    price_cache_write_per_mtok: float | None = None
    price_cache_read_per_mtok: float | None = None

    # sandbox
    base_image: str = "coding-agent-base"
    sandbox_cpus: float = 2.0
    sandbox_memory: str = "4g"
    sandbox_pids: int = 512
    sandbox_network: str = "none"     # "none" = no network at all
    command_timeout: int = 300

    # behavior
    reproduce_first: bool = True

    # paths
    repos_dir: Path = DATA / "repos"
    trajectories_dir: Path = DATA / "trajectories"
    patches_dir: Path = DATA / "patches"
    results_dir: Path = DATA / "benchmark_results"

    # secrets (host only, never passed into the container)
    anthropic_api_key: str = field(default_factory=lambda: os.getenv("ANTHROPIC_API_KEY", ""))
    gemini_api_key: str = field(default_factory=lambda: os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY", ""))
    github_token: str = field(default_factory=lambda: os.getenv("GITHUB_TOKEN", ""))
    def __post_init__(self):
        if self.provider not in PROVIDERS:
            raise ValueError(f"unknown provider {self.provider!r}; expected one of {', '.join(PROVIDERS)}")
        default_model, prices = PROVIDERS[self.provider]
        self.model = self.model or default_model
        names = ("price_input_per_mtok", "price_output_per_mtok",
                 "price_cache_write_per_mtok", "price_cache_read_per_mtok")
        for name, default in zip(names, prices):
            if getattr(self, name) is None:
                setattr(self, name, default)

    @property
    def api_key(self) -> str:
        return self.gemini_api_key if self.provider == "gemini" else self.anthropic_api_key

    @property
    def api_key_env(self) -> str:
        return "GEMINI_API_KEY" if self.provider == "gemini" else "ANTHROPIC_API_KEY"
