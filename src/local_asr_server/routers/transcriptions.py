from __future__ import annotations

from local_asr_server.app_services import get_services

import asyncio
import json
import logging
import os
import time
from pathlib import Path
from typing import Any, Literal, Optional

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel, Field
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse

from local_asr_server.recordings import RecordingConflict, RecordingNotFound
from local_asr_server.transcription_jobs import (
    DIARIZATION_JOB_TYPE,
    TRANSCRIPTION_JOB_TYPE,
    VISUAL_INTELLIGENCE_JOB_TYPE,
    TranscriptionJob,
)
from local_asr_server.settings import load_settings
from local_asr_server.speaker_diarization_benchmark import (
    BENCHMARK_JOB_TYPE, run_benchmark, validate_options,
    public_benchmark_job, benchmark_timeline_window,
)
from local_asr_server.transcription_diarization_review import (
    REVIEW_JOB_TYPE, fingerprint, project_review,
)
from local_asr_server.speaker_review import (
    project_speaker_action, project_verified_speaker_links,
    speaker_audio_samples, speaker_timeline_window,
)
from local_asr_server.env import get_env_var
from local_asr_server.services.transcription_service import TranscriptionService
from local_asr_server.services.transcription_application import (
    SingleFileTranscriptionRequest,
    SingleFileTranscriptionUseCase,
)
from local_asr_server.transcriber import (
    str_to_bool,
    hash_audio_file,
    get_cached_result,
    transcribe_file_sync,
    transcribe_stream_generator,
    VAD_GUIDED_DEFAULT,
    VAD_POST_FILTER_DEFAULT,
)
from local_asr_server.schemas import (
    TranscribePathRequest,
    TranscribeRecordingRequest,
    TranscriptionJobRequest,
    DiarizationJobRequest,
    MergeTranscriptionsRequest,
    AnalysisPipelineRequest,
)
from local_asr_server.routers.helpers import _build_projects
from local_asr_server.routers.project_reads import project_summaries, _project_overview_items
from local_asr_server.read_projections import compact_recordings
from local_asr_server.asr_provider import ASR_PROVIDER_LOCAL
from local_asr_server.transcription_diarization import (
    DIARIZATION_PROVIDER_DISABLED,
    DIARIZATION_PROVIDERS,
)

logger = logging.getLogger("uvicorn.error")

router = APIRouter()


class SpeakerNamesRequest(BaseModel):
    names: dict[str, str] = Field(default_factory=dict)


class ReviewedDiarizationUndoRequest(BaseModel):
    revision_id: str


class SpeakerReviewActionRequest(BaseModel):
    action: Literal["rename", "confirm", "merge", "exclude", "restore", "reassign_turn"]
    cluster: str = Field(min_length=1, max_length=160)
    target: str | None = Field(default=None, max_length=160)
    name: str | None = Field(default=None, max_length=120)
    segment_id: int | None = Field(default=None, ge=0)
    expected_fingerprint: str = Field(min_length=64, max_length=64)


class DiarizationBenchmarkRequest(BaseModel):
    engines: list[Literal["community-1", "nemotron3-fast128", "nemotron3-compact"]] = Field(
        default_factory=lambda: ["community-1", "nemotron3-fast128", "nemotron3-compact"],
        min_length=2, max_length=3,
    )
    scope: Literal["sample", "full", "range"] = "sample"
    start_seconds: Optional[float] = None
    end_seconds: Optional[float] = None


def _get_transcribe_file_sync():
    import sys
    server_mod = sys.modules.get("local_asr_server.server")
    if server_mod and hasattr(server_mod, "transcribe_file_sync"):
        return server_mod.transcribe_file_sync
    return transcribe_file_sync


def _transcribe_file(app: Any, **kwargs: Any) -> dict[str, Any]:
    patched_transcriber = _get_transcribe_file_sync()
    if patched_transcriber is not transcribe_file_sync:
        return patched_transcriber(**kwargs)
    service = getattr(app.state, "transcription_service", None)
    if service is not None:
        return service.transcribe_file(**kwargs)
    return transcribe_file_sync(**kwargs)


def _transcribe_audio_file_with_cache(app: Any, audio_path: Path, **options: Any) -> dict[str, Any]:
    service = getattr(getattr(app, "state", None), "transcription_service", None)
    service = service or TranscriptionService()
    return service.transcribe_cached(
        audio_path,
        engine=lambda **kwargs: _transcribe_file(app, **kwargs),
        **options,
    )


def _normalize_diarization_provider(provider: str | None) -> str:
    selected = str(provider or DIARIZATION_PROVIDER_DISABLED).strip().lower()
    if selected == DIARIZATION_PROVIDER_DISABLED:
        return selected
    if selected not in DIARIZATION_PROVIDERS:
        raise ValueError(f"Unsupported diarization provider: {provider}")
    return selected


def run_recording_transcription(
    app: Any,
    recording_id: str,
    body: TranscribeRecordingRequest,
    job: TranscriptionJob | None = None,
) -> dict:
    service: TranscriptionService = get_services(app).transcription
    return service.transcribe_recording(
        app,
        recording_id,
        body,
        job,
        engine=lambda **kwargs: _transcribe_file(app, **kwargs),
    )


