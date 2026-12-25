# TypeScript SDK

```ts
import { OntoClient } from "@onto-platform/sdk";
const client = new OntoClient({ baseUrl: "http://127.0.0.1:8100", actor: "bob" });
const task = client.task("WID", "task-id");
console.log(await task.progress(grantRef));
```

Compile with `tsc -p tsconfig.json` (or import the TypeScript source directly).
The client includes typed errors, async `PageIterator`, `TaskReference` progress/input/resume/evidence,
channel invoke, capability validation, execution inspection, and timeout polling.
