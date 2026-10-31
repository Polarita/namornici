"""HTTP object authorization with synthetic data and forbidden external side effects."""
from datetime import datetime
from io import BytesIO
from uuid import uuid4
from zipfile import ZipFile
from unittest.mock import patch

import pytest
from test_access import data, SessionLocal
from app.models import (Vessel, CrewMember, VoyageDocument, WatchGroup, WatchSchedule,
                        GalleyDuty, GeofenceZone, CashboxExpense, AnchorLog, Module)
from app.api.v1.auth import create_refresh_token


@pytest.fixture()
def objects(data, tmp_path):
    c, d = data
    with SessionLocal() as db:
        other = Vessel(name='Other synthetic boat', owner_id=d['owner'])
        db.add(other); db.flush()
        member = db.query(CrewMember).filter_by(vessel_id=d['vessel']).first()
        foreign_member = CrewMember(vessel_id=other.id, name='Other synthetic member')
        group = WatchGroup(vessel_id=d['vessel'], name='Synthetic watch', members=[member])
        foreign_group = WatchGroup(vessel_id=other.id, name='Other watch', members=[foreign_member])
        db.add_all([foreign_member, group, foreign_group]); db.flush()
        d.update(member=member.id, other=other.id, foreign_member=foreign_member.id,
                 group=group.id, foreign_group=foreign_group.id)
        for visibility in ('public', 'private'):
            doc = VoyageDocument(vessel_id=d['vessel'], logbook_id=d[visibility],
                                 doc_type='url', title='Synthetic '+visibility, url='https://example.invalid/')
            watch = WatchSchedule(logbook_id=d[visibility], watch_group_id=group.id,
                                  start_time=datetime(2026,1,1), end_time=datetime(2026,1,1,2))
            duty = GalleyDuty(logbook_id=d[visibility], cook_id=member.id, cleaner_id=member.id,
                              date=datetime(2026,1,1))
            zone = GeofenceZone(logbook_id=d[visibility], name='Synthetic zone', zone_type='safe',
                                latitude=1, longitude=2, radius=100)
            db.add_all([doc, watch, duty, zone]); db.flush()
            d[visibility+'_objects'] = dict(doc=doc.id, watch=watch.id, duty=duty.id, zone=zone.id)
        expense = CashboxExpense(vessel_id=d['vessel'], payer_name='Synthetic', category='other', amount=1, description='Synthetic expense')
        anchor = AnchorLog(vessel_id=d['vessel'], latitude=1, longitude=2)
        module = Module(name='Synthetic module', slug='synthetic')
        orphan = VoyageDocument(doc_type='url', title='Unassigned private document')
        db.add_all([expense,anchor,module,orphan]); db.flush()
        d.update(expense=expense.id, anchor=anchor.id, module=module.id, orphan=orphan.id)
        db.commit()
    with patch('app.api.v1.documents.UPLOAD_DIR', str(tmp_path/'uploads')), \
         patch('app.api.v1.documents.process_voyage_document_ai', side_effect=AssertionError('AI forbidden')), \
         patch('urllib.request.urlopen', side_effect=AssertionError('External network forbidden')):
        yield c,d,tmp_path


@pytest.mark.parametrize('visibility', ['public','private'])
@pytest.mark.parametrize('actor,expected', [('anonymous',401),('stranger',403),('owner',200),('crew',200)])
def test_reads_require_membership_even_when_public(objects, visibility, actor, expected):
    c,d,_=objects; h=d['headers'].get(actor,{})
    for url in [f'/documents/list/{d[visibility]}', f'/watches/schedule/{d[visibility]}',
                f'/galley/schedule/{d[visibility]}', f'/geofences/zones/{d[visibility]}',
                f'/geofences/verify-position/{d[visibility]}?lat=1&lng=2',
                f'/ais/targets/{d[visibility]}', f'/vessels/{d["vessel"]}',
                f'/crew/vessel/{d["vessel"]}', f'/watches/vessel/{d["vessel"]}']:
        r=c.get('/api/v1'+url,headers=h)
        assert r.status_code==expected,(actor,url,r.text)
    if actor=='stranger':
        assert c.get('/api/v1/documents/list/all',headers=h).json()==[]
        assert c.get('/api/v1/vessels',headers=h).json()==[]
    if actor=='crew':
        assert len(c.get('/api/v1/vessels',headers=h).json())==1
        assert len(c.get('/api/v1/documents/list/all',headers=h).json())==2