def _maybe_start_meeting_pipeline(app: Any, recording_id: str, transcription_id: str | None) -> dict[str, Any] | None:
    settings = load_settings()
    if not settings.get("meeting_auto_analysis"):
        return None
    pipeline_id = settings.get("meeting_default_pipeline") or "meeting_default"
    try:
        return get_services(app).analysis_jobs.create_pipeline(
            AnalysisPipelineRequest(
                recording_id=recording_id,
                transcription_id=transcription_id,
                pipeline_id=pipeline_id,
                source_ids=[item for item in [recording_id, transcription_id] if item],
            )
        )
    except Exception as exc:
        logger.warning("Failed to start meeting analysis pipeline for %s: %s", recording_id, exc)
        return {"status": "failed", "error": str(exc)[:500], "pipeline_id": pipeline_id}


@router.get("/v1/transcription/source-data")
def transcription_source_data(request: Request, limit: int = 100, compact: bool = False, include_recordings: bool = True):
    services = get_services(request.app)
    if compact:
        recordings = []
        projects = project_summaries(services.catalog) if include_recordings else {"items": []}
        if include_recordings:
            with services.catalog.connection() as conn:
                ids = [row["id"] for row in conn.execute(
                    "SELECT id FROM recordings WHERE (archived_at IS NULL OR archived_at = '') ORDER BY created_at DESC, id DESC LIMIT ?",
                    (max(1, min(limit, 100)),),
                )]
            by_id = compact_recordings(services.catalog, ids)
            recordings = [by_id[recording_id] for recording_id in ids if recording_id in by_id]
            by_project = {project["name"]: {**project, "items": []} for project in projects["items"]}
            for item in _project_overview_items(services, recordings):
                rec = item["recording"]
                name = (rec.get("project_name") or "").strip() or "Senza progetto"
                transcript = item["transcription"]
                by_project.setdefault(name, {"name": name, "is_unassigned": name == "Senza progetto", "items": []})["items"].append({
                    "recording": {"id": rec["id"]},
                    "transcription": {"id": transcript["id"], "merged_sources": transcript.get("merged_sources")} if transcript else None,
                    "analysis": bool(item["analysis"]),
                })
            projects = {"items": list(by_project.values())}
    else:
        recordings = services.recordings.list(limit=max(1, min(limit, 200)))
        projects = _build_projects(request.app)
    settings = load_settings()
    return {
        "recordings": recordings,
        "recordings_count": len(recordings),
        "projects": projects["items"],
        "settings": {
            "recordings_dir": settings.get("recordings_dir", ""),
            "default_model": settings.get("default_model", ""),
            "default_language": settings.get("default_language", "it"),
            "default_task": settings.get("default_task", "transcribe"),
            "default_word_timestamps": settings.get("default_word_timestamps", False),
            "default_condition_on_previous": settings.get("default_condition_on_previous", False),
            "asr_provider": settings.get("asr_provider", ASR_PROVIDER_LOCAL),
            "speechmatics_region": settings.get("speechmatics_region", ""),
            "speechmatics_model": settings.get("speechmatics_model", ""),
            "speechmatics_diarization": settings.get("speechmatics_diarization", "none"),
            "speechmatics_api_key_configured": bool(
                settings.get("speechmatics_api_key") or get_env_var("SPEECHMATICS_API_KEY")
            ),
            "speaker_diarization_enabled": bool(settings.get("speaker_diarization_enabled")),
            "visual_intelligence_enabled": bool(settings.get("visual_intelligence_enabled")),
        },
    }


