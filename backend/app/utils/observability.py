"""可观测性基础设施：结构化日志、任务轨迹与用量统计。

三路输出互相独立，任何一路写失败都不影响主流程：

- 结构化日志：`log_event` 在原有 loguru 单行格式后追加 `key=value` 字段
  （`task_id` / `agent` / `stage` / `status` / `duration_ms` / `error`），控制台仍可读；
- 任务轨迹：阶段开始/结束/失败/重试逐行追加到
  `work_dir/<task_id>/trace.jsonl`，一行一个 JSON 事件；
- 用量统计：从 litellm 响应取 `usage`，按 Agent 与阶段汇总 token；
  只有配置了单价（`PRICE_PROMPT_PER_1K` / `PRICE_COMPLETION_PER_1K`）才估算成本，
  未配置时只统计 token。
"""

import datetime
import json
import os
import time
from contextlib import asynccontextmanager
from contextvars import ContextVar

from app.config.setting import settings
from app.utils.common_utils import get_work_dir
from app.utils.log_util import logger

# 核心链路的阶段标识（拆题 / 建模 / 代码执行 / 写作 / 保存成稿 / 导出）
STAGE_COORDINATOR = "coordinator"
STAGE_MODELER = "modeler"
STAGE_CODER = "coder"
STAGE_CODE_EXEC = "code_exec"
STAGE_WRITER = "writer"
STAGE_SAVE = "save"
STAGE_EXPORT = "export"

EVENT_START = "start"
EVENT_END = "end"
EVENT_FAIL = "fail"
EVENT_RETRY = "retry"
EVENT_USAGE = "usage"

STATUS_RUNNING = "running"
STATUS_SUCCESS = "success"
STATUS_FAILED = "failed"

TRACE_FILE = "trace.jsonl"
USAGE_FILE = "usage.json"

# 日志/轨迹里的错误摘要长度，避免把整段堆栈塞进一行
MAX_ERROR_LEN = 300
# 轨迹摘要里保留的错误明细条数
MAX_ERROR_EVENTS = 20

# 当前阶段，供 LLM 调用等深层代码取用（由 stage_scope 设置）
_current_stage: ContextVar[str | None] = ContextVar("current_stage", default=None)

# 结构化日志字段的固定输出顺序
_LOG_FIELDS = (
    "task_id",
    "agent",
    "stage",
    "subtask",
    "status",
    "duration_ms",
    "tokens",
    "cost",
    "attempt",
    "max_attempts",
    "error",
)


def current_stage() -> str | None:
    """返回当前阶段标识；不在 stage_scope 内时为 None"""
    return _current_stage.get()


def now_iso() -> str:
    """本地时区带毫秒的 ISO8601 时间戳"""
    return datetime.datetime.now().astimezone().isoformat(timespec="milliseconds")


def elapsed_ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


def summarize_error(error) -> str:
    """把异常/错误信息压成单行短文本，便于日志与轨迹检索"""
    if error is None:
        return ""
    text = " ".join(str(error).split())
    return text[:MAX_ERROR_LEN]


def _agent_label(agent) -> str | None:
    """AgentType 枚举统一取 value，字符串原样返回"""
    if agent is None:
        return None
    return str(getattr(agent, "value", agent))


def _resolve_work_dir(task_id: str | None, work_dir: str | None) -> str | None:
    if work_dir:
        return work_dir
    if not task_id:
        return None
    try:
        return get_work_dir(task_id)
    except Exception:
        return None


def format_fields(**fields) -> str:
    """把字段拼成 `k=v` 串；空值跳过，含空白的值加引号，保证单行可读"""
    ordered = [key for key in _LOG_FIELDS if key in fields]
    ordered += [key for key in fields if key not in _LOG_FIELDS]

    parts = []
    for key in ordered:
        value = fields[key]
        if value is None or value == "":
            continue
        text = str(value)
        if any(ch.isspace() for ch in text) or '"' in text:
            text = json.dumps(text, ensure_ascii=False)
        parts.append(f"{key}={text}")
    return " ".join(parts)


def log_event(message: str, level: str = "INFO", **fields) -> str:
    """输出一行结构化日志，返回实际写入的文本（便于测试断言）"""
    suffix = format_fields(**fields)
    text = f"{message} | {suffix}" if suffix else message
    logger.log(level.upper(), text)
    return text


