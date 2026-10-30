"""Shared provider outcomes for paid AI work. Never carry raw provider errors."""


class ProviderRejected(RuntimeError):
    """Provider conclusively rejected the request before billable work."""


class ProviderOutcomeUnknown(RuntimeError):
    """Execution may have been billed; do not automatically retry or release."""


class ProviderNotStarted(RuntimeError):
    """Local validation/setup failed before any provider execution."""
