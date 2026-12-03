import json

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.api.v1.auth import get_current_user
from app.core.config import settings
from app.db.session import SessionLocal, get_db
from app.models.chat import ChatSession, Message
from app.models.document import Document
from app.models.knowledge_base import KnowledgeBase
from app.schemas.auth import CurrentUser
from app.schemas.chat import (
    AskRequest,
    AskResponse,
    MessageOut,
    SessionCreate,
    SessionOut,
)
from app.schemas.document import ChunkOut
from app.services.citations import build_source, strip_citations
from app.services.ragflow_client import RagflowClient, RagflowError

router = APIRouter(tags=["chat"])

FALLBACK_ANSWER = "抱歉，当前知识库中没有找到足够相关的内容来回答这个问题。请尝试换个问法，或补充相关文档后再试。"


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


def _history(db: Session, session_id: str) -> list[dict]:
    msgs = db.execute(
        select(Message)
        .where(Message.session_id == session_id)
        .order_by(Message.created_at)
    ).scalars().all()
    msgs = msgs[-settings.history_turns:]
    return [{"role": m.role, "content": m.content} for m in msgs if m.content]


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


def _ensure_chat(db: Session, kb: KnowledgeBase, client: RagflowClient) -> None:
    if kb.ragflow_chat_id:
        return
    try:
        kb.ragflow_chat_id = client.create_chat(kb.name, [kb.ragflow_dataset_id])
        db.commit()
    except RagflowError as e:
        raise HTTPException(
            status_code=502,
            detail=f"创建对话助手失败（文档可能尚未解析完成）: {e}",
        )


@router.get("/chat/sessions", response_model=list[SessionOut])
def list_sessions(
    db: Session = Depends(get_db), _: CurrentUser = Depends(get_current_user)
):
    return db.execute(
        select(ChatSession).order_by(ChatSession.created_at.desc())
    ).scalars().all()


@router.post("/chat/sessions", response_model=SessionOut, status_code=201)
def create_session(
    body: SessionCreate,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
):
    session = ChatSession(title=body.title or "新对话")
    db.add(session)
    db.commit()
    db.refresh(session)
    return session


@router.get("/chat/sessions/{session_id}/messages", response_model=list[MessageOut])
def list_messages(
    session_id: str,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
):
    if db.get(ChatSession, session_id) is None:
        raise HTTPException(status_code=404, detail="会话不存在")
    return db.execute(
        select(Message)
        .where(Message.session_id == session_id)
        .order_by(Message.created_at)
    ).scalars().all()


@router.post("/chat/sessions/{session_id}/messages", response_model=AskResponse)
def ask(
    session_id: str,
    body: AskRequest,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
):
    if db.get(ChatSession, session_id) is None:
        raise HTTPException(status_code=404, detail="会话不存在")

    db.add(Message(session_id=session_id, role="user", content=body.question))
    db.commit()

    kb = _resolve_kb(db, body.kb_id)
    client = RagflowClient()
    _ensure_chat(db, kb, client)

    thr = (
        body.similarity_threshold
        if body.similarity_threshold is not None
        else settings.similarity_threshold
    )
    top_k = body.top_k or settings.retrieval_top_k
    try:
        chunks = client.retrieval(
            body.question, [kb.ragflow_dataset_id], top_k, thr, body.vector_weight
        )
    except RagflowError as e:
        raise HTTPException(status_code=502, detail=f"RAGFlow 调用失败: {e}")

    name_map = _name_map(db, kb.id)
    max_sim = max((c.get("similarity") or 0) for c in chunks) if chunks else 0

    if not chunks or max_sim < thr:
        answer = FALLBACK_ANSWER
        refs: list[ChunkOut] = []
    else:
        messages = _history(db, session_id) or [{"role": "user", "content": body.question}]
        try:
            answer = strip_citations(client.chat(kb.ragflow_chat_id, messages))
        except RagflowError as e:
            raise HTTPException(status_code=502, detail=f"RAGFlow 调用失败: {e}")
        source = build_source(chunks, name_map)
        if source:
            answer = answer + "\n\n" + source
        refs = _to_chunks(chunks, name_map)

    assistant_msg = Message(
        session_id=session_id,
        role="assistant",
        content=answer,
        references=json.dumps([r.model_dump() for r in refs], ensure_ascii=False),
    )
    db.add(assistant_msg)
    db.commit()
    db.refresh(assistant_msg)
    return AskResponse(message=MessageOut.model_validate(assistant_msg), references=refs)


@router.post("/chat/sessions/{session_id}/messages/stream")
def ask_stream(
    session_id: str,
    body: AskRequest,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
):
    if db.get(ChatSession, session_id) is None:
        raise HTTPException(status_code=404, detail="会话不存在")

    db.add(Message(session_id=session_id, role="user", content=body.question))
    db.commit()

    kb = _resolve_kb(db, body.kb_id)
    client = RagflowClient()
    _ensure_chat(db, kb, client)

    thr = (
        body.similarity_threshold
        if body.similarity_threshold is not None
        else settings.similarity_threshold
    )
    top_k = body.top_k or settings.retrieval_top_k
    try:
        chunks = client.retrieval(
            body.question, [kb.ragflow_dataset_id], top_k, thr, body.vector_weight
        )
    except RagflowError as e:
        raise HTTPException(status_code=502, detail=f"RAGFlow 调用失败: {e}")

    name_map = _name_map(db, kb.id)
    refs = _to_chunks(chunks, name_map)
    refs_json = json.dumps([r.model_dump() for r in refs], ensure_ascii=False)
    max_sim = max((c.get("similarity") or 0) for c in chunks) if chunks else 0
    below = (not chunks) or (max_sim < thr)
    source = "" if below else build_source(chunks, name_map)
    messages = _history(db, session_id) or [{"role": "user", "content": body.question}]

    def gen():
        parts: list[str] = []
        yield "data: " + json.dumps({"refs": refs_json}, ensure_ascii=False) + "\n\n"
        if below:
            parts.append(FALLBACK_ANSWER)
            yield "data: " + json.dumps({"delta": FALLBACK_ANSWER}, ensure_ascii=False) + "\n\n"
        else:
            try:
                for delta in client.chat_stream(kb.ragflow_chat_id, messages):
                    d = strip_citations(delta)
                    if d:
                        parts.append(d)
                        yield "data: " + json.dumps({"delta": d}, ensure_ascii=False) + "\n\n"
            except RagflowError as e:
                yield "data: " + json.dumps({"error": str(e)}, ensure_ascii=False) + "\n\n"
            if source:
                tail = "\n\n" + source
                parts.append(tail)
                yield "data: " + json.dumps({"delta": tail}, ensure_ascii=False) + "\n\n"
        full = "".join(parts)
        s = SessionLocal()
        try:
            s.add(
                Message(
                    session_id=session_id,
                    role="assistant",
                    content=full,
                    references=refs_json,
                )
            )
            s.commit()
        finally:
            s.close()
        yield "data: " + json.dumps({"done": True}, ensure_ascii=False) + "\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream")


@router.delete("/chat/sessions/{session_id}", status_code=204)
def delete_session(
    session_id: str,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
):
    session = db.get(ChatSession, session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="会话不存在")
    db.execute(delete(Message).where(Message.session_id == session_id))
    db.delete(session)
    db.commit()