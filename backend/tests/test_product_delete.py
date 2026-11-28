import json
from test_studio import c,product
from app.db import Session,Record,Job


def test_delete_product_with_history_archives_without_losing_jobs(c):
 p=product(c)
 j=c.post('/api/jobs',json={'product_id':p['id'],'provider':'mock','duration':15,'approved':True}).json()
 assert c.delete('/api/products/'+p['id']).status_code==200
 assert p['id'] not in [x['id'] for x in c.get('/api/products').json()]
 assert p['id'] not in [x['id'] for x in c.get('/api/dashboard').json()['recent_products']]
 with Session() as s:
  assert s.get(Record,p['id']).kind=='archived_product'
  assert json.loads(s.get(Job,j['id']).data)['product_snapshot']['name']==p['name']
 assert c.get('/api/images/'+p['images'][0]).status_code==200
 assert c.delete('/api/products/'+p['id']).status_code==200
 assert c.put('/api/products/'+p['id'],json={'name':'Should not reappear'}).status_code==404
 assert c.post('/api/jobs',json={'product_id':p['id'],'provider':'mock','duration':15,'approved':True}).status_code==404


def test_delete_only_accepts_products(c):
 assert c.delete('/api/products/unknown-product').status_code==404
 with Session.begin() as s:s.add(Record(id='delete-setting-test',kind='setting',data='{}'))
 assert c.delete('/api/products/delete-setting-test').status_code==404
 with Session() as s:assert s.get(Record,'delete-setting-test').kind=='setting'
