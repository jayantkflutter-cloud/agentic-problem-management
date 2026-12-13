import pytest

from apm.agents import runner


@pytest.fixture(autouse=True)
def _no_live_model_calls(monkeypatch):
    """Tests are offline. A test that forgets to fake an agent must fail loudly instead of calling Claude."""

    def refuse(*args, **kwargs):
        pytest.fail("a test tried to call the model; fake the agent function")

    monkeypatch.setattr(runner, "query", refuse)
