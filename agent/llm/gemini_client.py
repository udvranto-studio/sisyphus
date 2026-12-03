"""Gemini backend with the same interface as LLMClient.

The agent loop speaks Anthropic's message format: assistant content is a list of blocks with
.type "text" / "tool_use" (.id, .name, .input), and tool results come back as user messages
holding {"type": "tool_result", "tool_use_id", "content"} dicts plus optional text. This client
translates that history into Gemini contents on every call and converts Gemini's reply back into
blocks of the same shape, so nothing else in the agent needs to know which provider is used.

Thought signatures: Gemini attaches signatures to the parts of its replies and requires them to
be sent back unchanged. Each reply's original Content is therefore kept on the returned block
list (GeminiBlocks.raw) and replayed as is, instead of being rebuilt from the blocks.
"""
import itertools

try:
    from google import genai
    from google.genai import types
except ImportError as e:  # optional dependency
    raise ImportError('Gemini support needs the google-genai package: pip install -e ".[gemini]"') from e


class Block:
    """A content block shaped like the anthropic SDK's TextBlock / ToolUseBlock."""

    def __init__(self, type, text="", id="", name="", input=None):
        self.type, self.text, self.id, self.name, self.input = type, text, id, name, input or {}

    def __repr__(self):
        return f"Block({self.type!r}, {self.name or self.text[:40]!r})"


class GeminiBlocks(list):
    """The blocks of one reply, plus the Content Gemini returned (replayed verbatim)."""

    raw = None


class Usage:
    def __init__(self, meta):
        prompt = getattr(meta, "prompt_token_count", 0) or 0
        cached = getattr(meta, "cached_content_token_count", 0) or 0
        # Same split as the anthropic SDK: input_tokens excludes cached tokens. Thinking tokens
        # are billed as output.
        self.input_tokens = max(0, prompt - cached)
        self.cache_read_input_tokens = cached
        self.cache_creation_input_tokens = 0   # Gemini's implicit caching has no write charge
        self.output_tokens = ((getattr(meta, "candidates_token_count", 0) or 0)
                              + (getattr(meta, "thoughts_token_count", 0) or 0))


class Response:
    def __init__(self, content, stop_reason, usage):
        self.content, self.stop_reason, self.usage = content, stop_reason, usage


STOP_REASONS = {"STOP": "end_turn", "MAX_TOKENS": "max_tokens"}


def to_function_declarations(tool_schemas):
    decls = []
    for t in tool_schemas:
        schema = t.get("input_schema") or {}
        kwargs = {"name": t["name"], "description": t.get("description", "")}
        if schema.get("properties"):   # parameterless tools must not declare an empty object
            kwargs["parameters_json_schema"] = schema
        decls.append(types.FunctionDeclaration(**kwargs))
    return [types.Tool(function_declarations=decls)]


def to_contents(messages):
    """Anthropic-style history -> list of Gemini Content."""
    contents, names = [], {}   # names: tool_use_id -> tool name (function responses need it)
    for msg in messages:
        content = msg["content"]
        if msg["role"] == "assistant":
            for b in content:
                if getattr(b, "type", None) == "tool_use":
                    names[b.id] = b.name
            if getattr(content, "raw", None) is not None:
                contents.append(content.raw)
                continue
            parts = []
            for b in content:
                if b.type == "text" and b.text:
                    parts.append(types.Part(text=b.text))
                elif b.type == "tool_use":
                    parts.append(types.Part(function_call=types.FunctionCall(id=b.id, name=b.name, args=b.input)))
            contents.append(types.Content(role="model", parts=parts or [types.Part(text="")]))
            continue

        if isinstance(content, str):
            contents.append(types.Content(role="user", parts=[types.Part(text=content)]))
            continue
        parts = []
        for item in content:
            if item.get("type") == "tool_result":
                call_id = item["tool_use_id"]
                parts.append(types.Part(function_response=types.FunctionResponse(
                    id=call_id, name=names.get(call_id, "tool"), response={"output": item.get("content", "")})))
            elif item.get("type") == "text":
                parts.append(types.Part(text=item["text"]))
        contents.append(types.Content(role="user", parts=parts))
    return contents


def from_response(resp, ids):
    if not resp.candidates:
        feedback = getattr(resp, "prompt_feedback", None)
        raise RuntimeError(f"Gemini returned no candidates (prompt feedback: {feedback})")
    cand = resp.candidates[0]
    blocks = GeminiBlocks()
    blocks.raw = cand.content
    for part in (cand.content.parts if cand.content and cand.content.parts else []):
        if part.function_call:
            fc = part.function_call
            # Not every model returns call ids. A generated one is written into the replayed
            # Content too, so the function response can be matched to its call.
            fc.id = fc.id or f"call_{next(ids)}"
            blocks.append(Block("tool_use", id=fc.id, name=fc.name, input=dict(fc.args or {})))
        elif part.text and not part.thought:
            blocks.append(Block("text", text=part.text))

    finish = getattr(cand.finish_reason, "name", str(cand.finish_reason or ""))
    if any(b.type == "tool_use" for b in blocks):
        stop = "tool_use"
    else:
        stop = STOP_REASONS.get(finish, finish.lower() or "end_turn")
    return Response(blocks, stop, Usage(resp.usage_metadata))


class GeminiClient:
    def __init__(self, cfg, cost_tracker):
        self.cfg = cfg
        self.cost = cost_tracker
        self.ids = itertools.count(1)
        self.client = genai.Client(
            api_key=cfg.gemini_api_key,
            # Free-tier per-minute limits are low; back off on 429 / 5xx instead of failing the run.
            http_options=types.HttpOptions(retry_options=types.HttpRetryOptions(
                attempts=8, initial_delay=2.0, max_delay=60.0)),
        )

    def create(self, system: str, messages: list, tools: list):
        resp = self.client.models.generate_content(
            model=self.cfg.model,
            contents=to_contents(messages),
            config=types.GenerateContentConfig(
                system_instruction=system,
                tools=to_function_declarations(tools),
                max_output_tokens=self.cfg.max_output_tokens,
                automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            ),
        )
        out = from_response(resp, self.ids)
        self.cost.add(out.usage)
        return out
