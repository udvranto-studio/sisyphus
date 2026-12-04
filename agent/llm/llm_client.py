import anthropic


class LLMClient:
    def __init__(self, cfg, cost_tracker):
        self.cfg = cfg
        self.cost = cost_tracker
        self.client = anthropic.Anthropic(api_key=cfg.anthropic_api_key, max_retries=5)

    def create(self, system: str, messages: list, tools: list):
        resp = self.client.messages.create(
            model=self.cfg.model,
            max_tokens=self.cfg.max_output_tokens,
            system=system,
            messages=messages,
            tools=tools,
            cache_control={"type": "ephemeral"},   # the history only grows, so each step reuses the last prefix
        )
        self.cost.add(resp.usage)
        return resp


def make_llm_client(cfg, cost_tracker):
    """The client for cfg.provider. Gemini is imported only when used (optional dependency)."""
    if cfg.provider == "local":
        from agent.llm.local_client import LocalClient
        return LocalClient(cfg, cost_tracker)
    if cfg.provider == "gemini":
        from agent.llm.gemini_client import GeminiClient
        return GeminiClient(cfg, cost_tracker)
    return LLMClient(cfg, cost_tracker)
