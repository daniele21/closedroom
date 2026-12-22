"""Authenticated local read-only transcript page, literal search and marker APIs."""
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field, FiniteFloat

from local_asr_server.app_services import get_services
from local_asr_server import transcript_turn_index as index

router = APIRouter()


class SearchRequest(BaseModel):
    revision: str = Field(min_length=1, max_length=64)
    query: str = Field(max_length=512)
    include_pages: bool = False


class LocationsRequest(BaseModel):
    revision: str = Field(min_length=1, max_length=64)
    timestamps: list[FiniteFloat] = Field(max_length=index.MAX_TIMES)
    marker: bool = True


def _read(request: Request, operation, transcription_id: str, *args):
    try:
        return operation(get_services(request.app).catalog, transcription_id, *args)
    except index.TurnRevisionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Transcription not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/v1/transcriptions/{transcription_id}/turns")
def read_turns(transcription_id: str, request: Request,
               revision: str = Query(min_length=1, max_length=64),
               page: int = Query(default=0, ge=0)):
    return _read(request, index.page, transcription_id, revision, page)


@router.post("/v1/transcriptions/{transcription_id}/turns/search")
def search_turns(transcription_id: str, body: SearchRequest, request: Request):
    # Search text stays in the HTTP body, not the access-log URL.
    return _read(request, index.search, transcription_id, body.revision, body.query, body.include_pages)


@router.post("/v1/transcriptions/{transcription_id}/turns/locate")
def locate_turns(transcription_id: str, body: LocationsRequest, request: Request):
    return _read(request, index.locate, transcription_id, body.revision, body.timestamps, body.marker)


@router.post("/v1/transcriptions/{transcription_id}/turns/contexts")
def context_turns(transcription_id: str, body: LocationsRequest, request: Request):
    return _read(request, index.contexts, transcription_id, body.revision, body.timestamps)
