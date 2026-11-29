import os

os.environ.setdefault('DATABASE_URL', 'sqlite://')
os.environ.setdefault('REDIS_URL', 'redis://localhost:6379/0')
os.environ.setdefault('JWT_SECRET', 'test-secret')

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine

from core import queueing
from core.db import metadata
from domain import light_sheets_service as svc
from domain import learning
from domain.light_sheets_model import light_sheets, light_readings
from domain.gel_reels_model import gel_reels
from domain.gel_curves_model import gel_curves
from domain.light_sheets_schemas import OpenSheet, AddReading, AdjudicateReading, SaveEstimate, SealSheet

OPERATOR = {'sub': 'operator@demo.test', 'role': 'operator'}
REVIEWER = {'sub': 'reviewer@demo.test', 'role': 'reviewer'}


@pytest.fixture()
def conn(monkeypatch):
    engine = create_engine('sqlite://')
    metadata.create_all(engine)
    with engine.begin() as c:
        c.execute(gel_reels.insert().values(code='REEL-H', family='耐热树脂', aged=True, eligible=True))
        c.execute(gel_reels.insert().values(code='REEL-X', family='覆膜', aged=False, eligible=False))
        for index in range(14):
            c.execute(gel_curves.insert().values(
                code=f'SP-T{index:02d}', reel='REEL-H',
                bands=[0.1 + index * 0.01, 0.3, 0.7, 0.8 - index * 0.005], rechecked=True))
        yield c


class _Job(dict):
    def __init__(self, payload):
        super().__init__(input=payload, result=learning.calculate(payload), status='ready')


def patch_broker(monkeypatch):
    jobs = {}

    def fake_submit(user, payload):
        token = f'tok-{len(jobs)}'
        jobs[token] = _Job(payload)
        return {'token': token, 'status': 'queued'}

    def fake_result(user, token):
        return jobs[token]

    monkeypatch.setattr(queueing, 'submit', fake_submit)
    monkeypatch.setattr(svc, 'submit', fake_submit)
    monkeypatch.setattr(queueing, 'result', fake_result)
    monkeypatch.setattr(svc, 'result', fake_result)
    return jobs


def sheet(conn, code):
    from core.records import get
    return get(conn, light_sheets, code)


def test_open_sheet_keeps_missing_bands_none(conn):
    out = svc.open_sheet(conn, OPERATOR, OpenSheet(code='LT-1', reel='REEL-H', readings={'1': 0.8, '3': 0.2}))
    assert out['measured'] == {'1': 0.8, '2': None, '3': 0.2, '4': None}
    assert [b['state'] for b in out['bands']] == ['active', 'missing', 'active', 'missing']


def test_open_sheet_rejects_ineligible_reel(conn):
    with pytest.raises(HTTPException) as exc:
        svc.open_sheet(conn, OPERATOR, OpenSheet(code='LT-X', reel='REEL-X', readings={'1': 0.5}))
    assert exc.value.status_code == 409


def test_open_sheet_rejects_out_of_range_and_empty(conn):
    with pytest.raises(HTTPException):
        svc.open_sheet(conn, OPERATOR, OpenSheet(code='LT-X', reel='REEL-H', readings={'5': 0.5}))
    with pytest.raises(HTTPException):
        svc.open_sheet(conn, OPERATOR, OpenSheet(code='LT-X', reel='REEL-H', readings={}))


def test_distinct_band_readings_are_both_kept(conn):
    svc.open_sheet(conn, OPERATOR, OpenSheet(code='LT-2', reel='REEL-H', readings={'1': 0.4}))
    out = svc.add_reading(conn, REVIEWER, AddReading(sheet='LT-2', band=2, value=0.6))
    assert out['bands'][0]['state'] == 'active'
    assert out['bands'][1]['state'] == 'active'


def test_same_band_conflict_becomes_disputed(conn):
    svc.open_sheet(conn, OPERATOR, OpenSheet(code='LT-3', reel='REEL-H', readings={'1': 0.4}))
    out = svc.add_reading(conn, REVIEWER, AddReading(sheet='LT-3', band=1, value=0.55))
    assert out['bands'][0]['state'] == 'disputed'
    statuses = {r['status'] for r in out['bands'][0]['readings']}
    assert statuses == {'disputed'}
    # 争议未裁定前不能再补测该波段
    with pytest.raises(HTTPException):
        svc.add_reading(conn, OPERATOR, AddReading(sheet='LT-3', band=1, value=0.45))


