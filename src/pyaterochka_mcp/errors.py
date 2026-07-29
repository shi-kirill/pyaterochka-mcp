from __future__ import annotations


class PyaterochkaError(Exception):
    """Base error returned to an MCP caller."""


class PyaterochkaConfigError(PyaterochkaError):
    """The local configuration is missing or incomplete."""


class PyaterochkaAuthError(PyaterochkaError):
    """The captured browser session is missing, stale, or blocked."""


class PyaterochkaApiError(PyaterochkaError):
    """The private upstream API returned an error."""

    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class PyaterochkaAmbiguousMutationError(PyaterochkaApiError):
    """A cart write may have succeeded although its response failed."""


class EndpointNotConfiguredError(PyaterochkaConfigError):
    """A private cart/checkout endpoint has not yet been captured."""
