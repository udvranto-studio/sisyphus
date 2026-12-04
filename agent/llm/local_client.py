"""Local-model backend with the same interface as LLMClient.

Talks to any server with an OpenAI-compatible chat completions API: Ollama, LM Studio, the
llama.cpp server, vLLM. Uses plain HTTP (requests), so it needs no extra package.

The agent loop speaks Anthropic's message format (see gemini_client.py). This client translates
the history into OpenAI chat messages on every call: assistant tool_use blocks become
`tool_calls`, each tool_result becomes a `role: "tool"` message, and any text sent along with the
results (nudges) follows as a user message. Replies are converted back into blocks of the same
shape as the anthropic SDK's.
"""
import itertools
import json
import time

import requests

STOP_REASONS = {"stop": "end_turn", "length": "max_tokens", "tool_calls": "tool_use"}
RETRIES = 3   # for 5xx answers; a refused connection or a timeout fails at once


class Block:
    """A content block shaped like the anthropic SDK's TextBlock / ToolUseBlock."""

    def __init__(self, type, text="", id="", name="", input=None):
        self.type, self.text, self.id, self.name, self.input = type, text, id, name, input or {}

    def __repr__(self):
        return f"Block({self.type!r}, {self.name or self.text[:40]!r})"


class Usage:
    def __init__(self, usage):
        usage = usage or {}
        self.input_tokens = usage.get("prompt_tokens", 0) or 0
        self.output_tokens = usage.get("completion_tokens", 0) or 0
        self.cache_creation_input_tokens = self.cache_read_input_tokens = 0


class Response:
    def __init__(self, content, stop_reason, usage):
        self.content, self.stop_reason, self.usage = content, stop_reason, usage


def to_tools(tool_schemas):
    return [{"type": "function", "function": {
        "name": t["name"],
        "description": t.get("description", ""),
        "parameters": t.get("input_schema") or {"type": "object", "properties": {}},
    }} for t in tool_schemas]


def to_messages(system, messages):
    """System prompt + Anthropic-style history -> OpenAI chat messages."""
    out = [{"role": "system", "content": system}]
    for msg in messages:
        content = msg["content"]
        if msg["role"] == "assistant":
            text = "\n".join(b.text for b in content if b.type == "text" and b.text)
            calls = [{"id": b.id, "type": "function",
                      "function": {"name": b.name, "arguments": json.dumps(b.input)}}
                     for b in content if b.type == "tool_use"]
            m = {"role": "assistant", "content": text}
            if calls:
                m["tool_calls"] = calls
            out.append(m)
            continue

        if isinstance(content, str):
            out.append({"role": "user", "content": content})
            continue
        texts = []
        for item in content:
            if item.get("type") == "tool_result":
                out.append({"role": "tool", "tool_call_id": item["tool_use_id"],
                            "content": str(item.get("content", ""))})
            elif item.get("type") == "text":
                texts.append(item["text"])
        if texts:   # tool messages must directly follow the assistant turn, so text goes after them
            out.append({"role": "user", "content": "\n\n".join(texts)})
    return out


def from_response(data, ids):
    choices = data.get("choices") or []
    if not choices:
        raise RuntimeError(f"local model server returned no choices: {str(data)[:500]}")
    choice = choices[0]
    msg = choice.get("message") or {}
    blocks = []
    if msg.get("content"):
        blocks.append(Block("text", text=msg["content"]))
    for call in msg.get("tool_calls") or []:
        fn = call.get("function") or {}
        args = fn.get("arguments") or {}
        if isinstance(args, str):
            try:
                args = json.loads(args) if args.strip() else {}
            except json.JSONDecodeError:
                # Malformed arguments: the call goes through with none, and the tool's error
                # ("missing required argument ...") tells the model what went wrong.
                args = {}
        if not isinstance(args, dict):
            args = {}
        blocks.append(Block("tool_use", id=call.get("id") or f"call_{next(ids)}",
                            name=fn.get("name", ""), input=args))

    finish = choice.get("finish_reason") or "stop"
    stop = "tool_use" if any(b.type == "tool_use" for b in blocks) else STOP_REASONS.get(finish, finish)
    return Response(blocks, stop, Usage(data.get("usage")))


class LocalClient:
    def __init__(self, cfg, cost_tracker):
        self.cfg = cfg
        self.cost = cost_tracker
        self.ids = itertools.count(1)
        self.url = cfg.local_base_url.rstrip("/") + "/chat/completions"
        self.session = requests.Session()
        if cfg.local_api_key:
            self.session.headers["Authorization"] = f"Bearer {cfg.local_api_key}"

    def _post(self, body):
        for attempt in range(RETRIES + 1):
            try:
                r = self.session.post(self.url, json=body, timeout=self.cfg.local_timeout)
            except requests.ConnectionError as e:
                raise RuntimeError(
                    f"could not reach the local model server at {self.cfg.local_base_url} "
                    "(is Ollama / LM Studio / llama.cpp running? set LOCAL_BASE_URL if it is elsewhere)"
                ) from e
            except requests.Timeout as e:   # a slow model will be just as slow on a retry
                raise RuntimeError(f"local model server did not answer within {self.cfg.local_timeout}s") from e
            if r.status_code >= 500 and attempt < RETRIES:
                time.sleep(2 ** attempt)
                continue
            if r.status_code >= 400:
                # e.g. Ollama: 'registry.ollama.ai/library/x does not support tools'
                raise RuntimeError(f"local model server returned {r.status_code}: {r.text[:500]}")
            return r.json()

    def create(self, system: str, messages: list, tools: list):
        data = self._post({
            "model": self.cfg.model,
            "messages": to_messages(system, messages),
            "tools": to_tools(tools),
            "max_tokens": self.cfg.max_output_tokens,
            "stream": False,
        })
        out = from_response(data, self.ids)
        self.cost.add(out.usage)
        return out
