"""G05 browser acceptance: external query shows its boundary and per-source read times."""
from http.server import ThreadingHTTPServer
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread

from onto_platform.interfaces.api import build_handler
from tests.conftest import make_platform
from examples.highway_settlement.zero_etl import setup, bind_route


def main():
    platform = make_platform()
    with TemporaryDirectory() as tmp:
        directory = Path(tmp)
        wid, aid, spec = setup(platform, directory)
        bind_route(platform, wid, aid, spec)
        with ThreadingHTTPServer(("127.0.0.1", 0), build_handler(platform)) as server:
            Thread(target=server.serve_forever, daemon=True).start()
            try:
                subprocess.run([
                    "node", str(Path(__file__).with_suffix(".cjs")),
                    f"http://127.0.0.1:{server.server_port}", wid,
                ], check=True, timeout=120)
            finally:
                server.shutdown()


if __name__ == "__main__":
    main()
