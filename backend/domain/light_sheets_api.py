from fastapi import APIRouter, Depends

from core.auth import actor, allow
from core.audit import record
from core.db import transaction
from domain import light_sheets_service as service
from domain.light_sheets_schemas import (
    AdjudicateReading, AddReading, EstimateSheet, OpenSheet, SaveEstimate, SealSheet)

router = APIRouter()


@router.get('/light_sheets')
def list_light_sheets(user=Depends(actor)):
    with transaction() as conn:
        return service.list_sheets(conn, user)


@router.post('/light_sheets/open-sheet')
def open_sheet(data: OpenSheet, user=Depends(actor)):
    allow(user, ('operator', 'reviewer'))
    with transaction() as conn:
        output = service.open_sheet(conn, user, data)
        record(conn, user, 'light_sheets.open_sheet')
        return output


@router.post('/light_sheets/add-reading')
def add_reading(data: AddReading, user=Depends(actor)):
    allow(user, ('operator', 'reviewer'))
    with transaction() as conn:
        output = service.add_reading(conn, user, data)
        record(conn, user, 'light_sheets.add_reading')
        return output


@router.post('/light_sheets/adjudicate-reading')
def adjudicate_reading(data: AdjudicateReading, user=Depends(actor)):
    allow(user, ('reviewer',))
    with transaction() as conn:
        output = service.adjudicate(conn, user, data)
        record(conn, user, 'light_sheets.adjudicate_reading')
        return output


@router.post('/light_sheets/estimate-sheet')
def estimate_sheet(data: EstimateSheet, user=Depends(actor)):
    allow(user, ('operator', 'reviewer'))
    with transaction() as conn:
        output = service.estimate_sheet(conn, user, data)
        record(conn, user, 'light_sheets.estimate_sheet')
        return output


@router.post('/light_sheets/save-estimate')
def save_estimate(data: SaveEstimate, user=Depends(actor)):
    allow(user, ('operator', 'reviewer'))
    with transaction() as conn:
        output = service.save_estimate(conn, user, data)
        record(conn, user, 'light_sheets.save_estimate')
        return output


@router.post('/light_sheets/seal-sheet')
def seal_sheet(data: SealSheet, user=Depends(actor)):
    allow(user, ('reviewer',))
    with transaction() as conn:
        output = service.seal_sheet(conn, user, data)
        record(conn, user, 'light_sheets.seal_sheet')
        return output
