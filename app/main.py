from __future__ import annotations

import asyncio
import os
import tempfile
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from uuid import UUID, uuid4

import httpx
import yt_dlp
from fastapi import FastAPI, HTTPException, Request, Response, status
from pydantic import BaseModel, Field


YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
    "youtube-nocookie.com",
    "www.youtube-nocookie.com",
}


def _positive_int(name: str, default: int) -> int:
    raw_value = os.getenv(name, str(default))
    try:
        value = int(raw_value)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be an integer") from exc
    if value <= 0:
        raise RuntimeError(f"{name} must be greater than zero")
    return value


AUDIO_TTL_SECONDS = _positive_int("AUDIO_TTL_SECONDS", 300)
JOB_METADATA_TTL_SECONDS = _positive_int("JOB_METADATA_TTL_SECONDS", 3600)
MAX_PENDING_JOBS = _positive_int("MAX_PENDING_JOBS", 100)
DOWNLOAD_WORKERS = _positive_int("DOWNLOAD_WORKERS", 2)
MAX_AUDIO_BYTES = _positive_int("MAX_AUDIO_BYTES", 256 * 1024 * 1024)
MAX_STORED_AUDIO_BYTES = _positive_int("MAX_STORED_AUDIO_BYTES", 1024 * 1024 * 1024)
MAX_SOURCE_BYTES = _positive_int("MAX_SOURCE_BYTES", 512 * 1024 * 1024)
MAX_DURATION_SECONDS = _positive_int("MAX_DURATION_SECONDS", 4 * 60 * 60)
SOURCE_URL = "https://github.com/xilefmusics/ytd-service"


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def isoformat(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def validate_youtube_url(value: str) -> str:
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise HTTPException(status_code=422, detail="url must be an http(s) YouTube URL")
    if parsed.username or parsed.password or parsed.hostname.lower() not in YOUTUBE_HOSTS:
        raise HTTPException(status_code=422, detail="url must point to a supported YouTube host")
    return value


def validate_callback_url(value: str | None) -> str | None:
    if value is None:
        return None
    parsed = urlparse(value)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.fragment
    ):
        raise HTTPException(
            status_code=422,
            detail="callback_url must be an http(s) URL without credentials or a fragment",
        )
    return value


class CreateJobRequest(BaseModel):
    url: str = Field(min_length=1, max_length=2048)
    callback_url: str | None = Field(default=None, max_length=2048)


@dataclass(slots=True)
class Job:
    job_id: UUID
    url: str
    callback_url: str | None
    status: str
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    expires_at: datetime | None = None
    error: str | None = None
    callback_status: str | None = None
    audio: bytes | None = None

    def public_view(self) -> dict[str, Any]:
        view: dict[str, Any] = {
            "job_id": str(self.job_id),
            "status": self.status,
            "created_at": isoformat(self.created_at),
            "started_at": isoformat(self.started_at),
            "finished_at": isoformat(self.finished_at),
            "expires_at": isoformat(self.expires_at),
            "callback_status": self.callback_status,
        }
        if self.error:
            view["error"] = self.error
        if self.status == "completed":
            view["download_url"] = f"/jobs/{self.job_id}/download"
        return view


class JobService:
    def __init__(self) -> None:
        self.jobs: dict[UUID, Job] = {}
        self.queue: asyncio.Queue[UUID] = asyncio.Queue(maxsize=MAX_PENDING_JOBS)
        self.stored_audio_bytes = 0

    def discard_audio(self, job: Job) -> None:
        if job.audio is not None:
            self.stored_audio_bytes -= len(job.audio)
            job.audio = None

    def expire_if_needed(self, job: Job, now: datetime | None = None) -> None:
        now = now or utc_now()
        if job.status == "completed" and job.expires_at and now >= job.expires_at:
            self.discard_audio(job)
            job.status = "expired"

    def cleanup(self) -> None:
        now = utc_now()
        for job_id, job in list(self.jobs.items()):
            self.expire_if_needed(job, now)
            if job.finished_at and (now - job.finished_at).total_seconds() >= JOB_METADATA_TTL_SECONDS:
                self.discard_audio(job)
                self.jobs.pop(job_id, None)


def _download_mp3(url: str) -> bytes:
    """Download and convert a video in a temporary directory, then return its MP3 bytes."""
    with tempfile.TemporaryDirectory(prefix="ytd-", dir=os.getenv("DOWNLOAD_TMP_DIR", "/tmp")) as tmpdir:
        options: dict[str, Any] = {
            "format": "bestaudio/best",
            "outtmpl": str(Path(tmpdir) / "%(id)s.%(ext)s"),
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
            "socket_timeout": 30,
            "retries": 3,
            "fragment_retries": 3,
            "max_filesize": MAX_SOURCE_BYTES,
            "match_filter": lambda info, incomplete: (
                f"Video duration exceeds {MAX_DURATION_SECONDS} seconds"
                if info.get("duration") is not None and info["duration"] > MAX_DURATION_SECONDS
                else None
            ),
            "postprocessors": [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": "192",
                }
            ],
        }
        with yt_dlp.YoutubeDL(options) as downloader:
            info = downloader.extract_info(url, download=True)
            if not info:
                raise RuntimeError("The video could not be downloaded")
            prepared_path = Path(downloader.prepare_filename(info))
            mp3_path = prepared_path.with_suffix(".mp3")

        if not mp3_path.is_file():
            raise RuntimeError("MP3 conversion did not produce an output file")
        audio_size = mp3_path.stat().st_size
        if audio_size > MAX_AUDIO_BYTES:
            raise RuntimeError(f"Converted MP3 exceeds the {MAX_AUDIO_BYTES}-byte limit")
        return mp3_path.read_bytes()


