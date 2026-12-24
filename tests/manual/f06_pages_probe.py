"""F06 browser acceptance: page params, link carry, published preview, rollback."""
from http.server import ThreadingHTTPServer
from pathlib import Path
import subprocess
from threading import Thread

from onto_platform.interfaces.api import build_handler
from tests.conftest import make_platform
from tests.test_application_pages import PAGES, _app_with_pages


def main():
    platform = make_platform()
    wid, aid = _app_with_pages(platform)
    platform.applications.publish(wid, aid, "admin")
    with ThreadingHTTPServer(("127.0.0.1", 0), build_handler(platform)) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            subprocess.run([
                "node", str(Path(__file__).with_suffix(".cjs")),
                f"http://127.0.0.1:{server.server_port}", wid, aid,
            ], check=True, timeout=120)
        finally:
            server.shutdown()


if __name__ == "__main__":
    main()
