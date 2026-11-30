"""Contract tests for read-only deployment history."""

from __future__ import annotations

import urllib.parse

import pytest
import responses
from mcp.server.fastmcp.exceptions import ToolError

GITLAB_URL = "https://gitlab.example.com"
PROJECT_PATH = "demo/repo"
PROJECT_ID = 42


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITLAB_URL", GITLAB_URL)
    monkeypatch.setenv("GITLAB_TOKEN", "glpat-dummy")
    monkeypatch.setenv("GITLAB_SSL_VERIFY", "false")
    from gitlab_ci_mcp import _mcp

    _mcp._managers.clear()


def _mock_project() -> None:
    encoded = urllib.parse.quote(PROJECT_PATH, safe="")
    responses.add(
        responses.GET,
        f"{GITLAB_URL}/api/v4/projects/{encoded}",
        json={"id": PROJECT_ID, "name": "repo", "path_with_namespace": PROJECT_PATH},
    )


@responses.activate
def test_lists_deployments_with_filters_and_pipeline_job_correlations() -> None:
    from gitlab_ci_mcp.tools.deployments import gitlab_list_deployments

    _mock_project()
    responses.add(
        responses.GET,
        f"{GITLAB_URL}/api/v4/projects/{PROJECT_ID}/deployments",
        json=[
            {
                "id": 501,
                "status": "success",
                "created_at": "2026-11-29T10:00:00Z",
                "updated_at": "2026-11-29T10:01:00Z",
                "ref": "main",
                "sha": "a" * 40,
                "environment": {"id": 7, "name": "staging", "external_url": "https://staging.example.com"},
                "deployable": {
                    "id": 901,
                    "name": "deploy-staging",
                    "status": "success",
                    "started_at": "2026-11-29T10:00:10Z",
                    "finished_at": "2026-11-29T10:01:00Z",
                    "pipeline": {
                        "id": 801,
                        "status": "success",
                        "ref": "main",
                        "sha": "a" * 40,
                        "web_url": f"{GITLAB_URL}/{PROJECT_PATH}/-/pipelines/801",
                    },
                },
            }
        ],
    )

    result = gitlab_list_deployments(
        project_path=PROJECT_PATH, environment="staging", status="success", limit=5
    )
    data = dict(result.structuredContent)

    assert data["count"] == 1
    row = data["deployments"][0]
    assert row["pipeline"]["id"] == 801 and row["pipeline"]["web_url"].endswith("/801")
    assert row["job"]["id"] == 901 and row["job"]["web_url"] is None
    query = responses.calls[-1].request.url
    assert "environment=staging" in query and "status=success" in query
    assert "per_page=5" in query and "sort=desc" in query


@responses.activate
def test_missing_pipeline_or_job_associations_remain_null_unknown() -> None:
    from gitlab_ci_mcp.tools.deployments import gitlab_list_deployments

    _mock_project()
    responses.add(
        responses.GET,
        f"{GITLAB_URL}/api/v4/projects/{PROJECT_ID}/deployments",
        json=[{"id": 502, "status": "running", "environment": None, "deployable": None}],
    )

    data = dict(gitlab_list_deployments(project_path=PROJECT_PATH).structuredContent)
    row = data["deployments"][0]

    assert row["environment"] is None
    assert row["pipeline"]["evidence"] == "unknown" and row["pipeline"]["id"] is None
    assert row["job"]["evidence"] == "unknown" and row["job"]["id"] is None


@responses.activate
def test_deployment_api_errors_surface_as_tool_errors() -> None:
    from gitlab_ci_mcp.tools.deployments import gitlab_list_deployments

    _mock_project()
    responses.add(
        responses.GET,
        f"{GITLAB_URL}/api/v4/projects/{PROJECT_ID}/deployments",
        json={"message": "403 Forbidden"},
        status=403,
    )

    with pytest.raises(ToolError, match="403"):
        gitlab_list_deployments(project_path=PROJECT_PATH)


@responses.activate
def test_deployment_list_is_capped_to_requested_limit() -> None:
    from gitlab_ci_mcp.tools.deployments import gitlab_list_deployments

    _mock_project()
    responses.add(
        responses.GET,
        f"{GITLAB_URL}/api/v4/projects/{PROJECT_ID}/deployments",
        json=[{"id": i, "status": "success"} for i in range(1, 6)],
        headers={"X-Page": "1", "X-Next-Page": "2", "X-Per-Page": "2"},
    )

    data = dict(gitlab_list_deployments(project_path=PROJECT_PATH, limit=2).structuredContent)

    assert len(data["deployments"]) == 2
    assert data["truncated"] is True
