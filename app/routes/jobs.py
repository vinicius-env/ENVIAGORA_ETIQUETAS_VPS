import os
import uuid
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session
from .. import models
from ..config import get_settings
from ..database import get_db
from ..deps import get_api_key_user, get_current_user
from ..jobs import process_upload_job, save_uploaded_files
from ..schemas import JobOut

router = APIRouter(tags=["jobs"])
settings = get_settings()


def _create_job_and_queue(user: models.User, batch_name: str | None, files: list[UploadFile], db: Session):
    if len(files) > settings.max_upload_files:
        raise HTTPException(status_code=400, detail=f"Limite excedido. Máximo: {settings.max_upload_files} PDFs")
    raw_files: list[tuple[str, bytes]] = []
    for item in files:
        if not item.filename.lower().endswith(".pdf"):
            raise HTTPException(status_code=400, detail=f"Arquivo inválido: {item.filename}")
        content = item.file.read()
        raw_files.append((item.filename, content))
    job = models.UploadJob(
        id=str(uuid.uuid4()),
        original_batch_name=batch_name,
        status=models.JobStatus.queued,
        total_files=len(raw_files),
        created_by_user_id=user.id,
    )
    db.add(job)
    db.commit()
    save_uploaded_files(job.id, raw_files, db)
    process_upload_job.send(job.id)
    db.refresh(job)
    return job


@router.post("/jobs", response_model=JobOut)
def create_job(
    files: list[UploadFile] = File(...),
    batch_name: str | None = Form(default=None),
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return _create_job_and_queue(current_user, batch_name, files, db)


@router.get("/jobs", response_model=list[JobOut])
def list_jobs(current_user: models.User = Depends(get_current_user), db: Session = Depends(get_db)):
    query = db.query(models.UploadJob)
    if current_user.role != models.UserRole.admin:
        query = query.filter(models.UploadJob.created_by_user_id == current_user.id)
    return query.order_by(models.UploadJob.created_at.desc()).limit(50).all()


@router.get("/jobs/{job_id}", response_model=JobOut)
def get_job(job_id: str, current_user: models.User = Depends(get_current_user), db: Session = Depends(get_db)):
    query = db.query(models.UploadJob).filter(models.UploadJob.id == job_id)
    if current_user.role != models.UserRole.admin:
        query = query.filter(models.UploadJob.created_by_user_id == current_user.id)
    job = query.first()
    if not job:
        raise HTTPException(status_code=404, detail="Job não encontrado")
    return job


@router.get("/jobs/{job_id}/export")
def export_job(job_id: str, current_user: models.User = Depends(get_current_user), db: Session = Depends(get_db)):
    query = db.query(models.UploadJob).filter(models.UploadJob.id == job_id)
    if current_user.role != models.UserRole.admin:
        query = query.filter(models.UploadJob.created_by_user_id == current_user.id)
    job = query.first()
    if not job:
        raise HTTPException(status_code=404, detail="Job não encontrado")
    export_path = os.path.join(settings.export_dir, f"{job.id}.xlsx")
    if not os.path.exists(export_path):
        raise HTTPException(status_code=404, detail="Export ainda não disponível")
    return FileResponse(export_path, filename=f"job_{job.id}.xlsx")


api_router = APIRouter(prefix="/api/v1", tags=["public-api"])


@api_router.post("/jobs", response_model=JobOut)
def api_create_job(files: list[UploadFile] = File(...), batch_name: str | None = Form(default=None), api_user: models.User = Depends(get_api_key_user), db: Session = Depends(get_db)):
    return _create_job_and_queue(api_user, batch_name, files, db)


@api_router.get("/jobs/{job_id}", response_model=JobOut)
def api_get_job(job_id: str, api_user: models.User = Depends(get_api_key_user), db: Session = Depends(get_db)):
    query = db.query(models.UploadJob).filter(models.UploadJob.id == job_id)
    if api_user.role != models.UserRole.admin:
        query = query.filter(models.UploadJob.created_by_user_id == api_user.id)
    job = query.first()
    if not job:
        raise HTTPException(status_code=404, detail="Job não encontrado")
    return job
