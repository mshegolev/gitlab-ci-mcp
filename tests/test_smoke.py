"""Smoke tests — verify package imports, tools register correctly, annotations set."""

from __future__ import annotations

import pytest


def test_import() -> None:
    """Package and all submodules import cleanly."""
    import gitlab_ci_mcp
    import gitlab_ci_mcp._mcp  # noqa: F401
    import gitlab_ci_mcp.ci_manager  # noqa: F401
    import gitlab_ci_mcp.errors  # noqa: F401
    import gitlab_ci_mcp.formatters  # noqa: F401
    import gitlab_ci_mcp.models  # noqa: F401
    import gitlab_ci_mcp.output  # noqa: F401
    import gitlab_ci_mcp.pipeline_health  # noqa: F401
    import gitlab_ci_mcp.resources  # noqa: F401
    import gitlab_ci_mcp.server  # noqa: F401
    import gitlab_ci_mcp.tools  # noqa: F401

    assert gitlab_ci_mcp.__version__ == "0.5.11"


def _get_tools() -> list:
    """Return registered tool objects from either old or new FastMCP API."""
    from gitlab_ci_mcp.server import mcp

    if hasattr(mcp, "_tool_manager") and hasattr(mcp._tool_manager, "_tools"):
        return list(mcp._tool_manager._tools.values())
    if hasattr(mcp, "list_tools"):
        return list(mcp.list_tools())
    pytest.skip("Could not discover registered tools in this FastMCP version")
    return []


EXPECTED_TOOLS = {
    "gitlab_list_pipelines",
    "gitlab_get_pipeline",
    "gitlab_get_pipeline_jobs",
    "gitlab_lint_ci_config",
    "gitlab_get_pipeline_diagnostics",
    "gitlab_get_pipeline_test_report_summary",
    "gitlab_get_pipeline_failed_tests",
    "gitlab_list_deployments",
    "gitlab_play_manual_job",
    "gitlab_get_job_log",
    "gitlab_list_job_artifacts",
    "gitlab_get_job_artifact",
    "gitlab_trigger_pipeline",
    "gitlab_retry_pipeline",
    "gitlab_cancel_pipeline",
    "gitlab_pipeline_health",
    "gitlab_list_schedules",
    "gitlab_create_schedule",
    "gitlab_update_schedule",
    "gitlab_delete_schedule",
    "gitlab_list_branches",
    "gitlab_list_tags",
    "gitlab_list_merge_requests",
    "gitlab_get_merge_request",
    "gitlab_get_merge_request_changes",
    "gitlab_create_merge_request",
    "gitlab_mark_mr_ready",
    "gitlab_merge_mr",
    "gitlab_get_file",
    "gitlab_list_repository_tree",
    "gitlab_compare_branches",
    "gitlab_project_info",
}


def _name_of(tool) -> str | None:
    return getattr(tool, "name", None)


def _annotations_of(tool) -> dict:
    """Extract annotations dict in a FastMCP-version-agnostic way."""
    ann = getattr(tool, "annotations", None)
    if ann:
        if hasattr(ann, "model_dump"):
            return ann.model_dump(exclude_none=True)
        if isinstance(ann, dict):
            return ann
    return {}


def test_all_tools_registered() -> None:
    tools = _get_tools()
    names = {_name_of(t) for t in tools}
    missing = EXPECTED_TOOLS - names
    assert not missing, f"Tools not registered: {missing}"


def test_every_tool_has_output_schema() -> None:
    """Each tool must advertise outputSchema for MCP clients."""
    tools = _get_tools()
    missing = [t.name for t in tools if getattr(t, "output_schema", None) is None]
    assert not missing, f"Tools without outputSchema: {missing}"


def test_destructive_tools_have_annotation() -> None:
    tools = _get_tools()
    destructive_expected = {
        "gitlab_cancel_pipeline",
        "gitlab_play_manual_job",
        "gitlab_update_schedule",
        "gitlab_delete_schedule",
        "gitlab_merge_mr",
    }
    for t in tools:
        if _name_of(t) in destructive_expected:
            ann = _annotations_of(t)
            if not ann:
                pytest.skip(f"annotations not exposed by current FastMCP for {_name_of(t)}")
            assert ann.get("destructiveHint") is True, (
                f"{_name_of(t)} should have destructiveHint=True, got {ann}"
            )


def test_play_manual_job_requires_scope_and_marks_state_change() -> None:
    tools = _get_tools()
    tool = next(t for t in tools if _name_of(t) == "gitlab_play_manual_job")

    assert {"project_path", "job_id"} <= set(tool.parameters.get("required", []))
    annotations = _annotations_of(tool)
    assert annotations.get("readOnlyHint") is False
    assert annotations.get("destructiveHint") is True
    assert annotations.get("idempotentHint") is False


def test_read_only_tools_are_marked() -> None:
    tools = _get_tools()
    read_only = {
        "gitlab_list_pipelines",
        "gitlab_get_pipeline",
        "gitlab_get_pipeline_jobs",
        "gitlab_lint_ci_config",
        "gitlab_get_pipeline_diagnostics",
        "gitlab_get_pipeline_test_report_summary",
        "gitlab_get_pipeline_failed_tests",
        "gitlab_list_deployments",
        "gitlab_list_job_artifacts",
        "gitlab_get_job_artifact",
        "gitlab_pipeline_health",
        "gitlab_list_schedules",
        "gitlab_list_branches",
        "gitlab_list_tags",
        "gitlab_list_merge_requests",
        "gitlab_get_file",
        "gitlab_project_info",
    }
    for t in tools:
        if _name_of(t) in read_only:
            ann = _annotations_of(t)
            if not ann:
                pytest.skip(f"annotations not exposed by current FastMCP for {_name_of(t)}")
            assert ann.get("readOnlyHint") is True
            assert ann.get("destructiveHint") is False


