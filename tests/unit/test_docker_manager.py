"""Unit tests for DockerHealthManager and Docker Sandbox readiness."""
import pytest
from torq_code.execution.docker_manager import DockerHealthManager


def test_docker_manager_singleton():
    m1 = DockerHealthManager.get_instance()
    m2 = DockerHealthManager.get_instance()
    assert m1 is m2


def test_docker_executable_detection():
    exe = DockerHealthManager.find_docker_executable()
    # If docker is installed in this test environment, it should be a non-empty string
    assert exe is None or isinstance(exe, str)


@pytest.mark.asyncio
async def test_docker_health_check_structure():
    mgr = DockerHealthManager.get_instance()
    status = await mgr.check_health(force_refresh=True)

    assert "status" in status
    assert "available" in status
    assert "installed" in status
    assert "running" in status
    assert "image" in status
    assert "message" in status
    assert isinstance(status["available"], bool)


@pytest.mark.asyncio
async def test_docker_harmless_verification_job():
    mgr = DockerHealthManager.get_instance()
    health = await mgr.check_health()
    if not health.get("available"):
        pytest.skip("Docker sandbox image or daemon not available in test environment")

    ok, msg = await mgr.run_harmless_verification_job()
    assert ok is True
    assert "Python" in msg