async def notify_callback(job: Job) -> None:
    if not job.callback_url:
        return

    job.callback_status = "sending"
    event: dict[str, Any] = {
        "event": "download.finished",
        "job_id": str(job.job_id),
        "status": job.status,
        "status_url": f"/jobs/{job.job_id}",
    }
    if job.status == "completed":
        event["download_url"] = f"/jobs/{job.job_id}/download"
    if job.error:
        event["error"] = job.error

    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=False) as client:
            response = await client.post(job.callback_url, json=event)
            response.raise_for_status()
    except Exception:
        job.callback_status = "failed"
    else:
        job.callback_status = "delivered"


async def worker(service: JobService) -> None:
    while True:
        job_id = await service.queue.get()
        job = service.jobs.get(job_id)
        if job is None:
            service.queue.task_done()
            continue

        job.status = "downloading"
        job.started_at = utc_now()
        try:
            audio = await asyncio.to_thread(_download_mp3, job.url)
        except Exception as exc:
            message = " ".join(str(exc).split())
            job.status = "failed"
            job.error = (message or "Download failed")[:500]
            job.finished_at = utc_now()
        else:
            job.finished_at = utc_now()
            if service.stored_audio_bytes + len(audio) > MAX_STORED_AUDIO_BYTES:
                job.status = "failed"
                job.error = "In-memory audio capacity is full; retry later"
            else:
                job.audio = audio
                service.stored_audio_bytes += len(audio)
                job.status = "completed"
                job.expires_at = datetime.fromtimestamp(
                    job.finished_at.timestamp() + AUDIO_TTL_SECONDS,
                    timezone.utc,
                )

        try:
            await notify_callback(job)
        finally:
            service.queue.task_done()


async def cleanup_loop(service: JobService) -> None:
    while True:
        await asyncio.sleep(1)
        service.cleanup()


@asynccontextmanager
async def lifespan(app: FastAPI):
    service = JobService()
    app.state.job_service = service
    workers = [asyncio.create_task(worker(service)) for _ in range(DOWNLOAD_WORKERS)]
    cleaner = asyncio.create_task(cleanup_loop(service))
    try:
        yield
    finally:
        cleaner.cancel()
        for task in workers:
            task.cancel()
        await asyncio.gather(cleaner, *workers, return_exceptions=True)


app = FastAPI(
    title="YouTube MP3 Job Service",
    description=(
        "Asynchronous YouTube audio conversion with one-time downloads and expiring in-memory results. "
        f"Source code: [{SOURCE_URL}]({SOURCE_URL}) (AGPL-3.0)."
    ),
    version="0.1.0",
    lifespan=lifespan,
)


@app.middleware("http")
async def advertise_source(_request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Source-Code"] = SOURCE_URL
    return response


def get_service(request: Request) -> JobService:
    return request.app.state.job_service


@app.get("/")
async def index() -> dict[str, str]:
    return {
        "service": "YouTube MP3 Job Service",
        "source_url": SOURCE_URL,
        "license": "AGPL-3.0",
        "docs_url": "/docs",
    }


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/jobs", status_code=status.HTTP_202_ACCEPTED)
async def create_job(body: CreateJobRequest, request: Request) -> dict[str, Any]:
    url = validate_youtube_url(body.url)
    callback_url = validate_callback_url(body.callback_url)
    service = get_service(request)
    if service.queue.full():
        raise HTTPException(status_code=503, detail="The download queue is full; try again shortly")

    job_id = uuid4()
    job = Job(
        job_id=job_id,
        url=url,
        callback_url=callback_url,
        status="queued",
        created_at=utc_now(),
        callback_status="pending" if callback_url else None,
    )
    service.jobs[job_id] = job
    try:
        service.queue.put_nowait(job_id)
    except asyncio.QueueFull:
        service.jobs.pop(job_id, None)
        raise HTTPException(status_code=503, detail="The download queue is full; try again shortly")

    return {
        "job_id": str(job_id),
        "status": "queued",
        "status_url": f"/jobs/{job_id}",
        "download_url": f"/jobs/{job_id}/download",
    }


@app.get("/jobs/{job_id}")
async def get_job(job_id: UUID, request: Request) -> dict[str, Any]:
    service = get_service(request)
    job = service.jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    service.expire_if_needed(job)
    return job.public_view()


@app.get("/jobs/{job_id}/download")
async def download_job(job_id: UUID, request: Request) -> Response:
    service = get_service(request)
    job = service.jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    service.expire_if_needed(job)

    if job.status == "completed" and job.audio is not None:
        audio = job.audio
        service.discard_audio(job)
        job.status = "downloaded"
        return Response(
            content=audio,
            media_type="audio/mpeg",
            headers={
                "Content-Disposition": f'attachment; filename="{job.job_id}.mp3"',
                "Cache-Control": "no-store",
            },
        )
    if job.status in {"queued", "downloading"}:
        raise HTTPException(status_code=409, detail={"status": job.status})
    if job.status == "failed":
        raise HTTPException(status_code=409, detail={"status": job.status, "error": job.error})
    if job.status in {"downloaded", "expired"}:
        raise HTTPException(status_code=410, detail={"status": job.status})
    raise HTTPException(status_code=409, detail={"status": job.status})
