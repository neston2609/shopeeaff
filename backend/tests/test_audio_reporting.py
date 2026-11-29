import json
from test_studio import c,product
from app import media
from app.db import Session,Job


def test_mock_silent_narration_never_adds_ambient_hum(tmp_path,monkeypatch):
 calls=[];monkeypatch.setattr(media,'run',lambda args:calls.append(args))
 def unexpected_speech(*args):raise AssertionError('No paid voice request expected')
 result=media.narration(tmp_path,[{'narration':'สวัสดี'}],{'provider':'mock','narration_provider':'auto','narration':True,'music':True,'duration':8},unexpected_speech)
 assert result['speech_generated'] is False and result['ambient_applied'] is False
 assert not any('sine=' in str(arg) for args in calls for arg in args)
 assert 'Select ElevenLabs' in result['warning']


def test_uploaded_narration_remains_available_with_ambient_disabled(tmp_path,monkeypatch):
 (tmp_path/'uploaded-narration').write_bytes(b'fixture')
 monkeypatch.setattr(media,'probe',lambda path:{'format':{'duration':'8'}})
 calls=[];monkeypatch.setattr(media,'run',lambda args:calls.append(args))
 result=media.narration(tmp_path,[{'narration':'Text'}],{'provider':'mock','narration_provider':'uploaded','narration':True,'music':False,'duration':8},lambda *args:None)
 assert result['source']=='uploaded' and result['speech_generated'] is True
 assert any(str(tmp_path/'uploaded-narration') in args for args in calls)


def test_existing_mock_jobs_report_missing_voice_without_changing_saved_data(c):
 p=product(c);j=c.post('/api/jobs',json={'product_id':p['id'],'provider':'mock','duration':15,'approved':True,'narration':True,'music':True}).json()
 with Session.begin() as s:
  row=s.get(Job,j['id']);row.status='completed';original=row.data
 result=next(x for x in c.get('/api/jobs').json() if x['id']==j['id'])
 assert result['audio']['speech_generated'] is False
 assert 'ambient tone' in result['audio']['warning']
 with Session() as s:assert s.get(Job,j['id']).data==original
