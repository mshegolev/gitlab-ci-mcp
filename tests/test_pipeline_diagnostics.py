"""Contract tests for bounded job-attempt and downstream-pipeline diagnosis."""

from __future__ import annotations

import urllib.parse

import pytest
import responses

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


def _job(job_id: int, name: str, status: str, **extra: object) -> dict:
    return {
        "id": job_id,
        "name": name,
        "stage": "test",
        "status": status,
        "allow_failure": False,
        "created_at": "2026-11-30T00:00:00Z",
        "web_url": f"{GITLAB_URL}/{PROJECT_PATH}/-/jobs/{job_id}",
        **extra,
    }


def _pipeline_payload() -> dict:
    return {
        "id": PIPELINE_ID,
        "status": "failed",
        "ref": "main",
        "web_url": f"{GITLAB_URL}/{PROJECT_PATH}/-/pipelines/{PIPELINE_ID}",
        "queued_duration": 12.5,
    }


@responses.activate
def test_pipeline_diagnostics_classifies_attempts_waits_and_cross_project_downstream() -> None:
    from gitlab_ci_mcp.tools.pipeline_diagnostics import gitlab_get_pipeline_diagnostics

    _mock_project()
    pipeline_url = f"{GITLAB_URL}/api/v4/projects/{PROJECT_ID}/pipelines/{PIPELINE_ID}"
    responses.add(responses.GET, pipeline_url, json=_pipeline_payload())
    responses.add(
        responses.GET,
        f"{pipeline_url}/jobs",
        json=[
            _job(31, "unit", "success"),
            _job(30, "unit", "failed", failure_reason="script_failure"),
            _job(29, "optional", "failed", allow_failure=True, failure_reason="script_failure"),
            _job(28, "queued", "pending", queued_duration=60, runner=None),
            _job(27, "resource", "waiting_for_resource"),
        ],
    )
    responses.add(
        responses.GET,
        f"{pipeline_url}/jobs",
        json=[
            _job(31, "unit", "success"),
            _job(29, "optional", "failed", allow_failure=True),
            _job(28, "queued", "pending"),
            _job(27, "resource", "waiting_for_resource"),
        ],
    )
    responses.add(
        responses.GET,
        f"{pipeline_url}/trigger_jobs",
        json=[
            {
                "id": 50,
                "name": "child",
                "stage": "downstream",
                "status": "failed",
                "web_url": f"{GITLAB_URL}/{PROJECT_PATH}/-/jobs/50",
                "downstream_pipeline": {
                    "id": 777,
                    "status": "failed",
                    "web_url": "https://gitlab.example.com/diaspora/diaspora-client/-/pipelines/777",
                },
            },
            {
                "id": 51,
                "name": "not-triggered-yet",
                "stage": "downstream",
                "status": "pending",
                "web_url": f"{GITLAB_URL}/{PROJECT_PATH}/-/jobs/51",
                "downstream_pipeline": None,
            },
        ],
    )

    result = gitlab_get_pipeline_diagnostics(project_path=PROJECT_PATH, pipeline_id=PIPELINE_ID, max_jobs=100)
    data = dict(result.structuredContent)

    attempts = {job["id"]: job for job in data["jobs"]}
    assert attempts[31]["attempts_observed"] == 2 and attempts[31]["is_latest_attempt"] is True
    assert attempts[30]["is_latest_attempt"] is False
    assert attempts[29]["outcome"] == "allowed_failure"
    assert attempts[28]["runner_wait"] == "queued_for_runner"
    assert attempts[27]["runner_wait"] == "waiting_for_resource"
    child = data["downstream_pipelines"][0]
    assert child["status"] == "failed"
    assert child["project_path"] == "diaspora/diaspora-client"
    assert child["web_url"].endswith("/pipelines/777")
    missing = data["downstream_pipelines"][1]
    assert missing["status"] == "unknown"
    assert "unavailable or not triggered" in missing["reason"]
    assert data["pipeline"]["status"] == "failed"


@responses.activate
def test_pipeline_diagnostics_marks_inaccessible_trigger_evidence_unknown() -> None:
    from gitlab_ci_mcp.tools.pipeline_diagnostics import gitlab_get_pipeline_diagnostics

    _mock_project()
    pipeline_url = f"{GITLAB_URL}/api/v4/projects/{PROJECT_ID}/pipelines/{PIPELINE_ID}"
    responses.add(responses.GET, pipeline_url, json=_pipeline_payload())
    responses.add(responses.GET, f"{pipeline_url}/jobs", json=[_job(28, "unit", "failed")])
    responses.add(responses.GET, f"{pipeline_url}/jobs", json=[_job(28, "unit", "failed")])
    responses.add(
        responses.GET,
        f"{pipeline_url}/trigger_jobs",
        json={"message": "403 Forbidden"},
        status=403,
    )

    result = gitlab_get_pipeline_diagnostics(project_path=PROJECT_PATH, pipeline_id=PIPELINE_ID, max_jobs=20)
    data = dict(result.structuredContent)

    assert data["jobs"][0]["outcome"] == "failed"
    assert data["downstream_evidence"] == "unknown"
    assert data["downstream_error_code"] == 403
    assert data["downstream_pipelines"] == []


