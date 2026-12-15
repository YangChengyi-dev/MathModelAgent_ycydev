import os
import tempfile
import unittest
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.config.setting import settings
from app.routers import files_router, health_router
from app.utils import observability
from app.utils.observability import (
    EVENT_END,
    EVENT_FAIL,
    EVENT_RETRY,
    EVENT_START,
    EVENT_USAGE,
    MAX_ERROR_LEN,
    STAGE_CODE_EXEC,
    STAGE_CODER,
    STAGE_COORDINATOR,
    append_trace,
    format_fields,
    load_trace_events,
    load_usage,
    log_event,
    record_llm_usage,
    record_stage_result,
    save_usage,
    stage_scope,
    summarize_trace,
    usage_tracker,
)

app = FastAPI()
app.include_router(files_router.router)
app.include_router(health_router.router)
client = TestClient(app)


class _Usage:
    """模拟 litellm 的 Usage 对象"""

    def __init__(self, prompt_tokens, completion_tokens, total_tokens=None):
        self.prompt_tokens = prompt_tokens
        self.completion_tokens = completion_tokens
        self.total_tokens = (
            total_tokens
            if total_tokens is not None
            else prompt_tokens + completion_tokens
        )


class _Response:
    def __init__(self, usage):
        self.usage = usage


class TestStructuredLog(unittest.TestCase):
    def test_fields_follow_fixed_order_and_skip_empty(self):
        text = format_fields(
            error=None,
            status="success",
            stage="coder",
            agent="CoderAgent",
            task_id="t1",
            duration_ms=12,
            tokens=0,
        )
        self.assertEqual(
            text,
            "task_id=t1 agent=CoderAgent stage=coder status=success "
            "duration_ms=12 tokens=0",
        )

    def test_error_with_space_is_quoted(self):
        text = format_fields(task_id="t1", error="connection timeout")
        self.assertEqual(text, 'task_id=t1 error="connection timeout"')

    def test_log_event_returns_readable_line(self):
        line = log_event(
            "[coder] 完成",
            "INFO",
            task_id="t1",
            agent="CoderAgent",
            stage="coder",
            status="success",
            duration_ms=15,
        )
        self.assertTrue(line.startswith("[coder] 完成 | "))
        for field in ("task_id=t1", "agent=CoderAgent", "stage=coder", "duration_ms=15"):
            self.assertIn(field, line)


class TestTraceWrite(unittest.TestCase):
    def test_append_trace_writes_jsonl(self):
        with tempfile.TemporaryDirectory() as work_dir:
            self.assertTrue(
                append_trace(
                    EVENT_START,
                    "t1",
                    work_dir,
                    agent="CoderAgent",
                    stage="coder",
                    status="running",
                )
            )
            events = load_trace_events(work_dir)
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]["event"], "start")
            self.assertEqual(events[0]["task_id"], "t1")
            self.assertEqual(events[0]["stage"], "coder")
            self.assertIn("ts", events[0])

    def test_append_trace_swallows_write_error(self):
        with tempfile.NamedTemporaryFile() as tmp_file:
            # work_dir 指向普通文件，拼接出的轨迹路径无法写入
            self.assertFalse(append_trace(EVENT_START, "t1", tmp_file.name, stage="coder"))

    def test_corrupted_line_is_skipped(self):
        with tempfile.TemporaryDirectory() as work_dir:
            path = os.path.join(work_dir, observability.TRACE_FILE)
            with open(path, "w", encoding="utf-8") as f:
                f.write('{"event":"start","stage":"coder","ts":"2026-12-15T10:00:00"}\n')
                f.write("not json\n")
            events = load_trace_events(work_dir)
            self.assertEqual(len(events), 1)

    def test_record_stage_result_marks_failure(self):
        with tempfile.TemporaryDirectory() as work_dir:
            status = record_stage_result(
                "t1",
                STAGE_CODE_EXEC,
                agent="CoderAgent",
                subtask="ques1",
                duration_ms=12,
                error="ValueError: 数据列缺失",
                work_dir=work_dir,
            )
            event = load_trace_events(work_dir)[-1]
        self.assertEqual(status, "failed")
        self.assertEqual(event["event"], EVENT_FAIL)
        self.assertEqual(event["error"], "ValueError: 数据列缺失")
        self.assertEqual(event["duration_ms"], 12)


