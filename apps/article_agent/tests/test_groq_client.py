import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import os

from django.conf import settings
from django.test import SimpleTestCase, override_settings

from apps.article_agent.infrastructure.ai.groq_client import (
    GroqClient,
    ProviderContextLimitError,
    ProviderEmptyResponseError,
    ProviderRateLimitError,
    ProviderTransientError,
)
from apps.article_agent.infrastructure.rate_limit import (
    QuotaLimit,
    RateLimitExceeded,
    RateLimitPolicy,
    Reservation,
)


class FakeLimiter:
    def __init__(self, outcomes=(), policy=None):
        self.outcomes = list(outcomes)
        self.policy = policy
        self.reservations = []
        self.settled = []
        self.released = []

    async def reserve(self, input_tokens, output_tokens, *, model):
        if self.outcomes:
            outcome = self.outcomes.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
        reservation = Reservation(
            str(len(self.reservations)), model, input_tokens, output_tokens
        )
        self.reservations.append(reservation)
        return reservation

    async def settle(self, reservation, *, actual_input_tokens, actual_output_tokens):
        reservation.released = reservation.settled = True
        self.settled.append((reservation, actual_input_tokens, actual_output_tokens))

    async def release(self, reservation):
        reservation.released = True
        self.released.append(reservation)

    async def close(self):
        pass


class FakeModelClient:
    def __init__(self, result=None, error=None):
        self.result, self.error = result, error
        self.calls = []
        self.closed = False

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.result

    async def close(self):
        self.closed = True


class SequencedModelClient(FakeModelClient):
    def __init__(self, results):
        super().__init__()
        self.results = list(results)

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        return self.results.pop(0)


def response(text="ok", prompt_tokens=10, completion_tokens=5):
    return SimpleNamespace(
        content=text,
        usage=SimpleNamespace(
            prompt_tokens=prompt_tokens, completion_tokens=completion_tokens
        ),
    )


class Http429(RuntimeError):
    status_code = 429
    headers = {"retry-after": "7"}


class Http503(RuntimeError):
    status_code = 503


class GroqClientConfigurationTests(SimpleTestCase):
    @override_settings(ARTICLE_AGENT_LLM_MAX_OUTPUT_TOKENS=4096)
    @patch("apps.article_agent.infrastructure.ai.groq_client.RedisGroqLimiter.from_url")
    @patch(
        "apps.article_agent.infrastructure.ai.groq_client.OpenAIChatCompletionClient"
    )
    def test_constructs_primary_client_with_configured_ceiling(
        self, model_client, limiter_factory
    ) -> None:
        client = GroqClient()
        client._client_for(client.route.primary)
        self.assertEqual(model_client.call_args.kwargs["max_tokens"], 4096)
        limiter_factory.assert_called_once()

    @override_settings(
        ARTICLE_AGENT_OPENROUTER_ENABLED=True,
        ARTICLE_AGENT_OPENROUTER_API_KEY="test-openrouter-key",
        ARTICLE_AGENT_LLM_BASE_URL="https://openrouter.example/api/v1",
        ARTICLE_AGENT_PRIMARY_MODEL="anthropic/claude-haiku-5.5",
    )
    @patch.dict(
        os.environ,
        {"OPENROUTER_NO_LIMIT_LLM_API_KEY": "test-openrouter-key"},
    )
    @patch("apps.article_agent.infrastructure.ai.groq_client.RedisGroqLimiter.from_url")
    @patch(
        "apps.article_agent.infrastructure.ai.groq_client.OpenAIChatCompletionClient"
    )
    def test_primary_client_uses_app_scoped_openrouter_configuration(
        self, model_client, _limiter_factory
    ) -> None:
        client = GroqClient()
        client._client_for(client.route.primary)

        kwargs = model_client.call_args.kwargs
        self.assertEqual(kwargs["model"], "anthropic/claude-haiku-5.5")
        self.assertEqual(kwargs["api_key"], "test-openrouter-key")
        self.assertEqual(kwargs["base_url"], "https://openrouter.example/api/v1")

    @override_settings(
        ARTICLE_AGENT_API_KEY_SLOTS=5,
        ARTICLE_AGENT_OPENROUTER_ENABLED=True,
    )
    @patch.dict(
        os.environ,
        {
            "OPENROUTER_NO_LIMIT_LLM_API_KEY": "test-openrouter-key",
            "LLM_API_KEY_2": "do-not-send-groq-key-to-openrouter",
        },
    )
    def test_openrouter_rotation_uses_only_openrouter_credential_slots(self) -> None:
        self.assertEqual(GroqClient._configured_credential_slots(), (1,))

    @override_settings(
        ARTICLE_AGENT_PRIMARY_MODEL="primary",
        ARTICLE_AGENT_FALLBACK_MODELS=("fallback",),
        ARTICLE_AGENT_REVIEW_MODEL="fallback",
    )
    def test_review_model_is_used_only_when_explicitly_configured(self) -> None:
        client = GroqClient()
        self.assertEqual(
            client.route.candidates("section_write"), ("primary", "fallback")
        )
        self.assertEqual(
            client.route.candidates("section_review"), ("fallback", "primary")
        )
        self.assertEqual(
            client.route.candidates("specialist_review"), ("fallback", "primary")
        )

    def test_invalid_model_quota_configuration_is_rejected(self) -> None:
        with self.settings(ARTICLE_AGENT_GROQ_MODEL_LIMITS={"primary": {"bad": 1}}):
            with self.assertRaisesRegex(ValueError, "Unsupported model quota"):
                GroqClient()


