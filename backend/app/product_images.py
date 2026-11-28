"""Download only selected public Shopee CDN images; never forward browser cookies."""
import io,time,re,http.client
from urllib.parse import urlsplit,urljoin
from PIL import Image
from .product_fetch import FetchFailure,public_addresses,PinnedHTTPS
HOSTS=('susercontent.com','shopee.co.th','shopee.com')
LIMIT=12*1024*1024

def validate_url(value):
 if not isinstance(value,str) or len(value)>2000 or re.search(r'[\x00-\x20\\]',value):raise FetchFailure('Invalid product image URL')
 try:u=urlsplit(value);port=u.port
 except ValueError:raise FetchFailure('Invalid product image URL') from None
 if u.scheme!='https' or not u.hostname or u.username is not None or u.password is not None or port not in (None,443) or not any(u.hostname==h or u.hostname.endswith('.'+h) for h in HOSTS):raise FetchFailure('Use a public HTTPS Shopee image URL')
 if not u.path.startswith('/file/'):raise FetchFailure('Only Shopee product image paths are supported')
 return u

def download(value,deadline):
 for _ in range(4):
  u=validate_url(value);address=public_addresses(u.hostname)[0];remaining=deadline-time.monotonic()
  if remaining<=0:raise FetchFailure('Product image import timed out')
  connection=PinnedHTTPS(u.hostname,address,min(8,remaining))
  try:
   connection.request('GET',u.path+('?' + u.query if u.query else ''),headers={'User-Agent':'ShopeeAffAIStudio/1.3','Accept':'image/jpeg,image/png,image/webp','Accept-Encoding':'identity'})
   response=connection.getresponse()
   if response.status in (301,302,303,307,308):
    value=urljoin(value,response.getheader('Location',''));continue
   if response.status!=200:raise FetchFailure('Shopee did not allow this image download. Upload the image manually instead.')
   if response.getheader('Content-Type','').split(';')[0].lower() not in ('image/jpeg','image/png','image/webp'):raise FetchFailure('Unsupported image response')
   raw=bytearray()
   while True:
    if time.monotonic()>deadline:raise FetchFailure('Product image import timed out')
    part=response.read1(min(65536,LIMIT+1-len(raw)))
    if not part:break
    raw.extend(part)
    if len(raw)>LIMIT:raise FetchFailure('Product image exceeds 12 MB')
   return normalize(bytes(raw))
  except (OSError,http.client.HTTPException):raise FetchFailure('Could not download the product image. Try again or upload it manually.') from None
  finally:connection.close()
 raise FetchFailure('Too many image redirects')

def normalize(raw):
 try:
  with Image.open(io.BytesIO(raw)) as image:
   if image.width*image.height>25000000:raise ValueError('Image dimensions too large')
   image.load();image.thumbnail((2400,2400));out=io.BytesIO();image.convert('RGB').save(out,'JPEG',quality=92);return out.getvalue()
 except Exception:raise FetchFailure('Invalid product image; upload JPEG, PNG or WebP manually') from None
