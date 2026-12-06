import argparse
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from agent.analysis.patch_validator import validate_patch
from agent.config import ENV_FILE, Config
from agent.core.agent_loop import RunOutcome, run_agent
from agent.core.state import AgentState
from agent.core.strategy_manager import StrategyManager
from agent.github.issue_fetcher import fetch_issue
from agent.github.pr_creator import create_pr
from agent.github.repo_cloner import clone_repo
from agent.llm.llm_client import make_llm_client
from agent.sandbox.bwrap_sandbox import BwrapSandbox, build_env
from agent.sandbox.docker_manager import DockerSandbox
from agent.sandbox.env_builder import build_image
from agent.sandbox.resource_limits import ResourceLimits
from agent.setup import run_setup
from agent.tools.registry import ToolContext
from agent.tools.repo_map import build_repo_map
from agent.tools.test_runner import run_tests
from agent.ui import NullView, RunView, make_view, show_banner, show_failure
from agent.utils.cost_tracker import CostTracker
from agent.utils.trajectory_logger import TrajectoryLogger


@dataclass
class TaskResult:
    run_id: str
    status: str                 # "resolved" | "unverified" | "unresolved"
    reason: str
    verified: bool
    steps: int
    cost: float
    patch: str = ""
    patch_path: str = ""
    summary: str = ""
    problems: list = field(default_factory=list)
    pr_url: str = ""
    image_tag: str = ""


def run_task(issue, repo_path, cfg: Config, open_pr: bool = False, run_id: str | None = None,
             view: RunView | None = None) -> TaskResult:
    """Run the agent on an already-cloned repo. Reused by the benchmark runner."""
    view = view or NullView()
    repo_path = Path(repo_path)
    run_id = run_id or f"{issue.repo}-{issue.number}-{int(time.time())}"

    cost = CostTracker(cfg)
    logger = TrajectoryLogger(cfg.trajectories_dir / f"{run_id}.json")
    logger.listeners.append(view.on_event)
    state = AgentState(require_repro=cfg.reproduce_first)

    view.phase("Building sandbox image")
    limits = ResourceLimits.from_config(cfg)
    if cfg.sandbox == "bwrap":
        image_tag = ""   # nothing for the benchmark runner to delete; envs stay cached in cfg.envs_dir
        sandbox = BwrapSandbox(build_env(repo_path, cfg), repo_path, limits)
    else:
        image_tag = build_image(repo_path, cfg)
        sandbox = DockerSandbox(image_tag, repo_path, limits)
    view.phase("Starting sandbox")
    sandbox.start()
    try:
        view.attach(state, cost, cfg)
        ctx = ToolContext(repo_path=repo_path, sandbox=sandbox, state=state, config=cfg)
        # Run the full suite on the untouched code ourselves: small models skip this step, and without
        # it pre-existing failures can't be told apart from regressions (see AgentState.verified).
        view.phase("Running the test suite on the unmodified code")
        try:
            baseline = run_tests(ctx, scope="full")
        except Exception:  # no baseline only means the model must run it; not worth losing the run
            baseline = ""
        baseline_note = (f"Baseline: the full test suite was already run on the unmodified code. Failures "
                         f"listed here are pre-existing; do not re-run the suite before editing.\n{baseline}"
                         if state.baseline_failures is not None else "")
        outcome = run_agent(
            issue, ctx, make_llm_client(cfg, cost), cost, logger,
            StrategyManager(cfg), build_repo_map(repo_path, 12000), baseline_note,
        )
    except Exception as e:  # keep the patch, cost and trajectory of a crashed run
        outcome = RunOutcome(f"error: {type(e).__name__}: {e}"[:300], state.step)
        logger.log("stop", reason=outcome.reason)
    finally:
        sandbox.stop()

    validation = validate_patch(repo_path)
    patch_path = ""
    if validation.diff.strip():
        cfg.patches_dir.mkdir(parents=True, exist_ok=True)
        patch_path = str(cfg.patches_dir / f"{run_id}.diff")
        Path(patch_path).write_text(validation.diff)

    verified = state.verified()
    # "resolved" requires test evidence. The agent claiming success without it is "unverified".
    if validation.ok and verified:
        status = "resolved"
    elif validation.ok and state.finish_status == "done":
        status = "unverified"
    else:
        status = "unresolved"
    summary = state.finish_summary or f"Stopped: {outcome.reason}"

    pr_url = ""
    if open_pr and status == "resolved":
        view.phase("Opening pull request")
        try:
            pr_url = create_pr(issue, repo_path, summary, cfg.github_token)
        except Exception as e:  # PR failure shouldn't lose the result
            validation.problems.append(f"PR creation failed: {e}")

    logger.meta.update({
        "run_id": run_id, "reason": outcome.reason, "verified": verified,
        "reproduced": state.reproduced, "repro_targets": state.repro_targets,
        "baseline_failures": sorted(state.baseline_failures or []),
        "status": status, "finish_status": state.finish_status,
        "steps": state.step, "attempts": state.attempts,
        "test_runs": state.test_runs, "problems": validation.problems,
        "cost": cost.summary(),
    })
    logger.save()

    return TaskResult(
        run_id=run_id, status=status,
        reason=outcome.reason, verified=verified, steps=state.step,
        cost=round(cost.total_cost, 4), patch=validation.diff, patch_path=patch_path,
        summary=summary, problems=validation.problems, pr_url=pr_url, image_tag=image_tag,
    )