def append_trace(
    event: str,
    task_id: str | None = None,
    work_dir: str | None = None,
    **fields,
) -> bool:
    """追加一条轨迹事件；写失败只告警，返回 False"""
    record: dict = {"ts": now_iso(), "event": event}
    if task_id:
        record["task_id"] = task_id
    for key, value in fields.items():
        if value is not None and value != "":
            record[key] = value

    directory = _resolve_work_dir(task_id, work_dir)
    if not directory:
        logger.debug(f"跳过轨迹写入（无工作目录）: event={event}")
        return False

    try:
        with open(
            os.path.join(directory, TRACE_FILE), "a", encoding="utf-8"
        ) as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
        return True
    except Exception as e:
        logger.warning(f"写任务轨迹失败（不影响主流程）: {e}")
        return False


def record_stage_result(
    task_id: str,
    stage: str,
    agent=None,
    subtask: str | None = None,
    duration_ms: int | None = None,
    error=None,
    work_dir: str | None = None,
    status: str | None = None,
) -> str:
    """记录一次阶段结束：有错误记 fail，否则记 end；返回最终状态"""
    error_text = summarize_error(error)
    final_status = status or (STATUS_FAILED if error_text else STATUS_SUCCESS)
    fields = {
        "agent": _agent_label(agent),
        "stage": stage,
        "subtask": subtask,
        "status": final_status,
        "duration_ms": duration_ms,
        "error": error_text or None,
    }
    append_trace(
        EVENT_FAIL if final_status == STATUS_FAILED else EVENT_END,
        task_id,
        work_dir,
        **fields,
    )
    log_event(
        f"[{stage}] 失败" if final_status == STATUS_FAILED else f"[{stage}] 完成",
        "ERROR" if final_status == STATUS_FAILED else "INFO",
        task_id=task_id,
        **fields,
    )
    return final_status


@asynccontextmanager
async def stage_scope(
    task_id: str,
    stage: str,
    agent=None,
    subtask: str | None = None,
    work_dir: str | None = None,
):
    """阶段计时上下文：进入记 start，正常退出记 end，异常记 fail 后原样抛出"""
    token = _current_stage.set(stage)
    started = time.perf_counter()
    started_at = now_iso()
    base_fields = {
        "agent": _agent_label(agent),
        "stage": stage,
        "subtask": subtask,
    }

    append_trace(
        EVENT_START,
        task_id,
        work_dir,
        status=STATUS_RUNNING,
        started_at=started_at,
        **base_fields,
    )
    log_event(
        f"[{stage}] 开始",
        "INFO",
        task_id=task_id,
        status=STATUS_RUNNING,
        **base_fields,
    )

    try:
        yield
    except Exception as e:
        record_stage_result(
            task_id,
            stage,
            agent=agent,
            subtask=subtask,
            duration_ms=elapsed_ms(started),
            error=e,
            work_dir=work_dir,
        )
        raise
    else:
        record_stage_result(
            task_id,
            stage,
            agent=agent,
            subtask=subtask,
            duration_ms=elapsed_ms(started),
            work_dir=work_dir,
        )
    finally:
        _current_stage.reset(token)


def record_retry(
    task_id: str,
    stage: str,
    agent=None,
    subtask: str | None = None,
    attempt: int | None = None,
    max_attempts: int | None = None,
    error=None,
    work_dir: str | None = None,
) -> None:
    """记录一次重试（LLM 请求、代码执行反思等）"""
    fields = {
        "agent": _agent_label(agent),
        "stage": stage,
        "subtask": subtask,
        "attempt": attempt,
        "max_attempts": max_attempts,
        "error": summarize_error(error) or None,
    }
    append_trace(EVENT_RETRY, task_id, work_dir, **fields)
    log_event(f"[{stage}] 重试", "WARNING", task_id=task_id, **fields)


def _usage_value(usage, key: str) -> int:
    """兼容 litellm 的 Usage 对象与 dict 两种形态"""
    if usage is None:
        return 0
    value = usage.get(key) if isinstance(usage, dict) else getattr(usage, key, None)
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def get_price() -> tuple[float, float] | None:
    """返回 (每 1K prompt token 单价, 每 1K completion token 单价)；未配置返回 None"""
    prompt_price = float(settings.PRICE_PROMPT_PER_1K or 0)
    completion_price = float(settings.PRICE_COMPLETION_PER_1K or 0)
    if prompt_price <= 0 and completion_price <= 0:
        return None
    return prompt_price, completion_price


