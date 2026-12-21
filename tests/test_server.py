"""Against a real server: the test client skips the part that reads request headers."""
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        number = s.getsockname()[1]
    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:create_app", "--factory", "--port", str(number), "--log-level", "warning"],
        cwd=ROOT)
    try:
        for _ in range(60):
            try:
                socket.create_connection(("127.0.0.1", number), 1).close()
                break
            except OSError:
                time.sleep(0.25)
        yield number
    finally:
        server.terminate()
        server.wait()


def test_websocket_opens_with_large_cookies(port):
    # Browsers send every "localhost" cookie, including those left by other projects.
    request = (
        "GET /ws/staff HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
        "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n"
        f"Cookie: x={'a' * 14000}\r\n\r\n"
    )
    with socket.create_connection(("127.0.0.1", port), 5) as s:
        s.sendall(request.encode())
        assert s.recv(100).startswith(b"HTTP/1.1 101")