@router.post("/v1/audio/transcriptions")
async def transcribe_upload(
    request: Request,
    file: UploadFile = File(...),
    model: Optional[str] = Form(None),
    language: Optional[str] = Form("it"),
    task: str = Form("transcribe"),
    response_format: str = Form("json"),
    word_timestamps: str = Form("false"),
    initial_prompt: Optional[str] = Form(None),
    temperature: Optional[float] = Form(None),
    condition_on_previous_text: str = Form("false"),
    verbose: Optional[str] = Form(None),
    stream: str = Form("false"),
    recording_id: Optional[str] = Form(None),
    vad_guided: str = Form(str(VAD_GUIDED_DEFAULT).lower()),
    vad_post_filter: str = Form(str(VAD_POST_FILTER_DEFAULT).lower()),
    asr_provider: Optional[str] = Form(None),
    speechmatics_region: Optional[str] = Form(None),
    speechmatics_model: Optional[str] = Form(None),
    speechmatics_diarization: Optional[str] = Form(None),
    diarization_provider: Optional[str] = Form(None),
):
    started_at = time.perf_counter()
    is_streaming = str_to_bool(stream)
    settings = load_settings()
    provider, provider_model, provider_options, public_options = TranscriptionService.resolve_asr(
        settings,
        provider=asr_provider,
        model=model or request.app.state.default_model,
        speechmatics_region=speechmatics_region,
        speechmatics_model=speechmatics_model,
        speechmatics_diarization=speechmatics_diarization,
    )
    target_model = provider_model or model or request.app.state.default_model
    selected_diarization_provider = _normalize_diarization_provider(diarization_provider)
    application_request = SingleFileTranscriptionRequest(
        model=target_model,
        language=language,
        task=task,
        word_timestamps=str_to_bool(word_timestamps),
        initial_prompt=initial_prompt,
        temperature=temperature,
        condition_on_previous_text=str_to_bool(condition_on_previous_text, False),
        verbose=None if verbose is None else str_to_bool(verbose),
        vad_guided=str_to_bool(vad_guided, VAD_GUIDED_DEFAULT),
        vad_post_filter=str_to_bool(vad_post_filter, VAD_POST_FILTER_DEFAULT),
        asr_provider=provider,
        provider_options=provider_options,
        public_provider_options=public_options,
        diarization_provider=selected_diarization_provider,
        diarization_region=speechmatics_region,
        diarization_model=speechmatics_model,
    )
    use_case = SingleFileTranscriptionUseCase(get_services(request.app).transcription)

    logger.info(
        "[/v1/audio/transcriptions] Received upload request. File: %r, Size: %s bytes, "
        "Model: %r, Stream: %s",
        file.filename,
        file.size if file.size else "unknown",
        target_model,
        is_streaming,
    )

    suffix = Path(file.filename or "audio").suffix or ".audio"
    try:
        with tempfile_NamedTemporaryFile_patch(suffix=suffix, cleanup=not is_streaming) as tmp_path:
            audio_path = Path(tmp_path)
            audio_path.write_bytes(await file.read())
            logger.info(
                "[/v1/audio/transcriptions] Saved uploaded file to temporary path: %s",
                audio_path,
            )
            cache_key = use_case.cache_key(audio_path, application_request)
            engine = lambda **kwargs: _transcribe_file(request.app, **kwargs)

            if is_streaming and get_cached_result(cache_key) is not None:
                cached_res = use_case.run(
                    request.app,
                    audio_path,
                    application_request,
                    audio_filename=file.filename,
                    recording_id=recording_id,
                    engine=engine,
                    started_at=started_at,
                )

                async def cached_event_generator():
                    try:
                        yield json.dumps({
                            "type": "progress",
                            "step": "loading_model",
                            "message": "Caricamento risultato della trascrizione da cache locale...",
                        }) + "\n"
                        await asyncio.sleep(0.5)
                        yield json.dumps({"type": "completed", "data": cached_res}) + "\n"
                    finally:
                        audio_path.unlink(missing_ok=True)

                return StreamingResponse(
                    cached_event_generator(),
                    media_type="application/x-ndjson",
                )

            if is_streaming:
                if provider != ASR_PROVIDER_LOCAL:
                    async def cloud_event_generator():
                        try:
                            from local_asr_server.runtime.asr_progress import TrackProgress
                            tracker = TrackProgress({"id": "file", "label": file.filename or "Audio"}, 0, 1, None)
                            _, detail = tracker.update({"phase": "remote_processing"})
                            yield json.dumps({
                                "type": "progress",
                                "step": "transcribing",
                                "progress_detail": detail,
                            }) + "\n"
                            payload = await asyncio.to_thread(
                                use_case.run,
                                request.app,
                                audio_path,
                                application_request,
                                audio_filename=file.filename,
                                recording_id=recording_id,
                                engine=engine,
                                started_at=started_at,
                            )
                            yield json.dumps({"type": "completed", "data": payload}) + "\n"
                        except Exception as exc:
                            yield json.dumps({"type": "error", "error": str(exc)}) + "\n"
                        finally:
                            audio_path.unlink(missing_ok=True)

                    return StreamingResponse(
                        cloud_event_generator(),
                        media_type="application/x-ndjson",
                    )

                async def event_generator_wrapper():
                    try:
                        async for event in transcribe_stream_generator(
                            audio_path=tmp_path,
                            model=target_model,
                            language=language,
                            task=task,
                            word_timestamps=word_timestamps,
                            initial_prompt=initial_prompt,
                            temperature=temperature,
                            condition_on_previous_text=condition_on_previous_text,
                            cache_key=cache_key,
                            audio_filename=file.filename,
                            recording_id=recording_id,
                            transcription_store=get_services(request.app).transcriptions,
                            started_at=started_at,
                            vad_guided=vad_guided,
                            vad_post_filter=vad_post_filter,
                            asr_provider=provider,
                            backend=TranscriptionService.backend(provider, target_model),
                            provider_options=public_options,
                            payload_postprocessor=(
                                lambda source_path, payload: SingleFileTranscriptionUseCase.apply_initial_diarization(
                                    request.app,
                                    source_path,
                                    payload,
                                    provider=selected_diarization_provider,
                                    speechmatics_region=speechmatics_region,
                                    speechmatics_model=speechmatics_model,
                                )
                            ) if selected_diarization_provider != DIARIZATION_PROVIDER_DISABLED else None,
                        ):
                            yield event
                    finally:
                        audio_path.unlink(missing_ok=True)

                return StreamingResponse(
                    event_generator_wrapper(),
                    media_type="application/x-ndjson",
                )

            payload = use_case.run(
                request.app,
                audio_path,
                application_request,
                audio_filename=file.filename,
                recording_id=recording_id,
                engine=engine,
                started_at=started_at,
            )
            if response_format == "text":
                return PlainTextResponse(payload["text"])
            if response_format == "verbose_json":
                return JSONResponse(payload)
            return JSONResponse({"text": payload["text"]})
    except Exception as exc:
        if is_streaming and "tmp_path" in locals():
            Path(tmp_path).unlink(missing_ok=True)
        logger.error(
            "[/v1/audio/transcriptions] Request failed: %s",
            exc,
            exc_info=True,
        )
        raise HTTPException(
            status_code=500,
            detail=f"Transcription failed: {exc}",
        ) from exc


