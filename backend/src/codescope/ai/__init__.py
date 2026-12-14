"""AI review provider abstraction (Task 4).

Provider-specific HTTP code lives in `providers.py`. Review business
logic lives in `services/pull_request_reviews.py` and never imports a
concrete provider.
"""

from codescope.ai.providers import (
    AIProvider,
    AIProviderConfigError,
    AIProviderPermanentError,
    AIProviderRateLimitError,
    AIProviderTransientError,
    AIReviewOutput,
    build_provider,
    parse_review_output,
)

__all__ = [
    "AIProvider",
    "AIProviderConfigError",
    "AIProviderPermanentError",
    "AIProviderRateLimitError",
    "AIProviderTransientError",
    "AIReviewOutput",
    "build_provider",
    "parse_review_output",
]
