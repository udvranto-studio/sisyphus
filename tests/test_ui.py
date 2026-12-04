import io
from types import SimpleNamespace as NS

from agent.core.agent_loop import run_agent
from agent.core.state import AgentState
from agent.core.strategy_manager import StrategyManager
from agent.ui.view import PlainView, describe_call, describe_result
from tests.test_agent_loop import build, reply, tool_call


def test_logger_notifies_listeners_for_logged_and_emitted_events(tmp_path):
    from agent.utils.trajectory_logger import TrajectoryLogger
    log = TrajectoryLogger(tmp_path / "t.json")
    seen = []
    log.listeners.append(lambda e: seen.append(e["kind"]))
    log.log("a")
    log.emit("progress")
    assert seen == ["a", "progress"]
    assert [e["kind"] for e in log.events] == ["a"]   # emitted events are not recorded


def test_describe_call():
    assert describe_call("view_file", {"path": "a.py", "start_line": 3, "end_line": 9}) == "a.py:3-9"
    assert describe_call("run_tests", {"scope": "full"}) == "full suite"
    assert describe_call("run_tests", {"scope": "targeted", "paths": ["x.py", "y.py"]}) == "x.py, y.py"
    assert describe_call("run_shell", {"command": "ls"}) == "$ ls"
    assert describe_call("search_code", {"pattern": "foo", "glob": "*.py"}) == "/foo/ in *.py"


def _run(**kw):
    base = dict(passed=0, failed=0, errors=0, complete=True, ok=False, scope="targeted", paths=["repro_x.py"])
    return {**base, **kw}


def test_describe_result_marks_expected_failures_ok():
    state = AgentState()
    state.reproduced, state.repro_targets = True, ["repro_x.py"]
    state.test_runs = [_run(failed=1)]
    assert describe_result("run_tests", "", state) == ("ok", "bug reproduced · 1 failed")
    state.test_runs = [_run(scope="full", paths=[], passed=10, failed=2)]
    assert describe_result("run_tests", "", state) == ("ok", "baseline · 2 failed, 10 passed")
    state.source_edits = 1   # after a fix: only failures beyond the baseline count
    state.baseline_failures = {"t::a"}
    state.test_runs = [_run(scope="full", paths=[], passed=10, failed=1, failed_ids=["t::a"])]
    assert describe_result("run_tests", "", state) == ("ok", "no new failures · 1 failed, 10 passed")
    state.test_runs = [_run(scope="full", paths=[], passed=10, failed=1, failed_ids=["t::b"])]
    assert describe_result("run_tests", "", state)[0] == "fail"
    state.test_runs = [_run(failed=1)]
    assert describe_result("run_tests", "", state) == ("fail", "1 failed")


def test_describe_result_errors():
    assert describe_result("str_replace", "ERROR: old_str not found\nmore", None) == ("error", "old_str not found")
    assert describe_result("view_file", "1| x = 1", None) == ("ok", "")


def test_plain_view_prints_one_line_per_tool(tmp_path):
    replies = [
        reply(tool_call("1", "view_file", path="a.py")),
        reply(tool_call("2", "finish", status="done", summary="ok")),
    ]
    ctx, state, cost, logger, issue, llm = build(tmp_path, replies)
    out = io.StringIO()
    view = PlainView(out)
    logger.listeners.append(view.on_event)
    view.attach(state, cost, ctx.config)
    run_agent(issue, ctx, llm, cost, logger, StrategyManager(ctx.config))
    lines = out.getvalue().splitlines()
    assert lines[0] == "Model: claude-sonnet-5-5"
    assert lines[1].startswith("[ 1] ok   view_file")
    assert "finish" in lines[2]
    assert lines[-1].startswith("Stopped: agent_finished")


def test_live_view_renders_without_a_terminal(tmp_path):
    from rich.console import Console
    from agent.ui.live import LiveView
    replies = [
        reply(NS(type="text", text="Looking."), tool_call("1", "view_file", path="a.py")),
        reply(tool_call("2", "finish", status="done", summary="ok")),
    ]
    ctx, state, cost, logger, issue, llm = build(tmp_path, replies)
    console = Console(file=io.StringIO(), width=100)
    view = LiveView(console)
    view.set_issue(issue)
    view.phase("Starting sandbox")
    logger.listeners.append(view.on_event)
    view.attach(state, cost, ctx.config)
    run_agent(issue, ctx, llm, cost, logger, StrategyManager(ctx.config))
    console.print(view._render())
    text = console.file.getvalue()
    assert "o/r#1" in text and "view_file" in text and "Stopped: agent_finished" in text


def test_headline_says_pass_or_fail_and_why():
    from types import SimpleNamespace as NS
    from agent.ui.view import headline
    assert headline(NS(status="resolved", problems=[], reason="finished")).startswith("✓ PASSED")
    failed = headline(NS(status="unresolved", problems=[], reason="max steps reached"))
    assert failed.startswith("✗ FAILED") and "max steps reached" in failed
