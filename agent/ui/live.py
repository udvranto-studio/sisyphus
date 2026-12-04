"""Live terminal panel for `agent solve`, built with rich. See agent/ui/view.py for the interface."""
import threading
import time

from rich import box
from rich.console import Console, Group
from rich.live import Live
from rich.panel import Panel
from rich.progress_bar import ProgressBar
from rich.spinner import Spinner
from rich.table import Table
from rich.text import Text

from agent.ui.view import RunView, clip, headline, describe_call, describe_result, fmt_duration, nudge_title

ACTIVITY_ROWS = 10
MARKS = {
    "running": ("…", "cyan"),
    "ok": ("✓", "green"),
    "fail": ("✗", "red"),
    "error": ("!", "yellow"),
}
TOOL_STYLE = {"str_replace": "magenta", "create_file": "magenta", "revert_changes": "magenta",
              "run_tests": "blue", "finish": "bold"}
STATUS_STYLE = {"resolved": "bold green", "unverified": "bold yellow", "unresolved": "bold red"}


class LiveView(RunView):
    def __init__(self, console: Console | None = None):
        self.console = console or Console()
        self.lock = threading.Lock()
        self.live = None
        self.issue = None
        self.setup: list[list] = []        # [text, done]
        self.state = self.cost = self.cfg = None
        self.started = None
        self.model = ""
        self.activity: list[dict] = []
        self.current = ""                  # what the agent is doing right now
        self.thought = ""
        self.nudge = ""
        self.nudge_step = 0
        self.stopped = ""
        self.spinner = Spinner("dots", style="cyan")

    # lifecycle -----------------------------------------------------------------------------

    def __enter__(self):
        self.live = Live(console=self.console, get_renderable=self._render,
                         refresh_per_second=8, transient=False, redirect_stdout=True,
                         redirect_stderr=True)
        self.live.start()
        return self

    def __exit__(self, *exc):
        with self.lock:
            for step in self.setup:
                step[1] = True
            if exc[0] is not None and self.setup and self.setup[-1][0] == self.current:
                self.setup[-1][1] = "failed"   # the setup step that raised
            self.current = ""
        if self.live:
            self.live.refresh()
            self.live.stop()
        return False

    # events --------------------------------------------------------------------------------

    def set_issue(self, issue):
        with self.lock:
            self.issue = issue

    def phase(self, text):
        with self.lock:
            for step in self.setup:
                step[1] = True
            self.setup.append([text, False])
            self.current = text

    def attach(self, state, cost, cfg):
        with self.lock:
            for step in self.setup:
                step[1] = True
            self.state, self.cost, self.cfg = state, cost, cfg
            self.current = "Starting the agent"

    def on_event(self, e):
        kind = e["kind"]
        with self.lock:
            if kind == "start":
                self.started = e["t"]
                self.model = e.get("model", "")
            elif kind == "thinking":
                self.current = f"Waiting for the model (step {e['step']})"
            elif kind == "assistant":
                if e.get("text", "").strip():
                    self.thought = e["text"].strip()
                self.current = ""
            elif kind == "tool_start":
                detail = describe_call(e["name"], e.get("input"))
                self.current = f"Running {e['name']}  {clip(detail, 70)}"
                self.activity.append({"step": e["step"], "name": e["name"], "detail": detail,
                                      "outcome": "running", "note": "", "t0": e["t"], "t1": None})
            elif kind == "tool":
                outcome, note = describe_result(e["name"], e.get("output", ""), self.state)
                row = self.activity[-1] if self.activity else None
                if row is None or row["outcome"] != "running" or row["name"] != e["name"]:
                    row = {"step": e["step"], "name": e["name"],
                           "detail": describe_call(e["name"], e.get("input")), "t0": e["t"]}
                    self.activity.append(row)
                row.update(outcome=outcome, note=note, t1=e["t"])
                self.current = ""
                if self.nudge and e["step"] > self.nudge_step:
                    self.nudge = ""
            elif kind == "nudge":
                self.nudge, self.nudge_step = nudge_title(e["text"]), e["step"]
            elif kind == "stop":
                self.stopped = e["reason"]
                self.current = ""

    # rendering -----------------------------------------------------------------------------

    def _render(self):
        with self.lock:
            parts = [self._header()]
            if self.state is None:
                parts.append(self._setup_list())
            else:
                parts += [self._budgets(), self._checks(), self._activity_table()]
                if self.thought:
                    parts.append(self._thought())
                if self.nudge:
                    parts.append(Text.assemble(("  nudge ", "bold yellow"), (self.nudge, "yellow")))
            parts.append(self._status_line())
            title = "sisyphus"
            if self.issue:
                title += f" · {self.issue.owner}/{self.issue.repo}#{self.issue.number}"
            return Panel(Group(*parts), title=f"[bold]{title}[/]", title_align="left",
                         border_style="blue", box=box.ROUNDED, padding=(0, 1))

    def _header(self):
        if not self.issue:
            return Text("Preparing run", style="dim")
        header = Text(clip(self.issue.title, 110), style="bold")
        if self.model:
            header.append(f"  {self.model}", style="dim")
        return header

    def _setup_list(self):
        lines = [Text.assemble((" ✗ ", "red"), (text, "red")) if done == "failed"
                 else Text.assemble((" ✓ ", "green"), (text, "dim")) for text, done in self.setup if done]
        return Group(*lines) if lines else Text("")

    def _bar(self, label, value_text, fraction):
        style = "green" if fraction < 0.6 else "yellow" if fraction < 0.85 else "red"
        return (Text(label, style="dim"), Text(value_text),
                ProgressBar(total=1.0, completed=min(1.0, fraction), width=24,
                            complete_style=style, finished_style="red"))

    def _budgets(self):
        cfg, state, cost = self.cfg, self.state, self.cost
        elapsed = (time.time() - self.started) if self.started else 0.0
        grid = Table.grid(padding=(0, 2))
        grid.add_column(justify="right")
        grid.add_column(min_width=16)
        grid.add_column()
        grid.add_row(*self._bar("Step", f"{state.step} / {cfg.max_steps}", state.step / cfg.max_steps))
        grid.add_row(*self._bar("Cost", f"${cost.total_cost:.2f} / ${cfg.max_cost_usd:.2f}",
                                cost.total_cost / cfg.max_cost_usd if cfg.max_cost_usd else 0))
        grid.add_row(*self._bar("Time", f"{fmt_duration(elapsed)} / {fmt_duration(cfg.timeout_seconds)}",
                                elapsed / cfg.timeout_seconds if cfg.timeout_seconds else 0))
        return grid

    def _checks(self):
        s = self.state

        def item(ok, label, detail="", pending_style="dim"):
            mark, style = ("✓", "green") if ok else ("○", pending_style)
            return Text.assemble((f"{mark} ", style), (label, "" if ok else "dim"),
                                 (f" {detail}" if detail else "", "dim"))

        if not s.require_repro:
            repro = item(True, "Repro", "(skipped)")
        else:
            repro = item(s.reproduced, "Reproduced",
                         f"({len(s.repro_targets)} test{'s' * (len(s.repro_targets) != 1)})" if s.reproduced else "")
        if s.baseline_failures is None:
            baseline = item(False, "Baseline", "(full suite not run yet)")
        else:
            baseline = item(True, "Baseline", f"({len(s.baseline_failures)} pre-existing failures)")
        edits = item(s.source_edits > 0, "Source edits", f"({s.source_edits})")
        verified = item(s.verified(), "Verified")
        row = Text("  ").join([repro, baseline, edits, verified])
        if s.attempts > 1:
            row.append(f"  attempt {s.attempts}", style="magenta")
        return row

    def _activity_table(self):
        table = Table(box=box.SIMPLE_HEAD, expand=True, show_edge=False, pad_edge=False,
                      header_style="dim")
        table.add_column("step", justify="right", width=4)
        table.add_column("", width=1)
        table.add_column("tool", width=14, no_wrap=True)
        table.add_column("target", ratio=1, no_wrap=True, overflow="ellipsis")
        table.add_column("result", ratio=1, no_wrap=True, overflow="ellipsis")
        table.add_column("time", justify="right", width=6)
        rows = self.activity[-ACTIVITY_ROWS:]
        hidden = len(self.activity) - len(rows)
        if hidden:
            table.add_row("", "", Text(f"… {hidden} earlier", style="dim"), "", "", "")
        now = time.time()
        for r in rows:
            mark, style = MARKS[r["outcome"]]
            took = (r["t1"] or now) - r["t0"]
            name_style = TOOL_STYLE.get(r["name"], "")
            table.add_row(str(r["step"]), Text(mark, style=style), Text(r["name"], style=name_style),
                          r["detail"], Text(r["note"], style=style if r["outcome"] != "ok" else "dim"),
                          Text(f"{took:.0f}s" if took >= 1 else "", style="dim"))
        if not rows:
            table.add_row("", "", Text("no tool calls yet", style="dim"), "", "", "")
        return table

    def _thought(self):
        lines = [l for l in self.thought.splitlines() if l.strip()][-2:]
        return Text.assemble(("  model ", "bold dim"), (clip(" ".join(lines), 160), "italic dim"))

    def _status_line(self):
        if self.stopped:
            return Text(f"Stopped: {self.stopped}", style="bold")
        if self.current:
            return self._spin(self.current)
        return Text("")

    def _spin(self, text):
        grid = Table.grid(padding=(0, 1))
        grid.add_row(self.spinner, Text(text, style="cyan"))
        return grid

    # final result --------------------------------------------------------------------------

    def show_result(self, result):
        grid = Table.grid(padding=(0, 2))
        grid.add_column(style="dim", justify="right")
        grid.add_column()
        grid.add_row("Status", Text.assemble((result.status, STATUS_STYLE.get(result.status, "bold")),
                                             (f"  ({result.reason})", "dim")))
        grid.add_row("Verified", Text("yes", style="green") if result.verified else Text("no", style="red"))
        grid.add_row("Steps", str(result.steps))
        grid.add_row("Cost", f"${result.cost:.4f}")
        grid.add_row("Summary", result.summary)
        if result.problems:
            grid.add_row("Problems", Text("\n".join(result.problems), style="yellow"))
        if result.patch_path:
            grid.add_row("Patch", result.patch_path)
        if result.pr_url:
            grid.add_row("PR", result.pr_url)
        border = {"resolved": "green", "unverified": "yellow"}.get(result.status, "red")
        self.console.print(Text(headline(result), style=STATUS_STYLE.get(result.status, "bold red")))
        self.console.print(Panel(grid, title="[bold]Result[/]", title_align="left",
                                 border_style=border, box=box.ROUNDED))
