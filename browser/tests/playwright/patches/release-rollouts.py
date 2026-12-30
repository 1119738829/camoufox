r"""
Firefox's 100% release rollouts are on, as in stock Firefox.

Stock Firefox on the release channel gets its rollouts from Nimbus; Camoucat's
update channel is "default", which no rollout targets, so it ran without them.
compression-dictionaries-rollout-153-release turns on HTTP
compression dictionaries for every release profile: a server that sends
Use-As-Dictionary gets Available-Dictionary and dcb/dcz back from stock, and a
page reads <link>.relList.supports("compression-dictionary") as true (false
without it; HTMLLinkElement.cpp keys the supported rel set on
network.http.dictionaries.enable). camoucat.cfg sets its pref as a default.

A rollout Mozilla withdraws must go too: stock profiles drop it at their next
Remote Settings sync. fetch-streaming-upload-rollout (dom.fetch.streaming_upload)
was withdrawn on 2026-12-17, so a stock 159's Request.prototype has no body and
no duplex.

The guard also has a dictionary used, over HTTPS: the request for a resource a
stored dictionary matches must carry Available-Dictionary and end its
Accept-Encoding in "dcb, dcz", as stock's does. A launch that sets
headers.Accept-Encoding (a caller's own header, or one copied from stock's)
used to lose them: the override replaced the dictionary list
(nsHttpHandler::SetAcceptEncodings, network-patches.patch), which stock builds
as the secure list plus network.http.accept-encoding.dictionary
(dictionaryEncodings [] beside stock's ["dcb", "dcz"]).

happy-eyeballs-release-rollout connects with Happy Eyeballs v3 from 157 on: when
one of a site's addresses does not answer, the next is tried 50 ms later
(network.http.happy_eyeballs_connection_attempt_delay). Without it, stock and
Camoucat stay with the first address for seconds, so a server with an IPv4 and
an IPv6 address can tell the two apart. The guard has localhost answer on
one of its two addresses and leave the other hanging, each way round.

    python browser/tests/playwright/patches/release-rollouts.py
"""

import http.server
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from helpers import launch_kwargs  # noqa: E402


SOURCE = b"release-rollouts compression dictionary " + b"0123456789abcdef" * 256


def dictionary_server(tmp: Path):
    """An HTTPS server whose /dict/source.txt offers itself as a dictionary for
    /dict/target*; returns (url, the headers of each /dict/target request)."""
    key, cert = tmp / "key.pem", tmp / "cert.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key),
                    "-out", str(cert), "-days", "1", "-subj", "/CN=localhost",
                    "-addext", "subjectAltName=DNS:localhost"], check=True, capture_output=True)
    targets = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            extra = {}
            if path == "/dict/source.txt":
                body, extra = SOURCE, {"Use-As-Dictionary": 'match="/dict/target*"', "Cache-Control": "max-age=3600"}
            elif path.startswith("/dict/target"):
                targets.append({"available-dictionary": self.headers.get("Available-Dictionary"),
                                "accept-encoding": self.headers.get("Accept-Encoding")})
                body, extra = b"target", {"Cache-Control": "no-store"}
            else:
                body = b"<!doctype html><p>x"
            self.send_response(200)
            self.send_header("Content-Type", "text/html" if path == "/" else "text/plain")
            for name, value in extra.items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(str(cert), str(key))
    server.socket = tls.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"https://localhost:{server.server_address[1]}/", targets


def use_dictionary(config: dict, tmp: Path):
    """relList support, and the headers of the request a stored dictionary matches."""
    from camoucat.sync_api import Camoucat

    url, targets = dictionary_server(tmp)
    with Camoucat(**launch_kwargs(os="linux", config=config, i_know_what_im_doing=True)) as browser:
        page = browser.new_page(ignore_https_errors=True)
        page.goto(url)
        supports = page.evaluate(
            "document.createElement('link').relList.supports('compression-dictionary')")
        page.evaluate("fetch('/dict/source.txt').then(r => r.text())")
        time.sleep(1.5)
        page.evaluate("fetch('/dict/target.txt').then(r => r.text())")
        streaming = page.evaluate("['body', 'duplex'].filter(name => name in Request.prototype)")
    return supports, targets, streaming


