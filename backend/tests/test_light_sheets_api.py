import os
import tempfile

os.environ.setdefault('DATABASE_URL', 'sqlite://')
os.environ.setdefault('REDIS_URL', 'redis://localhost:6379/0')
os.environ.setdefault('JWT_SECRET', 'test-secret')

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from core import db as db_module
from core import queueing
from core.app import app
from domain import learning, light_sheets_service as svc


@pytest.fixture()
def client(monkeypatch):
    db_file = tempfile.NamedTemporaryFile(suffix='.db', delete=False)
    db_file.close()
    monkeypatch.setattr(db_module, 'engine', create_engine(f'sqlite:///{db_file.name}'))
    jobs = {}

    def fake_submit(user, payload):
        token = f'tok-{len(jobs)}'
        jobs[token] = {'input': payload, 'status': 'ready',
                       'result': learning.calculate(payload)}
        return {'token': token, 'status': 'queued'}

    def fake_result(user, token):
        return jobs[token]

    monkeypatch.setattr(svc, 'submit', fake_submit)
    monkeypatch.setattr(svc, 'result', fake_result)
    monkeypatch.setattr(queueing, 'broker', type('FakeBroker', (), {'ping': staticmethod(lambda: True)})())
    with TestClient(app) as client:
        from core.db import transaction
        from domain.demo import FIXTURES
        with transaction() as conn:
            for table, rows in FIXTURES:
                for row in rows:
                    conn.execute(table.insert().values(**row))
        yield client
    os.unlink(db_file.name)


def login(client, role):
    response = client.post('/auth/login', json={'email': f'{role}@demo.test',
                                                 'password': 'DemoC0de!2026'})
    return response.json()['token']


def auth(client, role):
    return {'Authorization': 'Bearer ' + login(client, role)}


def test_full_light_sheet_flow(client):
    operator = auth(client, 'operator')
    reviewer = auth(client, 'reviewer')

    created = client.post('/light_sheets/open-sheet',
                          json={'code': 'LT-E2E', 'reel': 'REEL-H',
                                'readings': {'1': 0.81, '2': 0.5}}, headers=operator)
    assert created.status_code == 200, created.text
    body = created.json()
    assert body['measured'] == {'1': 0.81, '2': 0.5, '3': None, '4': None}
    assert [b['state'] for b in body['bands']] == ['active', 'active', 'missing', 'missing']

    # 另一人补测不同波段，各自保留
    more = client.post('/light_sheets/add-reading',
                       json={'sheet': 'LT-E2E', 'band': 3, 'value': 0.24}, headers=reviewer)
    assert more.json()['bands'][2]['state'] == 'active'

    # 同波段读数不合 -> 争议
    conflict = client.post('/light_sheets/add-reading',
                           json={'sheet': 'LT-E2E', 'band': 1, 'value': 0.9}, headers=reviewer)
    assert conflict.json()['bands'][0]['state'] == 'disputed'
    assert conflict.status_code == 200

    # 未封单前尝试封单被拒
    blocked = client.post('/light_sheets/seal-sheet', json={'sheet': 'LT-E2E'}, headers=reviewer)
    assert blocked.status_code == 409

    # 复核员裁定第二读数
    reading_id = next(r['id'] for r in conflict.json()['bands'][0]['readings']
                      if abs(r['value'] - 0.9) < 1e-9)
    ruled = client.post('/light_sheets/adjudicate-reading',
                        json={'sheet': 'LT-E2E', 'reading_id': reading_id}, headers=reviewer)
    assert ruled.json()['bands'][0]['state'] == 'accepted'

    # 估值只回填缺测波段，已实测位置保持为空占位
    queued = client.post('/light_sheets/estimate-sheet', json={'sheet': 'LT-E2E'}, headers=operator)
    saved = client.post('/light_sheets/save-estimate',
                        json={'sheet': 'LT-E2E', 'token': queued.json()['token']}, headers=operator)
    estimates = saved.json()['estimates']
    assert estimates[:3] == [None, None, None]
    assert estimates[3] is not None

    # 补齐最后一个波段后可封单，封单清空估值
    client.post('/light_sheets/add-reading',
                json={'sheet': 'LT-E2E', 'band': 4, 'value': 0.14}, headers=operator)
    sealed = client.post('/light_sheets/seal-sheet', json={'sheet': 'LT-E2E'}, headers=reviewer)
    assert sealed.status_code == 200, sealed.text
    assert sealed.json()['sealed'] is True
    assert sealed.json()['estimates'] == [None, None, None, None]

    # 封单后拒绝补测
    late = client.post('/light_sheets/add-reading',
                       json={'sheet': 'LT-E2E', 'band': 2, 'value': 0.51}, headers=operator)
    assert late.status_code == 409

    listed = client.get('/light_sheets', headers=reviewer).json()
    assert any(item['code'] == 'LT-E2E' and item['complete'] for item in listed)


def test_viewer_cannot_open_sheet(client):
    viewer = auth(client, 'viewer')
    response = client.post('/light_sheets/open-sheet',
                           json={'code': 'LT-RO', 'reel': 'REEL-H', 'readings': {'1': 0.5}},
                           headers=viewer)
    assert response.status_code == 403


def test_requires_login(client):
    assert client.get('/light_sheets').status_code == 401
