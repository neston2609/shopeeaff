import os,json,time,secrets,io,csv,uuid,shutil,hashlib
from pathlib import Path
from fastapi import FastAPI,Request,Response,HTTPException,Depends,UploadFile,File
from fastapi.responses import FileResponse
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from sqlalchemy import select,func,text
from PIL import Image,UnidentifiedImageError
from .db import *
from .schemas import *
from .security import auth,hasher,digest,cipher,revoke_user_sessions
from . import providers
from . import budgets,google_verification
from .google_errors import GoogleFailure,classify
from . import elevenlabs,product_fetch,browser_tools

app=FastAPI(title='Shopee Aff AI Studio',docs_url=None,redoc_url=None,openapi_url=None)
app.add_middleware(TrustedHostMiddleware,allowed_hosts=os.getenv('ALLOWED_HOSTS','localhost,127.0.0.1,testserver,aff.pramool.bid').split(','))
init()
@app.middleware('http')
async def security_headers(request,call_next):
 if int(request.headers.get('content-length','0'))>110*1024*1024: return Response(status_code=413)
 if request.method not in ('GET','HEAD','OPTIONS') and request.headers.get('origin') and request.headers['origin']!=os.getenv('APP_URL','http://localhost:3000'): return Response(status_code=403)
 response=await call_next(request)
 response.headers['X-Content-Type-Options']='nosniff';response.headers['Cache-Control']='no-store'
 return response
def uid(): return uuid.uuid4().hex
def get_record(s,id,kind=None):
 r=s.get(Record,id)
 if not r or (kind and r.kind!=kind): raise HTTPException(404,'Not found')
 return r
def job_json(j):
 with Session() as s:operations=[{'id':o.id,'state':o.state,'operation_name':o.name,'estimated_cost_usd':o.cost} for o in s.scalars(select(Operation).where(Operation.job_id==j.id)).all()]
 data=json.loads(j.data)
 if not data.get('audio') and j.status=='completed' and not (STORAGE/'jobs'/j.id/'uploaded-narration').exists() and (not data.get('narration') or data.get('narration_provider')=='silent' or (data.get('provider')!='google' and data.get('narration_provider','auto')=='auto')):
  data['audio']={'speech_generated':False,'source':'silent','warning':'This video has no spoken narration. Automatic narration in Mock/Flow uses silence. Select ElevenLabs or upload narration for a new version.'+(' The background sound is a synthesized ambient tone.' if data.get('music') else '')}
 return {**data,'id':j.id,'product_id':j.product_id,'status':j.status,'progress':j.progress,'stage':j.stage,'error':j.error,'created':j.created,'updated':j.updated,'operations':operations}
def get_job(s,id):
 j=s.get(Job,id)
 if not j: raise HTTPException(404,'Job not found')
 return j
@app.get('/api/health')
def health():
 with Session() as s: s.execute(text('SELECT 1'))
 return {'status':'ok'}