def test_adjudication_picks_one_reading_and_completes_band(conn):
    svc.open_sheet(conn, OPERATOR, OpenSheet(code='LT-4', reel='REEL-H',
                                             readings={'1': 0.4, '2': 0.3, '3': 0.2, '4': 0.1}))
    svc.add_reading(conn, REVIEWER, AddReading(sheet='LT-4', band=1, value=0.55))
    rows = svc._band_rows(conn, 'LT-4', 1)
    chosen = next(r for r in rows if abs(r['value'] - 0.55) < 1e-9)
    out = svc.adjudicate(conn, REVIEWER, AdjudicateReading(sheet='LT-4', reading_id=chosen['id']))
    band = out['bands'][0]
    assert band['state'] == 'accepted'
    assert sorted(r['status'] for r in band['readings']) == ['accepted', 'rejected']
    assert out['measured']['1'] == 0.55


def test_estimate_invalidated_by_later_reading(conn, monkeypatch):
    jobs = patch_broker(monkeypatch)
    svc.open_sheet(conn, OPERATOR, OpenSheet(code='LT-5', reel='REEL-H', readings={'1': 0.4, '2': 0.3}))
    queued = svc.estimate_sheet(conn, OPERATOR, type('Q', (), {'sheet': 'LT-5'})())
    svc.add_reading(conn, REVIEWER, AddReading(sheet='LT-5', band=3, value=0.2))
    # 旧估算任务在补测之后才回来入账，版本不符，拒绝显示
    with pytest.raises(HTTPException) as exc:
        svc.save_estimate(conn, OPERATOR, SaveEstimate(sheet='LT-5', token=queued['token']))
    assert '作废' in exc.value.detail
    assert sheet(conn, 'LT-5')['estimate_version'] == 1
    # 重新估值后可正常入账
    again = svc.estimate_sheet(conn, OPERATOR, type('Q', (), {'sheet': 'LT-5'})())
    out = svc.save_estimate(conn, OPERATOR, SaveEstimate(sheet='LT-5', token=again['token']))
    assert out['estimates'][:3] == [None, None, None]
    assert out['estimates'][3] is not None


def test_single_observed_band_estimates_are_blank(conn, monkeypatch):
    patch_broker(monkeypatch)
    svc.open_sheet(conn, OPERATOR, OpenSheet(code='LT-6', reel='REEL-H', readings={'2': 0.3}))
    queued = svc.estimate_sheet(conn, OPERATOR, type('Q', (), {'sheet': 'LT-6'})())
    out = svc.save_estimate(conn, OPERATOR, SaveEstimate(sheet='LT-6', token=queued['token']))
    assert out['estimates'] == [None, None, None, None]


def test_seal_requires_complete_undisputed_measurements(conn):
    svc.open_sheet(conn, OPERATOR, OpenSheet(code='LT-7', reel='REEL-H',
                                             readings={'1': 0.4, '2': 0.3, '3': 0.2}))
    with pytest.raises(HTTPException) as exc:
        svc.seal_sheet(conn, REVIEWER, SealSheet(sheet='LT-7'))
    assert '齐全' in exc.value.detail or '争议' in exc.value.detail


def test_seal_succeeds_when_four_bands_settled(conn):
    svc.open_sheet(conn, OPERATOR, OpenSheet(
        code='LT-8', reel='REEL-H', readings={'1': 0.4, '2': 0.3, '3': 0.2, '4': 0.1}))
    out = svc.seal_sheet(conn, REVIEWER, SealSheet(sheet='LT-8'))
    assert out['sealed'] is True
    assert out['complete'] is True
    # 封单后估值清空，且不再接收补测
    assert out['estimates'] == [None, None, None, None]
    with pytest.raises(HTTPException):
        svc.add_reading(conn, OPERATOR, AddReading(sheet='LT-8', band=1, value=0.5))


def test_disputed_band_excluded_from_estimate(conn, monkeypatch):
    patch_broker(monkeypatch)
    svc.open_sheet(conn, OPERATOR, OpenSheet(code='LT-9', reel='REEL-H', readings={'1': 0.4, '2': 0.3}))
    svc.add_reading(conn, REVIEWER, AddReading(sheet='LT-9', band=1, value=0.6))
    queued = svc.estimate_sheet(conn, OPERATOR, type('Q', (), {'sheet': 'LT-9'})())
    out = svc.save_estimate(conn, OPERATOR, SaveEstimate(sheet='LT-9', token=queued['token']))
    # 波段 1 进入争议，仅剩波段 2 可采信，单波段不可分，缺项全部留空
    assert out['estimates'] == [None, None, None, None]


def test_estimates_never_feed_nmf_target_history(conn, monkeypatch):
    patch_broker(monkeypatch)
    # 估值数据只存于 light_sheets，gel_curves 历史仍只含复测全谱
    history = svc._history_bands(conn)
    assert len(history) == 14
    assert all(len(bands) == 4 for bands in history)
