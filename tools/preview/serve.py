"""Serve the preview folder on localhost, for the build that loads its ground photo on demand.

A page opened from file:// may not load other local files into WebGL textures, so the chunked photo
(build_preview.py --tiles-out) needs http. Nothing leaves the machine: the server binds to 127.0.0.1 only.

    python tools/preview/serve.py data/m3/preview --open m3_flow_served.html
"""

from __future__ import annotations

import argparse
import functools
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer


class Handler(SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Cache-Control", "max-age=3600")   # chunk textures are refetched when the view moves back
        super().end_headers()

    def log_message(self, *args):
        pass


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("root", help="folder holding the preview html and its tiles folder")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--open", metavar="PAGE", help="open this page in the default browser")
    a = ap.parse_args(argv)
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), functools.partial(Handler, directory=a.root))
    url = f"http://127.0.0.1:{a.port}/{a.open or ''}"
    print(f"serving {a.root} at {url}  (Ctrl+C stops)", flush=True)
    if a.open:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