@app.post('/api/login')
async def login(request:Request,response:Response):
 body=await request.json();name=str(body.get('username',''))[:100];password=str(body.get('password',''))[:500]
 ip=request.client.host if request.client else 'unknown';key='ratelimit:'+hashlib.sha256(ip.encode()).hexdigest()+':'+str(int(time.time()//900))
 with Session.begin() as s:
  s.execute(text('BEGIN IMMEDIATE'))
  r=s.get(Record,key)
  n=int(r.data) if r else 0
  if n>=10: raise HTTPException(429,'Too many attempts; try again in 15 minutes')
  if not r: s.add(Record(id=key,kind='ratelimit',data='1'))
  else:r.data=str(n+1)
  u=s.get(User,name)
  try:
   hasher.verify(u.password if u else hasher.hash(secrets.token_hex(32)),password)
  except Exception: u=None
  if not u: return Response(content='{"detail":"Invalid username or password"}',status_code=401,media_type='application/json')
  token=secrets.token_urlsafe(48);csrf=secrets.token_urlsafe(32)
  s.add(LoginSession(id=digest(token),csrf=csrf,expires=time.time()+43200))
  s.add(Record(id='session-owner:'+digest(token),kind='session_owner',data=json.dumps({'username':name})))
 response.set_cookie('studio_session',token,httponly=True,secure=os.getenv('APP_ENV')=='production',samesite='strict',max_age=43200,path='/')
 return {'username':name,'csrf':csrf}
@app.get('/api/me')
def me(session=Depends(auth)): return {'username':session.username,'csrf':session.csrf}
@app.post('/api/logout')
def logout(response:Response,session=Depends(auth)):
 with Session.begin() as s:
  row=s.get(LoginSession,session.id)
  if row:s.delete(row)
  owner=s.get(Record,'session-owner:'+session.id)
  if owner:s.delete(owner)
 response.delete_cookie('studio_session');return {'ok':True}
@app.post('/api/account/password')
async def change_password(request:Request,response:Response,session=Depends(auth)):
 try:body=await request.json()
 except Exception:raise HTTPException(422,'Invalid password request')
 if not isinstance(body,dict):raise HTTPException(422,'Invalid password request')
 current=body.get('current_password');new=body.get('new_password');confirmation=body.get('confirm_password')
 if not all(isinstance(v,str) for v in [current,new,confirmation]) or not 1<=len(current)<=500 or not 14<=len(new)<=128:
  raise HTTPException(422,'New password must contain 14 to 128 characters')
 if new!=confirmation:raise HTTPException(422,'New password confirmation does not match')
 if new==current:raise HTTPException(422,'Choose a different password')
 key='password-limit:'+hashlib.sha256(session.username.encode()).hexdigest()+':'+str(int(time.time()//900))
 with Session.begin() as s:
  s.execute(text('BEGIN IMMEDIATE'))
  limit=s.get(Record,key);count=int(limit.data) if limit else 0
  if count>=5:raise HTTPException(429,'Too many attempts; try again in 15 minutes')
  if not limit:s.add(Record(id=key,kind='ratelimit',data='1'))
  else:limit.data=str(count+1)
  user=s.get(User,session.username)
  try:hasher.verify(user.password,current)
  except Exception:return __import__('fastapi').responses.JSONResponse({'detail':'Current password is incorrect'},status_code=400)
  user.password=hasher.hash(new)
  revoke_user_sessions(s,session.username)
 response.delete_cookie('studio_session',path='/',secure=os.getenv('APP_ENV')=='production',httponly=True,samesite='strict')
 return {'ok':True,'sign_in_required':True}

@app.get('/api/dashboard',dependencies=[Depends(auth)])
def dashboard():
 with Session() as s:
  jobs=s.scalars(select(Job)).all();products=s.scalars(select(Record).where(Record.kind=='product')).all()
  return dict(products=len(products),videos=sum(j.status=='completed' for j in jobs),failed=sum(j.status=='failed' for j in jobs),active=sum(j.status in ['queued','running'] for j in jobs),estimated_cost=sum(json.loads(j.data).get('reserved_cost',0) for j in jobs),recent_products=[payload(r) for r in products[-5:]],recent_jobs=[job_json(j) for j in jobs[-5:]],provider=google_verification.current_status())
@app.get('/api/products',dependencies=[Depends(auth)])
def products():
 with Session() as s:return [payload(r) for r in s.scalars(select(Record).where(Record.kind=='product').order_by(Record.created.desc())).all()]
@app.get('/api/tools/browser-import-extension.zip',dependencies=[Depends(auth)])
def download_browser_import_extension():
 return Response(content=browser_tools.extension_package(),media_type='application/zip',headers={'Content-Disposition':'attachment; filename="shopee-aff-browser-import.zip"'})
@app.post('/api/products/fetch-information')
def fetch_product_information(body:ProductFetchRequest,session=Depends(auth)):
 try:product_fetch.validate_url(body.url)
 except product_fetch.FetchFailure as error:raise HTTPException(422,str(error)) from None
 key='product-fetch-limit:'+hashlib.sha256(session.username.encode()).hexdigest()+':'+str(int(time.time()//60))
 with Session.begin() as s:
  s.execute(text('BEGIN IMMEDIATE'));row=s.get(Record,key);count=int(row.data) if row else 0
  if count>=10:raise HTTPException(429,'Too many fetch requests. Try again in one minute.')
  if row:row.data=str(count+1)
  else:s.add(Record(id=key,kind='ratelimit',data='1'))
 try:return product_fetch.fetch_information(body.url)
 except product_fetch.FetchFailure as error:raise HTTPException(422,str(error)) from None
@app.post('/api/products',dependencies=[Depends(auth)])
def create_product(p:Product):
 with Session.begin() as s:
  r=Record(id=uid(),kind='product',data=p.model_dump_json());s.add(r);s.flush();return payload(r)
@app.put('/api/products/{id}',dependencies=[Depends(auth)])
def update_product(id:str,p:Product):
 with Session.begin() as s:r=get_record(s,id,'product');r.data=p.model_dump_json();return payload(r)
@app.delete('/api/products/{id}',dependencies=[Depends(auth)])
def delete_product(id:str):
 with Session.begin() as s:
  s.execute(text('BEGIN IMMEDIATE'))
  r=get_record(s,id)
  if r.kind not in ('product','archived_product'):raise HTTPException(404,'Not found')
  # Jobs carry their own snapshots; retain the source and images for history.
  r.kind='archived_product'
 return {'ok':True}
@app.post('/api/products/csv/import',dependencies=[Depends(auth)])
async def csv_import(file:UploadFile):
 raw=await file.read(2*1024*1024+1)
 if len(raw)>2*1024*1024:raise HTTPException(413,'CSV limit is 2 MB')
 try:
  rows=list(csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))))
  if len(rows)>500:raise ValueError('Maximum 500 rows')
  ps=[Product.model_validate({k:v for k,v in row.items() if v and k in Product.model_fields}) for row in rows]
 except Exception as e:raise HTTPException(422,str(e)[:300])
 with Session.begin() as s:
  for p in ps:s.add(Record(id=uid(),kind='product',data=p.model_dump_json()))
 return {'imported':len(ps)}
@app.post('/api/products/{id}/images',dependencies=[Depends(auth)])
async def upload_image(id:str,file:UploadFile):
 raw=await file.read(12*1024*1024+1)
 if len(raw)>12*1024*1024:raise HTTPException(413,'Image limit is 12 MB')
 try:
  im=Image.open(io.BytesIO(raw));im.verify();im=Image.open(io.BytesIO(raw));im.thumbnail((2400,2400));im=im.convert('RGB')
 except Exception:raise HTTPException(422,'Invalid image; use JPEG, PNG or WebP')
 with Session.begin() as s:
  r=get_record(s,id,'product');p=json.loads(r.data)
  if len(p.get('images',[]))>=20:raise HTTPException(422,'Maximum 20 images')
  name=uid()+'.jpg';(STORAGE/'uploads').mkdir(exist_ok=True);im.save(STORAGE/'uploads'/name,'JPEG',quality=92)
  p.setdefault('images',[]).append(name);r.data=json.dumps(p,ensure_ascii=False);return payload(r)
@app.post('/api/products/{id}/import-images',dependencies=[Depends(auth)])
def import_product_images(id:str,body:ProductImageImport):
 from . import product_images
 if not body.authorized:raise HTTPException(422,'Confirm you are authorized to use the selected product images')
 urls=list(dict.fromkeys(body.urls))
 with Session() as s:get_record(s,id,'product')
 try:
  for url in urls:product_images.validate_url(url)
  deadline=time.monotonic()+30
  downloaded=[(url,product_images.download(url,deadline)) for url in urls]
 except product_fetch.FetchFailure as error:raise HTTPException(422,str(error)) from None
 saved=[]
 try:
  with Session.begin() as s:
   s.execute(text('BEGIN IMMEDIATE'));r=get_record(s,id,'product');p=json.loads(r.data)
   images=p.setdefault('images',[]);pending=[]
   for url,raw in downloaded:
    key='product-image-import:'+id+':'+hashlib.sha256(url.encode()).hexdigest();old=s.get(Record,key)
    if old and json.loads(old.data).get('name') in images:continue
    pending.append((key,old,raw))
   if len(images)+len(pending)>20:raise HTTPException(422,'Maximum 20 product images')
   (STORAGE/'uploads').mkdir(exist_ok=True)
   for key,old,raw in pending:
    name=uid()+'.jpg';path=STORAGE/'uploads'/name;path.write_bytes(raw);saved.append(path);images.append(name)
    if old:old.data=json.dumps({'name':name})
    else:s.add(Record(id=key,kind='product_image_import',data=json.dumps({'name':name})))
   r.data=json.dumps(p,ensure_ascii=False);result=payload(r)
  return result
 except Exception:
  for path in saved:path.unlink(missing_ok=True)
  raise
@app.get('/api/images/{name}',dependencies=[Depends(auth)])
def image(name:str):
 if not __import__('re').fullmatch(r'[a-f0-9]{32}\.jpg',name):raise HTTPException(404)
 p=STORAGE/'uploads'/name
 if not p.is_file():raise HTTPException(404)
 return FileResponse(p)
@app.post('/api/analyze',dependencies=[Depends(auth)])
def analyze(p:Project):
 with Session() as s: product=payload(get_record(s,p.product_id,'product'))
 if p.provider=='google':raise HTTPException(409,'Create and approve a Google project to run paid content analysis')
 return providers.mock_brief(product,p.duration,p.style,p.prompt_instructions).model_dump()
@app.get('/api/jobs',dependencies=[Depends(auth)])
def jobs():
 with Session() as s:return [job_json(j) for j in s.scalars(select(Job).where(Job.status!='archived').order_by(Job.created.desc())).all()]
@app.get('/api/jobs/{id}',dependencies=[Depends(auth)])
def job(id:str):
 with Session() as s:return job_json(get_job(s,id))
def estimate(p:Project):
 return budgets.breakdown(p,providers.config())['estimate_usd']
@app.post('/api/estimate',dependencies=[Depends(auth)])
def estimate_api(p:Project):return budgets.quote(p,providers.config())
@app.post('/api/jobs',dependencies=[Depends(auth)])
def create_job(p:Project):
 cost=estimate(p);c=providers.config()
 if not c.unlimited_budget and (not p.approved or cost>p.approved_budget):raise HTTPException(422,'Explicit approval and sufficient budget required')
 if not c.unlimited_budget and budgets.requires_quote(p) and cost>c.max_video:raise HTTPException(422,'Per-video budget exceeded')
 if p.brief and len(p.brief.scenes)!=__import__('math').ceil(p.duration/8):raise HTTPException(422,'Storyboard scene count must match target duration')
 with Session.begin() as s:
  s.execute(text('BEGIN IMMEDIATE'));product=payload(get_record(s,p.product_id,'product'))
  # One browser request key represents one project, even if the HTTP response is lost.
  request_digest=hashlib.sha256(p.model_dump_json().encode()).hexdigest()
  request_row=s.get(Record,'job-request:'+p.request_id) if p.request_id else None
  if request_row:
   previous=json.loads(request_row.data)
   if previous['digest']!=request_digest:raise HTTPException(409,'Request key was already used for different project settings')
   return job_json(get_job(s,previous['job_id']))
  quote_row=quote_value=None
  if budgets.requires_quote(p):
   quote_row,quote_value=budgets.validate_quote(s,p,c,get_record(s,p.product_id,'product'))
   if p.provider=='google':
    try:providers.credentials()
    except Exception as error:raise classify(error) from None
   if elevenlabs.selected(p.model_dump()):
    elevenlabs.key()
    if not (p.elevenlabs_voice_id or elevenlabs.config().voice_id) or not .7<=p.speed<=1.2:raise elevenlabs.SpeechFailure('configuration')
  if p.accuracy and not product.get('images'):raise HTTPException(422,'Upload a product image in Studio or My Products before using Product Accuracy Mode. Use a photo you own or are authorized to use.')
  all_jobs=s.scalars(select(Job)).all()
  previews=s.scalars(select(Record).where(Record.kind=='voice_preview')).all()
  now=time.time()
  for period,budget in [(86400,c.daily_budget),(86400*31,c.monthly_budget)]:
   used=sum(json.loads(j.data).get('reserved_cost',0) for j in all_jobs if j.created>=now-period)+sum(json.loads(r.data).get('estimated_cost',0) for r in previews if r.created>=now-period)
   if not c.unlimited_budget and cost+used>budget:raise HTTPException(422,'Daily or monthly budget exceeded')
  data=p.model_dump();data['reserved_cost']=cost;data['pricing_snapshot']=c.model_dump();data['product_snapshot']=product
  if c.unlimited_budget:data.update(approved=True,approved_budget=cost)
  if elevenlabs.selected(data):data['voice_snapshot']=elevenlabs.config().model_dump()
  if p.provider!='google' and not p.brief:data['brief']=providers.mock_brief(product,p.duration,p.style,p.prompt_instructions).model_dump()
  j=Job(id=uid(),product_id=p.product_id,status='draft',stage='Review storyboard / upload assets',data=json.dumps(data,ensure_ascii=False));s.add(j);s.flush()
  if p.regenerate_source:
   source=get_job(s,p.regenerate_source);old=json.loads(source.data)
   if source.status!='completed' or old['product_id']!=p.product_id or old['provider']!=p.provider or old['duration']!=p.duration or (p.regenerate_scene is None and not p.regenerate_voice) or (p.regenerate_scene is not None and p.regenerate_scene>=len(old['brief']['scenes'])):raise HTTPException(422,'Source project must match product, provider and duration')
   data['brief']=old['brief'];j.data=json.dumps(data,ensure_ascii=False)
   folder=STORAGE/'jobs'/j.id;folder.mkdir(parents=True,exist_ok=True)
   for i in range(len(old['brief']['scenes'])):
    for filename in [f'scene-{i}.mp4',f'voice-{i}.mp3']:
     src=STORAGE/'jobs'/source.id/filename
     if filename.endswith('.mp3') and (p.narration_provider!=old.get('narration_provider','auto') or p.elevenlabs_voice_id!=old.get('elevenlabs_voice_id','') or (elevenlabs.selected(data) and old.get('approval',{}).get('voice_fingerprint')!=elevenlabs.fingerprint())):continue
     if src.exists() and not (i==p.regenerate_scene and filename.endswith('.mp4')) and not (p.regenerate_voice and filename.endswith('.mp3')):shutil.copy2(src,folder/filename)
  if quote_row:budgets.approve_job(s,j,p,c,quote_row,quote_value)
  if p.request_id:s.add(Record(id='job-request:'+p.request_id,kind='job_request',data=json.dumps({'digest':request_digest,'job_id':j.id})))
  return job_json(j)
@app.delete('/api/jobs/{id}',dependencies=[Depends(auth)])
def archive_job(id:str):
 with Session.begin() as s:
  j=get_job(s,id)
  if j.status=='archived':return {'ok':True,'restore':f'/api/jobs/{id}/restore'}
  if j.status in ['running','queued']:raise HTTPException(409,'Cancel active job first')
  data=json.loads(j.data);data['previous_status']=j.status;j.data=json.dumps(data,ensure_ascii=False);j.status='archived'
 return {'ok':True,'restore':f'/api/jobs/{id}/restore'}
@app.post('/api/jobs/{id}/published',dependencies=[Depends(auth)])
async def published(id:str,request:Request):
 body=await request.json();url=str(body.get('url',''))
 Product(name='Publication',url=url)
 with Session.begin() as s:
  j=get_job(s,id);data=json.loads(j.data);data['publication']={'url':url,'date':time.time()};j.data=json.dumps(data,ensure_ascii=False)
 return {'ok':True}
@app.post('/api/jobs/{id}/{action}',dependencies=[Depends(auth)])
def action(id:str,action:str):
 with Session.begin() as s:
  j=get_job(s,id)
  if action=='start':
   if j.status!='draft':raise HTTPException(409,'Only draft projects can start')
   data=json.loads(j.data)
   if data.get('narration_provider')=='uploaded' and data.get('narration') and not (STORAGE/'jobs'/id/'uploaded-narration').exists():raise HTTPException(422,'Upload narration before starting')
   if data.get('provider')=='google':
    if not data.get('approved') or data.get('approved_budget',0)<data.get('reserved_cost',0):raise HTTPException(422,'Approve this project in Studio before starting')
    approval=data.get('approval')
    if approval and approval['fingerprint']!=google_verification.fingerprint():raise HTTPException(409,'Google configuration changed; create a new approved project')
   if elevenlabs.selected(data):
    if not data.get('approved') or data.get('approval',{}).get('voice_fingerprint')!=elevenlabs.fingerprint():raise HTTPException(409,'Approve the current ElevenLabs voice settings in Studio before starting')
   j.status='queued';j.stage='Queued'
  elif action=='cancel':
   if j.status=='completed':raise HTTPException(409,'Already completed')
   j.status='cancelled';j.stage='Cancelled'
  elif action in ['retry','resume']:
   if j.status not in ['failed','cancelled']:raise HTTPException(409,'Job must be failed or cancelled')
   uncertain=s.scalars(select(Operation).where(Operation.job_id==id,Operation.state.in_(['intent','submission_uncertain','rejected','failed']))).all()
   if uncertain:raise HTTPException(409,'Uncertain paid submission. Check the originating provider and saved assets before resuming; automatic resubmission is blocked')
   j.status='queued';j.error='';j.stage='Resuming existing assets'
   data=json.loads(j.data);data.pop('last_error',None);j.data=json.dumps(data,ensure_ascii=False)
  elif action=='duplicate':
   data=json.loads(j.data);data['reserved_cost']=0;data['approved']=False
   new=Job(id=uid(),product_id=j.product_id,status='draft',data=json.dumps(data,ensure_ascii=False));s.add(new);s.flush();return job_json(new)
  elif action=='restore':
   if j.status!='archived':raise HTTPException(409,'Job is not archived')
   j.status=json.loads(j.data).get('previous_status','draft')
  else:raise HTTPException(404)
  j.updated=time.time();return job_json(j)
@app.put('/api/jobs/{id}/content',dependencies=[Depends(auth)])
def edit_content(id:str,b:Brief):
 with Session.begin() as s:
  j=get_job(s,id)
  if j.status not in ['draft','completed']:raise HTTPException(409,'Edit only drafts or completed captions')
  data=json.loads(j.data)
  if j.status=='draft':data['brief']=b.model_dump()
  else:
   data['brief']['caption']=b.caption;data['brief']['hashtags']=b.hashtags
  j.data=json.dumps(data,ensure_ascii=False)
  if j.status=='completed':
   from .media import export
   export(STORAGE/'jobs'/id,data['product_snapshot'],data)
 return {'ok':True}
@app.post('/api/jobs/{id}/assets/{kind}',dependencies=[Depends(auth)])
async def upload_asset(id:str,kind:str,file:UploadFile):
 with Session() as s:
  j=get_job(s,id)
  if j.status!='draft':raise HTTPException(409,'Upload assets before starting')
  data=json.loads(j.data)
 if kind!='narration' and not __import__('re').fullmatch(r'scene-[0-9]+',kind):raise HTTPException(422,'Invalid asset type')
 if kind.startswith('scene') and data['provider']!='manual':raise HTTPException(422,'Select Manual Flow provider to import clips')
 raw=await file.read(100*1024*1024+1)
 if len(raw)>100*1024*1024:raise HTTPException(413,'Maximum 100 MB')
 folder=STORAGE/'jobs'/id;folder.mkdir(parents=True,exist_ok=True);tmp=folder/('upload-'+uid());tmp.write_bytes(raw)
 try:
  from .media import probe
  info=probe(tmp);codec='audio' if kind=='narration' else 'video'
  if not any(x['codec_type']==codec for x in info['streams']):raise ValueError('Wrong media type')
  if codec=='video' and float(info['format']['duration'])<8:raise ValueError('Each imported scene must be at least 8 seconds')
  dest=folder/('uploaded-narration' if kind=='narration' else kind+'-import')
  tmp.replace(dest)
 except Exception:tmp.unlink(missing_ok=True);raise HTTPException(422,'Invalid media; clips must be at least 8 seconds')
 return {'ok':True}
@app.get('/api/jobs/{id}/download/{name}',dependencies=[Depends(auth)])
def download(id:str,name:str):
 if name not in ['final_video.mp4','thumbnail.jpg','export.zip','caption.txt','hashtags.txt','product_link.txt','project_metadata.json','subtitles.ass','narration.wav']:raise HTTPException(404)
 with Session() as s:
  j=get_job(s,id)
  if j.status!='completed':raise HTTPException(409,'Export not ready')
 p=STORAGE/'jobs'/id/name
 if not p.is_file():raise HTTPException(404)
 return FileResponse(p,filename=None if name.endswith(('.mp4','.jpg','.wav')) else name)
@app.get('/api/settings',dependencies=[Depends(auth)])
def settings():return dict(provider=providers.config().model_dump(),identity=providers.identity(),status=google_verification.current_status(),has_credentials=bool(setting('credential')),defaults=setting('defaults',{}))
@app.get('/api/settings/elevenlabs',dependencies=[Depends(auth)])
def elevenlabs_settings():return {'config':elevenlabs.config().model_dump(),'configured':bool(setting('elevenlabs_credential')),'revision':elevenlabs.fingerprint(),'status':elevenlabs.status()}
@app.put('/api/settings/elevenlabs',dependencies=[Depends(auth)])
def save_elevenlabs(c:ElevenLabsConfig):
 from .provider_settings import update_settings
 update_settings({'elevenlabs_config':c.model_dump()});return {'ok':True}
@app.post('/api/settings/elevenlabs/key',dependencies=[Depends(auth)])
async def save_elevenlabs_key(request:Request):
 from .provider_settings import update_settings
 try:
  body=await request.json();value=body.get('key')
  if not isinstance(value,str) or not __import__('re').fullmatch(r'[A-Za-z0-9_-]{20,256}',value):raise ValueError()
 except Exception:raise HTTPException(422,'Invalid ElevenLabs API key')
 update_settings({'elevenlabs_credential':cipher().encrypt(value.encode()).decode(),'elevenlabs_status':{'status':'Key saved - verification required','live_verified':False}})
 return {'configured':True}
@app.post('/api/settings/elevenlabs/test',dependencies=[Depends(auth)])
def verify_elevenlabs():return elevenlabs.verify()
@app.get('/api/settings/elevenlabs/preview-estimate',dependencies=[Depends(auth)])
def eleven_preview_estimate():return elevenlabs.preview_estimate()
@app.post('/api/settings/elevenlabs/preview',dependencies=[Depends(auth)])
def eleven_preview(body:VoicePreview):
 cost=elevenlabs.preview_estimate()['estimate_usd']
 if not body.approved or body.approved_budget<cost:raise HTTPException(422,'Approve a sufficient preview budget before generating real audio')
 if not elevenlabs.config().voice_id:raise elevenlabs.SpeechFailure('configuration')
 id=hashlib.sha256(('eleven:'+body.request_id).encode()).hexdigest()[:32]
 with Session.begin() as s:
  s.execute(text('BEGIN IMMEDIATE'))
  row=s.get(Record,'eleven-preview:'+id)
  if row:
   data=json.loads(row.data)
   return data.get('result',{'status':'running','message':'Preview request already recorded; automatic resubmission blocked'})
  cost=elevenlabs.preview_estimate()['estimate_usd']
  if body.approved_budget<cost:raise HTTPException(409,'Voice pricing changed; approve the new preview estimate')
  jobs=s.scalars(select(Job)).all();previews=s.scalars(select(Record).where(Record.kind=='voice_preview')).all();limits=providers.config();now=time.time()
  for period,budget in [(86400,limits.daily_budget),(86400*31,limits.monthly_budget)]:
   used=sum(json.loads(j.data).get('reserved_cost',0) for j in jobs if j.created>=now-period)+sum(json.loads(r.data).get('estimated_cost',0) for r in previews if r.created>=now-period)
   if cost+used>budget:raise HTTPException(422,'Daily or monthly budget exceeded')
  s.add(Record(id='eleven-preview:'+id,kind='voice_preview',data=json.dumps({'state':'running','estimated_cost':cost,'approved_budget':body.approved_budget,'fingerprint':elevenlabs.fingerprint()})))
 try:
  folder=STORAGE/'provider-tests'/id;folder.mkdir(parents=True,exist_ok=True)
  elevenlabs.speech(elevenlabs.PREVIEW_TEXT,folder/'preview.mp3',elevenlabs.config().voice_id,1)
  elevenlabs.record_success('preview:'+id)
  url=f'/api/settings/tests/{id}/audio';value=elevenlabs.status();value['preview_audio_url']=url;set_setting('elevenlabs_status',value)
  result={'status':'completed','live_verified':True,'audio_url':url,'estimated_cost_usd':cost}
 except Exception as error:result={'status':'failed','live_verified':False,'error':elevenlabs.failure(error).public(),'estimated_cost_usd':cost}
 with Session.begin() as s:
  row=s.get(Record,'eleven-preview:'+id);data=json.loads(row.data);data['state']='done';data['result']=result;row.data=json.dumps(data)
 return result
@app.put('/api/settings/provider',dependencies=[Depends(auth)])
def save_provider(c:ProviderConfig):
 from .provider_settings import update_settings
 update_settings({'provider':c.model_dump(),'provider_status':{'status':'Configuration saved - live checks required','live_verified':False}})
 return {'ok':True}
@app.post('/api/settings/credentials',dependencies=[Depends(auth)])
async def save_credentials(file:UploadFile):
 raw=await file.read(65537)
 try:
  if len(raw)>65536:raise ValueError()
  info=json.loads(raw)
  if info.get('type')!='service_account' or not all(info.get(k) for k in ['private_key','client_email','project_id','token_uri']):raise ValueError()
  if info['token_uri']!='https://oauth2.googleapis.com/token':raise ValueError()
  if info.get('universe_domain','googleapis.com')!='googleapis.com':raise ValueError()
  from google.oauth2 import service_account
  service_account.Credentials.from_service_account_info(info)
 except Exception:raise HTTPException(422,'Invalid Google service-account JSON')
 from .provider_settings import update_settings
 c=providers.config();c.project=info['project_id']
 update_settings({'credential':cipher().encrypt(raw).decode(),'provider':c.model_dump(),'provider_status':{'status':'Credentials parsed - authentication and API test required','email':info['client_email'],'live_verified':False}})
 return {'email':info['client_email'],'project':info['project_id']}
@app.post('/api/settings/test',dependencies=[Depends(auth)])
def test_provider(body:ConnectionTest):
 if not body.approve_live_checks:raise HTTPException(422,'Approve the small live Gemini/TTS requests before testing; no Veo video will be submitted')
 test_id=hashlib.sha256(body.request_id.encode()).hexdigest()[:32]
 with Session.begin() as s:
  s.execute(text('BEGIN IMMEDIATE'))
  row=s.get(Record,'connection-test:'+test_id)
  if row:
   value=json.loads(row.data)
   if value.get('fingerprint',value.get('result',{}).get('fingerprint')) not in [None,google_verification.fingerprint()]:raise HTTPException(409,'Google configuration changed; run a new connection test')
   if value['state']=='running':return {'status':'Live checks pending or interrupted — automatic repetition blocked','test_id':test_id,'checks':{},'live_verified':google_verification.veo_status()['live_verified']}
   return value['result']
  if any(json.loads(r.data).get('state')=='running' and time.time()-r.created<600 for r in s.scalars(select(Record).where(Record.kind=='connection_test')).all()):raise HTTPException(409,'A connection test is already running')
  s.add(Record(id='connection-test:'+test_id,kind='connection_test',data=json.dumps({'state':'running','fingerprint':google_verification.fingerprint()})))
 try:r=providers.test_connection(test_id)
 except Exception as error:r={'status':'Connection check failed','checks':{'connection':{'status':'failed',**classify(error).public()}},'live_verified':google_verification.veo_status()['live_verified'],'veo':google_verification.veo_status()}
 with Session.begin() as s:s.get(Record,'connection-test:'+test_id).data=json.dumps({'state':'done','fingerprint':google_verification.fingerprint(),'result':r})
 set_setting('provider_status',r);return r
@app.get('/api/settings/tests/{test_id}/audio',dependencies=[Depends(auth)])
def test_audio(test_id:str):
 if not __import__('re').fullmatch(r'[a-f0-9]{32}',test_id):raise HTTPException(404)
 file=STORAGE/'provider-tests'/test_id/'preview.mp3'
 if not file.is_file():raise HTTPException(404)
 return FileResponse(file,media_type='audio/mpeg')
@app.put('/api/settings/defaults',dependencies=[Depends(auth)])
async def defaults(request:Request):
 body=await request.json()
 if len(json.dumps(body))>10000:raise HTTPException(422)
 set_setting('defaults',body);return {'ok':True}
@app.get('/api/prompts',dependencies=[Depends(auth)])
def video_prompts():
 from .prompts import list_prompts
 with Session() as s:return list_prompts(s)
@app.post('/api/prompts',dependencies=[Depends(auth)])
def add_video_prompt(body:VideoPrompt):
 id=uid()
 with Session.begin() as s:s.add(Record(id='prompt:'+id,kind='video_prompt',data=body.model_dump_json()))
 return {'id':id,**body.model_dump()}
@app.put('/api/prompts/{id}',dependencies=[Depends(auth)])
def edit_video_prompt(id:str,body:VideoPrompt):
 from .prompts import list_prompts
 with Session.begin() as s:
  s.execute(text('BEGIN IMMEDIATE'))
  if not any(p['id']==id for p in list_prompts(s)):raise HTTPException(404,'Prompt not found')
  r=s.get(Record,'prompt:'+id)
  if r:r.data=body.model_dump_json()
  else:s.add(Record(id='prompt:'+id,kind='video_prompt',data=body.model_dump_json()))
 return {'id':id,**body.model_dump()}
@app.get('/api/templates',dependencies=[Depends(auth)])
def templates():
 presets=['Problem → Solution','Product Review','Quick Sales Promotion','Lifestyle Video','Premium Product Showcase','Product Demonstration','Educational Product Explanation']
 return presets+setting('templates',[])
@app.post('/api/templates',dependencies=[Depends(auth)])
async def add_template(request:Request):
 body=await request.json();name=str(body.get('name','')).strip()[:100]
 if not name:raise HTTPException(422,'Enter a template name')
 set_setting('templates',list(dict.fromkeys(setting('templates',[])+[name])));return {'ok':True}
@app.get('/api/system',dependencies=[Depends(auth)])
def system():
 beat=setting('worker_heartbeat',0)
 return dict(version='1.1.0',environment=os.getenv('APP_ENV','development'),url=os.getenv('APP_URL',''),database='ok',backend='ok',worker='online' if time.time()-beat<45 else 'offline',worker_last_seen=beat,free_disk_gb=round(shutil.disk_usage(STORAGE).free/1024**3,2),google=google_verification.current_status(),checked=time.time())
@app.exception_handler(GoogleFailure)
async def google_error(request,error):return __import__('fastapi').responses.JSONResponse({'detail':str(error),'error':error.public()},status_code=422)
@app.exception_handler(elevenlabs.SpeechFailure)
async def speech_error(request,error):return __import__('fastapi').responses.JSONResponse({'detail':str(error),'error':error.public()},status_code=422)
@app.exception_handler(ValueError)
async def value_error(request,e):return __import__('fastapi').responses.JSONResponse({'detail':str(e)[:500]},status_code=422)