@pytest.mark.parametrize('actor,status', [('anonymous',401),('stranger',403),('owner',200),('crew',200)])
@pytest.mark.parametrize('visibility', ['private','public'])
def test_object_mutations_and_create(objects, actor, status, visibility):
    c,d,_=objects; h=d['headers'].get(actor,{}); ids=d[visibility+'_objects']; log=d[visibility]
    operations=[('put',f'/watches/schedule/{ids["watch"]}',{'notes':'Synthetic update'},200),
                ('put',f'/galley/duty/{ids["duty"]}',{'notes':'Synthetic update'},200),
                ('post',f'/geofences/zones/{ids["zone"]}/toggle',None,200),
                ('post','/watches/schedule',{'logbook_id':log,'watch_group_id':d['group'],
                    'start_time':'2026-01-01T02:00:00','end_time':'2026-01-01T04:00:00'},201),
                ('post','/galley/duty',{'logbook_id':log,'cook_id':d['member'],'cleaner_id':d['member'],
                    'date':'2026-01-01T00:00:00'},201),
                ('post','/geofences/zones',{'logbook_id':log,'name':'Synthetic circle','zone_type':'safe',
                    'latitude':1,'longitude':2,'radius':100},201),
                ('post','/ais/targets',{'logbook_id':log,'mmsi':'123456789','latitude':1,'longitude':2},201),
                ('post','/documents/add-url',{'logbook_id':log,'url':'https://example.invalid/'},200)]
    for method,path,payload,ok in operations:
        kwargs={'json':payload} if payload is not None else {}
        r=getattr(c,method)('/api/v1'+path,headers=h,**kwargs)
        assert r.status_code==(ok if status==200 else status),(actor,path,r.text)
    for path in [f'/watches/schedule/{ids["watch"]}',f'/galley/duty/{ids["duty"]}',
                 f'/geofences/zones/{ids["zone"]}',f'/documents/{ids["doc"]}']:
        r=c.delete('/api/v1'+path,headers=h)
        ok=200 if '/geofences/' in path else 204
        assert r.status_code==(ok if status==200 else status),(actor,path,r.text)


def test_missing_and_invalid_tokens(objects):
    c,d,_=objects; h=d['headers']['owner']; missing=str(uuid4())
    for path in [f'/documents/list/{missing}',f'/watches/schedule/{missing}',f'/galley/schedule/{missing}',
                 f'/geofences/zones/{missing}',f'/ais/targets/{missing}',f'/crew/vessel/{missing}',
                 f'/cashbox/vessel/{missing}',f'/vessels/{missing}']:
        assert c.get('/api/v1'+path,headers=h).status_code==404,path
    for path in [f'/documents/{missing}',f'/watches/schedule/{missing}',f'/galley/duty/{missing}',
                 f'/geofences/zones/{missing}',f'/cashbox/{missing}',f'/crew/{missing}']:
        assert c.delete('/api/v1'+path,headers=h).status_code==404,path
    for token in ('invalid.synthetic.token',create_refresh_token({'sub':d['owner']})):
        headers={'Authorization':'Bearer '+token}
        for path in [f'/documents/list/{d["private"]}',f'/crew/vessel/{d["vessel"]}',
                     f'/cashbox/vessel/{d["vessel"]}',f'/watches/schedule/{d["private"]}',
                     f'/galley/schedule/{d["private"]}',f'/ais/targets/{d["private"]}',
                     f'/geofences/zones/{d["private"]}']:
            assert c.get('/api/v1'+path,headers=headers).status_code==401


