"""Exercise the actual Compose interpolation used by self-hosted installs."""

import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(shutil.which("docker") is None, reason="Docker CLI is required")


@pytest.fixture(params=["compose.yaml", "release/compose.yaml"])
def compose_service(request, tmp_path):
    def resolve(settings=None, env_file=None):
        environment = {
            key: value for key, value in os.environ.items()
            if not key.startswith(("SPECTARR_", "COMPOSE_"))
        }
        environment.update(settings or {})
        command = ["docker", "compose", "--project-directory", str(tmp_path),
                   "--env-file", str(env_file or os.devnull), "-f", str(ROOT / request.param)]
        # Probe how this Compose version serializes an explicit false value.
        probe = tmp_path / "compose-probe.json"
        probe.write_text(json.dumps({"services": {"spectarr": {"volumes": [{
            "type": "bind", "source": str(tmp_path / "probe"),
            "target": "/compose-false-probe", "bind": {"create_host_path": False},
        }]}}}))
        command.extend(["-f", str(probe)])
        result = subprocess.run(
            [*command, "config", "--format", "json"],
            env=environment, check=True, capture_output=True, text=True, timeout=10,
        )
        service = json.loads(result.stdout)["services"]["spectarr"]
        probe_mount = next(mount for mount in service["volumes"]
                           if mount["target"] == "/compose-false-probe")
        if "create_host_path" not in probe_mount["bind"]:
            for mount in service["volumes"]:
                if mount["type"] == "bind":
                    mount["bind"].setdefault("create_host_path", False)
        service["volumes"].remove(probe_mount)
        return service
    return resolve


def test_new_install_has_private_ports_and_generated_secrets(compose_service):
    service = compose_service()
    assert all(port["host_ip"] == "127.0.0.1" for port in service["ports"])
    assert service["environment"]["SPECTARR_AUTH_MODE"] == "password"
    assert service["environment"]["SPECTARR_SECRET_KEY"] == ""
    assert service["environment"]["SPECTARR_WORKER_TOKEN"] == ""


def test_container_has_no_docker_control(compose_service):
    service = compose_service()
    assert {mount["target"] for mount in service["volumes"]} == {"/data", "/data/storage", "/imports"}
    assert not any("DOCKER" in name or "MSCONVERT" in name for name in service["environment"])


def test_dashboard_network_access_does_not_publish_mcp(compose_service):
    service = compose_service({"SPECTARR_BIND_ADDRESS": "0.0.0.0"})
    ports = {port["target"]: port["host_ip"] for port in service["ports"]}
    assert ports == {8000: "0.0.0.0", 8001: "127.0.0.1"}


def test_proxy_origin_reaches_the_container(compose_service):
    service = compose_service({
        "SPECTARR_CORS_ORIGINS": '["https://massspec.example.org"]',
        "SPECTARR_TRUSTED_HOSTS": '["localhost","massspec.example.org"]',
    })
    assert json.loads(service["environment"]["SPECTARR_CORS_ORIGINS"]) == ["https://massspec.example.org"]
    assert "massspec.example.org" in json.loads(service["environment"]["SPECTARR_TRUSTED_HOSTS"])


@pytest.mark.parametrize("env_file", [".env.example", "release/.env.example"])
def test_copying_an_example_keeps_automatic_secrets(compose_service, env_file):
    service = compose_service(env_file=ROOT / env_file)
    assert service["environment"]["SPECTARR_SECRET_KEY"] == ""
    assert service["environment"]["SPECTARR_WORKER_TOKEN"] == ""
