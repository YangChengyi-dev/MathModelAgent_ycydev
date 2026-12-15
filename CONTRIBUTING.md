# 协作规范

本仓库采用「存量改造」节奏：小步、按组件提交、每步可验证。以下规范对本仓库的所有改动生效。

## 1. 分支与 Git

- 只做本地 Git：不配置 remote、不执行 `push`，除非任务明确要求发布。
- 在工作分支上提交，不留下 detached HEAD、未完成的 merge / rebase。
- 一次提交只做一件事：同一次改造涉及多个组件时拆成多个提交，便于回滚与 review。
- 提交信息：

  ```
  <type>(<scope>): <一句话说明>

  - 变更点 1（说明影响面）
  - 变更点 2
  ```

  - `type`：`feat` / `fix` / `refactor` / `docs` / `test` / `chore`
  - `scope`：本次涉及的组件，常用取值见下表
  - 附带的顺手修复要单独说明，不隐藏在描述里

| scope | 对应范围 |
| --- | --- |
| `sections` | 章节顺序、`config/sections.py`、`md_template.toml` |
| `images` | 图片注册表、Coder 选图 / 图题 |
| `docx` | `md_2_docx`、Word 模板 |
| `export` | `utils/export_utils.py`、md/docx/tex/pdf 导出与编译 |
| `validate` | 成稿校验 `core/paper_validator.py` |
| `agent` | `core/agents/`、`core/prompts.py`、`core/flows.py` |
| `api` | `routers/`、`schemas/` |
| `ws` | WebSocket 与 Redis 消息 |
| `tools` | `app/tools/`（解释器、检索） |
| `vision` | `app/tools/vision.py`、视觉模型配置与题目图片摘要 |
| `deploy` | Docker、compose、nginx、环境变量 |
| `frontend` | `frontend/src/` |
| `docs` | `docs/`、`README`、规则文件 |

## 2. 提交前验证

后端（`backend/`，Python 3.12；本机默认 3.13 缺 g++，`shap` 装不上，务必显式指定）：

```bash
uv run --python 3.12 ruff check app
uv run --python 3.12 python -m unittest discover -s app/tests -p "test_*.py"
setsid nohup uv run --python 3.12 uvicorn app.main:app --port 8021 > /tmp/uv.log 2>&1 &
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8021/
curl -s http://127.0.0.1:8021/config
```

前端（`frontend/`）：

```bash
pnpm run build
```

注意：

- `uv run` 会改写 `backend/uv.lock`，提交前执行 `git checkout -- backend/uv.lock` 避免噪声。
- `backend/.env.dev` 为本地占位配置（已 gitignore），不要提交。
- 冒烟服务用完即停：`pkill -f "[u]vicorn app.main:app --port 8021"`。

## 3. 代码约定

- 先读现有实现再改，遵循既有分层与命名，不引入新框架、不做无关重构。
- 配置改动（格式、必填项、环境变量）属于高风险操作：说明理由与回滚方式后再动手，并同步 `.env.dev.example`。
- 不新增依赖；确有必要时在提交信息中写明理由、体积与替代方案。
- 产物写入 `backend/project/work_dir/{task_id}/`，不要写仓库其他位置。
- 日志统一用 `app/utils/log_util.logger`（loguru）。

## 4. 接口与消息兼容

- 不随意改动 WebSocket 事件与 Redis 消息结构；确需改动时：
  1. 在 [docs/architecture.md](architecture.md) 第 4、5、6 节登记字段变更；
  2. 确认 [frontend/src/stores/task.ts](../frontend/src/stores/task.ts) 的消费逻辑兼容；
  3. 在 `CHANGELOG.md` 的「不兼容变更」中注明。
- HTTP 接口变更同样需要同步 `docs/architecture.md` 第 3 节。
- 新增/修改 A2A 交接结构（[schemas/A2A.py](../backend/app/schemas/A2A.py)）时，同步第 6 节表格。

## 5. 文档同步

以下改动必须连带更新文档：

| 改动 | 需要更新 |
| --- | --- |
| 接口、事件、消息字段 | `docs/architecture.md` |
| 章节顺序、导出、校验等成稿行为 | `docs/architecture.md` 第 7 节 |
| 部署方式、环境变量 | `docs/deploy.md`、`README.md` |
| 规则文件与实际实现不一致 | `.cursor/rules/*.mdc` |

## 6. 记录变更

每次合并到主线的改动追加到 [CHANGELOG.md](../CHANGELOG.md) 对应版本号下，写清「改了什么 / 影响面 / 是否需要迁移」。
