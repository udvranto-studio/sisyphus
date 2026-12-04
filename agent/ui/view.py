"""Progress display for `agent solve`.

The agent loop reports what it does through TrajectoryLogger events; a view subscribes to them
(logger.listeners) and also reads AgentState and CostTracker directly for the budget and
verification picture. Views only display. They never change how a run behaves.

- LiveView (agent/ui/live.py): a live-updating panel, used when stdout is a terminal.
- PlainView: one line per step, for pipes, CI logs and --plain.
- NullView: shows nothing (benchmark runs, tests).
"""
import sys


def clip(text, n: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 1] + "…"


def describe_call(name: str, args: dict) -> str:
    """A short, human-readable description of a tool call's arguments."""
    args = args or {}
    if name == "view_file":
        rng = ""
        if args.get("start_line") or args.get("end_line"):
            rng = f":{args.get('start_line', 1)}-{args.get('end_line', '')}"
        return f"{args.get('path', '')}{rng}"
    if name == "search_code":
        where = args.get("path") or args.get("glob") or ""
        return f"/{args.get('pattern', '')}/" + (f" in {where}" if where else "")
    if name == "find_symbol":
        return str(args.get("name", ""))
    if name == "repo_map":
        return str(args.get("path") or ".")
    if name in ("str_replace", "create_file"):
        return str(args.get("path", ""))
    if name == "run_tests":
        paths = args.get("paths") or []
        if isinstance(paths, str):
            paths = [paths]
        scope = args.get("scope", "targeted")
        return "full suite" if scope == "full" else ", ".join(paths) or scope
    if name == "run_shell":
        return "$ " + " ".join(str(args.get("command", "")).split())   # one table row, even for scripts
    if name == "finish":
        return str(args.get("status", ""))
    return ""


def describe_result(name: str, output: str, state) -> tuple[str, str]:
    """(outcome, note) for a finished tool call. outcome is "ok", "fail" or "error"."""
    output = output or ""
    if output.startswith("ERROR"):
        return "error", output.removeprefix("ERROR:").strip().splitlines()[0] if output.strip() else "error"
    if name == "run_tests" and state is not None and state.test_runs:
        run = state.test_runs[-1]
        parts = []
        if run["failed"]:
            parts.append(f"{run['failed']} failed")
        if run["errors"]:
            parts.append(f"{run['errors']} errors")
        if run["passed"] or not parts:
            parts.append(f"{run['passed']} passed")
        if not run["complete"]:
            parts.append("incomplete")
        note = ", ".join(parts)
        # Failures on the unmodified code are expected: they reproduce the bug or set the baseline.
        if not run["ok"] and state.source_edits == 0:
            if run["scope"] == "targeted" and state.reproduced and set(run["paths"]) & set(state.repro_targets):
                return "ok", "bug reproduced · " + note
            if run["scope"] == "full" and run["complete"]:
                return "ok", "baseline · " + note
        if (not run["ok"] and run["scope"] == "full" and run["complete"]
                and state.baseline_failures is not None and set(run["failed_ids"]) <= state.baseline_failures):
            return "ok", "no new failures · " + note
        return ("ok" if run["ok"] else "fail"), note
    if name == "finish":
        return "ok", "run ended by agent"
    return "ok", ""


def nudge_title(text: str) -> str:
    text = text.removeprefix("[system note]").strip()
    return text.split(". ")[0].rstrip(".")


def fmt_duration(seconds: float) -> str:
    seconds = max(0, int(seconds))
    return f"{seconds // 60}:{seconds % 60:02d}"


class RunView:
    """Interface shared by all views. Use as a context manager around the whole run."""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def set_issue(self, issue):
        pass

    def phase(self, text: str):
        """A setup step started (fetching, cloning, building the sandbox ...)."""

    def attach(self, state, cost, cfg):
        """The agent loop is about to start; read live numbers from these objects."""

    def on_event(self, event: dict):
        """Called for every TrajectoryLogger event (see logger.listeners)."""

    def show_result(self, result):
        """Print the final outcome after the run (and the live display) has ended."""


