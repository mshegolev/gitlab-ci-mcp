"""Read bounded test report summaries and failed test details."""

from __future__ import annotations

from typing import Annotated, Any

from mcp.server.fastmcp import Context
from pydantic import Field

from gitlab_ci_mcp import output
from gitlab_ci_mcp._mcp import get_ci, mcp
from gitlab_ci_mcp.models import PipelineFailedTestsOutput, PipelineTestReportSummaryOutput

_MAX_SUITES = 100
_MAX_FAILURES = 50
_MAX_CASES_SCANNED = 10_000
_MAX_DETAIL_CHARS = 2_048


def _count(data: dict[str, Any], name: str) -> int | None:
    value = data.get(name)
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _unavailable(project_path: str, pipeline_id: int, page: int, per_page: int) -> dict[str, Any]:
    return {
        "project": project_path,
        "pipeline_id": pipeline_id,
        "status": "unavailable",
        "reason": "GitLab returned no accessible test report for this pipeline.",
        "total_time": None,
        "total_count": None,
        "success_count": None,
        "failed_count": None,
        "skipped_count": None,
        "error_count": None,
        "suite_error": None,
        "test_suites": [],
        "page": page,
        "per_page": per_page,
        "truncated": False,
    }


@mcp.tool(
    name="gitlab_get_pipeline_test_report_summary",
    annotations={"title": "Get GitLab Pipeline Test Summary", "readOnlyHint": True,
                 "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
    structured_output=True,
)
def gitlab_get_pipeline_test_report_summary(
    project_path: Annotated[str, Field(description="GitLab project path.", min_length=1)],
    pipeline_id: Annotated[int, Field(description="Numeric pipeline ID.", gt=0)],
    page: Annotated[int, Field(default=1, ge=1, description="Suite page, starting at 1.")] = 1,
    per_page: Annotated[int, Field(default=20, ge=1, le=100, description="Suites per page (1–100).")]=20,
    ctx: Context | None = None,
) -> PipelineTestReportSummaryOutput:
    """Return aggregate counts and bounded suite summaries from the GitLab test report API."""
    try:
        ci = get_ci(project_path, ctx=ctx)
        report = ci.get_pipeline_test_report(pipeline_id, summary=True, page=page, per_page=per_page)
        if report is None:
            data = _unavailable(project_path, pipeline_id, page, per_page)
        else:
            raw_suites = report.get("test_suites", [])
            if not isinstance(raw_suites, list):
                raise ValueError("GitLab test report summary has an invalid test_suites field")
            suites = []
            for suite in raw_suites[:_MAX_SUITES]:
                if not isinstance(suite, dict):
                    continue
                suites.append({
                    "name": suite.get("name", "")[:512] if isinstance(suite.get("name"), str) else "",
                    "total_count": _count(suite, "total_count"),
                    "success_count": _count(suite, "success_count"),
                    "failed_count": _count(suite, "failed_count"),
                    "skipped_count": _count(suite, "skipped_count"),
                    "error_count": _count(suite, "error_count"),
                })
            total = report.get("total") if isinstance(report.get("total"), dict) else {}
            total_time = total.get("time")
            suite_error = total.get("suite_error")
            data = {
                "project": project_path, "pipeline_id": pipeline_id, "status": "available", "reason": None,
                "total_time": (
                    total_time
                    if isinstance(total_time, (int, float)) and not isinstance(total_time, bool)
                    else None
                ),
                "total_count": _count(total, "count"), "success_count": _count(total, "success"),
                "failed_count": _count(total, "failed"), "skipped_count": _count(total, "skipped"),
                "error_count": _count(total, "error"),
                "suite_error": suite_error[:_MAX_DETAIL_CHARS] if isinstance(suite_error, str) else None,
                "test_suites": suites,
                "page": page, "per_page": per_page,
                "truncated": len(raw_suites) > _MAX_SUITES,
            }
        md = f"Pipeline {pipeline_id} test report: {data['status']}"
        if data["status"] == "available":
            md += f" · total={data['total_count']} failed={data['failed_count']} errors={data['error_count']}"
        else:
            md += f" · {data['reason']}"
        return output.ok(data, md)  # type: ignore[return-value]
    except Exception as exc:
        output.fail(exc, f"reading test report summary for pipeline {pipeline_id}")


@mcp.tool(
    name="gitlab_get_pipeline_failed_tests",
    annotations={"title": "Get GitLab Pipeline Failed Tests", "readOnlyHint": True,
                 "destructiveHint": False, "idempotentHint": True, "openWorldHint": True},
    structured_output=True,
)
def gitlab_get_pipeline_failed_tests(
    project_path: Annotated[str, Field(description="GitLab project path.", min_length=1)],
    pipeline_id: Annotated[int, Field(description="Numeric pipeline ID.", gt=0)],
    page: Annotated[int, Field(default=1, ge=1, description="Suite page, starting at 1.")] = 1,
    per_page: Annotated[int, Field(default=20, ge=1, le=100, description="Suites per page (1–100).")]=20,
    max_failures: Annotated[int, Field(default=20, ge=1, le=50, description="Maximum failed test cases (1–50).")]=20,
    ctx: Context | None = None,
) -> PipelineFailedTestsOutput:
    """Return bounded failed/error case details, including capped output and stack trace."""
    try:
        ci = get_ci(project_path, ctx=ctx)
        report = ci.get_pipeline_test_report(pipeline_id, summary=False, page=page, per_page=per_page)
        if report is None:
            data = {**_unavailable(project_path, pipeline_id, page, per_page), "failed_tests": []}
        else:
            raw_suites = report.get("test_suites", [])
            if not isinstance(raw_suites, list):
                raise ValueError("GitLab test report has an invalid test_suites field")
            failures: list[dict[str, Any]] = []
            observed = 0
            scan_truncated = False
            for suite in raw_suites:
                if not isinstance(suite, dict) or not isinstance(suite.get("test_cases", []), list):
                    continue
                for case in suite.get("test_cases", []):
                    observed += 1
                    if observed > _MAX_CASES_SCANNED:
                        scan_truncated = True
                        break
                    if not isinstance(case, dict) or case.get("status") not in {"failed", "error"}:
                        continue
                    entry: dict[str, Any] = {
                        "suite": suite.get("name", "")[:512] if isinstance(suite.get("name"), str) else "",
                        "classname": case.get("classname", "")[:512] if isinstance(case.get("classname"), str) else "",
                        "name": case.get("name", "")[:512] if isinstance(case.get("name"), str) else "",
                        "status": case["status"],
                    }
                    duration = case.get("execution_time")
                    entry["execution_time"] = (
                        duration
                        if isinstance(duration, (int, float)) and not isinstance(duration, bool)
                        else None
                    )
                    for field in ("system_output", "stack_trace"):
                        value = case.get(field)
                        text = value if isinstance(value, str) else ""
                        entry[field] = text[:_MAX_DETAIL_CHARS]
                        entry[f"{field}_truncated"] = len(text) > _MAX_DETAIL_CHARS
                    failures.append(entry)
                    if len(failures) >= max_failures:
                        break
                if scan_truncated or len(failures) >= max_failures:
                    break
            report_failed = _count(report, "failed_count")
            report_errors = _count(report, "error_count")
            known_total = (
                (report_failed or 0) + (report_errors or 0)
                if report_failed is not None or report_errors is not None
                else None
            )
            data = {
                "project": project_path, "pipeline_id": pipeline_id, "status": "available", "reason": None,
                "failed_count": known_total, "failed_tests": failures, "page": page, "per_page": per_page,
                "truncated": scan_truncated or (known_total is not None and len(failures) < known_total),
            }
        md = f"Pipeline {pipeline_id}: {len(data['failed_tests'])} failed/error test details ({data['status']})."
        if data["status"] == "unavailable":
            md += f" {data['reason']}"
        return output.ok(data, md)  # type: ignore[return-value]
    except Exception as exc:
        output.fail(exc, f"reading failed tests for pipeline {pipeline_id}")
