import json
from fastapi.testclient import TestClient
from test_studio import app,c,product
from app.db import Session,Job,STORAGE
from app import providers,budgets
from app.schemas import Project


def test_prompt_library_defaults_edit_create_and_job_snapshot(c):
 assert TestClient(app).get('/api/prompts').status_code==401
 prompts=c.get('/api/prompts').json();assert len(prompts)==10
 original=prompts[0]
 edited={'name':'Edited studio direction','instructions':'Slow macro camera movement with natural light.'}
 assert c.put('/api/prompts/'+original['id'],json=edited).status_code==200
 assert c.get('/api/prompts').json()[0]['instructions']==edited['instructions']
 custom=c.post('/api/prompts',json={'name':'Custom style','instructions':'Use a calm cinematic close-up.'}).json()
 assert len(c.get('/api/prompts').json())==11
 p=product(c);body={'product_id':p['id'],'provider':'mock','duration':15,'approved':True,'prompt_id':custom['id'],'prompt_name':custom['name'],'prompt_instructions':custom['instructions']}
 brief=c.post('/api/analyze',json=body).json()
 assert all(custom['instructions'] in scene['prompt'] for scene in brief['scenes'])
 j=c.post('/api/jobs',json=body).json();assert j['prompt_instructions']==custom['instructions']
 c.put('/api/prompts/'+custom['id'],json={'name':'New name','instructions':'Different camera direction.'})
 saved=next(x for x in c.get('/api/jobs').json() if x['id']==j['id'])
 assert saved['prompt_instructions']==custom['instructions']
 assert c.post('/api/prompts',json={'name':' ','instructions':' '}).status_code==422
 assert c.put('/api/prompts/missing',json=edited).status_code==404
 assert c.post('/api/prompts',json={'name':'Too long','instructions':'x'*2001}).status_code==422
 assert budgets.input_digest(Project(**body))!=budgets.input_digest(Project(**{**body,'prompt_instructions':'Changed'}))


def test_media_removal_preserves_files_and_repeated_removal_can_be_restored(c):
 p=product(c);j=c.post('/api/jobs',json={'product_id':p['id'],'provider':'mock','duration':15,'approved':True}).json()
 with Session.begin() as s:s.get(Job,j['id']).status='completed'
 folder=STORAGE/'jobs'/j['id'];folder.mkdir(parents=True,exist_ok=True);clip=folder/'final_video.mp4';clip.write_bytes(b'test-file-not-live-media')
 for _ in range(2):assert c.delete('/api/jobs/'+j['id']).status_code==200
 assert j['id'] not in [x['id'] for x in c.get('/api/jobs').json()]
 assert clip.read_bytes()==b'test-file-not-live-media'
 assert c.post('/api/jobs/'+j['id']+'/restore').json()['status']=='completed'
 assert j['id'] in [x['id'] for x in c.get('/api/jobs').json()]


def test_gemini_receives_custom_creative_direction_without_live_call(monkeypatch):
 from types import SimpleNamespace
 captured={}
 brief=providers.mock_brief({'name':'Fixture','price':1},15)
 class FakeClient:
  def __enter__(self):return self
  def __exit__(self,*args):pass
  def generate_content(self,**kwargs):captured.update(kwargs);return SimpleNamespace(text=brief.model_dump_json())
  @property
  def models(self):return self
 monkeypatch.setattr(providers,'client',lambda **kwargs:FakeClient())
 providers.generate_brief({'name':'Fixture'},15,'Review','Slow cinematic camera.')
 assert 'Slow cinematic camera.' in captured['contents']
 assert 'do not invent reviews' in captured['contents']
