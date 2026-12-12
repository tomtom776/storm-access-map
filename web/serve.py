"""Tiny static server for the storm access map, with HTTP Range support (PMTiles needs it).

Standard library only. Serves the web/ folder.

    uv run python web/serve.py            # http://localhost:8000/
    uv run python web/serve.py 8080       # another port
    uv run python web/serve.py --site     # serve the built site/ folder instead (after build_site.sh)
    python3 web/serve.py                  # works too: no third-party imports
"""

from __future__ import annotations

import argparse
import http.server
import mimetypes
import os
import re
import sys
from functools import partial
from pathlib import Path

WEB = Path(__file__).resolve().parent

mimetypes.add_type("text/javascript", ".mjs")
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("application/geo+json", ".geojson")
mimetypes.add_type("application/json", ".json")
mimetypes.add_type("application/octet-stream", ".pmtiles")

RANGE_RE = re.compile(r"bytes=(\d*)-(\d*)$")


class RangeHandler(http.server.SimpleHTTPRequestHandler):
    """SimpleHTTPRequestHandler plus single-range `Range: bytes=a-b` support."""

    def end_headers(self):
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def send_head(self):
        rng = self.headers.get("Range")
        path = self.translate_path(self.path)
        if not rng or os.path.isdir(path):
            return super().send_head()
        m = RANGE_RE.match(rng.strip())
        try:
            f = open(path, "rb")
        except OSError:
            self.send_error(404, "File not found")
            return None
        size = os.fstat(f.fileno()).st_size
        if not m or (m.group(1) == "" and m.group(2) == ""):
            f.close()
            self.send_error(400, "Bad Range")
            return None
        if m.group(1) == "":  # suffix range: last N bytes
            start = max(0, size - int(m.group(2)))
            end = size - 1
        else:
            start = int(m.group(1))
            end = int(m.group(2)) if m.group(2) else size - 1
        end = min(end, size - 1)
        if start >= size or start > end:
            f.close()
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{size}")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return None
        self.send_response(206)
        self.send_header("Content-Type", self.guess_type(path))
        self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Content-Length", str(end - start + 1))
        self.end_headers()
        f.seek(start)
        self._range_left = end - start + 1
        return f

    def copyfile(self, source, outputfile):
        left = getattr(self, "_range_left", None)
        if left is None:
            return super().copyfile(source, outputfile)
        try:
            while left > 0:
                chunk = source.read(min(64 * 1024, left))
                if not chunk:
                    break
                outputfile.write(chunk)
                left -= len(chunk)
        finally:
            self._range_left = None

    def log_message(self, fmt, *args):
        if os.environ.get("SERVE_QUIET"):
            return
        super().log_message(fmt, *args)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Serve the storm access map with Range support.")
    ap.add_argument("port", nargs="?", type=int, default=int(os.environ.get("PORT", 8000)))
    ap.add_argument("--bind", default="127.0.0.1")
    ap.add_argument("--site", action="store_true", help="serve ../site (the Pages build) instead of web/")
    args = ap.parse_args(argv)
    root = WEB.parent / "site" if args.site else WEB
    if not root.is_dir():
        sys.exit(f"{root} does not exist (run: bash web/build_site.sh)")
    handler = partial(RangeHandler, directory=str(root))
    httpd = http.server.ThreadingHTTPServer((args.bind, args.port), handler)
    print(f"Serving {root} at http://{args.bind}:{args.port}/  (Ctrl+C to stop)", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
