"""Small dependency-free Python client for the OntoPlatform HTTP API."""

from .client import (
    OntoAccessDeniedError, OntoClient, OntoConflictError, OntoConnectionError,
    OntoError, OntoNotFoundError, OntoTimeoutError, OntoValidationError,
    PageIterator, TaskGuide, TaskReference,
)

__all__ = [
    "OntoClient", "TaskGuide", "TaskReference", "PageIterator", "OntoError",
    "OntoValidationError", "OntoAccessDeniedError", "OntoNotFoundError",
    "OntoConflictError", "OntoTimeoutError", "OntoConnectionError",
]