def test_related_ids_must_stay_in_vessel(objects):
    c,d,_=objects; h=d['headers']['owner']; ids=d['private_objects']
    requests=[('post','/watches/group',{'vessel_id':d['vessel'],'name':'Synthetic','member_ids':[d['foreign_member']]}),
              ('put',f'/watches/group/{d["group"]}',{'member_ids':[d['foreign_member']]}),
              ('post','/watches/schedule',{'logbook_id':d['private'],'watch_group_id':d['foreign_group'],
                'start_time':'2026-01-01T00:00:00','end_time':'2026-01-01T02:00:00'}),
              ('put',f'/watches/schedule/{ids["watch"]}',{'watch_group_id':d['foreign_group']}),
              ('post','/galley/duty',{'logbook_id':d['private'],'cook_id':d['foreign_member'],
                'cleaner_id':d['member'],'date':'2026-01-01T00:00:00'}),
              ('put',f'/galley/duty/{ids["duty"]}',{'cleaner_id':d['foreign_member']}),
              ('post','/documents/add-url',{'logbook_id':d['private'],'vessel_id':d['other'],
                'url':'https://example.invalid/'})]
    for method,path,payload in requests:
        r=getattr(c,method)('/api/v1'+path,headers=h,json=payload)
        assert r.status_code==403,(path,r.text)
    with SessionLocal() as db:
        assert db.get(WatchSchedule,ids['watch']).watch_group_id==d['group']
        assert db.get(GalleyDuty,ids['duty']).cleaner_id==d['member']


@pytest.mark.parametrize('actor,status', [('anonymous',401),('stranger',403),('crew',403),('owner',200)])
def test_owner_only_operations(objects,actor,status):
    c,d,_=objects; h=d['headers'].get(actor,{})
    for method,path,payload,ok in [
        ('get',f'/cashbox/vessel/{d["vessel"]}',None,200),
        ('post','/cashbox',{'vessel_id':d['vessel'],'amount':1,'description':'Synthetic expense'},201),
        ('delete',f'/cashbox/{d["expense"]}',None,204),
        ('put',f'/crew/{d["member"]}',{'name':'Synthetic changed'},200),
        ('put',f'/watches/group/{d["group"]}',{'name':'Synthetic changed'},200),
        ('post',f'/documents/{d["private_objects"]["doc"]}/analyze',None,200),
    ]:
        r=getattr(c,method)('/api/v1'+path,headers=h,**({'json':payload} if payload is not None else {}))
        assert r.status_code==(ok if status==200 else status),(actor,path,r.text)


def test_upload_paths_zip_scope_and_no_ai(objects):
    c,d,tmp=objects; h=d['headers']['owner']
    # Unauthorized attempts are rejected before any files or records are created.
    for actor,status in [('anonymous',401),('stranger',403)]:
        r=c.post('/api/v1/documents/upload',headers=d['headers'].get(actor,{}),
                 data={'logbook_id':d['private']},files={'file':('synthetic.txt',b'Synthetic')})
        assert r.status_code==status
    assert not (tmp/'uploads').exists()
    for filename in ('../../escape.txt','/absolute.txt','..\\escape.txt'):
        r=c.post('/api/v1/documents/upload',headers=h,data={'logbook_id':d['private']},
                 files={'file':(filename,b'Synthetic')})
        assert r.status_code==400
    z=BytesIO()
    with ZipFile(z,'w') as archive: archive.writestr('../escape.txt','Synthetic')
    r=c.post('/api/v1/documents/upload',headers=h,data={'logbook_id':d['private']},
             files={'file':('unsafe.zip',z.getvalue())})
    assert r.status_code==400
    r=c.post('/api/v1/documents/upload',headers=d['headers']['crew'],data={'logbook_id':d['private']},
             files={'file':('folder/synthetic.txt',b'Synthetic document')})
    assert r.status_code==200,r.text
    doc=r.json(); assert doc['logbook_id']==d['private']
    assert c.post('/api/v1/documents/add-path',headers=h,json={'logbook_id':d['private'],
                       'file_path':doc['file_path']}).status_code==200
    for path in ['/etc/passwd',doc['file_path']]:
        # A second authorized boat still may not read the first boat's storage.
        assert c.post('/api/v1/documents/add-path',headers=h,json={'vessel_id':d['other'],
                         'file_path':path}).status_code==400
    assert c.post('/api/v1/documents/add-url',headers=h,json={'logbook_id':d['private'],
                     'url':'file:///etc/passwd'}).status_code==400
    assert c.post(f'/api/v1/documents/{d["orphan"]}/analyze',headers=h).status_code==403


