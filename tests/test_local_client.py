import json

import pytest
import requests

from agent.config import Config
from agent.core.agent_loop import run_agent
from agent.core.strategy_manager import StrategyManager
from agent.llm.llm_client import make_llm_client
from agent.llm.local_client import LocalClient, to_tools
from agent.tools.registry import TOOL_SCHEMAS
from agent.utils.cost_tracker import CostTracker
from tests.test_agent_loop import build


def local_reply(content=None, *calls, finish="stop", prompt=100, out=20):
    msg = {"role": "assistant", "content": content}
    if calls:
        msg["tool_calls"] = list(calls)
    return {"choices": [{"message": msg, "finish_reason": finish}],
            "usage": {"prompt_tokens": prompt, "completion_tokens": out}}


def call(name, id="", raw=None, **args):
    return {"id": id, "type": "function",
            "function": {"name": name, "arguments": raw if raw is not None else json.dumps(args)}}


class FakeHTTP:
    def __init__(self, replies):
        self.replies, self.requests = list(replies), []

    def post(self, url, **kw):
        self.requests.append({"url": url, "body": kw["json"]})
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        status, data = reply if isinstance(reply, tuple) else (200, reply)
        r = requests.Response()
        r.status_code, r._content = status, json.dumps(data).encode()
        return r


def local_client(cfg, cost, replies):
    client = LocalClient(cfg, cost)
    client.session = FakeHTTP(replies)
    return client


def local_cfg(**kw):
    return Config(provider="local", model="qwen2.5-coder:32b", **kw)


def test_tool_schemas_convert():
    tools = {t["function"]["name"]: t["function"] for t in to_tools(TOOL_SCHEMAS)}
    assert set(tools) == {t["name"] for t in TOOL_SCHEMAS}
    assert tools["view_file"]["parameters"]["required"] == ["path"]
    assert tools["revert_changes"]["parameters"]["type"] == "object"


def test_agent_loop_runs_on_local_model_and_replays_history(tmp_path, monkeypatch):
    monkeypatch.setattr("agent.llm.local_client.time.sleep", lambda s: None)
    replies = [
        local_reply("Let me look.", call("view_file", id="c1", path="a.py"), finish="tool_calls"),
        (503, {"error": "loading model"}),   # retried
        local_reply(None, call("finish", status="done", summary="ok"), prompt=300, out=10),
    ]
    ctx, state, _, logger, issue, _ = build(tmp_path, [])
    ctx.config = local_cfg()
    cost = CostTracker(ctx.config)
    llm = local_client(ctx.config, cost, replies)
    outcome = run_agent(issue, ctx, llm, cost, logger, StrategyManager(ctx.config))

    assert outcome.reason == "agent_finished" and state.finish_summary == "ok"
    reqs = llm.session.requests
    assert reqs[0]["url"] == "http://localhost:11434/v1/chat/completions"
    body = reqs[2]["body"]
    assert body["model"] == "qwen2.5-coder:32b" and body["stream"] is False
    msgs = body["messages"]
    assert [m["role"] for m in msgs] == ["system", "user", "assistant", "tool"]
    assert msgs[2]["content"] == "Let me look."
    assert msgs[2]["tool_calls"][0]["id"] == "c1"
    assert json.loads(msgs[2]["tool_calls"][0]["function"]["arguments"]) == {"path": "a.py"}
    assert msgs[3]["tool_call_id"] == "c1" and "x = 1" in msgs[3]["content"]
    assert (cost.input_tokens, cost.output_tokens, cost.total_cost) == (400, 30, 0.0)


def test_nudge_text_follows_tool_messages():
    cfg = local_cfg()
    llm = local_client(cfg, CostTracker(cfg), [local_reply("ok")])
    history = [
        {"role": "user", "content": "issue"},
        {"role": "assistant", "content": [type("B", (), {"type": "tool_use", "id": "c1", "name": "repo_map", "input": {}, "text": ""})()]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c1", "content": "map"},
                                     {"type": "text", "text": "You seem stuck."}]},
    ]
    llm.create("sys", history, TOOL_SCHEMAS)
    msgs = llm.session.requests[0]["body"]["messages"]
    assert [m["role"] for m in msgs] == ["system", "user", "assistant", "tool", "user"]
    assert msgs[-1]["content"] == "You seem stuck."


def test_missing_ids_and_bad_arguments():
    cfg = local_cfg()
    reply = local_reply(None, call("view_file", raw="{not json"), call("search_code", raw='{"pattern": "x"}'))
    llm = local_client(cfg, CostTracker(cfg), [reply])
    resp = llm.create("sys", [{"role": "user", "content": "hi"}], TOOL_SCHEMAS)
    assert resp.stop_reason == "tool_use"
    a, b = resp.content
    assert a.input == {} and b.input == {"pattern": "x"}
    assert a.id and b.id and a.id != b.id


def test_text_only_reply_maps_stop_reason():
    cfg = local_cfg()
    llm = local_client(cfg, CostTracker(cfg), [local_reply("hmm", finish="length")])
    resp = llm.create("sys", [{"role": "user", "content": "hi"}], TOOL_SCHEMAS)
    assert resp.stop_reason == "max_tokens" and [b.text for b in resp.content] == ["hmm"]


def test_server_errors_are_clear():
    cfg = local_cfg()
    llm = local_client(cfg, CostTracker(cfg), [(400, {"error": "model does not support tools"})])
    with pytest.raises(RuntimeError, match="400.*does not support tools"):
        llm.create("sys", [{"role": "user", "content": "hi"}], TOOL_SCHEMAS)
    llm = local_client(cfg, CostTracker(cfg), [requests.ConnectionError()])
    with pytest.raises(RuntimeError, match="could not reach the local model server"):
        llm.create("sys", [{"role": "user", "content": "hi"}], TOOL_SCHEMAS)


def test_provider_defaults_and_factory():
    with pytest.raises(ValueError, match="needs a model"):
        Config(provider="local", model="")
    cfg = local_cfg(local_base_url="http://box:8000/v1/", local_api_key="secret")
    assert not cfg.api_key_required and cfg.price_output_per_mtok == 0.0
    assert Config(provider="anthropic").api_key_required
    client = make_llm_client(cfg, CostTracker(cfg))
    assert isinstance(client, LocalClient)
    assert client.url == "http://box:8000/v1/chat/completions"
    assert client.session.headers["Authorization"] == "Bearer secret"