class TestStageScope(unittest.IsolatedAsyncioTestCase):
    async def test_success_records_start_and_end(self):
        with tempfile.TemporaryDirectory() as work_dir:
            async with stage_scope(
                "t1",
                STAGE_CODER,
                agent="CoderAgent",
                subtask="ques1",
                work_dir=work_dir,
            ):
                self.assertEqual(observability.current_stage(), STAGE_CODER)
            events = load_trace_events(work_dir)

        self.assertIsNone(observability.current_stage())
        self.assertEqual([e["event"] for e in events], [EVENT_START, EVENT_END])
        self.assertEqual(events[0]["status"], "running")
        self.assertEqual(events[1]["status"], "success")
        self.assertIsInstance(events[1]["duration_ms"], int)
        self.assertEqual(events[1]["subtask"], "ques1")

    async def test_failure_records_fail_and_reraises(self):
        with tempfile.TemporaryDirectory() as work_dir:
            with self.assertRaises(RuntimeError):
                async with stage_scope(
                    "t1", STAGE_COORDINATOR, agent="CoordinatorAgent", work_dir=work_dir
                ):
                    raise RuntimeError("拒绝回答用户非数学建模请求")
            events = load_trace_events(work_dir)

        self.assertEqual(events[-1]["event"], EVENT_FAIL)
        self.assertEqual(events[-1]["status"], "failed")
        self.assertIn("非数学建模", events[-1]["error"])

    async def test_error_summary_is_truncated(self):
        with tempfile.TemporaryDirectory() as work_dir:
            with self.assertRaises(ValueError):
                async with stage_scope("t1", STAGE_CODER, work_dir=work_dir):
                    raise ValueError("x" * (MAX_ERROR_LEN + 200))
            error = load_trace_events(work_dir)[-1]["error"]
        self.assertEqual(len(error), MAX_ERROR_LEN)


