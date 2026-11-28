import io,json,uuid
import pytest
from PIL import Image
from test_studio import c,product
from app.db import Session,Record,setting,set_setting
from app.schemas import ProviderConfig
from app import product_images
from app.product_fetch import FetchFailure


def test_unlimited_mode_skips_confirmation_and_app_caps_but_keeps_quotes_and_idempotency(c):
 previous=setting('provider',{})
 try:
  config=ProviderConfig.model_validate(previous).model_dump();config.update(unlimited_budget=True,max_video=0,daily_budget=0,monthly_budget=0);set_setting('provider',config)
  p=product(c);body={'product_id':p['id'],'provider':'mock','narration_provider':'auto','duration':15,'approved':False,'approved_budget':0,'request_id':uuid.uuid4().hex}
  first=c.post('/api/jobs',json=body);assert first.status_code==200
  assert first.json()['approved'] is True
  assert c.post('/api/jobs',json=body).json()['id']==first.json()['id']
  # A paid voice still requires a server quote and cannot bypass key/voice validation.
  assert c.post('/api/jobs',json={**body,'request_id':uuid.uuid4().hex,'narration_provider':'elevenlabs'}).status_code==422
  config['unlimited_budget']=False;set_setting('provider',config)
  assert c.post('/api/jobs',json={**body,'request_id':uuid.uuid4().hex}).status_code==422
 finally:set_setting('provider',previous)


def test_unlimited_paid_voice_keeps_duplicate_protection(c):
 from app.security import cipher
 from app.schemas import ElevenLabsConfig
 previous={k:setting(k) for k in ['provider','elevenlabs_config','elevenlabs_credential']}
 try:
  set_setting('provider',ProviderConfig(unlimited_budget=True,max_video=0,daily_budget=0,monthly_budget=0).model_dump())
  set_setting('elevenlabs_config',ElevenLabsConfig(voice_id='fixture-voice').model_dump())
  set_setting('elevenlabs_credential',cipher().encrypt(b'fixture-not-live-key').decode())
  p=product(c);body={'product_id':p['id'],'provider':'mock','narration_provider':'elevenlabs','duration':15,'approved':False,'approved_budget':0,'request_id':uuid.uuid4().hex}
  quote=c.post('/api/estimate',json=body).json();body['quote_id']=quote['quote_id']
  first=c.post('/api/jobs',json=body);assert first.status_code==200,first.text
  assert first.json()['approval']['budget_mode']=='unlimited' and first.json()['approval']['limit_usd'] is None
  assert c.post('/api/jobs',json=body).json()['id']==first.json()['id']
  assert c.post('/api/jobs',json={**body,'request_id':uuid.uuid4().hex}).status_code==409
 finally:
  for k,v in previous.items():
   if v is not None:set_setting(k,v)
   else:
    with Session.begin() as s:
     r=s.get(Record,'setting:'+k)
     if r:s.delete(r)


def test_selected_product_images_require_rights_validate_source_and_deduplicate(c,monkeypatch):
 p=product(c);url='https://down-th.img.susercontent.com/file/example-product';buf=io.BytesIO();Image.new('RGB',(100,100),'red').save(buf,'PNG')
 monkeypatch.setattr(product_images,'download',lambda *_:product_images.normalize(buf.getvalue()))
 assert c.post('/api/products/'+p['id']+'/import-images',json={'urls':[url]}).status_code==422
 assert c.post('/api/products/'+p['id']+'/import-images',json={'urls':['https://evil.example/file/one'],'authorized':True}).status_code==422
 response=c.post('/api/products/'+p['id']+'/import-images',json={'urls':[url],'authorized':True});assert response.status_code==200
 imported=response.json();assert len(imported['images'])==len(p['images'])+1 and imported['url']==p['url']
 assert c.get('/api/images/'+imported['images'][-1]).status_code==200
 assert c.post('/api/products/'+p['id']+'/import-images',json={'urls':[url],'authorized':True}).json()['images']==imported['images']


@pytest.mark.parametrize('url',['http://down-th.img.susercontent.com/file/x','https://down-th.img.susercontent.com.evil.example/file/x','https://user:pass@shopee.co.th/file/x','https://shopee.co.th:8100/file/x','https://shopee.co.th/buyer/login'])
def test_image_url_restrictions(url):
 with pytest.raises(FetchFailure):product_images.validate_url(url)

def test_image_fetch_blocks_private_dns_before_connect(monkeypatch):
 import app.product_fetch as fetch
 monkeypatch.setattr(fetch.socket,'getaddrinfo',lambda *a,**k:[(None,None,None,None,('127.0.0.1',443))])
 with pytest.raises(FetchFailure,match='non-public'):product_images.download('https://down-th.img.susercontent.com/file/x',__import__('time').monotonic()+5)


def test_image_redirect_cannot_escape_allowed_hosts(monkeypatch):
 class Response:
  status=302
  def getheader(self,key,default=None):return 'https://evil.example/file/x' if key=='Location' else default
 class Connection:
  def __init__(self,*args):pass
  def request(self,method,path,headers):assert 'Cookie' not in headers and 'Authorization' not in headers
  def getresponse(self):return Response()
  def close(self):pass
 monkeypatch.setattr(product_images,'public_addresses',lambda host:['1.1.1.1'])
 monkeypatch.setattr(product_images,'PinnedHTTPS',Connection)
 with pytest.raises(FetchFailure,match='HTTPS Shopee'):product_images.download('https://down-th.img.susercontent.com/file/x',__import__('time').monotonic()+5)