ADDRESSES = [(socket.AF_INET, "127.0.0.1"), (socket.AF_INET6, "::1")]


def answers_on_one(answering: int) -> tuple:
    """One port on both of localhost's addresses: (the listener that answers, the sockets that make the other hang).
    Linux drops a SYN to a listener whose queue is full, so a connection to that address hangs."""
    while True:
        server = socket.create_server((ADDRESSES[answering][1], 0), family=ADDRESSES[answering][0])
        port = server.getsockname()[1]
        family, address = ADDRESSES[1 - answering]
        try:
            held = [socket.create_server((address, port), family=family, backlog=0)]
            break
        except OSError:  # another program has this port on the other address
            server.close()
    for _ in range(4):
        client = socket.socket(family)
        client.setblocking(False)
        client.connect_ex((address, port))
        held.append(client)
    return server, held


def next_address_delay(readings: int = 5) -> float:
    """Milliseconds from a fetch to its connection to localhost's other address, when the first one hangs: the
    median of `readings`. Which address comes first is the browser's choice, so each is left hanging in turn and
    the longer median counts."""
    from camoucat.sync_api import Camoucat

    page_server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), http.server.SimpleHTTPRequestHandler)
    page_server.RequestHandlerClass.log_message = lambda *args: None
    threading.Thread(target=page_server.serve_forever, daemon=True).start()
    medians = []
    with Camoucat(**launch_kwargs(os="linux", i_know_what_im_doing=True)) as browser:
        page = browser.new_page()
        page.goto(f"http://127.0.0.1:{page_server.server_address[1]}/")
        time.sleep(8)  # a browser still starting up answers late
        for answering in (0, 1):
            delays = []
            for _ in range(readings):
                server, held = answers_on_one(answering)
                server.settimeout(3)
                started = time.monotonic()
                page.evaluate("url => { fetch(url, {mode: 'no-cors'}).catch(() => {}) }",
                              f"http://localhost:{server.getsockname()[1]}/")
                try:
                    server.accept()
                    delays.append((time.monotonic() - started) * 1000)
                except TimeoutError:
                    delays.append(float("inf"))
                for sock in (server, *held):
                    sock.close()
            print(f"  {ADDRESSES[1 - answering][1]} hangs, {ADDRESSES[answering][1]} tried after "
                  + ", ".join(f"{delay:.0f}" for delay in delays) + " ms")
            medians.append(sorted(delays)[readings // 2])
    return max(medians)


def main() -> int:
    failures = []
    delay = next_address_delay()
    if not 45 <= delay < 200:
        failures.append(f"localhost's other address was tried {delay:.0f} ms after the fetch; a stock release profile "
                        "tries it after 50 ms (happy-eyeballs-release-rollout), one without the rollout not at all in 3 s")
    for name, config in (("default", {}), ("headers.Accept-Encoding set",
                                           {"headers.Accept-Encoding": "gzip, deflate, br, zstd"})):
        with tempfile.TemporaryDirectory() as tmp:
            supports, targets, streaming = use_dictionary(config, Path(tmp))
        print(f"  {name}: Request.prototype's streaming upload members = {streaming}")
        if streaming:
            failures.append(f"{name}: Request.prototype has {streaming}; no stock 159 release profile does since "
                            "Mozilla withdrew fetch-streaming-upload-rollout")
        print(f"  {name}: <link>.relList.supports('compression-dictionary') = {supports}; target {targets}")
        if supports is not True:
            failures.append(f"{name}: compression dictionaries are off; every stock 158 release profile has "
                            "them on (compression-dictionaries-rollout-153-release)")
        if len(targets) != 1 or not targets[0]["available-dictionary"]:
            failures.append(f"{name}: the target request named no dictionary: {targets}")
        elif not (targets[0]["accept-encoding"] or "").endswith(", dcb, dcz"):
            failures.append(f"{name}: the target request offers a dictionary but its Accept-Encoding "
                            f"{targets[0]['accept-encoding']!r} lacks stock's dcb, dcz")
    for failure in failures:
        print(f"FAIL: {failure}")
    if failures:
        return 1
    print("PASS: compression dictionaries and Happy Eyeballs are on and streaming uploads off, as in stock Firefox's release rollouts.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
