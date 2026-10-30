"""Compatibility import for the Phase 1 module path.

All availability logic now lives in :mod:`companion.ai`; this file intentionally
contains no second state or detection implementation.
"""
from companion.ai.availability import AIAvailability

__all__ = ["AIAvailability"]
