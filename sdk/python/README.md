# Python SDK

```python
from onto_sdk import OntoClient, OntoValidationError
client = OntoClient("http://127.0.0.1:8100", actor="bob")
task = client.task("WID", "task-id")
print(task.progress(grant_ref))
```

- `client.start_task(...)` resolves an interaction context then returns a `TaskReference`.
- `TaskReference.handoff(...)` returns a scoped, expiring `grant_ref`.
- Every delegate request still uses the delegate's own credentials; a grant is not a bearer token.
- `PageIterator` consumes `next_cursor` pages lazily.
- HTTP failures become `OntoValidationError`, `OntoAccessDeniedError`, `OntoNotFoundError`,
  `OntoConflictError` or `OntoConnectionError`; timeout polling raises `OntoTimeoutError`.