def test_error_handler_produces_actionable_messages() -> None:
    import gitlab.exceptions as gle

    from gitlab_ci_mcp.errors import handle

    msg = handle(gle.GitlabAuthenticationError("401"), "listing pipelines")
    assert "GITLAB_TOKEN" in msg and "listing pipelines" in msg

    not_found = gle.GitlabGetError("not found")
    not_found.response_code = 404
    msg = handle(not_found, "getting pipeline 42")
    assert "404" in msg and "getting pipeline 42" in msg

    msg = handle(ValueError("GITLAB_URL env not set"), "init")
    assert "GITLAB_URL" in msg


def test_error_handler_429_rate_limit() -> None:
    """HTTP 429 must surface as an actionable rate-limit message across all
    Get/Create/Update/Delete subtypes."""
    import gitlab.exceptions as gle

    from gitlab_ci_mcp.errors import handle

    for exc_cls in (gle.GitlabGetError, gle.GitlabCreateError, gle.GitlabUpdateError, gle.GitlabDeleteError):
        exc = exc_cls("too many")
        exc.response_code = 429
        msg = handle(exc, "listing pipelines")
        assert "429" in msg
        assert "rate" in msg.lower()
        assert "listing pipelines" in msg


def test_error_handler_5xx_server_error() -> None:
    import gitlab.exceptions as gle

    from gitlab_ci_mcp.errors import handle

    exc = gle.GitlabGetError("bad gateway")
    exc.response_code = 502
    msg = handle(exc, "listing pipelines")
    assert "502" in msg
    assert "retry" in msg.lower()


def test_secret_masking_helper() -> None:
    """``mask_variables`` keeps keys visible but scrubs secret-looking values."""
    from gitlab_ci_mcp._mcp import is_secret_key, mask_variables

    assert is_secret_key("AWS_SECRET_ACCESS_KEY")
    assert is_secret_key("CI_JOB_TOKEN")
    assert is_secret_key("DB_PASSWORD")
    assert is_secret_key("GITHUB_API_KEY")
    assert is_secret_key("MY_CREDENTIAL")
    assert is_secret_key("SSH_PRIVATE_KEY")

    assert not is_secret_key("DEBUG")
    assert not is_secret_key("BUILD_ENV")
    assert not is_secret_key("MONKEY_REPO")

    masked = mask_variables({"DEBUG": "1", "AWS_SECRET_ACCESS_KEY": "hunter2", "FOO": "bar"})
    assert masked["DEBUG"] == "1"
    assert masked["FOO"] == "bar"
    assert masked["AWS_SECRET_ACCESS_KEY"] == "***"
    assert set(masked.keys()) == {"DEBUG", "AWS_SECRET_ACCESS_KEY", "FOO"}


def test_job_log_grep_parameters_registered() -> None:
    """``gitlab_get_job_log`` exposes ``grep_pattern`` and ``grep_context`` parameters."""
    import inspect

    from gitlab_ci_mcp.tools.pipelines import gitlab_get_job_log

    params = inspect.signature(gitlab_get_job_log).parameters
    assert "grep_pattern" in params
    assert "grep_context" in params
    assert "byte_offset" in params
    assert "byte_limit" in params
    assert params["grep_pattern"].default is None
    assert params["grep_context"].default == 3


def test_lifespan_registered() -> None:
    """The server must ship with a lifespan context manager for clean shutdown."""
    from gitlab_ci_mcp._mcp import app_lifespan
    from gitlab_ci_mcp.server import mcp

    assert callable(app_lifespan)
    assert mcp.name == "gitlab_ci_mcp"


def test_async_tools_use_context() -> None:
    """Tools that benefit from progress/logging are ``async def`` and accept Context."""
    import inspect

    from gitlab_ci_mcp.tools.pipelines import gitlab_get_job_log, gitlab_pipeline_health

    assert inspect.iscoroutinefunction(gitlab_pipeline_health)
    assert inspect.iscoroutinefunction(gitlab_get_job_log)

    sig_health = inspect.signature(gitlab_pipeline_health)
    assert "ctx" in sig_health.parameters
    assert sig_health.parameters["ctx"].default is None

    sig_log = inspect.signature(gitlab_get_job_log)
    assert "ctx" in sig_log.parameters
    assert sig_log.parameters["ctx"].default is None


def test_resources_registered() -> None:
    """MCP resources for the default project must be registered."""
    from gitlab_ci_mcp.server import mcp

    if not hasattr(mcp, "_resource_manager"):
        pytest.skip("current FastMCP version does not expose resource manager")
    uris = {str(r.uri) for r in mcp._resource_manager._resources.values()}
    assert "gitlab://project/info" in uris
    assert "gitlab://project/ci-config" in uris


def test_markdown_formatter_shape() -> None:
    from gitlab_ci_mcp.formatters import pipelines_list

    sample = {
        "project": "demo/repo",
        "count": 1,
        "pipelines": [
            {
                "id": 123,
                "status": "success",
                "ref": "master",
                "source": "push",
                "duration": 42,
                "created_at": "2026-04-17 10:00:00",
                "web_url": "https://example.com/p/123",
            }
        ],
    }
    md = pipelines_list(sample)
    assert "| ID |" in md
    assert "`master`" in md
    assert "demo/repo" in md
