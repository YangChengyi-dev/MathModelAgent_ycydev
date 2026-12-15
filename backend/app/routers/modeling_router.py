from fastapi import APIRouter, BackgroundTasks, File, Form, UploadFile
from app.core.workflow import MathModelWorkFlow
from app.schemas.enums import CompTemplate, FormatOutPut
from app.utils.log_util import logger
from app.services.redis_manager import redis_manager
from app.schemas.request import Problem
from app.schemas.response import SystemMessage
from app.utils.common_utils import (
    create_task_id,
    create_work_dir,
    get_current_files,
)
from app.utils.export_utils import export_documents, export_plan
from app.utils.observability import STAGE_EXPORT, stage_scope
import os
import json
import asyncio
import tempfile
from fastapi import HTTPException
from icecream import ic
from app.schemas.request import ExampleRequest
from app.tools.attachment_parser import (
    apply_image_descriptions,
    build_attachment_context,
    parse_attachments,
    save_attachments,
    summarize_attachments,
)
from app.tools.vision import annotate_attachments, vision_configured

router = APIRouter()


def _parse_image_descriptions(raw: str) -> tuple[dict[str, str], str | None]:
    """解析前端提交的「文件名 -> 图片说明」JSON；非法输入只告警"""
    if not raw or not raw.strip():
        return {}, None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        logger.warning(f"图片说明不是合法 JSON，已忽略: {raw[:200]}")
        return {}, "图片说明格式不合法，已忽略；如需补充请在附件列表逐图填写"
    if not isinstance(data, dict):
        return {}, "图片说明格式不合法，已忽略；如需补充请在附件列表逐图填写"
    return {str(k): str(v) for k, v in data.items() if str(v).strip()}, None


async def _read_uploads(files: list | None) -> list[tuple[str, bytes]]:
    """读取上传文件内容，空文件跳过"""
    uploads: list[tuple[str, bytes]] = []
    for file in files or []:
        if not file.filename:
            logger.warning("跳过空文件名")
            continue
        content = await file.read()
        if not content:
            logger.warning(f"文件 {file.filename} 内容为空")
            continue
        uploads.append((file.filename, content))
    return uploads


@router.post("/attachments/parse")
async def parse_attachment_files(files: list[UploadFile] = File(default=None)):
    """解析题目附件并返回状态/分类，不创建任务（供前端提交前预览）

    已配置视觉模型时顺带生成图片摘要；摘要按内容 hash 缓存在进程内，
    提交任务时同一张图不会再次调用视觉模型。
    """
    uploads = await _read_uploads(files)
    with tempfile.TemporaryDirectory() as tmp_dir:
        attachments = parse_attachments(uploads, tmp_dir)
        vision_warnings = await annotate_attachments(attachments, tmp_dir)
        save_attachments(tmp_dir, attachments)
        _, warnings = build_attachment_context(attachments)

    return {
        "attachments": summarize_attachments(attachments, with_preview=True),
        "warnings": vision_warnings + warnings,
        "vision_configured": vision_configured(),
    }



@router.post("/example")
async def exampleModeling(
    example_request: ExampleRequest,
    background_tasks: BackgroundTasks,
):
    task_id = create_task_id()
    work_dir = create_work_dir(task_id)
    example_dir = os.path.join("app", "example", "example", example_request.source)
    ic(example_dir)
    with open(os.path.join(example_dir, "questions.txt"), "r", encoding="utf-8") as f:
        ques_all = f.read()

    current_files = get_current_files(example_dir, "data")
    for file in current_files:
        src_file = os.path.join(example_dir, file)
        dst_file = os.path.join(work_dir, file)
        with open(src_file, "rb") as src, open(dst_file, "wb") as dst:
            dst.write(src.read())
    # 存储任务ID
    await redis_manager.set(f"task_id:{task_id}", task_id)

    logger.info(f"Adding background task for task_id: {task_id}")
    # 将任务添加到后台执行
    background_tasks.add_task(
        run_modeling_task_async,
        task_id,
        ques_all,
        CompTemplate.CHINA,
        FormatOutPut.Markdown,
    )
    return {"task_id": task_id, "status": "processing"}


