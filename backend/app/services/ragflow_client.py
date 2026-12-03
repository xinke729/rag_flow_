import json
from typing import Iterator

import httpx

from app.core.config import settings


class RagflowError(Exception):
    pass


def concise_prompt_config() -> dict:
    system = (
        "你是银行的智能客服助手。请严格遵守：\n"
        "1. 只使用简体中文回答。\n"
        "2. 只回答用户所问，先给直接结论（含关键数字），必要时再给最多 2 条要点，整体尽量不超过 80 字。\n"
        "3. 不要寒暄、不要罗列与问题无关的信息、不要长篇大论、不要输出 [ID] 之类的标记。\n"
        "4. 若知识库内容与问题无关，直接说明未找到相关依据。\n\n"
        "知识库内容：\n{knowledge}\n以上为知识库内容。"
    )
    return {
        "empty_response": "抱歉，知识库中暂未找到相关内容。",
        "parameters": [{"key": "knowledge", "optional": False}],
        "prologue": "你好，我是小暖，请问有什么可以帮你？",
        "quote": False,
        "reference_metadata": {"fields": [], "include": False},
        "refine_multiturn": True,
        "tts": False,
        "system": system,
    }


class RagflowClient:
    def __init__(self, base_url: str | None = None, api_key: str | None = None):
        self.base_url = (base_url or settings.ragflow_base_url).rstrip("/")
        self.api_key = api_key or settings.ragflow_api_key

    def _headers(self) -> dict:
        if not self.api_key:
            raise RagflowError("未配置 RAGFLOW_API_KEY，请在后端 .env 或环境变量中设置")
        return {"Authorization": f"Bearer {self.api_key}"}

    def _request(self, method: str, path: str, **kwargs) -> dict:
        url = f"{self.base_url}{path}"
        try:
            with httpx.Client(timeout=120) as client:
                resp = client.request(method, url, headers=self._headers(), **kwargs)
        except httpx.HTTPError as e:
            raise RagflowError(f"无法连接 RAGFlow({self.base_url}): {e}") from e
        if resp.status_code >= 400:
            raise RagflowError(f"RAGFlow 返回 {resp.status_code}: {resp.text[:200]}")
        try:
            return json.loads(resp.text, strict=False)
        except json.JSONDecodeError:
            return {"raw": resp.text}

    def _check(self, data: dict, action: str) -> dict:
        code = data.get("code") if isinstance(data, dict) else None
        if code not in (None, 0):
            raise RagflowError(
                f"{action}失败: {data.get('message') if isinstance(data, dict) else data}"
            )
        return data

    # ---------- 知识库/数据集 ----------
    def create_dataset(self, name: str) -> str:
        data = self._request(
            "POST",
            "/api/v1/datasets",
            json={
                "name": name,
                "parse_type": 1,
                "parser_id": settings.ragflow_parser_id,
                "embedding_model": settings.ragflow_embedding_model,
            },
        )
        self._check(data, "创建数据集")
        ds = data.get("data") or {}
        ds_id = ds.get("id") if isinstance(ds, dict) else ""
        if not ds_id:
            raise RagflowError(f"创建数据集失败: {data}")
        return ds_id

    def create_chat(self, name: str, dataset_ids: list[str]) -> str:
        data = self._request(
            "POST",
            "/api/v1/chats",
            json={
                "name": name,
                "dataset_ids": dataset_ids,
                "prompt_config": concise_prompt_config(),
            },
        )
        self._check(data, "创建对话助手")
        c = data.get("data") or {}
        return c.get("id", "") if isinstance(c, dict) else ""

    def update_chat_prompt(self, chat_id: str, prompt_config: dict | None = None) -> dict:
        data = self._request(
            "PUT",
            f"/api/v1/chats/{chat_id}",
            json={"prompt_config": prompt_config or concise_prompt_config()},
        )
        return self._check(data, "更新对话助手")

    def list_chats(self) -> list[dict]:
        data = self._request("GET", "/api/v1/chats", params={"page": 1, "page_size": 100})
        payload = data.get("data") or {}
        return payload.get("chats") or []

    # ---------- 文档 ----------
    def upload_document(self, dataset_id: str, filename: str, content: bytes) -> str:
        files = {"file": (filename, content)}
        data = self._request(
            "POST", f"/api/v1/datasets/{dataset_id}/documents", files=files
        )
        self._check(data, "上传文档")
        docs = data.get("data") or []
        if isinstance(docs, dict):
            docs = [docs]
        if not docs:
            raise RagflowError(f"上传文档失败: {data}")
        return docs[0].get("id", "")

    def parse_documents(self, dataset_id: str, document_ids: list[str]) -> dict:
        data = self._request(
            "POST",
            f"/api/v1/datasets/{dataset_id}/chunks",
            json={"document_ids": document_ids},
        )
        return self._check(data, "触发解析")

    def delete_document(self, dataset_id: str, document_id: str) -> dict:
        data = self._request(
            "DELETE",
            f"/api/v1/datasets/{dataset_id}/documents",
            json={"ids": [document_id]},
        )
        return self._check(data, "删除文档")

    def list_chunks(self, dataset_id: str, document_id: str) -> list[dict]:
        data = self._request(
            "GET", f"/api/v1/datasets/{dataset_id}/documents/{document_id}/chunks"
        )
        payload = data.get("data") or {}
        chunks = payload.get("chunks") if isinstance(payload, dict) else None
        return chunks or []

    # ---------- 检索 ----------
    def retrieval(
        self,
        question: str,
        dataset_ids: list[str],
        top_k: int = 5,
        similarity_threshold: float | None = None,
        vector_weight: float | None = None,
    ) -> list[dict]:
        body = {
            "question": question,
            "dataset_ids": dataset_ids,
            "top_k": top_k,
            "page": 1,
            "page_size": top_k,
        }
        if similarity_threshold is not None:
            body["similarity_threshold"] = similarity_threshold
        if vector_weight is not None:
            body["vector_similarity_weight"] = vector_weight
        data = self._request("POST", "/api/v1/retrieval", json=body)
        payload = data.get("data") or {}
        chunks = payload.get("chunks") if isinstance(payload, dict) else None
        return chunks or []

    # ---------- 问答 ----------
    def chat(self, chat_id: str, messages: list[dict]) -> str:
        body = {"chat_id": chat_id, "messages": messages, "stream": False}
        data = self._request("POST", "/api/v1/chat/completions", json=body)
        if isinstance(data, dict):
            if data.get("code") not in (None, 0):
                raise RagflowError(f"问答失败: {data.get('message') or data}")
            payload = data.get("data")
            if isinstance(payload, dict) and payload.get("answer") is not None:
                return payload["answer"]
            try:
                return data["choices"][0]["message"]["content"]
            except (KeyError, IndexError, TypeError):
                pass
        raise RagflowError(f"无法解析 RAGFlow 回答: {str(data)[:200]}")

    def chat_stream(self, chat_id: str, messages: list[dict]) -> Iterator[str]:
        body = {"chat_id": chat_id, "messages": messages, "stream": True}
        url = f"{self.base_url}/api/v1/chat/completions"
        try:
            with httpx.Client(timeout=None) as client:
                with client.stream("POST", url, headers=self._headers(), json=body) as resp:
                    for line in resp.iter_lines():
                        if not line:
                            continue
                        text = line.decode("utf-8") if isinstance(line, bytes) else line
                        if not text.startswith("data:"):
                            continue
                        payload = text[5:].strip()
                        if payload in ("[DONE]", "true"):
                            break
                        try:
                            obj = json.loads(payload, strict=False)
                        except json.JSONDecodeError:
                            continue
                        d = obj.get("data") if isinstance(obj, dict) else None
                        if isinstance(d, dict) and d.get("answer"):
                            yield d["answer"]
        except httpx.HTTPError as e:
            raise RagflowError(f"RAGFlow 流式调用失败: {e}") from e