@responses.activate
def test_pipeline_diagnostics_limits_job_and_trigger_pages() -> None:
    from gitlab_ci_mcp.tools.pipeline_diagnostics import gitlab_get_pipeline_diagnostics

    _mock_project()
    pipeline_url = f"{GITLAB_URL}/api/v4/projects/{PROJECT_ID}/pipelines/{PIPELINE_ID}"
    responses.add(responses.GET, pipeline_url, json=_pipeline_payload())
    responses.add(responses.GET, f"{pipeline_url}/jobs", json=[_job(28, "unit", "success")])
    responses.add(responses.GET, f"{pipeline_url}/jobs", json=[_job(28, "unit", "success")])
    responses.add(responses.GET, f"{pipeline_url}/trigger_jobs", json=[])

    gitlab_get_pipeline_diagnostics(project_path=PROJECT_PATH, pipeline_id=PIPELINE_ID, max_jobs=20)

    assert "per_page=20" in responses.calls[-2].request.url
    assert "per_page=20" in responses.calls[-1].request.url


@responses.activate
def test_parallel_jobs_with_same_name_are_not_misreported_as_retries() -> None:
    from gitlab_ci_mcp.tools.pipeline_diagnostics import gitlab_get_pipeline_diagnostics

    _mock_project()
    pipeline_url = f"{GITLAB_URL}/api/v4/projects/{PROJECT_ID}/pipelines/{PIPELINE_ID}"
    responses.add(responses.GET, pipeline_url, json=_pipeline_payload())
    responses.add(
        responses.GET,
        f"{pipeline_url}/jobs",
        json=[_job(22, "matrix", "success"), _job(21, "matrix", "success"), _job(20, "matrix", "failed")],
    )
    responses.add(
        responses.GET,
        f"{pipeline_url}/jobs",
        json=[_job(22, "matrix", "success"), _job(21, "matrix", "success")],
    )
    responses.add(responses.GET, f"{pipeline_url}/trigger_jobs", json=[])

    data = dict(gitlab_get_pipeline_diagnostics(project_path=PROJECT_PATH, pipeline_id=PIPELINE_ID).structuredContent)
    jobs = {item["id"]: item for item in data["jobs"]}

    assert jobs[22]["is_latest_attempt"] is True
    assert jobs[21]["is_latest_attempt"] is True
    assert jobs[20]["is_latest_attempt"] is False
    assert all(item["attempts_observed"] is None for item in jobs.values())
    assert all(item["attempts_evidence"] == "unknown" for item in jobs.values())
    assert "does not distinguish retry lineage" in jobs[20]["attempts_reason"]


@responses.activate
def test_pipeline_diagnostics_uses_pagination_headers_for_truncation() -> None:
    from gitlab_ci_mcp.tools.pipeline_diagnostics import gitlab_get_pipeline_diagnostics

    _mock_project()
    pipeline_url = f"{GITLAB_URL}/api/v4/projects/{PROJECT_ID}/pipelines/{PIPELINE_ID}"
    responses.add(responses.GET, pipeline_url, json=_pipeline_payload())
    responses.add(
        responses.GET,
        f"{pipeline_url}/jobs",
        json=[_job(31, "unit", "success")],
        headers={"X-Page": "1", "X-Next-Page": "2", "X-Per-Page": "1"},
    )
    responses.add(
        responses.GET,
        f"{pipeline_url}/jobs",
        json=[_job(31, "unit", "success")],
        headers={"X-Page": "1", "X-Per-Page": "1"},
    )
    responses.add(
        responses.GET,
        f"{pipeline_url}/trigger_jobs",
        json=[{"id": 50, "name": "child", "status": "pending"}],
        headers={"X-Page": "1", "X-Next-Page": "2", "X-Per-Page": "1"},
    )

    data = dict(
        gitlab_get_pipeline_diagnostics(project_path=PROJECT_PATH, pipeline_id=PIPELINE_ID, max_jobs=1)
        .structuredContent
    )

    assert data["jobs_truncated"] is True
    assert data["downstream_truncated"] is True
