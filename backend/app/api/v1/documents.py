import os
import uuid

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.auth import get_current_user
from app.core.config import settings
from app.db.session import get_db
from app.models.document import Document
from app.models.knowledge_base import KnowledgeBase
from app.schemas.auth import CurrentUser
from app.schemas.document import ChunkOut, DocumentOut
from app.services.ragflow_client import RagflowClient, RagflowError

router = APIRouter(tags=["documents"])

ALLOWED_EXT = {".pdf", ".docx", ".txt", ".md"}


def _get_kb(db: Session, kb_id: str) -> KnowledgeBase:
    kb = db.get(KnowledgeBase, kb_id)
    if kb is None:
        raise HTTPException(status_code=404, detail="知识库不存在")
    return kb


def _sync_status(db: Session, kb: KnowledgeBase, docs: list[Document]) -> None:
    if not kb.ragflow_dataset_id:
        return
    client = None
    changed = False
    for doc in docs:
        if doc.status in ("pending", "parsing") and doc.ragflow_document_id:
            try:
                if client is None:
                    client = RagflowClient()
                chunks = client.list_chunks(
                    kb.ragflow_dataset_id, doc.ragflow_document_id
                )
                if chunks:
                    doc.status = "done"
                    doc.chunk_count = len(chunks)
                    changed = True
            except RagflowError:
                pass
    if changed:
        db.commit()


@router.get("/knowledge-bases/{kb_id}/documents", response_model=list[DocumentOut])
def list_documents(
    kb_id: str,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
):
    kb = _get_kb(db, kb_id)
    docs = db.execute(
        select(Document)
        .where(Document.kb_id == kb_id)
        .order_by(Document.created_at)
    ).scalars().all()
    _sync_status(db, kb, docs)
    return docs


@router.post(
    "/knowledge-bases/{kb_id}/documents", response_model=DocumentOut, status_code=201
)
async def upload_document(
    kb_id: str,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
):
    kb = _get_kb(db, kb_id)
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in ALLOWED_EXT:
        raise HTTPException(
            status_code=400, detail="不支持的文件类型（仅支持 pdf/docx/txt/md）"
        )
    content = await file.read()
    if len(content) > settings.max_upload_mb * 1024 * 1024:
        raise HTTPException(
            status_code=400, detail=f"文件过大（上限 {settings.max_upload_mb}MB）"
        )
    os.makedirs(settings.upload_dir, exist_ok=True)
    path = os.path.join(settings.upload_dir, f"{uuid.uuid4().hex}{ext}")
    with open(path, "wb") as f:
        f.write(content)

    doc = Document(
        kb_id=kb_id,
        filename=file.filename or "unnamed",
        file_type=ext.lstrip("."),
        file_path=path,
        size=len(content),
        status="pending",
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)

    if not kb.ragflow_dataset_id:
        doc.status = "failed"
        doc.error = "知识库未绑定 RAGFlow 数据集"
        db.commit()
        db.refresh(doc)
        return doc

    try:
        client = RagflowClient()
        rf_id = client.upload_document(kb.ragflow_dataset_id, doc.filename, content)
        client.parse_documents(kb.ragflow_dataset_id, [rf_id])
        doc.ragflow_document_id = rf_id
        doc.status = "parsing"
    except RagflowError as e:
        doc.status = "failed"
        doc.error = str(e)
    db.commit()
    db.refresh(doc)
    return doc


@router.get("/documents/{doc_id}", response_model=DocumentOut)
def get_document(
    doc_id: str,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
):
    doc = db.get(Document, doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="文档不存在")
    return doc


@router.delete("/documents/{doc_id}", status_code=204)
def delete_document(
    doc_id: str,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
):
    doc = db.get(Document, doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="文档不存在")
    kb = db.get(KnowledgeBase, doc.kb_id)
    if kb and kb.ragflow_dataset_id and doc.ragflow_document_id:
        try:
            RagflowClient().delete_document(
                kb.ragflow_dataset_id, doc.ragflow_document_id
            )
        except RagflowError:
            pass
    db.delete(doc)
    db.commit()


@router.get("/documents/{doc_id}/chunks", response_model=list[ChunkOut])
def get_document_chunks(
    doc_id: str,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
):
    doc = db.get(Document, doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="文档不存在")
    kb = db.get(KnowledgeBase, doc.kb_id)
    if kb is None or not kb.ragflow_dataset_id or not doc.ragflow_document_id:
        raise HTTPException(status_code=400, detail="文档尚未完成解析")
    try:
        chunks = RagflowClient().list_chunks(
            kb.ragflow_dataset_id, doc.ragflow_document_id
        )
    except RagflowError as e:
        raise HTTPException(status_code=502, detail=f"RAGFlow 调用失败: {e}")
    if chunks and (doc.status != "done" or doc.chunk_count != len(chunks)):
        doc.status = "done"
        doc.chunk_count = len(chunks)
        db.commit()
    return [
        ChunkOut(
            id=c.get("id", ""),
            content=c.get("content", "") or c.get("content_with_weight", ""),
            document_id=doc.id,
            document_name=doc.filename,
        )
        for c in chunks
    ]


@router.post("/documents/{doc_id}/reprocess", response_model=DocumentOut)
def reprocess_document(
    doc_id: str,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
):
    doc = db.get(Document, doc_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="文档不存在")
    kb = db.get(KnowledgeBase, doc.kb_id)
    if kb is None or not kb.ragflow_dataset_id or not doc.ragflow_document_id:
        raise HTTPException(status_code=400, detail="文档尚未上传到 RAGFlow")
    try:
        RagflowClient().parse_documents(
            kb.ragflow_dataset_id, [doc.ragflow_document_id]
        )
        doc.status = "parsing"
        doc.error = ""
    except RagflowError as e:
        doc.status = "failed"
        doc.error = str(e)
    db.commit()
    db.refresh(doc)
    return doc