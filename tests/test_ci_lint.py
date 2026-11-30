"""Contract tests for the scoped CI lint and pipeline simulation tool."""

from __future__ import annotations

import json
import urllib.parse

import pytest
import responses
from mcp.server.fastmcp.exceptions import ToolError

GITLAB_URL = "https://gitlab.example.com"
PROJECT_PATH = "demo/repo"
PROJECT_ID = 42
PROJECT_PATH_ENC = urllib.parse.quote(PROJECT_PATH, safe="")


@pytest.fixture(autouse=True)
def _env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITLAB_URL", GITLAB_URL)
    monkeypatch.setenv("GITLAB_TOKEN", "glpat-dummy")
    monkeypatch.setenv("GITLAB_SSL_VERIFY", "false")
    from gitlab_ci_mcp import _mcp

    _mcp._managers.clear()


def _mock_project() -> None:
    responses.add(
        responses.GET,
        f"{GITLAB_URL}/api/v4/projects/{PROJECT_PATH_ENC}",
        json={"id": PROJECT_ID, "name": "repo", "path_with_namespace": PROJECT_PATH},
    )


@responses.activate
def test_candidate_lint_summarizes_jobs_without_returning_merged_config() -> None:
    from gitlab_ci_mcp.tools.ci_lint import gitlab_lint_ci_config

    _mock_project()
    lint_url = f"{GITLAB_URL}/api/v4/projects/{PROJECT_ID}/ci/lint"
    responses.add(
        responses.POST,
        lint_url,
        json={
            "valid": True,
            "errors": [],
            "warnings": [],
            "merged_yaml": "deploy:\n  script: echo embedded-token-value",
            "jobs": [
                {"name": "test", "stage": "test", "when": "on_success", "allow_failure": False, "script": ["pytest"]}
            ],
        },
    )

    result = gitlab_lint_ci_config(
        project_path=PROJECT_PATH,
        content="test:\n  script: pytest\n",
        simulate=True,
        dry_run_ref="main",
    )

    data = dict(result.structuredContent)
    assert data["valid"] is True
    assert data["simulated"] is True
    assert data["jobs"] == [{"name": "test", "stage": "test", "when": "on_success", "allow_failure": False}]
    assert "merged_yaml" not in data
    request = json.loads(responses.calls[-1].request.body)
    assert request == {
        "content": "test:\n  script: pytest\n",
        "dry_run": True,
        "include_jobs": True,
        "ref": "main",
    }


@responses.activate
def test_repository_lint_uses_project_context_and_content_ref() -> None:
    from gitlab_ci_mcp.tools.ci_lint import gitlab_lint_ci_config

    _mock_project()
    lint_url = f"{GITLAB_URL}/api/v4/projects/{PROJECT_ID}/ci/lint"
    responses.add(
        responses.GET,
        lint_url,
        json={"valid": False, "errors": ["invalid include"], "warnings": [], "jobs": []},
    )

    result = gitlab_lint_ci_config(project_path=PROJECT_PATH, content_ref="feature-ci", simulate=False)

    assert dict(result.structuredContent)["errors"] == ["invalid include"]
    request = responses.calls[-1].request
    assert request.method == "GET"
    assert "content_ref=feature-ci" in request.url
    assert "include_jobs=true" in request.url


@responses.activate
def test_ci_lint_api_error_is_reported_as_tool_error() -> None:
    from gitlab_ci_mcp.tools.ci_lint import gitlab_lint_ci_config

    _mock_project()
    responses.add(
        responses.POST,
        f"{GITLAB_URL}/api/v4/projects/{PROJECT_ID}/ci/lint",
        json={"message": "403 Forbidden"},
        status=403,
    )

    with pytest.raises(ToolError) as excinfo:
        gitlab_lint_ci_config(project_path=PROJECT_PATH, content="job:\n  script: echo ok")

    assert "403" in str(excinfo.value)
    assert "linting CI configuration" in str(excinfo.value)


@responses.activate
def test_ci_lint_response_is_bounded() -> None:
    from gitlab_ci_mcp.tools.ci_lint import gitlab_lint_ci_config

    _mock_project()
    responses.add(
        responses.POST,
        f"{GITLAB_URL}/api/v4/projects/{PROJECT_ID}/ci/lint",
        json={
            "valid": True,
            "errors": [],
            "warnings": [],
            "jobs": [
                {"name": f"job-{index}-" + "x" * 600, "stage": "test", "when": "on_success", "allow_failure": False}
                for index in range(150)
            ],
        },
    )

    result = gitlab_lint_ci_config(project_path=PROJECT_PATH, content="job:\n  script: echo ok")

    data = dict(result.structuredContent)
    assert len(data["jobs"]) == 100
    assert all(len(job["name"]) <= 512 for job in data["jobs"])
    assert data["jobs_truncated"] is True
    assert data["jobs_count"] == 150
