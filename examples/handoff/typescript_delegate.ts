/** TypeScript delegate: use your own login plus the scoped grant reference.
 *  The grant is a reference, not a bearer token; never send the owner's chat. */
import { OntoClient } from "@onto-platform/sdk";

const client = new OntoClient({
  baseUrl: process.env.ONTO_URL ?? "http://127.0.0.1:8100",
  actor: process.env.ONTO_ACTOR ?? "bob",
});

const workspace = process.env.ONTO_WORKSPACE!;
const grantRef = process.env.ONTO_GRANT!;
const task = client.task(workspace, "toll-shift-review");

const progress = await task.progress(grantRef);
console.log(progress.state, progress.version);
await task.submitInput({ timezone: "Asia/Shanghai" }, grantRef);
await task.resume(progress.version, { filters: { status: "active" } }, grantRef);
console.log(await task.evidence(grantRef));