def test_module_administration_is_not_vessel_membership(objects):
    c,d,_=objects; h=d['headers']['owner']
    for action in ('install','activate','deactivate'):
        assert c.post(f'/api/v1/modules/{d["module"]}/{action}',headers=h).status_code==403
    with SessionLocal() as db:
        from app.models import User
        db.get(User,d['owner']).role='admin';db.commit()
    assert c.post(f'/api/v1/modules/{d["module"]}/activate',headers=h).status_code==200


def test_legacy_cross_vessel_relationships_are_not_serialized(objects):
    c,d,_=objects; h=d['headers']['owner']; ids=d['private_objects']
    with SessionLocal() as db:
        db.get(WatchSchedule,ids['watch']).watch_group_id=d['foreign_group']
        db.get(GalleyDuty,ids['duty']).cook_id=d['foreign_member']
        db.commit()
    for path in [f'/watches/schedule/{d["private"]}',f'/galley/schedule/{d["private"]}']:
        assert c.get('/api/v1'+path,headers=h).status_code==403


def test_auto_generation_and_ai_authorize_before_side_effects(objects):
    c,d,_=objects
    with patch('app.api.v1.watches.auto_generate_schedules',return_value={'synthetic':True}) as generate, \
         patch('app.api.v1.ai.generate_narrative_from_gps',side_effect=AssertionError('Model forbidden')):
        for actor,status in [('anonymous',401),('stranger',403),('crew',403),('owner',200)]:
            r=c.post('/api/v1/watches/auto-generate',headers=d['headers'].get(actor,{}),json={
                'logbook_id':d['private'],'started_at':'2026-01-01T00:00:00','ended_at':'2026-01-02T00:00:00'})
            assert r.status_code==status,r.text
        assert generate.call_count==1
        for actor,status in [('anonymous',401),('stranger',403),('crew',503),('owner',503)]:
            r=c.post('/api/v1/ai/generate-entry',headers=d['headers'].get(actor,{}),json={'logbook_id':d['private']})
            assert r.status_code==status,r.text


def test_crew_and_cashbox_deletion_owner_boundary(objects):
    c,d,_=objects
    for path in [f'/crew/{d["member"]}',f'/watches/group/{d["group"]}']:
        for actor,status in [('anonymous',401),('stranger',403),('crew',403),('owner',200 if '/crew/' in path else 204)]:
            assert c.delete('/api/v1'+path,headers=d['headers'].get(actor,{})).status_code==status


def test_anchor_weather_and_dashboard_existing_boundaries(objects):
    c,d,_=objects
    with patch('app.api.v1.weather.httpx.AsyncClient.get',side_effect=RuntimeError('Synthetic outage')):
        for actor,status in [('anonymous',401),('stranger',403),('crew',403),('owner',200)]:
            h=d['headers'].get(actor,{})
            for path in [f'/anchoring/vessel/{d["vessel"]}/status',f'/weather/vessel/{d["vessel"]}']:
                assert c.get('/api/v1'+path,headers=h).status_code==status
    assert c.get('/api/v1/dashboard/stats',headers=d['headers']['stranger']).json()['entries']==0
    assert c.get('/api/v1/dashboard/stats',headers=d['headers']['owner']).json()['entries']==2


def test_missing_related_ids_and_document_filtering(objects):
    c,d,_=objects; h=d['headers']['owner']
    assert c.put(f'/api/v1/watches/group/{d["group"]}',headers=h,
                 json={'member_ids':[str(uuid4())]}).status_code==404
    # A foreign logbook-only and a deliberately inconsistent legacy document are excluded.
    with SessionLocal() as db:
        foreign=VoyageDocument(vessel_id=d['other'],logbook_id=d['private'],doc_type='url',title='Inconsistent')
        db.add(foreign);db.commit(); foreign_id=foreign.id
    for actor in ('owner','crew'):
        docs=c.get('/api/v1/documents/list/all',headers=d['headers'][actor]).json()
        assert d['orphan'] not in [x['id'] for x in docs]
        assert foreign_id not in [x['id'] for x in docs]
    assert len(c.get(f'/api/v1/documents/list/{d["public"]}',headers=h).json())==1