class TestUsageTracker(unittest.TestCase):
    task_id = "usage-task"

    def setUp(self):
        usage_tracker.reset(self.task_id)
        self.addCleanup(usage_tracker.reset, self.task_id)

    def test_aggregates_tokens_by_agent_and_stage(self):
        usage_tracker.record(
            self.task_id,
            agent="CoderAgent",
            stage="coder",
            usage={"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
        )
        usage_tracker.record(
            self.task_id,
            agent="CoderAgent",
            stage="writer",
            usage=_Usage(20, 10),
        )
        snapshot = usage_tracker.snapshot(self.task_id)

        self.assertEqual(snapshot["total"]["calls"], 2)
        self.assertEqual(snapshot["total"]["prompt_tokens"], 120)
        self.assertEqual(snapshot["total"]["completion_tokens"], 60)
        self.assertEqual(snapshot["total"]["total_tokens"], 180)
        # 未配置单价时只统计 token
        self.assertIsNone(snapshot["total"]["cost"])
        self.assertIsNone(snapshot["price"])

        agents = {item["agent"]: item for item in snapshot["by_agent"]}
        self.assertEqual(agents["CoderAgent"]["total_tokens"], 180)
        stages = {item["stage"]: item for item in snapshot["by_stage"]}
        self.assertEqual(stages["coder"]["total_tokens"], 150)
        self.assertEqual(stages["writer"]["total_tokens"], 30)

    def test_cost_estimated_when_price_configured(self):
        with (
            mock.patch.object(settings, "PRICE_PROMPT_PER_1K", 0.01),
            mock.patch.object(settings, "PRICE_COMPLETION_PER_1K", 0.02),
        ):
            self.assertEqual(observability.estimate_cost(100, 50), 0.002)
            entry = usage_tracker.record(
                self.task_id,
                agent="WriterAgent",
                stage="writer",
                usage=_Usage(100, 50),
            )
            snapshot = usage_tracker.snapshot(self.task_id)

        self.assertEqual(entry["cost"], 0.002)
        self.assertEqual(snapshot["total"]["cost"], 0.002)
        self.assertEqual(
            snapshot["price"], {"prompt_per_1k": 0.01, "completion_per_1k": 0.02}
        )

    def test_record_without_usage_is_ignored(self):
        self.assertIsNone(usage_tracker.record(self.task_id, agent="CoderAgent"))
        self.assertFalse(usage_tracker.has(self.task_id))

    def test_save_and_load_usage(self):
        usage_tracker.record(
            self.task_id,
            agent="ModelerAgent",
            stage="modeler",
            usage=_Usage(10, 5),
        )
        with tempfile.TemporaryDirectory() as work_dir:
            snapshot = save_usage(self.task_id, work_dir)
            loaded = load_usage(work_dir)

        self.assertEqual(loaded, snapshot)
        self.assertEqual(loaded["total"]["total_tokens"], 15)

    def test_record_llm_usage_writes_trace_event(self):
        with tempfile.TemporaryDirectory() as work_dir:
            entry = record_llm_usage(
                self.task_id,
                agent="WriterAgent",
                model="openai/gpt-4o-mini",
                response=_Response(_Usage(30, 20)),
                stage="writer",
                subtask="ques1",
                work_dir=work_dir,
            )
            event = load_trace_events(work_dir)[-1]

        self.assertEqual(entry["total_tokens"], 50)
        self.assertEqual(event["event"], EVENT_USAGE)
        self.assertEqual(event["agent"], "WriterAgent")
        self.assertEqual(event["stage"], "writer")
        self.assertEqual(event["total_tokens"], 50)


class TestSummarizeTrace(unittest.TestCase):
    def test_missing_trace_returns_none(self):
        with tempfile.TemporaryDirectory() as work_dir:
            self.assertIsNone(summarize_trace(work_dir, "t1"))

    def test_summarizes_stages_retries_and_errors(self):
        with tempfile.TemporaryDirectory() as work_dir:
            append_trace(
                EVENT_START,
                "t1",
                work_dir,
                agent="CoordinatorAgent",
                stage="coordinator",
                status="running",
            )
            append_trace(
                EVENT_END,
                "t1",
                work_dir,
                agent="CoordinatorAgent",
                stage="coordinator",
                status="success",
                duration_ms=100,
            )
            append_trace(
                EVENT_START,
                "t1",
                work_dir,
                agent="CoderAgent",
                stage="coder",
                subtask="ques1",
                status="running",
            )
            append_trace(
                EVENT_RETRY,
                "t1",
                work_dir,
                agent="CoderAgent",
                stage="coder",
                subtask="ques1",
                attempt=1,
                max_attempts=5,
                error="NameError: x",
            )
            append_trace(
                EVENT_FAIL,
                "t1",
                work_dir,
                agent="CoderAgent",
                stage="coder",
                subtask="ques1",
                status="failed",
                duration_ms=50,
                error="NameError: x",
            )
            summary = summarize_trace(work_dir, "t1")

        self.assertEqual(summary["status"], "failed")
        self.assertEqual(summary["event_count"], 5)
        self.assertEqual(summary["retries"], 1)
        stages = {(item["stage"], item["subtask"]): item for item in summary["stages"]}
        self.assertEqual(stages[("coordinator", None)]["status"], "success")
        self.assertEqual(stages[("coordinator", None)]["duration_ms"], 100)
        self.assertEqual(stages[("coder", "ques1")]["status"], "failed")
        self.assertEqual(stages[("coder", "ques1")]["errors"], ["NameError: x"])
        self.assertEqual(summary["errors"][0]["stage"], "coder")
        self.assertIsNone(summary["usage"])

    def test_running_stage_keeps_running_status(self):
        with tempfile.TemporaryDirectory() as work_dir:
            append_trace(EVENT_START, "t1", work_dir, stage=STAGE_CODER, status="running")
            summary = summarize_trace(work_dir, "t1")
        self.assertEqual(summary["status"], "running")

    def test_includes_usage_from_saved_file(self):
        task_id = "summary-usage"
        usage_tracker.reset(task_id)
        self.addCleanup(usage_tracker.reset, task_id)
        usage_tracker.record(
            task_id, agent="CoderAgent", stage="coder", usage=_Usage(10, 5)
        )
        with tempfile.TemporaryDirectory() as work_dir:
            append_trace(EVENT_START, task_id, work_dir, stage="coder")
            append_trace(
                EVENT_END,
                task_id,
                work_dir,
                stage="coder",
                status="success",
                duration_ms=10,
            )
            save_usage(task_id, work_dir)
            summary = summarize_trace(work_dir, task_id)

        self.assertEqual(summary["usage"]["total"]["total_tokens"], 15)


class TestTracesRoute(unittest.TestCase):
    def test_pending_when_no_trace_file(self):
        with tempfile.TemporaryDirectory() as work_dir:
            with mock.patch.object(
                files_router, "get_work_dir", return_value=work_dir
            ):
                response = client.get("/traces", params={"task_id": "t1"})

        body = response.json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["status"], "pending")
        self.assertEqual(body["trace_url"], "/static/t1/trace.jsonl")
        self.assertTrue(body["warnings"])

    def test_returns_summary_with_trace_file(self):
        with tempfile.TemporaryDirectory() as work_dir:
            append_trace(
                EVENT_START,
                "t1",
                work_dir,
                agent="CoderAgent",
                stage="coder",
                status="running",
            )
            append_trace(
                EVENT_END,
                "t1",
                work_dir,
                agent="CoderAgent",
                stage="coder",
                status="success",
                duration_ms=20,
            )
            with mock.patch.object(
                files_router, "get_work_dir", return_value=work_dir
            ):
                response = client.get("/traces", params={"task_id": "t1"})

        body = response.json()
        self.assertEqual(body["status"], "success")
        self.assertEqual(body["stages"][0]["stage"], "coder")
        self.assertEqual(body["trace_url"], "/static/t1/trace.jsonl")