@router.post("/v1/audio/transcriptions/path")
def transcribe_path(request: Request, body: TranscribePathRequest):
    started_at = time.perf_counter()
    settings = load_settings()
    provider, provider_model, provider_options, public_options = TranscriptionService.resolve_asr(
        settings,
        provider=body.asr_provider,
        model=body.model or request.app.state.default_model,
        speechmatics_region=body.speechmatics_region,
        speechmatics_model=body.speechmatics_model,
        speechmatics_diarization=body.speechmatics_diarization,
    )
    target_model = provider_model or body.model or request.app.state.default_model
    selected_diarization_provider = _normalize_diarization_provider(body.diarization_provider)

    audio_path = Path(body.file).expanduser()
    logger.info(f"[/v1/audio/transcriptions/path] Received request for file: '{audio_path}', Model: '{target_model}'")

    if not audio_path.exists():
        logger.error(f"[/v1/audio/transcriptions/path] File not found: '{audio_path}'")
        raise HTTPException(
            status_code=404,
            detail=f"Audio file not found: {audio_path}",
        )

    try:
        result = _transcribe_audio_file_with_cache(
            request.app,
            audio_path,
            model=target_model,
            language=body.language,
            task=body.task,
            word_timestamps=body.word_timestamps,
            initial_prompt=body.initial_prompt,
            temperature=body.temperature,
            condition_on_previous_text=body.condition_on_previous_text,
            verbose=body.verbose,
            vad_guided=body.vad_guided,
            vad_post_filter=body.vad_post_filter,
            asr_provider=provider,
            provider_options=provider_options,
        )

        elapsed = time.perf_counter() - started_at
        logger.info(f"[/v1/audio/transcriptions/path] Finished processing. Time taken: {elapsed:.2f} seconds")

        payload = {
            "text": result.get("text", ""),
            "language": result.get("language", body.language),
            "segments": result.get("segments", []),
            "metadata": result.get("metadata", {}),
            "model": result.get("model", target_model),
            "backend": result.get("backend", TranscriptionService.backend(provider, target_model)),
            "asr_provider": provider,
            "provider_options": public_options,
            "stats": {
                "time_total_seconds": elapsed,
                **TranscriptionService.payload_metadata(provider, target_model, public_options),
            },
        }
        payload = SingleFileTranscriptionUseCase.apply_initial_diarization(
            request.app,
            audio_path,
            payload,
            provider=selected_diarization_provider,
            speechmatics_region=body.speechmatics_region,
            speechmatics_model=body.speechmatics_model,
        )

        saved_meta = get_services(request.app).transcriptions.save(payload, audio_filename=audio_path.name)
        payload["saved_id"] = saved_meta["id"]
        payload["saved_file_path"] = str(get_services(request.app).transcriptions.root)

        if body.response_format == "text":
            return PlainTextResponse(payload["text"])

        if body.response_format == "verbose_json":
            return JSONResponse(payload)

        return JSONResponse({"text": payload["text"]})

    except Exception as exc:
        logger.error(f"[/v1/audio/transcriptions/path] Transcription failed: {exc}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"Transcription failed: {exc}",
        ) from exc


@router.post("/v1/recordings/{recording_id}/transcriptions")
def transcribe_recording(recording_id: str, request: Request, body: TranscribeRecordingRequest):
    try:
        payload = run_recording_transcription(request.app, recording_id, body)
        pipeline = _maybe_start_meeting_pipeline(request.app, recording_id, payload.get("saved_id"))
        if pipeline:
            payload["analysis_pipeline"] = pipeline
        if body.response_format == "text":
            return PlainTextResponse(payload["text"])
        return JSONResponse(payload)
    except RecordingNotFound as exc:
        raise HTTPException(status_code=404, detail="Recording not found") from exc
    except RecordingConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        logger.error(f"[/v1/recordings/{recording_id}/transcriptions] Transcription failed: {exc}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Transcription failed: {exc}") from exc


@router.post("/v1/recordings/{recording_id}/transcription-jobs", status_code=202)
def create_transcription_job(recording_id: str, request: Request, body: TranscriptionJobRequest):
    try:
        get_services(request.app).recordings.get(recording_id, include_result=False)
    except RecordingNotFound as exc:
        raise HTTPException(status_code=404, detail="Recording not found") from exc

    def runner(job: TranscriptionJob) -> dict[str, Any]:
        payload = run_recording_transcription(request.app, recording_id, body, job)
        pipeline = _maybe_start_meeting_pipeline(request.app, recording_id, payload.get("saved_id"))
        if pipeline:
            payload["analysis_pipeline"] = pipeline
        return payload

    return get_services(request.app).transcription_jobs.create(
        recording_id,
        runner,
        payload={
            "recording_id": recording_id,
            "visual_intelligence_enabled": body.visual_intelligence_enabled,
        },
    )


