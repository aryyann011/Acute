import os
import re
import time
from loguru import logger
from google import genai
from google.genai import types
from pydantic import BaseModel, Field
from dotenv import load_dotenv

from agent.core.prompts import SYSTEM_PROMPT, first_attempt_prompt, retry_prompt

load_dotenv()

MODEL_CHAIN = [
    "gemini-4-hydrogen",
    "gemini-3.8-flash",
    "gemini-3.6-flash",
    "gemini-3.5-flash-lite",
]

MAX_TRANSIENT_RETRIES_PER_MODEL = 1
TOTAL_CALL_BUDGET = 6
TRANSIENT_BACKOFF_SECONDS = 2

_THINKING_LEVELS = {
    "minimal": types.ThinkingLevel.MINIMAL,
    "low": types.ThinkingLevel.LOW,
    "medium": types.ThinkingLevel.MEDIUM,
    "high": types.ThinkingLevel.HIGH,
}

_ADVANCE_CODES = {403, 404, 429}
_RETRY_CODES = {500, 502, 503, 504}
_FATAL_CODES = {400, 401}


class CodePatch(BaseModel):
    filepath: str = Field(description="The exact relative filepath of the file to modify.")
    target_function: str = Field(description="The exact name of the function or class to replace.")
    explanation: str = Field(description="The reasoning for this specific fix. Must be generated before the code.")
    fixed_code: str = Field(description="The raw, complete python or javascript code for the fixed function. Do NOT include markdown fences like ```python.")

class MultiFilePatch(BaseModel):
    edits: list[CodePatch] = Field(description="The list of edits to apply (one per changed function).")

class Coder:
    def __init__(self, client=None, chain: list[str] | None = None):
        if client is None:
            api_key = os.getenv("GEMINI_API_KEY")
            if not api_key:
                logger.error("GEMINI_API_KEY is missing from .env file. The Coder will fail.")
            client = genai.Client(api_key=api_key)

        self.client = client
        self.chain = chain if chain is not None else self._build_chain()
        self._chain_index = 0
        self._thinking_disabled: set[str] = set()
        self.thinking_level = os.getenv("ACUTE_THINKING", "medium").strip().lower()
        self.api_timeout_ms = self._api_timeout()
        self.model_used: str | None = None

    @staticmethod
    def _api_timeout() -> int:
        try:
            return max(0, int(os.getenv("ACUTE_API_TIMEOUT_MS", "600000")))
        except ValueError:
            return 600000

    @staticmethod
    def _build_chain() -> list[str]:
        """
        Default order is strongest-first. ACUTE_MODEL pins a single model, which
        disables failover and is what benchmark runs use so pass rates stay comparable.
        """
        pinned = os.getenv("ACUTE_MODEL", "").strip()
        return [pinned] if pinned else list(MODEL_CHAIN)

    @staticmethod
    def _status_code(error: Exception) -> int | None:
        code = getattr(error, "code", None)
        if isinstance(code, int):
            return code
        match = re.search(r"\b(4\d\d|5\d\d)\b", str(error))
        return int(match.group(1)) if match else None

    @classmethod
    def _error_action(cls, error: Exception) -> str:
        """
        Maps an API failure to a policy:
          advance -> this model is out of quota/gone, try the next one right away
          retry   -> transient (server overload, network), back off and try again
          thinking-> model rejected the thinking config, retry once without it
          abort   -> request itself is wrong; hopping models would only burn quotas
        """
        code = cls._status_code(error)
        message = str(error)

        if "timeout" in message.lower() or "timed out" in message.lower():
            return "advance"
        if code == 400 and "thinking" in message.lower():
            return "thinking"
        if code in _ADVANCE_CODES or "RESOURCE_EXHAUSTED" in message:
            return "advance"
        if code in _RETRY_CODES:
            return "retry"
        if code in _FATAL_CODES:
            return "abort"
        if code is None:
            return "retry"
        return "advance"

    def _config(self, model: str) -> types.GenerateContentConfig:
        config = {
            "system_instruction": SYSTEM_PROMPT,
            "response_mime_type": "application/json",
            "response_schema": MultiFilePatch,
        }
        level = _THINKING_LEVELS.get(self.thinking_level)
        if level is not None and model not in self._thinking_disabled:
            config["thinking_config"] = types.ThinkingConfig(thinking_level=level)
        if self.api_timeout_ms:
            config["http_options"] = types.HttpOptions(timeout=self.api_timeout_ms)
        return types.GenerateContentConfig(**config)

    def generate_patch(
        self,
        bug_report: str,
        xml_context: str,
        previous_patch=None,
        failure_output: str | None = None,
    ) -> MultiFilePatch | None:
        """
        First attempt uses the plain prompt. A retry passes previous_patch +
        failure_output so the model gets its rejected edit and the verbatim test output.
        Returns a MultiFilePatch containing a list of edits, or None if every model
        in the chain fails without producing one.
        """
        logger.info(f"Generating patch for bug: '{bug_report[:30]}...'")

        if previous_patch is None and failure_output is None:
            user_prompt = first_attempt_prompt(bug_report, xml_context)
        else:
            user_prompt = retry_prompt(bug_report, xml_context, previous_patch, failure_output or "(no output captured)")

        calls = 0
        while self._chain_index < len(self.chain) and calls < TOTAL_CALL_BUDGET:
            model = self.chain[self._chain_index]
            transient_failures = 0

            while calls < TOTAL_CALL_BUDGET:
                calls += 1
                try:
                    response = self.client.models.generate_content(
                        model=model,
                        contents=user_prompt,
                        config=self._config(model),
                    )
                except Exception as e:
                    action = self._error_action(e)

                    if action == "thinking":
                        if model in self._thinking_disabled:
                            logger.error(f"{model} kept rejecting its request ({e}). Aborting.")
                            return None
                        logger.warning(f"{model} rejected the thinking config. Retrying without it.")
                        self._thinking_disabled.add(model)
                        continue

                    if action == "retry" and transient_failures < MAX_TRANSIENT_RETRIES_PER_MODEL:
                        transient_failures += 1
                        logger.warning(
                            f"{model} call failed (transient, {transient_failures}/{MAX_TRANSIENT_RETRIES_PER_MODEL}):"
                            f" {e}. Retrying in {TRANSIENT_BACKOFF_SECONDS}s..."
                        )
                        time.sleep(TRANSIENT_BACKOFF_SECONDS)
                        continue

                    if action == "abort":
                        logger.error(f"Non-retryable API error on {model}: {e}. Not switching models.")
                        return None

                    logger.error(f"{model} unavailable ({action}): {e}. Moving down the model chain.")
                    self._chain_index += 1
                    break

                patch_data = response.parsed

                if not patch_data or not patch_data.edits:
                    logger.error(f"{model} failed to return structured edits.")
                    return None

                self.model_used = model
                logger.success(f"Successfully generated {len(patch_data.edits)} code edits via {model}.")
                return patch_data

            if calls >= TOTAL_CALL_BUDGET:
                logger.error(f"API call budget exhausted ({TOTAL_CALL_BUDGET} calls). No patch generated.")
                return None

        logger.error("Every model in the chain failed. No patch generated.")
        return None
