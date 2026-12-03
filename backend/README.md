# Bank RAG BFF（银行智能问答后端）

> 独立 Python 子项目：FastAPI 作银行业务 BFF，调用本地 **RAGFlow** 作 RAG 内核；不修改 RAGFlow 主干。
> 演示采用固定账号 `root / 123`（假登录），单用户单知识库。

## 功能概览

- 登录鉴权（JWT）｜单知识库｜文档上传/解析/分块/重处理｜删除文档同步 RAGFlow
- 真实 RAG 问答（向量+关键词混合检索、相似度阈值、多轮上下文）
- 引用溯源（文档名统一、页码、相似度、点击展开原文）
- 无相关证据时兜底（不硬编答案）
- 流式输出（SSE）｜RAG 调试（召回/生成耗时、最大相似度、阈值判定）
- 前端一套响应式页面（手机/PC 共用）+ PWA（可“添加到主屏”）

## 启动（本地）

```bash
cd bank-rag-app/backend
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
# 首次运行前创建 backend/.env：
#   RAGFLOW_BASE_URL=http://localhost:9380
#   RAGFLOW_API_KEY=ragflow-xxxx
.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8001
```

- 页面：`http://localhost:8001/`　手机：`http://<Mac局域网IP>:8001/`
- API 文档：`http://localhost:8001/docs`
- 演示账号：**root / 123**

## 自测

```bash
cd bank-rag-app/backend
BANK_BFF_URL=http://127.0.0.1:8001 .venv/bin/python self_test.py
```

## Docker 部署（可选）

```bash
cd bank-rag-app
export RAGFLOW_API_KEY=ragflow-xxxx        # RAGFlow 在宿主机 9380
docker compose up -d --build
# 访问 http://localhost:8001/ ，数据持久化在 ./data
```

## 接口一览（前缀 `/api/v1`）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/health` | 健康检查 |
| POST | `/auth/login` | 登录（root/123） |
| POST | `/auth/logout` | 退出 |
| GET | `/users/me` | 当前用户 |
| GET/POST | `/knowledge-bases` | 知识库列表/创建 |
| GET/DELETE | `/knowledge-bases/{id}` | 详情/删除 |
| GET/POST | `/knowledge-bases/{id}/documents` | 文档列表/上传 |
| GET/DELETE | `/documents/{id}` | 详情/删除（同步 RAGFlow） |
| GET | `/documents/{id}/chunks` | 分块预览 |
| POST | `/documents/{id}/reprocess` | 重新解析 |
| GET/POST | `/chat/sessions` | 会话列表/新建 |
| GET | `/chat/sessions/{id}/messages` | 消息历史（含引用） |
| POST | `/chat/sessions/{id}/messages` | 提问（答案+引用） |
| POST | `/chat/sessions/{id}/messages/stream` | 提问（SSE 流式） |
| DELETE | `/chat/sessions/{id}` | 删除会话 |
| POST | `/rag/retrieve` | 仅检索（阈值/相似度） |
| POST | `/rag/debug` | RAG 调试（召回/生成耗时） |
| GET | `/rag/debug/{trace_id}` | 查询调试 trace |

## 配置（环境变量 / backend/.env）

| 变量 | 默认值 | 说明 |
|---|---|---|
| `DATABASE_URL` | `sqlite:///./bank_rag.db` | 业务库 |
| `JWT_SECRET` | `change-me-in-production` | JWT 密钥 |
| `ROOT_USERNAME` / `ROOT_PASSWORD` | `root` / `123` | 演示固定账号 |
| `RAGFLOW_BASE_URL` | `http://localhost:9380` | RAGFlow 地址 |
| `RAGFLOW_API_KEY` | 空 | RAGFlow API Key（必填） |
| `RAGFLOW_EMBEDDING_MODEL` | `BAAI/bge-small-zh-v1.5@Builtin` | 建库向量模型 |
| `SIMILARITY_THRESHOLD` | `0.15` | 问答相关性阈值（低于则兜底） |
| `RETRIEVAL_TOP_K` | `5` | 默认召回数 |
| `HISTORY_TURNS` | `6` | 多轮上下文条数 |
| `MAX_UPLOAD_MB` | `50` | 上传大小上限 |