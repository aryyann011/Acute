"""
Model-failover verification - run with:  uv run python verify_fallback.py

Proves the coder's free-tier failover policy WITHOUT calling Gemini:
  1. 429 advances to the next model immediately (no sleep, no retry)
  2. transient 503 retries the same model with backoff, then succeeds
  3. transient failures that outlast the retry budget advance the chain
  4. fatal 400 aborts without hopping models
  5. a model rejecting thinking_config is retried once without it
  6. the total call budget caps a fully failing chain at 6 calls
  7. the sticky cursor does not re-probe a dead model on the next attempt
  8. model_used reports the model that actually served the patch
  9. ACUTE_MODEL pins a single model (no failover)
 10. a call timeout advances instead of retrying (a 10-minute hang must not repeat)
"""
import os
from contextlib import contextmanager
from unittest import mock

import agent.tools.coder as coder_module
from agent.tools.coder import Coder, CodePatch, MultiFilePatch, TOTAL_CALL_BUDGET

PASSED = []

PATCH = MultiFilePatch(edits=[
    CodePatch(filepath="m.py", target_function="f", explanation="x", fixed_code="def f():\n    return 1\n")
])


class FakeApiError(Exception):
    def __init__(self, code: int, message: str = "boom"):
        super().__init__(f"{code} {message}")
        self.code = code


class FakeTimeout(Exception):
    pass


class StubResponse:
    def __init__(self, parsed):
        self.parsed = parsed


class StubModels:
    def __init__(self, script: dict):
        self.script = {model: list(outcomes) for model, outcomes in script.items()}
        self.calls: list[str] = []
        self.configs: list[tuple[str, object]] = []

    def generate_content(self, model, contents, config):
        self.calls.append(model)
        self.configs.append((model, config))
        queue = self.script.get(model)
        outcome = queue.pop(0) if queue else FakeApiError(429)
        if isinstance(outcome, Exception):
            raise outcome
        return StubResponse(outcome)


class StubClient:
    def __init__(self, script: dict):
        self.models = StubModels(script)


@contextmanager
def captured_sleeps():
    slept = []
    with mock.patch.object(coder_module.time, "sleep", lambda seconds: slept.append(seconds)):
        yield slept


def make(script: dict, chain: list[str]) -> Coder:
    return Coder(client=StubClient(script), chain=chain)


def case_429_advances_without_sleep():
    coder = make({"m1": [FakeApiError(429, "RESOURCE_EXHAUSTED")], "m2": [PATCH]}, ["m1", "m2"])
    with captured_sleeps() as slept:
        result = coder.generate_patch("bug", "<ctx/>")
    assert result is PATCH, "second model should serve the patch"
    assert coder.client.models.calls == ["m1", "m2"], coder.client.models.calls
    assert slept == [], "a 429 must not sleep"
    PASSED.append("1. 429 advances immediately")


def case_503_retries_then_succeeds():
    coder = make({"m1": [FakeApiError(503), PATCH], "m2": [PATCH]}, ["m1", "m2"])
    with captured_sleeps() as slept:
        result = coder.generate_patch("bug", "<ctx/>")
    assert result is PATCH
    assert coder.client.models.calls == ["m1", "m1"], coder.client.models.calls
    assert slept == [2], f"one backoff of 2s expected, got {slept}"
    PASSED.append("2. 503 retried on same model")


def case_503_exhausted_advances():
    coder = make({"m1": [FakeApiError(503), FakeApiError(503)], "m2": [PATCH]}, ["m1", "m2"])
    with captured_sleeps():
        result = coder.generate_patch("bug", "<ctx/>")
    assert result is PATCH
    assert coder.client.models.calls == ["m1", "m1", "m2"], coder.client.models.calls
    assert coder.model_used == "m2"
    PASSED.append("3. exhausted retries advance the chain")


def case_400_aborts():
    coder = make({"m1": [FakeApiError(400, "bad request")], "m2": [PATCH]}, ["m1", "m2"])
    result = coder.generate_patch("bug", "<ctx/>")
    assert result is None, "fatal error must not produce a patch"
    assert coder.client.models.calls == ["m1"], "fatal error must not switch models"
    PASSED.append("4. 400 aborts without hopping")


def case_thinking_config_dropped():
    coder = make({"m1": [FakeApiError(400, "thinking_level is unsupported"), PATCH]}, ["m1"])
    result = coder.generate_patch("bug", "<ctx/>")
    assert result is PATCH
    assert coder.client.models.calls == ["m1", "m1"], coder.client.models.calls
    first_config = coder.client.models.configs[0][1]
    second_config = coder.client.models.configs[1][1]
    assert first_config.thinking_config is not None, "first call should carry thinking config"
    assert second_config.thinking_config is None, "retry should drop thinking config"
    PASSED.append("5. thinking config drops on rejection")


def case_budget_caps_a_dead_chain():
    script = {f"m{i}": [FakeApiError(503) for _ in range(10)] for i in range(1, 5)}
    coder = make(script, ["m1", "m2", "m3", "m4"])
    with captured_sleeps():
        result = coder.generate_patch("bug", "<ctx/>")
    assert result is None
    assert len(coder.client.models.calls) == TOTAL_CALL_BUDGET, coder.client.models.calls
    PASSED.append(f"6. call budget caps at {TOTAL_CALL_BUDGET}")


def case_sticky_cursor():
    coder = make({"m1": [FakeApiError(429)], "m2": [PATCH, PATCH]}, ["m1", "m2"])
    with captured_sleeps():
        coder.generate_patch("bug", "<ctx/>")
        coder.generate_patch("bug", "retry", previous_patch=PATCH, failure_output="fail")
    assert coder.client.models.calls == ["m1", "m2", "m2"], coder.client.models.calls
    PASSED.append("7. sticky cursor skips dead model")


def case_model_used_reports_server():
    coder = make({"m1": [FakeApiError(429)], "m2": [PATCH]}, ["m1", "m2"])
    with captured_sleeps():
        coder.generate_patch("bug", "<ctx/>")
    assert coder.model_used == "m2", coder.model_used
    PASSED.append("8. model_used names the real server")


def case_acutemodel_pin():
    with mock.patch.dict(os.environ, {"ACUTE_MODEL": "pinned-model"}):
        pinned = Coder(client=StubClient({}))
    assert pinned.chain == ["pinned-model"], pinned.chain
    PASSED.append("9. ACUTE_MODEL pins one model")


def case_timeout_advances():
    coder = make({"m1": [FakeTimeout("ReadTimeout: request timed out")], "m2": [PATCH]}, ["m1", "m2"])
    with captured_sleeps() as slept:
        result = coder.generate_patch("bug", "<ctx/>")
    assert result is PATCH
    assert coder.client.models.calls == ["m1", "m2"], coder.client.models.calls
    assert slept == [], "a timeout must not sleep/retry the same model"
    PASSED.append("10. timeout advances the chain")


def main():
    case_429_advances_without_sleep()
    case_503_retries_then_succeeds()
    case_503_exhausted_advances()
    case_400_aborts()
    case_thinking_config_dropped()
    case_budget_caps_a_dead_chain()
    case_sticky_cursor()
    case_model_used_reports_server()
    case_acutemodel_pin()
    case_timeout_advances()

    print("\n" + "=" * 60)
    for item in PASSED:
        print(f"  PASS  {item}")
    print("=" * 60)
    print(f"  {len(PASSED)}/10 failover guarantees verified.\n")


if __name__ == "__main__":
    main()
