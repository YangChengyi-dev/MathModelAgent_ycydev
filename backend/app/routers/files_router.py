from fastapi import APIRouter
from app.utils.common_utils import get_current_files, get_work_dir
from app.utils.export_utils import export_plan, load_exports, static_url
from app.utils.observability import TRACE_FILE, summarize_trace
import os
import subprocess
from icecream import ic
from fastapi import HTTPException

router = APIRouter()


@router.get("/files")
async def get_files(task_id: str):
    work_dir = get_work_dir(task_id)
    files = get_current_files(work_dir, "all")

    return {"files": files}


@router.get("/exports")
async def get_exports(task_id: str):
    """成稿导出结果：各格式状态与 /static 地址（含 tex 路径）

    任务尚未跑完时 exports.json 不存在，返回按 EXPORT_FORMATS 推断的待生成计划。
    """
    work_dir = get_work_dir(task_id)
    result = load_exports(work_dir)
    if result is None:
        return {
            **export_plan(task_id),
            "status": "pending",
            "warnings": ["导出结果尚未生成，任务完成后可再次查询"],
        }
    return result


@router.get("/traces")
async def get_traces(task_id: str):
    """任务轨迹摘要：阶段耗时/状态/重试/错误与用量，数据源 trace.jsonl

    任务刚开始或轨迹尚未写入时返回 `status: "pending"`，与 /exports 的 pending 风格一致。
    """
    work_dir = get_work_dir(task_id)
    trace_url = static_url(task_id, TRACE_FILE)
    summary = summarize_trace(work_dir, task_id)
    if summary is None:
        return {
            "task_id": task_id,
            "trace_url": trace_url,
            "status": "pending",
            "warnings": ["任务轨迹尚未生成，任务开始后可再次查询"],
        }
    return {**summary, "trace_url": trace_url}


@router.get("/open_folder")
async def open_folder(task_id: str):
    ic(task_id)
    # 打开工作目录
    work_dir = get_work_dir(task_id)

    # 打开工作目录
    if os.name == "nt":
        subprocess.run(["explorer", work_dir])
    elif os.name == "posix":
        subprocess.run(["open", work_dir])
    else:
        raise HTTPException(status_code=500, detail=f"不支持的操作系统: {os.name}")

    return {"message": "打开工作目录成功", "work_dir": work_dir}
