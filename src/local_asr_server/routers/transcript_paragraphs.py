"""Authenticated local-only standalone text pages and explicit original-text copy."""
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from local_asr_server import transcript_paragraph_index as index
from local_asr_server.app_services import get_services
from local_asr_server.transcript_turn_index import TurnRevisionConflict

router = APIRouter()


class SearchRequest(BaseModel):
    revision: str = Field(min_length=1, max_length=64)
    query: str = Field(max_length=index.MAX_QUERY)


def _read(request: Request, operation, transcription_id: str, *args):
    try:
        return operation(get_services(request.app).catalog, transcription_id, *args)
    except TurnRevisionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Transcription not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/v1/transcriptions/{transcription_id}/paragraphs")
def read_paragraphs(transcription_id: str, request: Request,
                    revision: str = Query(min_length=1, max_length=64),
                    page: int = Query(default=0, ge=0)):
    return _read(request, index.page, transcription_id, revision, page)


@router.post("/v1/transcriptions/{transcription_id}/paragraphs/search")
def search_paragraphs(transcription_id: str, body: SearchRequest, request: Request):
    return _read(request, index.search, transcription_id, body.revision, body.query)


@router.get("/v1/transcriptions/{transcription_id}/text")
def copy_full_text(transcription_id: str, request: Request, revision: str = Query(min_length=1, max_length=64)):
    return _read(request, index.full_text, transcription_id, revision)
