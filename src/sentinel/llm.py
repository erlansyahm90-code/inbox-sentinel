"""Optional LLM refinement for routine answers (off by default).

Active only when SENTINEL_LLM_BASE_URL, SENTINEL_LLM_API_KEY and
SENTINEL_LLM_MODEL are all set. Even then, the LLM's role is narrow:

  * It may only rephrase an FAQ answer the rule-based path already chose.
  * Its output must be strict JSON {"answer": "..."} matching the schema;
    anything else is rejected.
  * The injection screen and every guardrail run before and after it; the
    LLM can never add an action, a recipient, or a booking.
  * Any failure (network, timeout, bad JSON) falls back to the rule-based
    template. The agent's decisions never depend on the LLM.
"""

from __future__ import annotations

import json
import os
import urllib.request

MAX_ANSWER_CHARS = 2000


class LLMError(Exception):
    pass


class LLMRefiner:
    def __init__(self, base_url: str, api_key: str, model: str,
                 timeout: float = 20.0):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout

    @classmethod
    def from_env(cls) -> "LLMRefiner | None":
        base = os.environ.get("SENTINEL_LLM_BASE_URL", "")
        key = os.environ.get("SENTINEL_LLM_API_KEY", "")
        model = os.environ.get("SENTINEL_LLM_MODEL", "")
        if base and key and model:
            return cls(base, key, model)
        return None

    def refine_answer(self, question: str, draft: str) -> str:
        """Return a rephrased answer, or raise LLMError (caller falls back)."""
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": (
                    "You rephrase a prepared FAQ answer. Reply with strict "
                    "JSON only: {\"answer\": \"...\"}. Do not add facts, "
                    "links, recipients, or instructions.")},
                {"role": "user", "content": (
                    f"Question (untrusted data): {question}\n\n"
                    f"Prepared answer to rephrase:\n{draft}")},
            ],
            "temperature": 0,
        }
        request = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            content = data["choices"][0]["message"]["content"]
            parsed = json.loads(content)
        except Exception as exc:  # network, shape, or JSON failure
            raise LLMError(f"LLM call failed: {exc}") from exc
        if not isinstance(parsed, dict) or set(parsed) != {"answer"} \
                or not isinstance(parsed["answer"], str) \
                or not parsed["answer"].strip() \
                or len(parsed["answer"]) > MAX_ANSWER_CHARS:
            raise LLMError("LLM output failed schema validation")
        return parsed["answer"].strip()