class NullView(RunView):
    pass


class PlainView(RunView):
    """Line-oriented output: readable in logs and when piped."""

    def __init__(self, stream=None):
        self.out = stream or sys.stdout
        self.state = None
        self.started = None

    def _print(self, text=""):
        print(text, file=self.out, flush=True)

    def set_issue(self, issue):
        self._print(f"Issue: {issue.owner}/{issue.repo}#{issue.number}  {issue.title}")

    def phase(self, text):
        self._print(f"-> {text}")

    def attach(self, state, cost, cfg):
        self.state = state

    def on_event(self, e):
        kind = e["kind"]
        if kind == "start":
            self.started = e["t"]
            self._print(f"Model: {e.get('model', '')}")
        elif kind == "tool":
            outcome, note = describe_result(e["name"], e.get("output", ""), self.state)
            mark = {"ok": "ok  ", "fail": "FAIL", "error": "ERR "}[outcome]
            line = f"[{e['step']:>2}] {mark} {e['name']:<14} {clip(describe_call(e['name'], e.get('input')), 60)}"
            if note:
                line += f"  ({clip(note, 70)})"
            self._print(line)
        elif kind == "nudge":
            self._print(f"     nudge: {nudge_title(e['text'])}")
        elif kind == "stop":
            elapsed = f" after {fmt_duration(e['t'] - self.started)}" if self.started else ""
            self._print(f"Stopped: {e['reason']}{elapsed}")

    def show_result(self, result):
        self._print()
        self._print("=" * 60)
        self._print(headline(result))
        self._print(f"Status:   {result.status} ({result.reason})")
        self._print(f"Verified: {result.verified}   Steps: {result.steps}   Cost: ${result.cost}")
        self._print(f"Summary:  {result.summary}")
        if result.problems:
            self._print("Problems: " + "; ".join(result.problems))
        if result.patch_path:
            self._print(f"Patch:    {result.patch_path}")
        if result.pr_url:
            self._print(f"PR:       {result.pr_url}")


NAME = "Sisyphus"


def headline(result) -> str:
    """One line saying whether the run passed, and why not when it didn't."""
    if result.status == "resolved":
        return "✓ PASSED: issue resolved, fix verified by tests"
    if result.status == "unverified":
        return "! NOT VERIFIED: a patch was made but no test proves it"
    why = "; ".join([result.reason, *result.problems])   # why it stopped, then what's wrong with the patch
    return f"✗ FAILED: {why}"


def _rich_console(plain):
    if plain or not sys.stdout.isatty():
        return None
    try:
        from rich.console import Console
    except ImportError:
        return None
    return Console()


def show_banner(cfg, plain: bool = False):
    """Agent name plus the provider and model in use, shown once at startup."""
    console = _rich_console(plain)
    if console is None:
        print(f"{NAME}  ·  {cfg.provider} / {cfg.model}\n", flush=True)
        return
    from rich.panel import Panel
    from rich.text import Text
    body = Text.assemble((f"✻ {NAME}", "bold cyan"), ("\nautonomous GitHub issue solver\n\n", "dim"),
                         ("provider  ", "dim"), (cfg.provider, "bold"),
                         ("\nmodel     ", "dim"), (cfg.model, "bold"))
    console.print(Panel(body, border_style="cyan", expand=False, padding=(0, 2)))


def show_failure(reason: str, plain: bool = False):
    console = _rich_console(plain)
    if console is None:
        print(f"✗ FAILED: {reason}", flush=True)
    else:
        from rich.text import Text
        console.print(Text.assemble(("✗ FAILED ", "bold red"), (reason, "red")))


def make_view(plain: bool = False) -> RunView:
    """LiveView on an interactive terminal, PlainView otherwise (or when asked for)."""
    if not plain and sys.stdout.isatty():
        try:
            from agent.ui.live import LiveView
        except ImportError:   # rich not installed
            return PlainView()
        return LiveView()
    return PlainView()

