"""Regression tests for TORQ CODE Projects, Workspace Explorer, Switcher, and Settings repairs."""

from __future__ import annotations

import json
import os
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from torq_code.config import Settings
from torq_code.gateway import ProviderHealth
from torq_code.ui.app import (
    _dedupe_project_paths,
    _is_transient_test_workspace,
    _load_persisted_projects,
    create_ui_app,
)


def _make_client(workspace: Path, projects_file: Path) -> TestClient:
    app = create_ui_app(
        workspace_root=str(workspace),
        settings=Settings(),
        projects_file=projects_file,
    )
    return TestClient(app, headers={"X-TORQ-Token": app.state.api_token})


def test_transient_workspace_filter_and_non_pytest_cleanup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Transient pytest folders are pruned while real user folders (even under Temp) remain."""
    repo_root = Path(__file__).resolve().parents[2]
    test_ws = repo_root / "test_workspace"
    transient_ws = tmp_path / "pytest-of-admin" / "pytest-19" / "test_ui_create_project_0"
    transient_ws.mkdir(parents=True)

    assert _is_transient_test_workspace(str(transient_ws)) is True
    assert _is_transient_test_workspace("E:/Aiver/TORQ/qa-runs/live_verify") is True
    assert _is_transient_test_workspace("E:\\Aiver\\RealProjects\\ClientApp") is False
    assert _is_transient_test_workspace("C:\\Users\\admin\\Temp\\UserApp") is False

    pf = tmp_path / "projects.json"
    entries = [str(transient_ws), str(repo_root)]
    if test_ws.exists():
        entries.append(str(test_ws))
    entries.append(str(tmp_path / "missing_dir"))
    pf.write_text(json.dumps(entries), encoding="utf-8")

    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    cleaned = _load_persisted_projects(str(repo_root), projects_file=pf)

    normed = {os.path.normcase(p) for p in cleaned}
    assert os.path.normcase(str(repo_root.resolve())) in normed
    if test_ws.exists():
        assert os.path.normcase(str(test_ws.resolve())) in normed
    assert os.path.normcase(str(transient_ws.resolve())) not in normed

    persisted_after = json.loads(pf.read_text(encoding="utf-8"))
    assert all(not _is_transient_test_workspace(p) for p in persisted_after)


def test_dedupe_project_paths_preserves_order_and_case_insensitivity(tmp_path: Path) -> None:
    ws_a = tmp_path / "AlphaApp"
    ws_b = tmp_path / "BetaApp"
    ws_a.mkdir()
    ws_b.mkdir()
    variant = str(ws_a).upper() if os.name == "nt" else str(ws_a)
    deduped = _dedupe_project_paths([str(ws_a), str(ws_b), variant])
    assert len(deduped) == 2
    assert os.path.normcase(deduped[0]) == os.path.normcase(str(ws_a.resolve()))
    assert os.path.normcase(deduped[1]) == os.path.normcase(str(ws_b.resolve()))


def test_projects_create_rejects_overwrite_and_reserved_names(tmp_path: Path) -> None:
    ws1 = tmp_path / "WorkspaceOne"
    parent = tmp_path / "ProjectsParent"
    existing = parent / "ExistingApp"
    ws1.mkdir()
    existing.mkdir(parents=True)
    sentinel_file = existing / "README.md"
    sentinel_file.write_text("KEEP ME INTACT", encoding="utf-8")

    client = _make_client(ws1, tmp_path / "projects.json")

    # Reject overwriting existing directory
    res_conflict = client.post(
        "/api/projects/create",
        json={"parent_dir": str(parent), "project_name": "ExistingApp", "set_active": True},
    )
    assert res_conflict.status_code == 409
    assert sentinel_file.read_text(encoding="utf-8") == "KEEP ME INTACT"

    # Reject reserved/secret folder names and path traversal
    res_reserved = client.post(
        "/api/projects/create",
        json={"parent_dir": str(parent), "project_name": ".torq", "set_active": True},
    )
    assert res_reserved.status_code == 403

    res_traversal = client.post(
        "/api/projects/create",
        json={"parent_dir": str(parent), "project_name": "../escape", "set_active": True},
    )
    assert res_traversal.status_code == 400

    # Valid creation activates workspace cleanly
    res_ok = client.post(
        "/api/projects/create",
        json={"parent_dir": str(parent), "project_name": "BrandNewApp", "set_active": True},
    )
    assert res_ok.status_code == 200
    payload = res_ok.json()
    assert payload["project"]["name"] == "BrandNewApp"
    assert (parent / "BrandNewApp" / "README.md").exists()
    status_after = client.get("/api/status").json()
    assert os.path.normcase(status_after["workspace_root"]) == os.path.normcase(str((parent / "BrandNewApp").resolve()))


def test_project_remove_preserves_disk_and_switches_when_active_removed(tmp_path: Path) -> None:
    ws1 = tmp_path / "App One"
    ws2 = tmp_path / "App Two"
    ws1.mkdir()
    ws2.mkdir()
    (ws1 / "one.py").write_text("x = 1\n", encoding="utf-8")
    (ws2 / "two.py").write_text("x = 2\n", encoding="utf-8")

    client = _make_client(ws1, tmp_path / "projects.json")
    assert client.post("/api/projects/add", json={"path": str(ws2)}).status_code == 200

    # Currently ws2 is active; removing ws2 must switch back to ws1 AND keep ws2 files intact
    del_res = client.request("DELETE", "/api/projects", json={"path": str(ws2)})
    assert del_res.status_code == 200
    assert (ws2 / "two.py").exists()

    status = client.get("/api/status").json()
    assert os.path.normcase(status["workspace_root"]) == os.path.normcase(str(ws1.resolve()))
    files_res = client.get("/api/workspace").json()
    assert "one.py" in files_res["files"]
    assert "two.py" not in files_res["files"]


def test_workspace_switch_conflict_and_spaces_validation(tmp_path: Path) -> None:
    ws1 = tmp_path / "Main Project"
    ws2 = tmp_path / "Second Project With Spaces"
    ws1.mkdir()
    ws2.mkdir()
    (ws2 / "hello world.py").write_text("print('hi')\n", encoding="utf-8")

    app = create_ui_app(
        workspace_root=str(ws1),
        settings=Settings(),
        projects_file=tmp_path / "projects.json",
    )
    client = TestClient(app, headers={"X-TORQ-Token": app.state.api_token})

    # Nonexistent folder returns 400
    bad_res = client.post("/api/workspace/switch", json={"path": str(tmp_path / "DoesNotExist")})
    assert bad_res.status_code == 400

    # Busy active run returns 409 Conflict
    app.state.state_store["active_run_id"] = "run-busy-1"
    busy_res = client.post("/api/workspace/switch", json={"path": str(ws2)})
    assert busy_res.status_code == 409
    app.state.state_store["active_run_id"] = None

    # Valid switch to path with spaces clears last_paused_run_id and loads new files
    app.state.state_store["last_paused_run_id"] = "stale-paused-run"
    ok_res = client.post("/api/workspace/switch", json={"path": str(ws2)})
    assert ok_res.status_code == 200
    assert ok_res.json()["workspace_name"] == "Second Project With Spaces"
    assert app.state.state_store["last_paused_run_id"] is None
    assert "hello world.py" in client.get("/api/workspace").json()["files"]


def test_workspace_children_lazy_loading_and_traversal_security(tmp_path: Path) -> None:
    ws = tmp_path / "DeepRepo"
    deep_dir = ws / "a" / "b" / "c" / "d" / "e"
    deep_dir.mkdir(parents=True)
    (deep_dir / "nested.py").write_text("VALUE = 42\n", encoding="utf-8")
    (ws / ".env").write_text("GROQ_API_KEY=super-secret-value\n", encoding="utf-8")

    client = _make_client(ws, tmp_path / "projects.json")

    res_children = client.get("/api/workspace/children", params={"path": "a/b/c/d"})
    assert res_children.status_code == 200
    data = res_children.json()
    assert "a/b/c/d/e/" in data["entries"]
    assert "a/b/c/d/e/nested.py" in data["entries"]

    # Path traversal and secret paths blocked
    assert client.get("/api/workspace/children", params={"path": "../"}).status_code in (400, 403)
    assert client.get("/api/workspace/children", params={"path": ".torq"}).status_code in (400, 403, 404)
    assert client.get("/api/file", params={"path": ".env"}).status_code in (400, 403, 404)


def test_native_picker_returns_selected_cancel_and_error(tmp_path: Path) -> None:
    ws = tmp_path / "PickerRepo"
    picked = tmp_path / "PickedTarget"
    ws.mkdir()
    picked.mkdir()
    client = _make_client(ws, tmp_path / "projects.json")

    with patch("torq_code.ui.app._pick_directory_native", return_value=str(picked)):
        res = client.post("/api/workspace/pick-folder")
        assert res.status_code == 200
        assert res.json()["canceled"] is False
        assert os.path.normcase(res.json()["path"]) == os.path.normcase(str(picked.resolve()))

    with patch("torq_code.ui.app._pick_directory_native", return_value=None):
        res = client.post("/api/workspace/pick-folder")
        assert res.status_code == 200
        assert res.json()["canceled"] is True

    with patch("torq_code.ui.app._pick_directory_native", side_effect=RuntimeError("No display available")):
        res = client.post("/api/workspace/pick-folder")
        assert res.status_code == 200
        assert res.json()["canceled"] is True
        assert "No display" in res.json()["error"]


def test_status_configuration_probe_and_no_secret_exposure(tmp_path: Path) -> None:
    ws = tmp_path / "ConfigRepo"
    ws.mkdir()
    settings = Settings(
        groq_api_key="gsk_test_secret_123456",
        gemini_api_key="AIza_test_secret_abcdef",
    )
    app = create_ui_app(
        workspace_root=str(ws),
        settings=settings,
        projects_file=tmp_path / "projects.json",
    )
    client = TestClient(app, headers={"X-TORQ-Token": app.state.api_token})

    with patch("torq_code.providers.groq_provider.GroqProvider.health_check", new_callable=AsyncMock, return_value=ProviderHealth.HEALTHY):
        res = client.get("/api/status", params={"probe": "true"})
    assert res.status_code == 200
    body_text = res.text
    assert "gsk_test_secret_123456" not in body_text
    assert "AIza_test_secret_abcdef" not in body_text
    assert app.state.api_token not in body_text

    data = res.json()
    assert data["workspace_health"]["accessible"] is True
    assert data["api_health"]["status"] == "healthy"
    assert data["provider_order"]
    assert data["provider_details"]["groq"]["status"] == "healthy"
    assert len(data["models"]) >= 1
    assert "max_agent_iterations" in data["limits"]


def test_index_html_has_repaired_config_and_explorer_bindings(tmp_path: Path) -> None:
    ws = tmp_path / "HtmlCheckRepo"
    ws.mkdir()
    client = _make_client(ws, tmp_path / "projects.json")
    html = client.get("/").text

    # Confirm previous JS template literal corruption in openConfigModal is gone
    assert "${!!data.cloud_code_context})" in html
    assert "statusColor = isDockerReady" in html
    # The bug placed `const dsb = data.docker_sandbox` INSIDE the backtick template string after `<div class="font-semibold`
    assert "`\n          <div class=\"p-3 bg-canvas rounded-xl border border-white/[0.06] space-y-2\">\n            <div class=\"font-semibold text-text-primary flex items-center justify-between\">\n              <span>Inference Providers</span>\n              <span class=\"text-[10px] text-accent-steel font-mono\">Order: Gemini" not in html

    # Confirm safe DOM handlers & diagnostic controls are present
    assert "function showToast(" in html
    assert "function loadFolderChildren(" in html
    assert "removeProject('${escapeHtml(" not in html
    assert "previewFile('${escapeHtml(" not in html
    assert "AbortController" in html
    assert "Refresh Health" in html
    assert "const placeholderToken = '__TORQ_' + 'API_TOKEN__';" in html
    assert "token !== placeholderToken" in html
    assert f"token !== '{client.app.state.api_token}'" not in html
    assert 'id="btn-add-project-browse"' in html
    assert "function pickAddProjectDirNative(" in html
