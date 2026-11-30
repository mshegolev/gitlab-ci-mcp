"""Contract tests for bounded pipeline test reports."""

from __future__ import annotations

import urllib.parse

import pytest
import responses
from mcp.server.fastmcp.exceptions import ToolError

GITLAB_URL = "https://gitlab.example.com"
PROJECT_PATH = "demo/repo"
PROJECT_ID = 42
PIPELINE_ID = 100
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


def _pipeline_url() -> str:
    return f"{GITLAB_URL}/api/v4/projects/{PROJECT_ID}/pipelines/{PIPELINE_ID}"


@responses.activate
def test_summary_returns_bounded_suite_counts_and_pagination() -> None:
    from gitlab_ci_mcp.tools.test_reports import gitlab_get_pipeline_test_report_summary

    _mock_project()
    responses.add(responses.GET, _pipeline_url(), json={"id": PIPELINE_ID, "status": "failed"})
    responses.add(
        responses.GET,
        f"{_pipeline_url()}/test_report_summary",
        json={
            "total": {
                "time": 12.5,
                "count": 25,
                "success": 20,
                "failed": 3,
                "skipped": 2,
                "error": 0,
                "suite_error": None,
            },
            "test_suites": [{"name": "suite-a", "total_count": 25, "failed_count": 3}],
        },
    )

    result = gitlab_get_pipeline_test_report_summary(
        project_path=PROJECT_PATH, pipeline_id=PIPELINE_ID, page=2, per_page=1
    )
    data = dict(result.structuredContent)

    assert data["status"] == "available"
    assert data["failed_count"] == 3
    assert data["total_count"] == 25 and data["success_count"] == 20
    assert data["test_suites"][0]["name"] == "suite-a"
    assert data["page"] == 2 and data["per_page"] == 1
    assert "page=2" in responses.calls[-1].request.url
    assert "per_page=1" in responses.calls[-1].request.url


@responses.activate
def test_failed_test_reader_preserves_failure_output_with_caps() -> None:
    from gitlab_ci_mcp.tools.test_reports import gitlab_get_pipeline_failed_tests

    _mock_project()
    responses.add(responses.GET, _pipeline_url(), json={"id": PIPELINE_ID, "status": "failed"})
    responses.add(
        responses.GET,
        f"{_pipeline_url()}/test_report",
        json={
            "failed_count": 2,
            "test_suites": [
                {
                    "name": "suite-a",
                    "failed_count": 2,
                    "test_cases": [
                        {"status": "failed", "name": "bad-case", "classname": "pkg.C", "execution_time": 1.25,
                         "system_output": "stdout" * 1000, "stack_trace": "trace" * 1000},
                        {"status": "success", "name": "good-case"},
                        {"status": "error", "name": "error-case", "stack_trace": "boom"},
                    ],
                }
            ],
        },
    )

    result = gitlab_get_pipeline_failed_tests(project_path=PROJECT_PATH, pipeline_id=PIPELINE_ID, max_failures=1)
    data = dict(result.structuredContent)

    assert data["status"] == "available"
    assert len(data["failed_tests"]) == 1
    case = data["failed_tests"][0]
    assert case["name"] == "bad-case" and case["suite"] == "suite-a"
    assert len(case["system_output"]) <= 2048 and case["system_output_truncated"] is True
    assert len(case["stack_trace"]) <= 2048 and case["stack_trace_truncated"] is True
    assert data["truncated"] is True


@responses.activate
def test_missing_report_is_unavailable_not_zero_failures() -> None:
    from gitlab_ci_mcp.tools.test_reports import gitlab_get_pipeline_test_report_summary

    _mock_project()
    responses.add(responses.GET, _pipeline_url(), json={"id": PIPELINE_ID, "status": "success"})
    responses.add(
        responses.GET,
        f"{_pipeline_url()}/test_report_summary",
        json={"message": "404 Not Found"},
        status=404,
    )

    result = gitlab_get_pipeline_test_report_summary(project_path=PROJECT_PATH, pipeline_id=PIPELINE_ID)
    data = dict(result.structuredContent)

    assert data["status"] == "unavailable"
    assert data["failed_count"] is None
    assert "no accessible test report" in data["reason"]


@responses.activate
def test_non_404_report_api_errors_are_returned_as_tool_errors() -> None:
    from gitlab_ci_mcp.tools.test_reports import gitlab_get_pipeline_test_report_summary

    _mock_project()
    responses.add(responses.GET, _pipeline_url(), json={"id": PIPELINE_ID, "status": "success"})
    responses.add(
        responses.GET,
        f"{_pipeline_url()}/test_report_summary",
        json={"message": "403 Forbidden"},
        status=403,
    )

    with pytest.raises(ToolError, match="403"):
        gitlab_get_pipeline_test_report_summary(project_path=PROJECT_PATH, pipeline_id=PIPELINE_ID)


@responses.activate
def test_empty_report_is_available_and_empty() -> None:
    from gitlab_ci_mcp.tools.test_reports import gitlab_get_pipeline_failed_tests

    _mock_project()
    responses.add(responses.GET, _pipeline_url(), json={"id": PIPELINE_ID, "status": "success"})
    responses.add(responses.GET, f"{_pipeline_url()}/test_report", json={"failed_count": 0, "test_suites": []})

    result = gitlab_get_pipeline_failed_tests(project_path=PROJECT_PATH, pipeline_id=PIPELINE_ID)
    data = dict(result.structuredContent)

    assert data["status"] == "available"
    assert data["failed_tests"] == []
    assert data["failed_count"] == 0