def estimate_cost(prompt_tokens: int, completion_tokens: int) -> float | None:
    """按配置单价估算成本；未配置单价返回 None（只统计 token）"""
    price = get_price()
    if price is None:
        return None
    return round(
        prompt_tokens / 1000 * price[0] + completion_tokens / 1000 * price[1], 6
    )


def _empty_bucket() -> dict:
    return {
        "calls": 0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "cost": None,
    }


def _add_usage(
    bucket: dict, prompt_tokens: int, completion_tokens: int, total_tokens: int, cost
) -> None:
    bucket["calls"] += 1
    bucket["prompt_tokens"] += prompt_tokens
    bucket["completion_tokens"] += completion_tokens
    bucket["total_tokens"] += total_tokens
    if cost is not None:
        bucket["cost"] = round((bucket["cost"] or 0.0) + cost, 6)


class UsageTracker:
    """进程内用量汇总：按 Agent 与阶段累计 token / 成本

    多 worker 部署时各进程独立统计，最终以落盘的 `usage.json` 为准。
    """

    def __init__(self) -> None:
        self._tasks: dict[str, dict] = {}

    def reset(self, task_id: str) -> None:
        self._tasks.pop(task_id, None)

    def has(self, task_id: str) -> bool:
        return task_id in self._tasks

    def record(
        self,
        task_id: str,
        agent=None,
        stage: str | None = None,
        model: str | None = None,
        usage=None,
    ) -> dict | None:
        """记录一次 LLM 调用的用量；没有 usage 时返回 None"""
        if usage is None:
            return None

        prompt_tokens = _usage_value(usage, "prompt_tokens")
        completion_tokens = _usage_value(usage, "completion_tokens")
        total_tokens = _usage_value(usage, "total_tokens") or (
            prompt_tokens + completion_tokens
        )
        cost = estimate_cost(prompt_tokens, completion_tokens)

        agent_label = _agent_label(agent) or "unknown"
        stage_label = stage or current_stage() or "unknown"
        task = self._tasks.setdefault(
            task_id, {"total": _empty_bucket(), "agents": {}, "stages": {}}
        )
        for bucket in (
            task["total"],
            task["agents"].setdefault(agent_label, _empty_bucket()),
            task["stages"].setdefault(stage_label, _empty_bucket()),
        ):
            _add_usage(bucket, prompt_tokens, completion_tokens, total_tokens, cost)

        return {
            "agent": agent_label,
            "stage": stage_label,
            "model": model,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens,
            "cost": cost,
        }

    def snapshot(self, task_id: str) -> dict:
        """返回可序列化的汇总；任务未记录时各分组为空、总数全 0"""
        task = self._tasks.get(task_id, {})
        price = get_price()
        return {
            "task_id": task_id,
            "price": (
                {
                    "prompt_per_1k": price[0],
                    "completion_per_1k": price[1],
                }
                if price
                else None
            ),
            "total": dict(task.get("total") or _empty_bucket()),
            "by_agent": [
                {"agent": key, **bucket}
                for key, bucket in (task.get("agents") or {}).items()
            ],
            "by_stage": [
                {"stage": key, **bucket}
                for key, bucket in (task.get("stages") or {}).items()
            ],
        }


usage_tracker = UsageTracker()


def record_llm_usage(
    task_id: str,
    agent=None,
    model: str | None = None,
    response=None,
    stage: str | None = None,
    subtask: str | None = None,
    work_dir: str | None = None,
) -> dict | None:
    """从 litellm 响应取 usage 并写入汇总与轨迹"""
    usage = None
    if response is not None:
        usage = (
            response.get("usage")
            if isinstance(response, dict)
            else getattr(response, "usage", None)
        )
    if usage is None:
        return None

    entry = usage_tracker.record(
        task_id, agent=agent, stage=stage, model=model, usage=usage
    )
    if entry is None:
        return None

    append_trace(
        EVENT_USAGE,
        task_id,
        work_dir,
        agent=entry["agent"],
        stage=entry["stage"],
        subtask=subtask,
        model=entry["model"],
        prompt_tokens=entry["prompt_tokens"],
        completion_tokens=entry["completion_tokens"],
        total_tokens=entry["total_tokens"],
        cost=entry["cost"],
    )
    log_event(
        "[usage] LLM 用量",
        "INFO",
        task_id=task_id,
        agent=entry["agent"],
        stage=entry["stage"],
        tokens=entry["total_tokens"],
        cost=entry["cost"],
    )
    return entry