def provider_problem(cfg: Config) -> str:
    """Why the configured provider can't be used yet, or "" when it can."""
    if cfg.api_key_required and not cfg.api_key:
        return (f"{cfg.api_key_env} is not set for provider '{cfg.provider}'.\n"
                f"Run `sisyphus config` to choose a provider, add it to {ENV_FILE} as "
                f"{cfg.api_key_env}=..., or export it in your shell.\n"
                f"To use a model on your own machine instead: --provider local --model <name>.")
    return ""


def load_config(args) -> Config | None:
    """Build the Config; at a terminal, run setup once when the provider isn't usable yet."""
    overrides = {k: v for k, v in (("provider", args.provider), ("model", args.model)) if v}
    for attempt in range(2):
        try:
            cfg = Config(**overrides)
            problem = provider_problem(cfg)
        except ValueError as e:
            problem = str(e)
        if not problem:
            return cfg
        print(problem)
        if attempt or overrides or not sys.stdin.isatty():   # flags win over the menu, so don't ask
            return None
        try:
            run_setup()
        except (KeyboardInterrupt, EOFError):
            print("\nSetup cancelled.")
            return None
    return None


def solve(args) -> int:
    cfg = load_config(args)
    if cfg is None:
        return 1
    cfg.max_steps = args.max_steps
    cfg.max_cost_usd = args.max_cost
    cfg.timeout_seconds = args.timeout
    cfg.reproduce_first = not args.no_reproduce
    cfg.sandbox = args.sandbox or cfg.sandbox

    show_banner(cfg, plain=args.plain)
    if args.issue_url:   # one-shot: scripts and CI get the run's exit code
        return solve_one(args.issue_url, cfg, args)

    # Interactive session: keep asking for issues until Ctrl+C (or Ctrl+D) at the prompt.
    print("Paste a GitHub issue link to start. Ctrl+C cancels a run; Ctrl+C at the prompt exits.\n")
    while True:
        try:
            issue_url = input("GitHub issue link › ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nBye.")
            return 0
        if issue_url:
            solve_one(issue_url, cfg, args)
            print()


def solve_one(issue_url: str, cfg: Config, args) -> int:
    view = make_view(plain=args.plain)
    try:
        with view:
            view.phase(f"Fetching issue {issue_url}")
            issue = fetch_issue(issue_url, cfg.github_token)
            view.set_issue(issue)

            view.phase(f"Cloning {issue.owner}/{issue.repo}")
            dest = cfg.repos_dir / f"{issue.owner}__{issue.repo}__{issue.number}"
            repo_path, sha = clone_repo(issue.owner, issue.repo, dest, cfg.github_token, args.commit)
            view.phase(f"Checked out {sha[:10]}")

            result = run_task(issue, repo_path, cfg, open_pr=args.open_pr, view=view)
    except KeyboardInterrupt:
        show_failure("interrupted", plain=args.plain)
        return 130
    except Exception as e:  # bad link, network, clone or sandbox build: say why instead of a traceback
        show_failure(f"{type(e).__name__}: {e}", plain=args.plain)
        return 1

    view.show_result(result)
    return 0 if result.status == "resolved" else 2


def cli():
    parser = argparse.ArgumentParser()   # prog: whichever command started it (sisyphus or agent)
    sub = parser.add_subparsers(dest="command", required=True)

    s = sub.add_parser("solve", help="Resolve a GitHub issue")
    s.add_argument("issue_url", nargs="?", help="GitHub issue link (asked for when omitted)")
    s.add_argument("--commit", default=None, help="Checkout this commit instead of default branch HEAD")
    s.add_argument("--max-steps", type=int, default=40)
    s.add_argument("--max-cost", type=float, default=2.0)
    s.add_argument("--timeout", type=int, default=1800)
    s.add_argument("--open-pr", action="store_true")
    s.add_argument("--no-reproduce", action="store_true")
    s.add_argument("--provider", choices=["anthropic", "gemini", "local"], default=None,
                   help="LLM provider (default: $LLM_PROVIDER or anthropic)")
    s.add_argument("--model", default=None, help="Model id (default: the provider's default model)")
    s.add_argument("--sandbox", choices=["docker", "bwrap"], default=None,
                   help="Where the repo's code runs: docker (default) or bwrap (Linux, no Docker needed)")
    s.add_argument("--plain", action="store_true", help="Plain line-by-line output instead of the live view")

    sub.add_parser("config", help="Choose the model provider and save it")

    # `agent` and `agent --flags` mean `agent solve`, which asks for the issue link.
    argv = sys.argv[1:]
    if not argv or argv[0] not in ("solve", "config", "-h", "--help"):
        argv = ["solve", *argv]
    args = parser.parse_args(argv)
    if args.command == "config":
        try:
            run_setup()
        except (KeyboardInterrupt, EOFError):
            print("\nSetup cancelled.")
            sys.exit(1)
        sys.exit(0)
    sys.exit(solve(args))


if __name__ == "__main__":
    cli()