import pytest

# Settings a developer's .env may set (agent/config.py loads it on import). Tests assume the
# defaults, so they are cleared for every test.
ENV_SETTINGS = ("LLM_PROVIDER", "LLM_MODEL", "LOCAL_BASE_URL", "LOCAL_API_KEY")


@pytest.fixture(autouse=True)
def default_settings(monkeypatch):
    for name in ENV_SETTINGS:
        monkeypatch.delenv(name, raising=False)