def save_usage(task_id: str, work_dir: str | None = None) -> dict:
    """把用量汇总写 `usage.json` 并返回快照；写盘失败只告警"""
    snapshot = usage_tracker.snapshot(task_id)
    directory = _resolve_work_dir(task_id, work_dir)
    if directory:
        try:
            with open(
                os.path.join(directory, USAGE_FILE), "w", encoding="utf-8"
            ) as f:
                json.dump(snapshot, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.warning(f"写用量统计失败（不影响主流程）: {e}")
    return snapshot


def load_usage(work_dir: str) -> dict | None:
    path = os.path.join(work_dir, USAGE_FILE)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        logger.warning(f"读取用量统计失败: {e}")
        return None


def load_trace_events(work_dir: str) -> list[dict]:
    """读取 trace.jsonl；损坏行跳过，不抛异常"""
    path = os.path.join(work_dir, TRACE_FILE)
    if not os.path.isfile(path):
        return []

    events: list[dict] = []
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    events.append(json.loads(line))
                except json.JSONDecodeError:
                    logger.warning(f"跳过损坏的轨迹行: {line[:120]}")
    except Exception as e:
        logger.warning(f"读取任务轨迹失败: {e}")
    return events


def _parse_ts(value: str | None) -> datetime.datetime | None:
    if not value:
        return None
    try:
        return datetime.datetime.fromisoformat(value)
    except ValueError:
        return None


def summarize_trace(work_dir: str, task_id: str | None = None) -> dict | None:
    """把 trace.jsonl 汇总成阶段视图；没有轨迹文件返回 None"""
    events = load_trace_events(work_dir)
    if not events:
        return None

    stages: dict[tuple, dict] = {}
    errors: list[dict] = []
    retries = 0

    for event in events:
        name = event.get("event")
        if name == EVENT_USAGE:
            continue

        agent = event.get("agent")
        stage = event.get("stage") or "unknown"
        subtask = event.get("subtask")
        key = (stage, agent, subtask)
        entry = stages.setdefault(
            key,
            {
                "stage": stage,
                "agent": agent,
                "subtask": subtask,
                "status": STATUS_RUNNING,
                "started_at": None,
                "ended_at": None,
                "duration_ms": None,
                "attempts": 0,
                "errors": [],
            },
        )

        if name == EVENT_START:
            entry["started_at"] = event.get("ts")
            entry["attempts"] += 1
            entry["status"] = STATUS_RUNNING
        elif name == EVENT_RETRY:
            retries += 1
        elif name in (EVENT_END, EVENT_FAIL):
            entry["ended_at"] = event.get("ts")
            entry["duration_ms"] = event.get("duration_ms")
            entry["status"] = event.get("status") or (
                STATUS_SUCCESS if name == EVENT_END else STATUS_FAILED
            )
            if event.get("error"):
                entry["errors"].append(event["error"])
                if len(errors) < MAX_ERROR_EVENTS:
                    errors.append(
                        {
                            "ts": event.get("ts"),
                            "agent": agent,
                            "stage": stage,
                            "subtask": subtask,
                            "error": event["error"],
                        }
                    )

    stage_list = sorted(
        stages.values(),
        key=lambda item: item.get("started_at") or "",
    )
    started_at = next(
        (event.get("ts") for event in events if event.get("ts")), None
    )
    ended_at = next(
        (event.get("ts") for event in reversed(events) if event.get("ts")), None
    )
    started = _parse_ts(started_at)
    ended = _parse_ts(ended_at)
    duration_ms = (
        int((ended - started).total_seconds() * 1000) if started and ended else None
    )

    failed = any(item["status"] == STATUS_FAILED for item in stage_list)
    running = any(item["status"] == STATUS_RUNNING for item in stage_list)
    overall = STATUS_FAILED if failed else (STATUS_RUNNING if running else STATUS_SUCCESS)

    usage = load_usage(work_dir)
    if usage is None and task_id and usage_tracker.has(task_id):
        usage = usage_tracker.snapshot(task_id)

    return {
        "task_id": task_id,
        "status": overall,
        "event_count": len(events),
        "started_at": started_at,
        "ended_at": ended_at,
        "duration_ms": duration_ms,
        "retries": retries,
        "stages": stage_list,
        "errors": errors,
        "usage": usage,
    }
