"""Python owner: start a context task and hand it to a delegate.

Run with ONTO_URL and a workspace id; the delegate uses its own credentials.
Only the task reference and grant are passed -- never the chat transcript.
"""
import os
from onto_sdk import OntoClient

url = os.environ.get("ONTO_URL", "http://127.0.0.1:8100")
workspace = os.environ["ONTO_WORKSPACE"]
client = OntoClient(url, actor=os.environ.get("ONTO_ACTOR", "admin"))
task = client.start_task(workspace, "toll-shift-review",
                         focus_refs=["TollStation/ST001"])
grant = task.handoff("user:bob",
                     ["task.read", "evidence.read", "input.write", "task.resume"],
                     "2099-01-01T00:00:00+00:00")
print({"task_id": task.task_id, "grant_ref": grant})
