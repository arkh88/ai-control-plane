"""A real OPA server for gateway tests, started on first use.

The server loads the same `policies/` directory as Docker Compose
(model_access.rego plus data.json), so tests exercise the real policy
instead of a Python copy of it.

Where the OPA binary comes from:
- AICP_TEST_OPA_URL: use an OPA server that is already running.
- OPA_BIN, or `opa` on PATH: start one on a free localhost port.
  macOS: `brew install opa`. CI downloads a pinned, checksummed binary.
"""

import os
import shutil
import socket
import subprocess
import time
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
POLICIES_DIR = ROOT / "policies"
# OPA API access policy, as in Compose: the gateway must work with it.
SYSTEM_AUTHZ_DIR = ROOT / "opa"
READY_PATH = "/v1/data/aicp/authz/policy_version"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class OPAServer:
    def __init__(self) -> None:
        self._url = os.getenv("AICP_TEST_OPA_URL")
        self._process: subprocess.Popen | None = None

    @property
    def url(self) -> str:
        if self._url is None:
            self._url = self._start()

        return self._url

    def _start(self) -> str:
        binary = os.getenv("OPA_BIN") or shutil.which("opa")

        if binary is None:
            pytest.fail(
                "Gateway tests need a real OPA binary. Install it "
                "(macOS: brew install opa), set OPA_BIN, or point "
                "AICP_TEST_OPA_URL at a running OPA server."
            )

        url = f"http://127.0.0.1:{_free_port()}"
        self._process = subprocess.Popen(
            [
                binary,
                "run",
                "--server",
                f"--addr={url.removeprefix('http://')}",
                "--log-level=error",
                "--authorization=basic",
                str(POLICIES_DIR),
                str(SYSTEM_AUTHZ_DIR),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )

        deadline = time.monotonic() + 15

        while time.monotonic() < deadline:
            if self._process.poll() is not None:
                error = self._process.stderr.read().decode(errors="replace")
                pytest.fail(f"OPA exited during startup:\n{error}")

            try:
                response = httpx.get(url + READY_PATH, timeout=1, trust_env=False)

                if response.status_code == 200 and response.json().get("result"):
                    return url
            except httpx.HTTPError:
                pass

            time.sleep(0.1)

        self.stop()
        pytest.fail("OPA did not load the policy within 15 seconds.")

    def stop(self) -> None:
        if self._process is not None and self._process.poll() is None:
            self._process.terminate()

            try:
                self._process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._process.kill()

        self._process = None
