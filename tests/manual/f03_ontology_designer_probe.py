"""F03 browser acceptance: derived property editor and publish impact drawer."""
from http.server import ThreadingHTTPServer
from pathlib import Path
import subprocess
from threading import Thread

from onto_platform.interfaces.api import build_handler
from tests.conftest import make_platform, seed_workspace


def _add_derived(platform, wid):
    platform.ontologies.revise(wid, "admin")
    obj = platform.ontologies.get(wid, "admin")["objects"]["Vehicle"]
    props = [dict(item) for item in obj["properties"].values()]
    props.append({"name": "doubleBalance", "type": "number",
                  "derived": "balance * 2"})
    platform.ontologies.upsert_object(
        wid, "admin", "Vehicle", props,
        description=obj.get("description", ""),
        identity=obj.get("identity") or [],
        category=obj.get("category", "object"),
        state_machine=obj.get("state_machine"))
    return obj


def main():
    platform = make_platform()
    compatible = seed_workspace(platform)
    _add_derived(platform, compatible)

    incompatible = seed_workspace(platform)
    _add_derived(platform, incompatible)
    obj = platform.ontologies.get(incompatible, "admin")["objects"]["Vehicle"]
    props = [dict(item) for item in obj["properties"].values()]
    for prop in props:
        if prop["name"] == "balance":
            prop["maximum"] = 50
    platform.ontologies.upsert_object(
        incompatible, "admin", "Vehicle", props,
        description=obj.get("description", ""),
        identity=obj.get("identity") or [],
        category=obj.get("category", "object"),
        state_machine=obj.get("state_machine"))

    with ThreadingHTTPServer(("127.0.0.1", 0), build_handler(platform)) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            subprocess.run([
                "node", str(Path(__file__).with_suffix(".cjs")),
                f"http://127.0.0.1:{server.server_port}",
                compatible, incompatible,
            ], check=True, timeout=120)
        finally:
            server.shutdown()


if __name__ == "__main__":
    main()
