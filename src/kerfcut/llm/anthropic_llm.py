"""Claude via the official Anthropic SDK: `pip install anthropic` next to kerf.

Credentials: `ant auth login` (browser sign-in) or ANTHROPIC_API_KEY.
"""

from __future__ import annotations

DEFAULT_MODEL = "claude-opus-5-5"


class AnthropicLLM:
    name = "anthropic"

    def __init__(self, model: str = "", effort: str = "low"):
        try:
            import anthropic
        except ImportError:
            raise ValueError("the anthropic SDK is not installed: pip install anthropic "
                             "(in the environment kerf runs from)") from None
        self._anthropic = anthropic
        self._client = anthropic.Anthropic()  # ANTHROPIC_API_KEY or an `ant auth login` profile
        self.model = model or DEFAULT_MODEL
        self.effort = effort  # picking takes is a short structured task; raise it in kerf.toml if needed

    def complete(self, system: str, user: str) -> str:
        a = self._anthropic
        try:
            response = self._client.beta.messages.create(
                model=self.model,
                max_tokens=16000,
                system=system,
                messages=[{"role": "user", "content": user}],
                output_config={"effort": self.effort},
                # on a policy decline the API re-runs the request on a fallback model inside the same call
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except a.AuthenticationError:
            raise RuntimeError("Claude: not signed in. Run `ant auth login` or set ANTHROPIC_API_KEY.") from None
        except a.NotFoundError:
            raise RuntimeError(f"Claude: unknown model '{self.model}' (check llm.model)") from None
        except a.RateLimitError:
            raise RuntimeError("Claude: still rate limited after retries; try again later") from None
        except a.APIStatusError as e:
            raise RuntimeError(f"Claude API error {e.status_code}: {e.message}") from None
        except a.APIConnectionError:
            raise RuntimeError("Claude: network error, check your connection") from None
        if response.stop_reason == "refusal":
            detail = response.stop_details.category if response.stop_details else "unspecified"
            raise RuntimeError(f"Claude declined the request (category: {detail})")
        return "".join(b.text for b in response.content if b.type == "text")
