"""Editable creative directions. Jobs retain independent prompt snapshots."""
from .db import Record,payload
from sqlalchemy import select
PRESETS=[
('Clean Product Showcase','Use a clean studio background, soft lighting and slow close-ups of verified product details.'),
('Problem to Solution','Open with an everyday problem and explain how documented product features may address it. Avoid unsupported performance claims.'),
('Honest Product Overview','Introduce documented features and intended use. Do not imply personal experience or invented customer reviews.'),
('Lifestyle Story','Show the product in a plausible everyday setting with natural lighting and a simple beginning, middle and end.'),
('Premium Cinematic','Use cinematic lighting, restrained motion and elegant composition. Focus on visible materials and real design details.'),
('Detail First','Build the story around close-ups of verified details. Preserve the exact product shape, proportions and accessories.'),
('How to Use','Explain only documented usage steps. Do not invent functions, accessories or safety assurances.'),
('Three Key Features','Organize the story around up to three verified features. Use fewer if necessary rather than inventing details.'),
('Quick Discovery','Use a concise opening and fast clean cuts. End with an affiliate disclosure and invitation to check current listing details.'),
('Calm Minimalist','Use gentle motion, uncluttered framing and calm narration focused on accurate appearance and verified information.')]
def list_prompts(s):
 overrides={r.id.removeprefix('prompt:'):payload(r) for r in s.scalars(select(Record).where(Record.kind=='video_prompt')).all()}
 result=[]
 for i,(name,instructions) in enumerate(PRESETS):
  id='preset-'+str(i+1);r=overrides.pop(id,None)
  result.append({'id':id,'name':name,'instructions':instructions} if r is None else {**r,'id':id})
 return result+[{**r,'id':id} for id,r in overrides.items()]
