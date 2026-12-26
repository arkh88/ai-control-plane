"""The OPA policy bundle and its revision check (P11).

These tests use the real OPA server from tests/opa_server.py, which serves
a bundle built by app.policy_bundle, and a second OPA started here with a
different policy, to show the gateway refuses decisions it did not expect.
"""

import json
import shutil
import subprocess
import tarfile
import time

import httpx
import pytest
from fakes import TEST_POLICY_REVISION
from fastapi.testclient import TestClient
from opa_server import _free_port

from app.main import app
from app.policy_bundle import (
    BUNDLE_FILES,
    BUNDLE_NAME,
    BUNDLE_ROOTS,
    ENV_FILE_NAME,
    build_bundle,
    compute_revision,
    main,
)
from app.policy_client import get_policy_client


def copy_sources(tmp_path):
    for source in BUNDLE_FILES.values():
        (tmp_path / source).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, tmp_path / source)
    return tmp_path


def test_revision_format_and_determinism():
    revision = compute_revision()

    assert revision.startswith("sha256:")
    assert len(revision) == len("sha256:") + 64
    assert compute_revision() == revision


@pytest.mark.parametrize("changed", sorted(BUNDLE_FILES))
def test_any_byte_change_in_any_bundle_file_changes_revision(tmp_path, changed):
    root = copy_sources(tmp_path)
    before = compute_revision(root)

    with open(root / BUNDLE_FILES[changed], "ab") as file:
        file.write(b" ")

    assert compute_revision(root) != before


def test_built_bundle_contains_exactly_the_reviewed_files(tmp_path):
    revision = build_bundle(tmp_path, opa=shutil.which("opa") or "opa")

    with tarfile.open(tmp_path / BUNDLE_NAME) as bundle:
        names = {member.name.lstrip("/") for member in bundle.getmembers()}
        manifest = json.load(bundle.extractfile("/.manifest"))

    assert names == set(BUNDLE_FILES) | {".manifest"}
    # opa build adds rego_version; ours are the revision and roots.
    assert manifest["revision"] == revision
    assert manifest["roots"] == BUNDLE_ROOTS
    assert (tmp_path / ENV_FILE_NAME).read_text().splitlines()[-1] == (
        f"AICP_EXPECTED_POLICY_REVISION={revision}"
    )


def test_revision_command_prints_revision(capsys):
    assert main(["revision"]) == 0
    assert capsys.readouterr().out.strip() == TEST_POLICY_REVISION


def test_build_command_reports_missing_opa(tmp_path, capsys):
    assert main(["build", "--output", str(tmp_path), "--opa", "no-such-opa"]) == 2
    assert "not found" in capsys.readouterr().err


# The real test OPA serves the built bundle and reports its revision.
def test_test_opa_serves_the_expected_revision(opa_server):
    response = httpx.get(
        f"{opa_server.url}/v1/data/aicp/authz/policy_revision", trust_env=False
    )

    assert response.json()["result"] == TEST_POLICY_REVISION


# End to end: an OPA serving a different policy gets every request refused.
@pytest.fixture
def other_policy_opa(tmp_path):
    binary = shutil.which("opa")
    if binary is None:
        pytest.fail("Gateway tests need a real OPA binary (brew install opa).")

    root = copy_sources(tmp_path / "src")
    data_file = root / BUNDLE_FILES["data.json"]
    data = json.loads(data_file.read_text())
    # A plausible malicious change: test-app quietly gains the restricted model.
    data["aicp"]["model_access"]["applications"]["test-app"]["models"].append(
        "restricted-small"
    )
    data_file.write_text(json.dumps(data))
    build_bundle(tmp_path / "dist", opa=binary, root=root)

    port = _free_port()
    process = subprocess.Popen(
        [
            binary,
            "run",
            "--server",
            f"--addr=127.0.0.1:{port}",
            "--log-level=error",
            "--authorization=basic",
            "--bundle",
            str(tmp_path / "dist" / BUNDLE_NAME),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    url = f"http://127.0.0.1:{port}"
    try:
        for _ in range(150):
            try:
                if (
                    httpx.get(
                        f"{url}/v1/data/aicp/authz/policy_revision", trust_env=False
                    ).status_code
                    == 200
                ):
                    break
            except httpx.HTTPError:
                time.sleep(0.1)
        yield url
    finally:
        process.terminate()
        process.wait(timeout=5)


def test_gateway_refuses_decisions_from_another_policy(evidence, other_policy_opa):
    async def other_client():
        async with httpx.AsyncClient(base_url=other_policy_opa, trust_env=False) as opa:
            yield opa

    app.dependency_overrides[get_policy_client] = other_client

    response = TestClient(app).post(
        "/v1/chat/completions",
        json={
            "model": "restricted-small",
            "messages": [{"role": "user", "content": "hello"}],
        },
    )

    assert response.status_code == 503
    assert response.json() == {"detail": "Policy evaluation unavailable."}

    [row] = evidence.rows
    assert row["outcome"] == "error"
    assert row["reason"] == "POLICY_EVALUATION_ERROR"
    # Evidence names the policy that actually answered, for investigation.
    assert row["policy_revision"].startswith("sha256:")
    assert row["policy_revision"] != TEST_POLICY_REVISION


def test_allowed_decision_records_the_bundle_revision(evidence):
    response = TestClient(app).post(
        "/v1/chat/completions",
        json={
            "model": "local-small",
            "messages": [{"role": "user", "content": "hello"}],
        },
    )

    assert response.status_code == 200
    [row] = evidence.rows
    assert row["policy_version"] == "model-access/v1"
    assert row["policy_revision"] == TEST_POLICY_REVISION
