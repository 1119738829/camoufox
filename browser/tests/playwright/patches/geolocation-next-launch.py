r"""
A profile's next launch asks for its location again; it does not repeat the
last launch's.

Firefox keeps the last network location in the profile for up to 30 days
(bug 2078452) and answers from it while the machine is on the same network. A
proxy's exit changes without the network changing, so a profile launched behind
another exit would report the last one's place. patches/geolocation-spoofing.patch
keeps that cache in memory.

Two launches share a profile, with no location configured. The location service
they ask is a local server that names another place for each launch, and each
page must read the one it named last.

    python browser/tests/playwright/patches/geolocation-next-launch.py
"""

import http.server
import json
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from helpers import launch_kwargs  # noqa: E402

LOCATIONS = ((12.3456, -65.4321), (-33.1234, 101.9876))
READ = """() => new Promise((resolve, reject) => navigator.geolocation.getCurrentPosition(
  ({coords}) => resolve([coords.latitude, coords.longitude]),
  error => reject(new Error(error.message)), {timeout: 20000}))"""


class Service(http.server.BaseHTTPRequestHandler):
    """The page, and the location service at /locate."""

    location = LOCATIONS[0]
    asked = 0

    def reply(self, kind: str, body: bytes) -> None:
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        self.reply("text/html", b"<!doctype html><title>location</title>")

    def do_POST(self) -> None:
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        Service.asked += 1
        latitude, longitude = Service.location
        self.reply("application/json", json.dumps(
            {"location": {"lat": latitude, "lng": longitude}, "accuracy": 1000}).encode())

    def log_message(self, *args) -> None:
        pass


def main() -> int:
    from camoucat.sync_api import Camoucat

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Service)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    origin = f"http://localhost:{server.server_address[1]}"
    failures = 0
    try:
        with tempfile.TemporaryDirectory() as profile:
            for number, location in enumerate(LOCATIONS, 1):
                Service.location, Service.asked = location, 0
                with Camoucat(**launch_kwargs(
                    persistent_context=True, user_data_dir=profile, i_know_what_im_doing=True,
                    firefox_user_prefs={
                        "permissions.default.geo": 1,
                        "geo.provider.network.url": f"{origin}/locate",
                    },
                )) as context:
                    page = context.new_page()
                    page.goto(origin)
                    read = tuple(page.evaluate(READ))
                ok = read == location and Service.asked > 0
                failures += not ok
                print(f"  {'PASS' if ok else 'FAIL'}  launch {number} of the profile: the service names "
                      f"{location} and was asked {Service.asked} time(s), the page reads {read}")
    finally:
        server.shutdown()
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
