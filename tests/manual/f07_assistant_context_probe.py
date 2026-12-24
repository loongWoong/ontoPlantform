"""F07 browser acceptance: object/set context, tool call trace and failure reason."""
from http.server import ThreadingHTTPServer
from pathlib import Path
import json
import subprocess
from threading import Thread

from onto_platform.infrastructure.llm.echo import EchoLLMProvider
from onto_platform.interfaces.api import build_handler
from tests.conftest import make_platform, seed_workspace
from tests.test_assistant_context import _saved_set


def main():
    platform = make_platform()
    wid = seed_workspace(platform)
    app_id = _saved_set(platform, wid)
    platform.configure_llm(EchoLLMProvider([
        json.dumps({"think": "try an unavailable tool",
                    "action": {"tool": "no_such_tool", "args": {}}}),
        json.dumps({"think": "read the referenced object",
                    "action": {"tool": "get",
                               "args": {"ref": "Vehicle/V002"}}}),
        json.dumps({"think": "done",
                    "answer": "V002 余额 20，引用对象与低余额集合均已核对。"}),
    ]))
    with ThreadingHTTPServer(("127.0.0.1", 0), build_handler(platform)) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            subprocess.run([
                "node", str(Path(__file__).with_suffix(".cjs")),
                f"http://127.0.0.1:{server.server_port}", wid, app_id,
            ], check=True, timeout=120)
        finally:
            server.shutdown()


if __name__ == "__main__":
    main()
