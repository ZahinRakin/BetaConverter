"""
LLM Client Module
Supports both Anthropic Claude and Google Gemini models.

Set the LLM_PROVIDER environment variable to choose:
  - "claude" (default) - Anthropic Claude API
  - "gemini" - Google Gemini API

The appropriate client will be automatically loaded.
"""

import os

# Determine which LLM provider to use
_provider = os.getenv("LLM_PROVIDER", "claude").lower()

if _provider == "gemini":
    from .gemini_client import (
        translate_event_handler,
        translate_biz_method,
        review_angular_component,
    )
else:
    # Default to Claude
    from .claude_client import (
        translate_event_handler,
        translate_biz_method,
        review_angular_component,
    )

__all__ = ["translate_event_handler", "translate_biz_method", "review_angular_component"]