@router.post("/v1/recordings/{recording_id}/diarization-benchmarks", status_code=202)
def create_diarization_benchmark(
    recording_id: str, request: Request, body: DiarizationBenchmarkRequest,
):
    try:
        validate_options(
            body.engines, body.scope, start_seconds=body.start_seconds,
            end_seconds=body.end_seconds,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    services = get_services(request.app)
    try:
        recording = services.recordings.get(recording_id, include_result=False)
        if recording.get("status") in {"recording", "finalizing", "recoverable", "interrupted"}:
            raise RecordingConflict("Finish the recording before comparing speakers")
        services.recordings.diarization_track(recording_id)
    except RecordingNotFound as exc:
        raise HTTPException(status_code=404, detail="Recording not found") from exc
    except RecordingConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    existing = services.transcription_jobs.list(
        job_type=BENCHMARK_JOB_TYPE, scope_type="recording", scope_id=recording_id, limit=10,
    )
    active = next((item for item in existing if item["status"] not in {
        "completed", "failed", "cancelled", "interrupted",
    }), None)
    if active:
        raise HTTPException(status_code=409, detail="A comparison is already running for this meeting")

    def runner(job: TranscriptionJob) -> dict[str, Any]:
        def progress(percent: int, step: str, detail: dict[str, Any]) -> None:
            services.transcription_jobs.update_progress(
                job.id, "running", percent, step, event_payload=detail,
            )

        return run_benchmark(
            services.recordings, recording_id, engines=list(body.engines), scope=body.scope,
            start_seconds=body.start_seconds, end_seconds=body.end_seconds,
            cancel_requested=lambda: job.cancel_requested,
            on_progress=progress,
        )

    return services.transcription_jobs.create(
        recording_id, runner, job_type=BENCHMARK_JOB_TYPE,
        scope_type="recording", scope_id=recording_id,
        payload={
            "recording_id": recording_id, "engines": list(body.engines),
            "scope": body.scope, "start_seconds": body.start_seconds,
            "end_seconds": body.end_seconds,
        },
    )


@router.get("/v1/recordings/{recording_id}/diarization-benchmarks")
def list_diarization_benchmarks(recording_id: str, request: Request):
    try:
        get_services(request.app).recordings.get(recording_id, include_result=False)
    except RecordingNotFound as exc:
        raise HTTPException(status_code=404, detail="Recording not found") from exc
    return {"items": [public_benchmark_job(job) for job in get_services(request.app).transcription_jobs.list(
        job_type=BENCHMARK_JOB_TYPE, scope_type="recording", scope_id=recording_id, limit=10,
    )]}


@router.get("/v1/recordings/{recording_id}/diarization-benchmarks/{job_id}/timeline")
def get_diarization_benchmark_timeline(
    recording_id: str, job_id: str, request: Request,
    start_seconds: float = Query(ge=0), end_seconds: float = Query(gt=0),
):
    services = get_services(request.app)
    try:
        services.recordings.get(recording_id, include_result=False)
    except RecordingNotFound as exc:
        raise HTTPException(status_code=404, detail="Recording not found") from exc
    job = services.transcription_jobs.get(job_id)
    if not job or job.get("type") != BENCHMARK_JOB_TYPE or job.get("scope_id") != recording_id:
        raise HTTPException(status_code=404, detail="Benchmark not found for this recording")
    if job.get("status") != "completed":
        raise HTTPException(status_code=409, detail="Benchmark is not completed")
    try:
        return benchmark_timeline_window(
            job, start_seconds=start_seconds, end_seconds=end_seconds,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/v1/activities")
def list_activities(request: Request, recent_limit: int = Query(default=30, ge=1, le=100)):
    arbiter = request.app.state.heavy_workload_arbiter.snapshot()
    return {
        "items": get_services(request.app).jobs.activity_summaries(recent_limit=recent_limit),
        "capture_blocked": bool(arbiter["capture_reservation"]["active"]),
        "active_count": arbiter["active_count"],
        "queue_depth": arbiter["queue_depth"],
    }


@router.get("/v1/jobs")
def list_jobs(
    request: Request,
    type: str | None = Query(default=None),
    scope_type: str | None = Query(default=None),
    scope_id: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
):
    return {
        "items": get_services(request.app).transcription_jobs.list(
            job_type=type,
            scope_type=scope_type,
            scope_id=scope_id,
            limit=limit,
        )
    }


def _transcription_review_context(transcription_id: str, app: Any, *, require_segments: bool = True):
    services = get_services(app)
    try:
        transcription = services.transcriptions.get(transcription_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Transcription not found") from exc
    if not transcription.get("recording_id") or transcription.get("merged_sources"):
        raise HTTPException(status_code=409, detail="Review requires an unmerged saved meeting")
    if require_segments and not transcription.get("segments"):
        raise HTTPException(status_code=409, detail="Review requires a timed transcription")
    return services, transcription


def _completed_review_job(transcription_id: str, job_id: str, app: Any):
    services, transcription = _transcription_review_context(transcription_id, app)
    job = services.transcription_jobs.get(job_id)
    if not job or job.get("type") != REVIEW_JOB_TYPE or job.get("scope_id") != transcription_id:
        raise HTTPException(status_code=404, detail="Speaker review not found for this transcription")
    if job.get("status") != "completed":
        raise HTTPException(status_code=409, detail="Speaker review has not completed")
    if job.get("recording_id") != transcription.get("recording_id"):
        raise HTTPException(status_code=404, detail="Speaker review belongs to another meeting")
    return services, transcription, job


@router.get("/v1/transcriptions/{transcription_id}/speaker-review")
def get_speaker_review(transcription_id: str, request: Request):
    services, transcription = _transcription_review_context(
        transcription_id, request.app, require_segments=False,
    )
    return {
        "fingerprint": fingerprint(transcription),
        "undo": services.transcriptions.reviewed_diarization_undo(transcription_id),
    }


@router.get("/v1/transcriptions/{transcription_id}/speaker-review/samples")
def get_speaker_review_samples(transcription_id: str, request: Request):
    services, transcription = _transcription_review_context(
        transcription_id, request.app, require_segments=False,
    )
    try:
        return speaker_audio_samples(transcription, services.recordings)
    except RecordingNotFound as exc:
        raise HTTPException(status_code=404, detail="Recording not found") from exc
    except (RecordingConflict, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/v1/transcriptions/{transcription_id}/speaker-review/timeline")
def get_speaker_review_timeline(
    transcription_id: str, request: Request,
    start: float = Query(default=0.0, ge=0),
    end: float = Query(default=300.0, gt=0),
):
    services, transcription = _transcription_review_context(
        transcription_id, request.app, require_segments=False,
    )
    diarization = (transcription.get("speaker_diarization")
                   or (transcription.get("stats") or {}).get("speaker_diarization") or {})
    job_id = str(diarization.get("applied_review_job_id") or "")
    review_job = services.transcription_jobs.get(job_id) if (
        diarization.get("source") == "reviewed_meeting" and job_id
    ) else None
    try:
        return speaker_timeline_window(
            transcription, services.recordings, start_seconds=start, end_seconds=end,
            review_job=review_job,
        )
    except RecordingNotFound as exc:
        raise HTTPException(status_code=404, detail="Recording not found") from exc
    except (RecordingConflict, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


def _speaker_review_response(request: Request, transcription_id: str, result: dict[str, Any]) -> dict[str, Any]:
    if request.headers.get("x-closedroom-turn-index") != "1":
        return result
    from local_asr_server.transcript_turn_index import transcription_projection
    return {**result, "transcription": transcription_projection(get_services(request.app).catalog, transcription_id)}


@router.post("/v1/transcriptions/{transcription_id}/speaker-review/auto-link")
def auto_link_verified_speakers(transcription_id: str, request: Request):
    """Idempotent local reconciliation; no inference or remote processing.

    The timeline endpoint's provenance rules remain the sole authority for
    native intervals. Only a verified match can create an undoable revision.
    """
    if request.headers.get("x-closedroom-turn-index") == "1":
        from local_asr_server.transcript_turn_index import transcription_projection
        services = get_services(request.app)
        try:
            projection = transcription_projection(services.catalog, transcription_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Transcription not found") from exc
        if not projection.get("recording_id") or projection.get("merged_sources"):
            raise HTTPException(status_code=409, detail="Review requires an unmerged saved meeting")
        info = projection["turn_index"]
        if services.transcriptions.reviewed_diarization_undo(transcription_id):
            return {"status": "undo_pending", "linked_segments": 0}
        if not info["has_timed_text"]:
            return {"status": "no_timed_text", "linked_segments": 0}
        if not info["has_verified_diarization"]:
            return {"status": "no_verified_diarization", "linked_segments": 0}
    services, transcription = _transcription_review_context(
        transcription_id, request.app, require_segments=False,
    )
    if services.transcriptions.reviewed_diarization_undo(transcription_id):
        return {"status": "undo_pending", "linked_segments": 0}
    if not any(str(item.get("text") or "").strip()
               for item in transcription.get("segments") or []):
        return {"status": "no_timed_text", "linked_segments": 0}
    diarization = (transcription.get("speaker_diarization")
                   or (transcription.get("stats") or {}).get("speaker_diarization") or {})
    if diarization.get("status") != "completed" or not diarization.get("clusters_by_track"):
        return {"status": "no_verified_diarization", "linked_segments": 0}
    job_id = str(diarization.get("applied_review_job_id") or "")
    review_job = services.transcription_jobs.get(job_id) if (
        diarization.get("source") == "reviewed_meeting" and job_id
    ) else None
    try:
        timeline = speaker_timeline_window(
            transcription, services.recordings,
            start_seconds=0, end_seconds=28800,
            review_job=review_job,
        )
        candidate, status, linked = project_verified_speaker_links(transcription, timeline)
        if candidate is None:
            return {"status": status, "linked_segments": 0}
        committed = services.transcriptions.apply_reviewed_diarization(
            transcription_id, candidate=candidate,
            expected_fingerprint=fingerprint(transcription),
            preserve_raw_text=True,
        )
        return _speaker_review_response(request, transcription_id, {"status": "linked", "linked_segments": linked, **committed})
    except (RecordingConflict, ValueError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RecordingNotFound as exc:
        raise HTTPException(status_code=404, detail="Recording not found") from exc


@router.post("/v1/transcriptions/{transcription_id}/speaker-review")
def commit_speaker_review(
    transcription_id: str, body: SpeakerReviewActionRequest, request: Request,
):
    services, transcription = _transcription_review_context(
        transcription_id, request.app, require_segments=False,
    )
    if fingerprint(transcription) != body.expected_fingerprint:
        raise HTTPException(
            status_code=409, detail="Speaker review is stale; reload the meeting before editing",
        )
    try:
        candidate = project_speaker_action(
            transcription, action=body.action, cluster=body.cluster,
            target=body.target, name=body.name, segment_id=body.segment_id,
        )
        result = services.transcriptions.apply_reviewed_diarization(
            transcription_id,
            candidate=candidate,
            expected_fingerprint=body.expected_fingerprint,
            preserve_raw_text=True,
        )
        return _speaker_review_response(request, transcription_id, result)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/v1/transcriptions/{transcription_id}/speaker-review/undo")
def undo_speaker_review(
    transcription_id: str, body: ReviewedDiarizationUndoRequest, request: Request,
):
    services, _ = _transcription_review_context(
        transcription_id, request.app, require_segments=False,
    )
    try:
        result = {
            "transcription": services.transcriptions.undo_reviewed_diarization(
                transcription_id, body.revision_id,
            ),
        }
        return _speaker_review_response(request, transcription_id, result)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/v1/transcriptions/{transcription_id}/diarization-reviews", status_code=202)
def start_community_review(transcription_id: str, request: Request):
    services, transcription = _transcription_review_context(transcription_id, request.app)
    recording_id = str(transcription["recording_id"])
    try:
        recording = services.recordings.get(recording_id, include_result=False)
        if recording.get("status") in {"recording", "finalizing", "recoverable", "interrupted"}:
            raise RecordingConflict("Finish the recording before reviewing speaker labels")
        services.recordings.diarization_track(recording_id)
    except RecordingNotFound as exc:
        raise HTTPException(status_code=404, detail="Recording not found") from exc
    except RecordingConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    # A staged result is scoped to its exact transcription and checks for
    # concurrent modifications at both preview and explicit apply time.
    pending = services.transcription_jobs.list(
        job_type=REVIEW_JOB_TYPE, scope_type="transcription", scope_id=transcription_id, limit=10,
    )
    if any(item["status"] not in {"completed", "failed", "cancelled", "interrupted"} for item in pending):
        raise HTTPException(status_code=409, detail="A speaker review is already running")
    source_fingerprint = fingerprint(transcription)

    def runner(job: TranscriptionJob) -> dict[str, Any]:
        def progress(percent: int, step: str, detail: dict[str, Any]) -> None:
            services.transcription_jobs.update_progress(
                job.id, "running", percent, step, event_payload=detail,
            )

        result = run_benchmark(
            services.recordings, recording_id, engines=["community-1"], scope="full",
            cancel_requested=lambda: job.cancel_requested, on_progress=progress,
            allow_single=True,
        )
        result["transcription_fingerprint"] = source_fingerprint
        return result

    return public_benchmark_job(services.transcription_jobs.create(
        recording_id, runner, job_type=REVIEW_JOB_TYPE,
        scope_type="transcription", scope_id=transcription_id,
        payload={"recording_id": recording_id, "transcription_id": transcription_id,
                 "engine": "fluidaudio-community-1"},
    ))


@router.get("/v1/transcriptions/{transcription_id}/diarization-reviews")
def list_community_reviews(transcription_id: str, request: Request):
    services, _ = _transcription_review_context(transcription_id, request.app)
    jobs = services.transcription_jobs.list(
        job_type=REVIEW_JOB_TYPE, scope_type="transcription", scope_id=transcription_id, limit=5,
    )
    return {
        "items": [public_benchmark_job(job) for job in jobs],
        "undo": services.transcriptions.reviewed_diarization_undo(transcription_id),
    }


@router.get("/v1/transcriptions/{transcription_id}/diarization-reviews/{job_id}/preview")
def preview_community_review(transcription_id: str, job_id: str, request: Request):
    _, transcription, job = _completed_review_job(transcription_id, job_id, request.app)
    try:
        projected = project_review(transcription, job)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {key: value for key, value in projected.items() if key != "candidate"}


@router.post("/v1/transcriptions/{transcription_id}/diarization-reviews/{job_id}/apply")
def apply_community_review(transcription_id: str, job_id: str, request: Request):
    services, transcription, job = _completed_review_job(transcription_id, job_id, request.app)
    try:
        projection = project_review(transcription, job)
        return services.transcriptions.apply_reviewed_diarization(
            transcription_id, candidate=projection["candidate"],
            expected_fingerprint=job["result"]["transcription_fingerprint"],
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/v1/transcriptions/{transcription_id}/diarization-reviews/undo")
def undo_community_review(transcription_id: str, request: Request, body: ReviewedDiarizationUndoRequest):
    services, _ = _transcription_review_context(transcription_id, request.app)
    try:
        return {"transcription": services.transcriptions.undo_reviewed_diarization(
            transcription_id, body.revision_id,
        )}
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/v1/transcriptions/{transcription_id}/diarization-jobs", status_code=202)
def create_diarization_job(
    transcription_id: str,
    request: Request,
    body: DiarizationJobRequest,
):
    try:
        transcription = get_services(request.app).transcriptions.get(transcription_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Transcription not found") from exc
    recording_id = str(transcription.get("recording_id") or "")
    if not recording_id:
        raise HTTPException(
            status_code=400,
            detail="Only transcriptions linked to a recording can be re-diarized",
        )
    try:
        get_services(request.app).recordings.get(recording_id, include_result=False)
    except RecordingNotFound as exc:
        raise HTTPException(status_code=404, detail="Recording not found") from exc

    def runner(job: TranscriptionJob) -> dict[str, Any]:
        def progress(step: str, value: int, detail: dict[str, Any] | None = None) -> None:
            get_services(request.app).transcription_jobs.update_progress(
                job.id,
                "running",
                value,
                step,
                event_payload=detail,
            )

        return get_services(request.app).diarization.run(
            get_services(request.app).recordings,
            get_services(request.app).transcriptions,
            transcription_id,
            provider=body.provider,
            speechmatics_region=body.speechmatics_region,
            speechmatics_model=body.speechmatics_model,
            progress_callback=progress,
        )

    return get_services(request.app).transcription_jobs.create(
        recording_id,
        runner,
        job_type=DIARIZATION_JOB_TYPE,
        scope_type="transcription",
        scope_id=transcription_id,
        payload={
            "recording_id": recording_id,
            "transcription_id": transcription_id,
            "provider": body.provider,
            "speechmatics_region": body.speechmatics_region,
            "speechmatics_model": body.speechmatics_model,
        },
    )


@router.get("/v1/jobs/{job_id}")
def get_job(job_id: str, request: Request):
    job = get_services(request.app).transcription_jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return public_benchmark_job(job)


@router.get("/v1/jobs/{job_id}/events")
def job_events(job_id: str, request: Request):
    if get_services(request.app).transcription_jobs.get(job_id) is None:
        raise HTTPException(status_code=404, detail="Job not found")

    def event_stream():
        last_sequence = 0
        while True:
            if hasattr(get_services(request.app).transcription_jobs, "events_after"):
                events = get_services(request.app).transcription_jobs.events_after(job_id, last_sequence) or []
            else:
                events = get_services(request.app).transcription_jobs.drain_events(job_id) or []
            for event in events:
                last_sequence = max(last_sequence, int(event.get("sequence") or last_sequence))
                yield f"data: {json.dumps(event)}\n\n"
                if event.get("status") in {"completed", "failed", "cancelled", "interrupted"}:
                    return
            time.sleep(0.5)

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@router.post("/v1/jobs/{job_id}/cancel")
def cancel_job(job_id: str, request: Request):
    existing = get_services(request.app).jobs.get(job_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Job not found")
    job = (
        get_services(request.app).transcription_jobs.cancel(job_id)
        if existing["type"] in {TRANSCRIPTION_JOB_TYPE, DIARIZATION_JOB_TYPE, VISUAL_INTELLIGENCE_JOB_TYPE, BENCHMARK_JOB_TYPE, REVIEW_JOB_TYPE}
        else get_services(request.app).analysis_jobs.cancel(job_id)
        if existing["type"] == "analysis"
        else get_services(request.app).jobs.request_cancel(job_id)
    )
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@router.post("/v1/transcriptions/merge")
def merge_transcriptions(request: Request, body: MergeTranscriptionsRequest):
    try:
        return get_services(request.app).transcriptions.merge(
            transcription_ids=body.transcription_ids,
            title=body.title
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Merge failed: {exc}") from exc


@router.get("/v1/transcriptions")
def list_transcriptions(request: Request, page: int = 1, limit: int = 10, compact: bool = False):
    services = get_services(request.app)
    if compact:
        page, limit = max(1, page), max(1, min(200, limit))
        with services.catalog.connection() as conn:
            total = conn.execute("SELECT COUNT(*) FROM transcriptions WHERE hidden=0 AND merged_into IS NULL").fetchone()[0]
            rows = conn.execute("""
                SELECT id,timestamp,audio_filename,recording_id,model,language,
                       CASE WHEN json_valid(stats) THEN json_extract(stats,'$.time_total_seconds') END AS duration
                FROM transcriptions WHERE hidden=0 AND merged_into IS NULL
                ORDER BY timestamp DESC LIMIT ? OFFSET ?
            """, (limit, (page-1)*limit)).fetchall()
        items = [{**dict(row), "stats": {"time_total_seconds": row["duration"]}} for row in rows]
    else:
        items, total = services.transcriptions.list(page=page, limit=limit)
    return {"items": items, "total": total, "page": page, "limit": limit}


@router.get("/v1/transcriptions/{transcription_id}")
def get_transcription(transcription_id: str, request: Request):
    try:
        if request.headers.get("x-closedroom-turn-index") == "1":
            from local_asr_server.transcript_turn_index import transcription_projection
            return transcription_projection(get_services(request.app).catalog, transcription_id)
        return get_services(request.app).transcriptions.get(transcription_id)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Transcription not found")


@router.delete("/v1/transcriptions/{transcription_id}")
def delete_transcription(transcription_id: str, request: Request):
    success = get_services(request.app).transcriptions.delete(transcription_id)
    if not success:
        raise HTTPException(status_code=404, detail="Transcription not found")
    return {"ok": True}


@router.patch("/v1/transcriptions/{transcription_id}/speakers")
def update_transcription_speakers(
    transcription_id: str,
    body: SpeakerNamesRequest,
    request: Request,
):
    try:
        return get_services(request.app).transcriptions.update_speaker_names(
            transcription_id,
            body.names,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/v1/transcriptions/{transcription_id}/split")
def split_transcription(transcription_id: str, request: Request):
    try:
        restored_ids = get_services(request.app).transcriptions.split(transcription_id)
        return {"ok": True, "restored_ids": restored_ids}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


import tempfile
import contextlib

@contextlib.contextmanager
def tempfile_NamedTemporaryFile_patch(suffix="", *, cleanup: bool = True):
    """Own a temporary path, optionally transferring cleanup to a stream."""
    fd, path = tempfile.mkstemp(suffix=suffix)
    os.close(fd)
    try:
        yield path
    finally:
        if cleanup:
            try:
                if os.path.exists(path):
                    os.remove(path)
            except OSError:
                pass
