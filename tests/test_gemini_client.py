import pytest

pytest.importorskip("google.genai")

from google.genai import types  # noqa: E402

from agent.config import Config  # noqa: E402
from agent.core.agent_loop import run_agent  # noqa: E402
from agent.core.strategy_manager import StrategyManager  # noqa: E402
from agent.llm.gemini_client import GeminiClient, to_function_declarations  # noqa: E402
from agent.tools.registry import TOOL_SCHEMAS  # noqa: E402
from agent.utils.cost_tracker import CostTracker  # noqa: E402
from tests.test_agent_loop import build  # noqa: E402


def gemini_reply(*parts, finish="STOP", prompt=100, cached=0, out=20, thoughts=0):
    return types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(role="model", parts=list(parts)), finish_reason=finish)],
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=prompt, cached_content_token_count=cached,
            candidates_token_count=out, thoughts_token_count=thoughts),
    )


def call(name, sig=None, id=None, **args):
    return types.Part(function_call=types.FunctionCall(name=name, args=args, id=id), thought_signature=sig)


class FakeModels:
    def __init__(self, replies):
        self.replies, self.requests = list(replies), []

    def generate_content(self, model, contents, config):
        self.requests.append({"model": model, "contents": list(contents), "config": config})
        return self.replies.pop(0)


def gemini_client(cfg, cost, replies):
    client = GeminiClient(cfg, cost)
    client.client = type("C", (), {"models": FakeModels(replies)})()
    return client


def test_tool_schemas_convert_and_parameterless_tools_have_no_parameters():
    decls = {d.name: d for d in to_function_declarations(TOOL_SCHEMAS)[0].function_declarations}
    assert set(decls) == {t["name"] for t in TOOL_SCHEMAS}
    assert decls["revert_changes"].parameters_json_schema is None
    assert decls["view_file"].parameters_json_schema["required"] == ["path"]


def test_agent_loop_runs_on_gemini_and_replays_history(tmp_path):
    replies = [
        gemini_reply(types.Part(text="Let me look."), call("view_file", sig=b"sig-1", path="a.py")),
        gemini_reply(call("finish", status="done", summary="ok"), prompt=300, cached=200, out=10, thoughts=5),
    ]
    ctx, state, cost, logger, issue, _ = build(tmp_path, [])
    ctx.config.provider, ctx.config.gemini_api_key = "gemini", "test-key"
    llm = gemini_client(ctx.config, cost, replies)
    outcome = run_agent(issue, ctx, llm, cost, logger, StrategyManager(ctx.config))

    assert outcome.reason == "agent_finished" and state.finish_summary == "ok"
    second = llm.client.models.requests[1]["contents"]
    assert [c.role for c in second] == ["user", "model", "user"]
    # the model turn is replayed exactly as received, thought signature included
    assert second[1].parts[1].thought_signature == b"sig-1"
    # the tool result is sent as a function response matched to its call
    resp = second[2].parts[0].function_response
    call_id = second[1].parts[1].function_call.id
    assert call_id and resp.id == call_id and resp.name == "view_file"
    assert "x = 1" in resp.response["output"]
    # usage: cached tokens split out, thinking billed as output
    assert (cost.input_tokens, cost.cache_read_tokens, cost.output_tokens) == (100 + 100, 200, 20 + 15)


def test_text_only_reply_maps_stop_reason():
    cfg = Config(provider="gemini", gemini_api_key="test-key")
    llm = gemini_client(cfg, CostTracker(cfg), [gemini_reply(types.Part(text="hmm"), finish="MAX_TOKENS")])
    resp = llm.create("sys", [{"role": "user", "content": "hi"}], TOOL_SCHEMAS)
    assert resp.stop_reason == "max_tokens"
    assert [b.type for b in resp.content] == ["text"]


def test_thought_parts_are_not_shown_as_text():
    cfg = Config(provider="gemini", gemini_api_key="test-key")
    reply = gemini_reply(types.Part(text="secret reasoning", thought=True), types.Part(text="visible"))
    llm = gemini_client(cfg, CostTracker(cfg), [reply])
    resp = llm.create("sys", [{"role": "user", "content": "hi"}], TOOL_SCHEMAS)
    assert [b.text for b in resp.content] == ["visible"]


def test_provider_defaults():
    cfg = Config(provider="gemini", gemini_api_key="k")
    assert cfg.model == "gemini-3.8-flash" and cfg.price_input_per_mtok == 0.0
    assert cfg.api_key == "k" and cfg.api_key_env == "GEMINI_API_KEY"
    cfg = Config(provider="anthropic")
    assert cfg.model == "claude-sonnet-5-5" and cfg.price_output_per_mtok == 10.0
    with pytest.raises(ValueError):
        Config(provider="nope")
