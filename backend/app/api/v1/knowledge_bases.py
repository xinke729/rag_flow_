from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1.auth import get_current_user
from app.db.session import get_db
from app.models.knowledge_base import KnowledgeBase
from app.schemas.auth import CurrentUser
from app.schemas.kb import KBCreate, KBOut
from app.services.ragflow_client import RagflowClient, RagflowError

router = APIRouter(tags=["knowledge-bases"])


@router.get("/knowledge-bases", response_model=list[KBOut])
def list_kbs(
    db: Session = Depends(get_db), _: CurrentUser = Depends(get_current_user)
):
    return db.execute(
        select(KnowledgeBase).order_by(KnowledgeBase.created_at)
    ).scalars().all()


@router.post("/knowledge-bases", response_model=KBOut, status_code=201)
def create_kb(
    body: KBCreate,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
):
    client = RagflowClient()
    try:
        dataset_id = client.create_dataset(body.name)
    except RagflowError as e:
        raise HTTPException(
            status_code=502, detail=f"RAGFlow 不可用，无法创建知识库: {e}"
        )
    kb = KnowledgeBase(
        name=body.name,
        description=body.description,
        ragflow_dataset_id=dataset_id,
        ragflow_chat_id="",
    )
    db.add(kb)
    db.commit()
    db.refresh(kb)
    return kb


@router.get("/knowledge-bases/{kb_id}", response_model=KBOut)
def get_kb(
    kb_id: str,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
):
    kb = db.get(KnowledgeBase, kb_id)
    if kb is None:
        raise HTTPException(status_code=404, detail="知识库不存在")
    return kb


@router.delete("/knowledge-bases/{kb_id}", status_code=204)
def delete_kb(
    kb_id: str,
    db: Session = Depends(get_db),
    _: CurrentUser = Depends(get_current_user),
):
    kb = db.get(KnowledgeBase, kb_id)
    if kb is None:
        raise HTTPException(status_code=404, detail="知识库不存在")
    db.delete(kb)
    db.commit()