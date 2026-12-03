"""Watch the `agent solve` terminal UI without Docker, an API key or any cost.

    python scripts/demo_ui.py            # live panel
    python scripts/demo_ui.py --plain    # line-by-line output (what CI logs and pipes get)
    python scripts/demo_ui.py --fast     # no artificial delays

It runs the real agent loop, tools, state tracking and stopping criteria on a tiny throwaway repo
with a bug in it. Only two things are stand-ins:
- the model: a script that replays a fixed sequence of tool calls (with made-up token usage), and
- the sandbox: commands run with pytest on this machine instead of in a Docker container.

Needs the dev dependencies: pip install -e ".[dev]"
"""
import argparse
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agent.config import Config  # noqa: E402
from agent.core.agent_loop import run_agent  # noqa: E402
from agent.core.state import AgentState  # noqa: E402
from agent.core.strategy_manager import StrategyManager  # noqa: E402
from agent.github.issue_fetcher import Issue  # noqa: E402
from agent.tools.registry import ToolContext  # noqa: E402
from agent.ui import make_view  # noqa: E402
from agent.utils.cost_tracker import CostTracker  # noqa: E402
from agent.utils.trajectory_logger import TrajectoryLogger  # noqa: E402

CALC = '''def add(a, b):
    return a - b


def mul(a, b):
    return a * b


def div(a, b):
    return a // b
'''

TESTS = '''from calc import div, mul


def test_mul():
    assert mul(3, 4) == 12


def test_div():
    # pre-existing failure, unrelated to the issue: shows up in the baseline
    assert div(7, 2) == 3.5
'''

REPRO = '''from calc import add


def test_add_returns_sum():
    assert add(2, 3) == 5
'''

ISSUE = Issue("demo", "calc", 42, "add() returns the difference instead of the sum",
              "calc.add(2, 3) returns -1. Expected 5.")


def tool(i, name, **args):
    return NS(type="tool_use", id=f"t{i}", name=name, input=args)


def text(s):
    return NS(type="text", text=s)


SCRIPT = [
    [text("I'll start with an overview of the repository."), tool(1, "repo_map")],
    [text("calc.py holds add(). Let me read it."), tool(2, "view_file", path="calc.py")],
    [text("add() subtracts. I'll write a repro test before touching the source."),
     tool(3, "create_file", path="repro_add.py", content=REPRO)],
    [tool(4, "run_tests", scope="targeted", paths=["repro_add.py"])],
    [text("Reproduced. Now a full run to record pre-existing failures."), tool(5, "run_tests", scope="full")],
    [text("test_div already fails and is unrelated. Fixing add()."),
     tool(6, "str_replace", path="calc.py", old_str="return a - b", new_str="return a + b")],
    [tool(7, "run_tests", scope="targeted", paths=["repro_add.py"])],
    [text("Repro passes. Full suite to check for regressions."), tool(8, "run_tests", scope="full")],
    # Not reached: once the repro passes and the full suite has no new failures, the run stops as
    # "verified" before the model is asked again. Kept in case the fix does not verify.
    [tool(9, "finish", status="done", summary="add() now returns a + b; repro passes, no new failures.")],
]


class ScriptedLLM:
    def __init__(self, cost, delay):
        self.cost, self.delay, self.replies = cost, delay, list(SCRIPT)

    def create(self, system, messages, tools):
        time.sleep(self.delay)
        self.cost.add(NS(input_tokens=1500, output_tokens=350, cache_read_input_tokens=9000,
                         cache_creation_input_tokens=0))
        blocks = self.replies.pop(0)
        return NS(content=blocks, stop_reason="tool_use")


class LocalSandbox:
    """Runs commands in the repo directory on this machine, with this Python."""

    def __init__(self, repo, delay):
        self.repo, self.delay = repo, delay

    def exec(self, cmd, timeout=None, fresh=False):
        time.sleep(self.delay)
        if isinstance(cmd, str):
            cmd = ["bash", "-c", cmd]
        cmd = [sys.executable if c == "python" else c for c in cmd]
        proc = subprocess.run(cmd, cwd=self.repo, capture_output=True, text=True, timeout=timeout)
        return proc.returncode, proc.stdout + proc.stderr


def make_repo(root: Path) -> Path:
    repo = root / "calc"
    (repo / "tests").mkdir(parents=True)
    (repo / "calc.py").write_text(CALC)
    (repo / "tests" / "__init__.py").write_text("")
    (repo / "tests" / "test_calc.py").write_text(TESTS)
    (repo / "conftest.py").write_text("")   # puts the repo root on sys.path for pytest
    for args in (["init", "-q"], ["add", "."],
                 ["-c", "user.name=demo", "-c", "user.email=demo@example.com", "commit", "-qm", "init"]):
        subprocess.run(["git", *args], cwd=repo, check=True)
    return repo


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--plain", action="store_true", help="line-by-line output instead of the live view")
    parser.add_argument("--fast", action="store_true", help="skip the artificial delays")
    args = parser.parse_args()
    llm_delay, tool_delay = (0, 0) if args.fast else (1.2, 0.8)

    with tempfile.TemporaryDirectory(prefix="sisyphus-demo-") as tmp:
        tmp = Path(tmp)
        cfg = Config()
        cfg.max_steps = 20
        cost = CostTracker(cfg)
        state = AgentState(require_repro=True)
        logger = TrajectoryLogger(tmp / "trajectory.json")

        view = make_view(plain=args.plain)
        with view:
            view.phase("Creating a demo repository")
            repo = make_repo(tmp)
            view.set_issue(ISSUE)
            time.sleep(tool_delay)
            view.phase("Starting sandbox (local stand-in)")
            time.sleep(tool_delay)

            logger.listeners.append(view.on_event)
            view.attach(state, cost, cfg)
            ctx = ToolContext(repo_path=repo, sandbox=LocalSandbox(repo, tool_delay), state=state, config=cfg)
            outcome = run_agent(ISSUE, ctx, ScriptedLLM(cost, llm_delay), cost, logger, StrategyManager(cfg))

        verified = state.verified()
        status = "resolved" if verified else "unverified" if state.finish_status == "done" else "unresolved"
        view.show_result(NS(
            status=status, reason=outcome.reason, verified=verified, steps=state.step,
            cost=round(cost.total_cost, 4),
            summary=state.finish_summary or f"Stopped: {outcome.reason}",
            problems=[], patch_path="", pr_url="",
        ))
    return 0 if status == "resolved" else 2


if __name__ == "__main__":
    sys.exit(main())
