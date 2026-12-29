"""One request per local connection. Never log inputs or partial responses."""

import json
import socket
import socketserver
from collections.abc import Callable
from pathlib import Path

_MAX_BYTES = 8 * 1024 * 1024


def request(path: str, text: str) -> dict:
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(15)
        client.connect(path)
        client.sendall(json.dumps(text).encode() + b"\n")
        with client.makefile("rb") as stream:
            return json.loads(stream.readline(_MAX_BYTES))


def serve(path: Path, predict: Callable[[str], dict]) -> None:
    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            try:
                self.connection.settimeout(15)
                line = self.rfile.readline(_MAX_BYTES)
                if not line:
                    return  # Health probe
                result = predict(json.loads(line))
                self.wfile.write(json.dumps(result, allow_nan=False).encode() + b"\n")
            except Exception:
                # Close on native inference failures without exposing the input.
                return

    if path.is_socket():
        path.unlink()
    with socketserver.UnixStreamServer(str(path), Handler) as server:
        server.serve_forever()