class GroqClientGenerationTests(SimpleTestCase):
    def make_client(self, *, limiter, clients):
        client = GroqClient()
        client.limiter = limiter
        client._model_clients = clients
        return client

    @override_settings(
        ARTICLE_AGENT_OPENROUTER_ENABLED=True,
        ARTICLE_AGENT_PRIMARY_MODEL="anthropic/claude-haiku-5.5",
    )
    def test_openrouter_generation_uses_low_reasoning_for_prose_quality(self) -> None:
        limiter = FakeLimiter()
        model = FakeModelClient(response())
        client = self.make_client(
            limiter=limiter,
            clients={"anthropic/claude-haiku-5.5": model},
        )

        self.assertEqual(
            asyncio.run(client.generate("متن کوتاه", output_tokens=256)), "ok"
        )
        self.assertEqual(
            model.calls[0]["extra_create_args"],
            {"max_tokens": 256, "reasoning_effort": "low"},
        )

    @override_settings(
        ARTICLE_AGENT_OPENROUTER_ENABLED=True,
        ARTICLE_AGENT_PRIMARY_MODEL="anthropic/claude-sonnet-5.5",
        ARTICLE_AGENT_REVIEW_MODEL="anthropic/claude-sonnet-5.5",
    )
    def test_sonnet_keeps_mandatory_reasoning_enabled(self) -> None:
        limiter = FakeLimiter()
        model = FakeModelClient(response())
        client = self.make_client(
            limiter=limiter,
            clients={"anthropic/claude-sonnet-5.5": model},
        )

        asyncio.run(client.generate("متن کوتاه", output_tokens=256))

        self.assertEqual(
            model.calls[0]["extra_create_args"],
            {"max_tokens": 256, "reasoning_effort": "low"},
        )

    @override_settings(
        ARTICLE_AGENT_OPENROUTER_ENABLED=True,
        ARTICLE_AGENT_PRIMARY_MODEL="anthropic/claude-haiku-5.5",
        ARTICLE_AGENT_FALLBACK_MODELS=(),
        ARTICLE_AGENT_FALLBACK_ON_TRANSIENT_FAILURES=False,
    )
    def test_truncated_provider_completion_is_not_returned_as_article_text(self) -> None:
        limiter = FakeLimiter()
        truncated = response("{\"partial\":", 10, 100)
        truncated.finish_reason = "length"
        model = FakeModelClient(truncated)
        client = self.make_client(
            limiter=limiter,
            clients={"anthropic/claude-haiku-5.5": model},
        )

        with self.assertRaisesRegex(ProviderTransientError, "completion_truncated"):
            asyncio.run(client.generate("متن کوتاه", output_tokens=256))

    @override_settings(
        ARTICLE_AGENT_OPENROUTER_ENABLED=True,
        ARTICLE_AGENT_PRIMARY_MODEL="anthropic/claude-haiku-5.5",
        ARTICLE_AGENT_REVIEW_MODEL="openai/gpt-oss-120b",
    )
    def test_openrouter_specialist_review_requests_structured_json(self) -> None:
        limiter = FakeLimiter()
        model = FakeModelClient(response("{}"))
        client = self.make_client(
            limiter=limiter,
            clients={"openai/gpt-oss-120b": model},
        )

        self.assertEqual(
            asyncio.run(
                client.generate("review prompt", operation="specialist_review", output_tokens=350)
            ),
            "{}",
        )
        self.assertEqual(
            model.calls[0]["extra_create_args"],
            {
                "max_tokens": 350,
                "reasoning_effort": "low",
                "response_format": {"type": "json_object"},
            },
        )

    @override_settings(
        ARTICLE_AGENT_OPENROUTER_ENABLED=True,
        ARTICLE_AGENT_PRIMARY_MODEL="anthropic/claude-haiku-5.5",
        ARTICLE_AGENT_REVIEW_MODEL="openai/gpt-oss-120b",
    )
    def test_openrouter_requires_a_provider_that_supports_the_json_schema(self) -> None:
        limiter = FakeLimiter()
        model = FakeModelClient(response("{}"))
        client = self.make_client(
            limiter=limiter,
            clients={"openai/gpt-oss-120b": model},
        )
        schema = {
            "type": "json_schema",
            "json_schema": {
                "name": "review",
                "strict": True,
                "schema": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
            },
        }

        asyncio.run(
            client.generate(
                "review prompt",
                operation="specialist_review",
                output_tokens=350,
                response_format=schema,
            )
        )

        self.assertEqual(
            model.calls[0]["extra_create_args"]["response_format"], schema
        )
        self.assertEqual(
            model.calls[0]["extra_create_args"]["extra_body"]["provider"],
            {"require_parameters": True},
        )

    def test_small_actual_response_settles_large_operation_reservation(self) -> None:
        limiter = FakeLimiter()
        model = FakeModelClient(response(prompt_tokens=12, completion_tokens=8))
        client = self.make_client(
            limiter=limiter, clients={settings.ARTICLE_AGENT_PRIMARY_MODEL: model}
        )
        result = asyncio.run(
            client.generate("a prompt", operation="section_write", output_tokens=2000)
        )
        self.assertEqual(result, "ok")
        self.assertEqual(limiter.reservations[0].output_tokens, 2000)
        self.assertEqual(limiter.settled[0][1:], (12, 8))
        self.assertEqual(model.calls[0]["extra_create_args"]["max_tokens"], 2000)

    def test_completion_reservation_is_reduced_to_fit_the_configured_tpm(self) -> None:
        limiter = FakeLimiter(
            policy=RateLimitPolicy(
                account=QuotaLimit(tokens_per_window=1_000)
            )
        )
        model = FakeModelClient(response())
        client = self.make_client(
            limiter=limiter, clients={settings.ARTICLE_AGENT_PRIMARY_MODEL: model}
        )
        # 400 UTF-8 bytes conservatively estimate to 200 input tokens, so a
        # 900-token completion must be reduced to 800 before reservation.
        self.assertEqual(asyncio.run(client.generate("x" * 400, output_tokens=900)), "ok")
        self.assertEqual(limiter.reservations[0].output_tokens, 800)
        self.assertEqual(model.calls[0]["extra_create_args"]["max_tokens"], 800)

    @override_settings(
        ARTICLE_AGENT_PRIMARY_MODEL="primary",
        ARTICLE_AGENT_FALLBACK_MODELS=("fallback",),
        ARTICLE_AGENT_REVIEW_MODEL="",
    )
    def test_model_quota_rejection_uses_configured_fallback_once(self) -> None:
        limiter = FakeLimiter([RateLimitExceeded("model_tokens", 4)])
        fallback = FakeModelClient(response())
        client = self.make_client(limiter=limiter, clients={"fallback": fallback})
        self.assertEqual(asyncio.run(client.generate("prompt")), "ok")
        self.assertEqual([item.model for item in limiter.reservations], ["fallback"])

    @override_settings(
        ARTICLE_AGENT_FALLBACK_MODELS=(),
        ARTICLE_AGENT_REVIEW_MODEL="",
    )
    def test_provider_429_is_distinct_from_local_rate_limit(self) -> None:
        limiter = FakeLimiter()
        model = FakeModelClient(error=Http429("quota"))
        client = self.make_client(
            limiter=limiter, clients={settings.ARTICLE_AGENT_PRIMARY_MODEL: model}
        )
        with self.assertRaises(ProviderRateLimitError) as raised:
            asyncio.run(client.generate("prompt"))
        self.assertEqual(raised.exception.retry_after, 7)
        self.assertEqual(len(limiter.released), 1)

    @override_settings(
        ARTICLE_AGENT_API_KEY_SLOTS=5,
        ARTICLE_AGENT_OPENROUTER_ENABLED=False,
    )
    @patch.dict(
        os.environ,
        {
            "LLM_API_KEY_2": "test-secondary-key",
            "LLM_API_KEY_3": "test-third-key",
            "LLM_API_KEY_4": "test-fourth-key",
            "LLM_API_KEY_5": "test-fifth-key",
        },
    )
    def test_daily_token_limit_rotates_through_configured_credentials(self) -> None:
        limiter = FakeLimiter()
        primary = FakeModelClient(error=Http429("tokens per day exhausted"))
        secondary = FakeModelClient(error=Http429("tokens per day exhausted"))
        third = FakeModelClient(error=Http429("tokens per day exhausted"))
        fourth = FakeModelClient(error=Http429("tokens per day exhausted"))
        fifth = FakeModelClient(response("from fifth credential"))
        model = settings.ARTICLE_AGENT_PRIMARY_MODEL
        client = self.make_client(
            limiter=limiter,
            clients={
                (model, 1): primary,
                (model, 2): secondary,
                (model, 3): third,
                (model, 4): fourth,
                (model, 5): fifth,
            },
        )

        self.assertEqual(asyncio.run(client.generate("prompt")), "from fifth credential")
        self.assertEqual(len(primary.calls), 1)
        self.assertEqual(len(secondary.calls), 1)
        self.assertEqual(len(third.calls), 1)
        self.assertEqual(len(fourth.calls), 1)
        self.assertEqual(len(fifth.calls), 1)
        self.assertEqual(len(limiter.released), 4)

    @override_settings(ARTICLE_AGENT_EMPTY_RESPONSE_RETRIES=1)
    def test_empty_response_is_retried_locally_before_budget_manager_sees_it(
        self,
    ) -> None:
        limiter = FakeLimiter()
        model = SequencedModelClient([response("  "), response("recovered prose")])
        client = self.make_client(
            limiter=limiter, clients={settings.ARTICLE_AGENT_PRIMARY_MODEL: model}
        )

        self.assertEqual(asyncio.run(client.generate("prompt")), "recovered prose")
        self.assertEqual(len(model.calls), 2)
        self.assertEqual(len(limiter.settled), 2)

    @override_settings(
        ARTICLE_AGENT_EMPTY_RESPONSE_RETRIES=1,
        ARTICLE_AGENT_FALLBACK_ON_TRANSIENT_FAILURES=False,
    )
    def test_repeated_empty_response_is_a_transient_provider_error(self) -> None:
        limiter = FakeLimiter()
        model = SequencedModelClient([response(""), response("\t")])
        client = self.make_client(
            limiter=limiter, clients={settings.ARTICLE_AGENT_PRIMARY_MODEL: model}
        )

        with self.assertRaises(ProviderEmptyResponseError):
            asyncio.run(client.generate("prompt"))
        self.assertEqual(len(model.calls), 2)

    @override_settings(
        ARTICLE_AGENT_PRIMARY_MODEL="primary",
        ARTICLE_AGENT_FALLBACK_MODELS=("fallback",),
        ARTICLE_AGENT_REVIEW_MODEL="",
        ARTICLE_AGENT_EMPTY_RESPONSE_RETRIES=0,
        ARTICLE_AGENT_FALLBACK_ON_TRANSIENT_FAILURES=True,
    )
    def test_empty_primary_response_uses_configured_fallback_model(self) -> None:
        limiter = FakeLimiter()
        primary = FakeModelClient(response(""))
        fallback = FakeModelClient(response("fallback prose"))
        client = self.make_client(
            limiter=limiter,
            clients={"primary": primary, "fallback": fallback},
        )

        self.assertEqual(asyncio.run(client.generate("prompt")), "fallback prose")
        self.assertEqual(len(primary.calls), 1)
        self.assertEqual(len(fallback.calls), 1)

    @override_settings(ARTICLE_AGENT_FALLBACK_ON_TRANSIENT_FAILURES=False)
    def test_timeout_is_normalized_and_releases_the_active_slot(self) -> None:
        limiter = FakeLimiter()
        model = FakeModelClient(error=TimeoutError("provider timed out"))
        client = self.make_client(
            limiter=limiter, clients={settings.ARTICLE_AGENT_PRIMARY_MODEL: model}
        )
        from apps.article_agent.infrastructure.ai.groq_client import (
            ProviderTransientError,
        )

        with self.assertRaises(ProviderTransientError):
            asyncio.run(client.generate("prompt"))
        self.assertEqual(len(limiter.released), 1)

    @override_settings(
        ARTICLE_AGENT_LLM_CONTEXT_WINDOW_TOKENS=1_024,
        ARTICLE_AGENT_LLM_CONTEXT_SAFETY_TOKENS=64,
    )
    def test_oversized_prompt_is_never_sent_to_the_provider(self) -> None:
        limiter = FakeLimiter()
        model = FakeModelClient(response())
        client = self.make_client(
            limiter=limiter, clients={settings.ARTICLE_AGENT_PRIMARY_MODEL: model}
        )
        with self.assertRaises(ProviderContextLimitError) as raised:
            asyncio.run(client.generate("x" * 4_000, output_tokens=512))
        self.assertIn("estimated_input_tokens", str(raised.exception))
        self.assertFalse(model.calls)
        self.assertFalse(limiter.reservations)

    @override_settings(ARTICLE_AGENT_FALLBACK_ON_TRANSIENT_FAILURES=False)
    def test_provider_5xx_is_normalized_and_releases_the_active_slot(self) -> None:
        limiter = FakeLimiter()
        model = FakeModelClient(error=Http503("temporary capacity"))
        client = self.make_client(
            limiter=limiter, clients={settings.ARTICLE_AGENT_PRIMARY_MODEL: model}
        )
        from apps.article_agent.infrastructure.ai.groq_client import (
            ProviderTransientError,
        )

        with self.assertRaises(ProviderTransientError):
            asyncio.run(client.generate("prompt"))
        self.assertEqual(len(limiter.released), 1)

    @override_settings(
        ARTICLE_AGENT_PRIMARY_MODEL="primary",
        ARTICLE_AGENT_FALLBACK_MODELS=("fallback",),
        ARTICLE_AGENT_REVIEW_MODEL="",
    )
    def test_fallback_stops_after_each_candidate_is_rate_limited(self) -> None:
        limiter = FakeLimiter(
            [
                RateLimitExceeded("model_tokens", 4),
                RateLimitExceeded("model_tokens", 5),
            ]
        )
        client = self.make_client(limiter=limiter, clients={})
        with self.assertRaises(RateLimitExceeded):
            asyncio.run(client.generate("prompt"))
        self.assertFalse(limiter.reservations)

    def test_cancellation_releases_only_the_active_slot(self) -> None:
        limiter = FakeLimiter()

        class CancellingClient(FakeModelClient):
            async def create(self, **kwargs):
                raise asyncio.CancelledError()

        client = self.make_client(
            limiter=limiter,
            clients={settings.ARTICLE_AGENT_PRIMARY_MODEL: CancellingClient()},
        )
        with self.assertRaises(asyncio.CancelledError):
            asyncio.run(client.generate("prompt"))
        self.assertEqual(len(limiter.released), 1)
        self.assertFalse(limiter.settled)