@router.post("/modeling")
async def modeling(
    background_tasks: BackgroundTasks,
    ques_all: str = Form(...),  # 从表单获取
    comp_template: CompTemplate = Form(...),  # 从表单获取
    format_output: FormatOutPut = Form(...),  # 从表单获取
    files: list[UploadFile] = File(default=None),
    image_descriptions: str = Form(default=""),  # 图片文字描述：{"文件名": "说明"}
):
    task_id = create_task_id()
    work_dir = create_work_dir(task_id)

    uploads: list[tuple[str, bytes]] = []
    # 如果有上传文件，保存文件
    if files:
        logger.info(f"开始处理上传的文件，工作目录: {work_dir}")
        for file in files:
            try:
                data_file_path = os.path.join(work_dir, file.filename)
                logger.info(f"保存文件: {file.filename} -> {data_file_path}")

                # 确保文件名不为空
                if not file.filename:
                    logger.warning("跳过空文件名")
                    continue

                content = await file.read()
                if not content:
                    logger.warning(f"文件 {file.filename} 内容为空")
                    continue

                with open(data_file_path, "wb") as f:
                    f.write(content)
                uploads.append((file.filename, content))
                logger.info(f"成功保存文件: {data_file_path}")

            except Exception as e:
                logger.error(f"保存文件 {file.filename} 失败: {str(e)}")
                raise HTTPException(
                    status_code=500, detail=f"保存文件 {file.filename} 失败: {str(e)}"
                )
    else:
        logger.warning("没有上传文件")

    # 附件解析：文本进入题目上下文，图片登记元数据 + 用户说明 / 视觉摘要
    descriptions, description_warning = _parse_image_descriptions(image_descriptions)
    attachments = parse_attachments(uploads, work_dir) if uploads else []
    vision_warnings: list[str] = []
    if attachments:
        # 用户填写的说明优先，已说明的图片不再调用视觉模型
        apply_image_descriptions(attachments, descriptions)
        vision_warnings = await annotate_attachments(attachments, work_dir)
        save_attachments(work_dir, attachments)
    attachment_context, warnings = build_attachment_context(attachments)
    warnings = vision_warnings + warnings
    if description_warning:
        warnings.insert(0, description_warning)
    if attachment_context:
        ques_all = f"{ques_all}\n\n{attachment_context}" if ques_all.strip() else attachment_context
    for warning in warnings:
        logger.warning(f"附件提示: {warning}")

    # 存储任务ID
    await redis_manager.set(f"task_id:{task_id}", task_id)

    logger.info(f"Adding background task for task_id: {task_id}")
    # 将任务添加到后台执行
    background_tasks.add_task(
        run_modeling_task_async, task_id, ques_all, comp_template, format_output
    )
    return {
        "task_id": task_id,
        "status": "processing",
        "attachments": summarize_attachments(attachments),
        "warnings": warnings,
        "vision_configured": vision_configured(),
        # 按 EXPORT_FORMATS 预先给出产物路径（含 tex），是否生成成功见 GET /exports
        "exports": export_plan(task_id),
    }


async def run_modeling_task_async(
    task_id: str,
    ques_all: str,
    comp_template: CompTemplate,
    format_output: FormatOutPut,
):
    logger.info(f"run modeling task for task_id: {task_id}")

    problem = Problem(
        task_id=task_id,
        ques_all=ques_all,
        comp_template=comp_template,
        format_output=format_output,
    )

    # 发送任务开始状态
    await redis_manager.publish_message(
        task_id,
        SystemMessage(content="任务开始处理"),
    )

    # 给一个短暂的延迟，确保 WebSocket 有机会连接
    await asyncio.sleep(1)

    # 创建任务并等待它完成
    task = asyncio.create_task(MathModelWorkFlow().execute(problem))
    # 设置超时时间（比如 60 分钟）
    await asyncio.wait_for(task, timeout=3600)

    # 发送任务完成状态
    await redis_manager.publish_message(
        task_id,
        SystemMessage(content="任务处理完成", type="success"),
    )
    # 按配置导出 md/docx/tex/pdf：单步失败只记 warning，不影响已生成的产物
    try:
        async with stage_scope(task_id, STAGE_EXPORT, agent="Export"):
            export_result = export_documents(task_id)
        logger.info(f"导出结果: {export_result.get('artifacts')}")
    except Exception as e:  # 导出异常不应影响任务完成状态
        logger.warning(f"成稿导出失败: {e}")