class TestHealthzRoute(unittest.TestCase):
    def test_redis_unavailable_reports_degraded(self):
        with mock.patch.object(
            health_router.redis_manager,
            "ping",
            new=mock.AsyncMock(return_value=False),
        ):
            response = client.get("/healthz")

        body = response.json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["status"], "degraded")
        self.assertFalse(body["redis"]["ok"])
        self.assertEqual(len(body["models"]), 5)
        self.assertEqual(
            set(body["models"][0]),
            {
                "role",
                "model",
                "api_key_configured",
                "base_url_configured",
                "configured",
            },
        )

    def test_missing_model_config_marks_degraded(self):
        with (
            mock.patch.object(
                health_router.redis_manager,
                "ping",
                new=mock.AsyncMock(return_value=True),
            ),
            mock.patch.object(settings, "COORDINATOR_MODEL", ""),
            mock.patch.object(settings, "COORDINATOR_API_KEY", ""),
        ):
            response = client.get("/healthz")

        body = response.json()
        self.assertEqual(body["status"], "degraded")
        coordinator = next(m for m in body["models"] if m["role"] == "coordinator")
        self.assertFalse(coordinator["configured"])
        self.assertFalse(coordinator["api_key_configured"])
        self.assertIsNone(coordinator["model"])

    def test_api_keys_never_returned(self):
        with (
            mock.patch.object(
                health_router.redis_manager,
                "ping",
                new=mock.AsyncMock(return_value=True),
            ),
            mock.patch.object(settings, "CODER_API_KEY", "sk-secret-value"),
        ):
            response = client.get("/healthz")

        self.assertNotIn("sk-secret-value", response.text)
        coder = next(m for m in response.json()["models"] if m["role"] == "coder")
        self.assertTrue(coder["api_key_configured"])

    def test_redact_url_hides_credentials(self):
        self.assertEqual(
            health_router.redact_url("redis://user:pass@localhost:6379/0"),
            "redis://localhost:6379/0",
        )
        self.assertEqual(
            health_router.redact_url("redis://redis:6379/0"), "redis://redis:6379/0"
        )


def json_dumps_keys(data: dict) -> str:
    return ",".join(data.keys())


if __name__ == "__main__":
    unittest.main()
