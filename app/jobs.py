from __future__ import annotations

import io
import os
import uuid
from datetime import datetime
from pathlib import Path
from typing import Sequence

import pandas as pd
from dramatiq import actor
from sqlalchemy.orm import Session

from .config import get_settings
from .broker import redis_broker  # noqa: F401
from .database import SessionLocal
from .detector import process_batch
from .models import JobStatus, UploadJob, UploadedFile

settings = get_settings()
Path(settings.upload_dir).mkdir(parents=True, exist_ok=True)
Path(settings.export_dir).mkdir(parents=True, exist_ok=True)


@actor(queue_name="pdf_jobs", max_retries=0)
def process_upload_job(job_id: str) -> None:
    db: Session = SessionLocal()
    try:
        job = db.query(UploadJob).filter(UploadJob.id == job_id).first()
        if not job:
            return
        job.status = JobStatus.processing
        job.started_at = datetime.utcnow()
        db.add(job)
        db.commit()

        file_rows: Sequence[UploadedFile] = db.query(UploadedFile).filter(UploadedFile.job_id == job_id).all()
        batch: list[tuple[str, bytes]] = []
        for row in file_rows:
            with open(row.stored_path, "rb") as f:
                batch.append((row.id, f.read()))

        results = process_batch(batch, max_workers=settings.workers_hint)
        success = 0
        failed = 0
        for file_id, payload in results:
            row = db.query(UploadedFile).filter(UploadedFile.id == file_id).first()
            if not row:
                continue
            row.transportadora = payload.transportadora
            row.codigo_rastreio = payload.codigo_rastreio
            row.num_nf = payload.num_nf
            row.chave_acesso_nf = payload.chave_acesso_nf
            row.score = payload.score
            row.is_fake = payload.is_fake
            row.error_message = payload.error_message
            if payload.error_message:
                failed += 1
            else:
                success += 1
            job.processed_files += 1
            db.add(row)
            db.add(job)
            db.commit()

        job.success_files = success
        job.failed_files = failed
        job.status = JobStatus.done
        job.finished_at = datetime.utcnow()
        db.add(job)
        db.commit()

        export_path = os.path.join(settings.export_dir, f"{job.id}.xlsx")
        export_job_results(db, job_id, export_path)
    except Exception as exc:
        job = db.query(UploadJob).filter(UploadJob.id == job_id).first()
        if job:
            job.status = JobStatus.failed
            job.error_message = str(exc)
            job.finished_at = datetime.utcnow()
            db.add(job)
            db.commit()
        raise
    finally:
        db.close()


def save_uploaded_files(job_id: str, files: list[tuple[str, bytes]], db: Session) -> list[UploadedFile]:
    rows: list[UploadedFile] = []
    job_folder = Path(settings.upload_dir) / job_id
    job_folder.mkdir(parents=True, exist_ok=True)
    for filename, content in files:
        ext = Path(filename).suffix or ".pdf"
        unique_name = f"{uuid.uuid4()}{ext}"
        path = job_folder / unique_name
        path.write_bytes(content)
        row = UploadedFile(
            job_id=job_id,
            original_filename=filename,
            stored_path=str(path),
            file_size=len(content),
        )
        db.add(row)
        rows.append(row)
    db.commit()
    return rows


def export_job_results(db: Session, job_id: str, export_path: str) -> str:
    files = db.query(UploadedFile).filter(UploadedFile.job_id == job_id).all()
    data = [
        {
            "arquivo": f.original_filename,
            "transportadora": f.transportadora,
            "codigo_rastreio": f.codigo_rastreio,
            "num_nf": f.num_nf,
            "chave_acesso_nf": f.chave_acesso_nf,
            "score": f.score,
            "is_fake": f.is_fake,
            "erro": f.error_message,
        }
        for f in files
    ]
    df = pd.DataFrame(data)
    if df.empty:
        df = pd.DataFrame(columns=["arquivo", "transportadora", "codigo_rastreio", "num_nf", "chave_acesso_nf", "score", "is_fake", "erro"])
    out = io.BytesIO()
    with pd.ExcelWriter(out, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="etiquetas")
    Path(export_path).write_bytes(out.getvalue())
    return export_path
