"""Synthetic HTTP regression matrix. Never imports or opens the production DB."""
import os
import tempfile
from pathlib import Path
from datetime import datetime, timedelta
from uuid import uuid4
from unittest.mock import patch

# Configure before any application import; no live integrations or runtime data.
_tmp = tempfile.TemporaryDirectory(prefix='pol31-synthetic-')
os.environ.update(DATABASE_URL='sqlite:///' + str(Path(_tmp.name) / 'test.sqlite'),
                  DEBUG='false', AI_ENABLED='false', ENABLE_TELEGRAM='false',
                  ENABLE_SPARROW='false', SECRET_KEY='synthetic-test-key-with-at-least-32-characters')
import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.database import Base, engine, SessionLocal
from app.models import User, Vessel, CrewMember, Logbook, LogEntry, GpsPoint
from app.api.v1.auth import get_password_hash, create_access_token, create_refresh_token


@pytest.fixture()
def data():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        owner, stranger, crew = [User(username=n, email=n+'@example.invalid',
                                     password_hash=get_password_hash('test-only'))
                                 for n in ('owner', 'stranger', 'crew')]
        db.add_all([owner, stranger, crew]); db.flush()
        vessel = Vessel(name='Synthetic boat', owner_id=owner.id)
        db.add(vessel); db.flush()
        db.add(CrewMember(vessel_id=vessel.id, user_id=crew.id, name='Synthetic crew'))
        start = datetime(2026, 1, 1)
        public = Logbook(vessel_id=vessel.id, title='Public', is_public=True,
                         started_at=start, ended_at=start+timedelta(days=1))
        private = Logbook(vessel_id=vessel.id, title='Private', is_public=False,
                          started_at=start+timedelta(days=2), ended_at=start+timedelta(days=3))
        db.add_all([public, private]); db.flush()
        for log, offset in [(public, 0), (private, 2)]:
            db.add(LogEntry(logbook_id=log.id, timestamp=start+timedelta(days=offset, hours=1),
                            notes=log.title+' synthetic', latitude=1, longitude=2))
        for offset in [-1, 0, 2, 4]:
            db.add(GpsPoint(vessel_id=vessel.id, timestamp=start+timedelta(days=offset, hours=1),
                            latitude=1, longitude=2))
        db.commit()
        ids = dict(vessel=vessel.id, public=public.id, private=private.id,
                   entry=db.query(LogEntry).filter_by(logbook_id=private.id).first().id,
                   owner=owner.id)
        ids['headers'] = {u.username: {'Authorization':'Bearer '+create_access_token({'sub':u.id})}
                          for u in (owner, stranger, crew)}
    # No network permitted in these tests; weather/model services cannot be called.
    with patch('httpx.AsyncClient.send', side_effect=AssertionError('External call in synthetic test')):
        with TestClient(app) as client:
            yield client, ids


def test_public_matrix_and_missing(data):
    c,d=data
    for route in ('logbooks/public', 'entries/public/logbook', 'gps/public/logbook'):
        assert c.get(f'/api/v1/{route}/{d["public"]}').status_code == 200
        assert c.get(f'/api/v1/{route}/{d["private"]}').status_code == 403
        assert c.get(f'/api/v1/{route}/{uuid4()}').status_code == 404
    r=c.get('/api/v1/logbooks/public/list')
    assert r.status_code == 200 and [x['id'] for x in r.json()] == [d['public']]
    r=c.get(f'/api/v1/gps/public/logbook/{d["public"]}')
    assert len(r.json()) == 1
    # Vessel-wide legacy URL must not expose other voyages.
    assert c.get(f'/api/v1/gps/public/vessel/{d["vessel"]}').status_code == 422
    assert len(c.get(f'/api/v1/gps/public/vessel/{d["vessel"]}',params={'logbook_id':d['public']}).json()) == 1


@pytest.mark.parametrize('actor,status', [('anonymous',401), ('owner',200), ('crew',200), ('stranger',403)])
def test_private_read_and_export_matrix(data, actor, status):
    c,d=data; h=d['headers'].get(actor,{})
    urls=[f'/logbooks/{d["private"]}', f'/logbooks?vessel_id={d["vessel"]}',
          f'/entries/logbook/{d["private"]}', f'/gps/vessel/{d["vessel"]}',
          f'/gps/vessel/{d["vessel"]}/latest']
    urls += [f'/export/{fmt}/{d["private"]}' for fmt in ('csv','gpx','pdf')]
    for url in urls:
        r=c.get('/api/v1'+url,headers=h)
        assert r.status_code == status, (actor,url,r.text[:200])
    if status==200:
        assert c.get(f'/api/v1/export/pdf/{d["private"]}',headers=h).content.startswith(b'%PDF')


def test_public_does_not_grant_write_and_member_can_append(data):
    c,d=data
    payload={'logbook_id':d['public'], 'timestamp':'2026-01-01T02:00:00', 'notes':'Synthetic append'}
    for actor,status in [('anonymous',401),('stranger',403),('owner',201),('crew',201)]:
        r=c.post(f'/api/v1/entries/logbook/{d["public"]}',json=payload,headers=d['headers'].get(actor,{}))
        assert r.status_code==status, r.text
    for method in ('put','delete'):
        kwargs={'json':payload} if method=='put' else {}
        assert getattr(c,method)(f'/api/v1/entries/{d["entry"]}',headers=d['headers']['stranger'],**kwargs).status_code==403
    gps={'vessel_id':d['vessel'],'timestamp':'2026-01-01T03:00:00','latitude':1,'longitude':2}
    assert c.post('/api/v1/gps',json=gps,headers=d['headers']['stranger']).status_code==403
    assert c.post('/api/v1/gps',json=gps,headers=d['headers']['owner']).status_code==201


def test_gps_private_overlap_and_ambiguous_dates(data):
    c,d=data
    with SessionLocal() as db:
        private=db.get(Logbook,d['private']);private.started_at=datetime(2026,1,1);db.commit()
    assert c.get(f'/api/v1/gps/public/logbook/{d["public"]}').json()==[]
    with SessionLocal() as db:
        private=db.get(Logbook,d['private']);private.started_at=None;private.ended_at=None;db.commit()
    assert c.get(f'/api/v1/gps/public/logbook/{d["public"]}').json()==[]
    with SessionLocal() as db:
        public=db.get(Logbook,d['public']);public.started_at=None;db.commit()
    assert c.get(f'/api/v1/gps/public/logbook/{d["public"]}').status_code==409


def test_login_refresh_and_access_token_type(data):
    c,d=data
    r=c.post('/api/v1/auth/login/json',json={'username':'owner','password':'test-only'})
    assert r.status_code==200
    tokens=r.json()
    assert c.get('/api/v1/auth/me',headers={'Authorization':'Bearer '+tokens['access_token']}).status_code==200
    assert c.get('/api/v1/auth/me',headers={'Authorization':'Bearer '+tokens['refresh_token']}).status_code==401
    assert c.post('/api/v1/auth/refresh',json={'refresh_token':tokens['refresh_token']}).status_code==200
    assert c.get('/healthz').json()['status']=='healthy'
