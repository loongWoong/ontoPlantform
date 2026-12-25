"""Small dependency-free Python client for the OntoPlatform HTTP API."""

from .client import (
    OntoAccessDeniedError, OntoClient, OntoConflictError, OntoConnectionError,
    OntoError, OntoNotFoundError, OntoTimeoutError, OntoValidationError,
    PageIterator, TaskReference,
)

__all__ = [
    "OntoClient", "TaskReference", "PageIterator", "OntoError",
    "OntoValidationError", "OntoAccessDeniedError", "OntoNotFoundError",
    "OntoConflictError", "OntoTimeoutError", "OntoConnectionError",
]
