import time
import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.auth import get_current_user
from app.core.config import settings
from app.db.session import get_db
from app.models.document import Document
from app.models.knowledge_base import KnowledgeBase
from app.schemas.auth import CurrentUser
from app.schemas.chat import AskRequest
from app.schemas.document import ChunkOut
from app.services.citations import build_source, strip_citations
from app.services.ragflow_client import RagflowClient, RagflowError

router = APIRouter(tags=["rag"])

_TRACES: dict[str, dict] = {}


def _resolve_kb(db: Session, kb_id: str | None) -> KnowledgeBase:
    if kb_id:
        kb = db.get(KnowledgeBase, kb_id)
    else:
        kb = db.execute(
            select(KnowledgeBase).order_by(KnowledgeBase.created_at)
        ).scalars().first()
    if kb is None or not kb.ragflow_dataset_id:
        raise HTTPException(status_code=400, detail="请先创建知识库（需 RAGFlow 可用）")
    return kb


def _pick(c: dict, *keys):
    for k in keys:
        v = c.get(k)
        if v not in (None, ""):
            return v
    return ""


def _extract_page(c: dict):
    pos = c.get("positions")
    if isinstance(pos, list) and pos:
        first = pos[0]
        if isinstance(first, (list, tuple)) and first:
            try:
                return int(first[0])
            except (TypeError, ValueError):
                return None
    pg = c.get("page")
    try:
        return int(pg) if pg is not None else None
    except (TypeError, ValueError):
        return None


def _name_map(db: Session, kb_id: str) -> dict:
    docs = db.execute(select(Document).where(Document.kb_id == kb_id)).scalars().all()
    return {d.ragflow_document_id: d.filename for d in docs if d.ragflow_document_id}


def _to_chunks(chunks: list[dict], name_map: dict) -> list[ChunkOut]:
    out = []
    for c in chunks:
        doc_id = _pick(c, "document_id", "doc_id")
        name = _pick(c, "document_name", "docnm_kwd", "document_keyword")
        out.append(
            ChunkOut(
                id=_pick(c, "id", "chunk_id"),
                content=_pick(c, "content", "content_with_weight"),
                document_id=doc_id,
                document_name=name_map.get(doc_id, name),
                similarity=c.get("similarity"),
                page=_extract_page(c),
            )
        )
    return out


@router.post("/rag/retrieve")
def retrieve(
    body: AskRequest,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
):
    kb = _resolve_kb(db, body.kb_id)
    thr = (
        body.similarity_threshold
        if body.similarity_threshold is not None
        else settings.similarity_threshold
    )
    top_k = body.top_k or settings.retrieval_top_k
    start = time.time()
    try:
        chunks = RagflowClient().retrieval(
            body.question, [kb.ragflow_dataset_id], top_k, thr, body.vector_weight
        )
    except RagflowError as e:
        raise HTTPException(status_code=502, detail=str(e))
    name_map = _name_map(db, kb.id)
    max_sim = max((c.get("similarity") or 0) for c in chunks) if chunks else 0
    return {
        "question": body.question,
        "elapsed_ms": int((time.time() - start) * 1000),
        "top_k": top_k,
        "similarity_threshold": thr,
        "max_similarity": max_sim,
        "below_threshold": (not chunks) or (max_sim < thr),
        "source": build_source(chunks, name_map),
        "chunks": [c.model_dump() for c in _to_chunks(chunks, name_map)],
    }


@router.post("/rag/debug")
def debug(
    body: AskRequest,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
):
    kb = _resolve_kb(db, body.kb_id)
    trace_id = uuid.uuid4().hex
    client = RagflowClient()
    if not kb.ragflow_chat_id:
        try:
            kb.ragflow_chat_id = client.create_chat(kb.name, [kb.ragflow_dataset_id])
            db.commit()
        except RagflowError as e:
            raise HTTPException(status_code=502, detail=f"创建对话助手失败: {e}")

    thr = (
        body.similarity_threshold
        if body.similarity_threshold is not None
        else settings.similarity_threshold
    )
    top_k = body.top_k or settings.retrieval_top_k

    t0 = time.time()
    try:
        chunks = client.retrieval(
            body.question, [kb.ragflow_dataset_id], top_k, thr, body.vector_weight
        )
        t1 = time.time()
    except RagflowError as e:
        raise HTTPException(status_code=502, detail=str(e))

    name_map = _name_map(db, kb.id)
    refs = _to_chunks(chunks, name_map)
    max_sim = max((c.get("similarity") or 0) for c in chunks) if chunks else 0
    below = (not chunks) or (max_sim < thr)
    source = "" if below else build_source(chunks, name_map)
    answer = ""
    t2 = t1
    if not below:
        try:
            answer = strip_citations(
                client.chat(kb.ragflow_chat_id, [{"role": "user", "content": body.question}])
            )
        except RagflowError as e:
            raise HTTPException(status_code=502, detail=str(e))
        if source:
            answer = answer + "\n\n" + source
        t2 = time.time()

    trace = {
        "trace_id": trace_id,
        "question": body.question,
        "params": {
            "top_k": top_k,
            "similarity_threshold": thr,
            "vector_weight": body.vector_weight,
        },
        "stages": [
            {"name": "retrieval", "ms": int((t1 - t0) * 1000), "count": len(chunks)},
            {"name": "generation", "ms": int((t2 - t1) * 1000), "skipped": below},
        ],
        "max_similarity": max_sim,
        "below_threshold": below,
        "source": source,
        "chunks": [r.model_dump() for r in refs],
        "answer": answer if not below else "（命中相关性低于阈值，未生成答案）",
        "total_ms": int((t2 - t0) * 1000),
    }
    _TRACES[trace_id] = trace
    return trace


@router.get("/rag/debug/{trace_id}")
def get_debug(trace_id: str, _: CurrentUser = Depends(get_current_user)):
    trace = _TRACES.get(trace_id)
    if trace is None:
        raise HTTPException(status_code=404, detail="trace 不存在")
    return trace