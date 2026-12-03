import asyncio, os, sqlite3, secrets, hashlib, hmac, re, time, smtplib, ssl, base64, io, logging
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
from email.message import EmailMessage
from pathlib import Path
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps, UnidentifiedImageError

ROOT=Path(__file__).resolve().parent
DATA=Path(os.environ.get('IDLE_DATA_DIR',ROOT/'data')); DATA.mkdir(parents=True,exist_ok=True)
DB=DATA/'idle.sqlite3'
PROD=os.environ.get('IDLE_ENV')=='production'
BASE=os.environ.get('IDLE_BASE_URL','http://localhost:8000').rstrip('/')
ADMIN=os.environ.get('IDLE_ADMIN_EMAIL','').lower().strip()
SUPPORT=os.environ.get('IDLE_SUPPORT_EMAIL','').strip()
OPERATOR=os.environ.get('IDLE_OPERATOR','').strip()
CATEGORIES=['Parking','Tools','Storage','Workspaces','EV charging','Clothing','Private spaces','Expert time','Retail space']
IST=timezone(timedelta(hours=5,minutes=30)); Image.MAX_IMAGE_PIXELS=18_000_000
app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None)

def connect():
    c=sqlite3.connect(DB,timeout=15,isolation_level=None); c.row_factory=sqlite3.Row
    c.execute('PRAGMA foreign_keys=ON'); c.execute('PRAGMA busy_timeout=15000'); return c
@contextmanager
def tx(write=False):
    c=connect()
    try:
        c.execute('BEGIN IMMEDIATE' if write else 'BEGIN'); yield c; c.commit()
    except BaseException: c.rollback(); raise
    finally: c.close()

def init():
    c=connect(); c.execute('PRAGMA journal_mode=WAL')
    c.executescript('''
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,name TEXT NOT NULL,email TEXT NOT NULL UNIQUE,password TEXT NOT NULL,phone TEXT NOT NULL,verified INTEGER DEFAULT 0,created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY,user_id INTEGER REFERENCES users(id),expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS email_tokens(token TEXT PRIMARY KEY,user_id INTEGER REFERENCES users(id),kind TEXT NOT NULL,expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS listings(id INTEGER PRIMARY KEY,owner_id INTEGER NOT NULL REFERENCES users(id),title TEXT NOT NULL,category TEXT NOT NULL,city TEXT NOT NULL,area TEXT NOT NULL,address TEXT NOT NULL,description TEXT NOT NULL,price INTEGER NOT NULL,open_time TEXT NOT NULL,close_time TEXT NOT NULL,photo BLOB NOT NULL,status TEXT NOT NULL DEFAULT 'pending',created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS bookings(id INTEGER PRIMARY KEY,listing_id INTEGER NOT NULL REFERENCES listings(id),renter_id INTEGER NOT NULL REFERENCES users(id),start INTEGER NOT NULL,end INTEGER NOT NULL,total INTEGER NOT NULL,status TEXT NOT NULL DEFAULT 'confirmed',payment TEXT NOT NULL DEFAULT 'unreported',created INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS bookings_range ON bookings(listing_id,status,start,end);
CREATE TABLE IF NOT EXISTS saved(user_id INTEGER REFERENCES users(id),listing_id INTEGER REFERENCES listings(id),PRIMARY KEY(user_id,listing_id));
CREATE TABLE IF NOT EXISTS limits(bucket TEXT PRIMARY KEY,count INTEGER NOT NULL,expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS reports(id INTEGER PRIMARY KEY,user_id INTEGER REFERENCES users(id),listing_id INTEGER REFERENCES listings(id),reason TEXT NOT NULL,created INTEGER NOT NULL,status TEXT NOT NULL DEFAULT 'open');
'''); c.close()
init()

def now(): return int(time.time())
def fail(msg,code=400): raise HTTPException(code,msg)
def tokenhash(x): return hashlib.sha256(x.encode()).hexdigest()
def password_hash(p):
    salt=secrets.token_hex(16); return salt+':'+hashlib.scrypt(p.encode(),salt=bytes.fromhex(salt),n=2**15,r=8,p=1,maxmem=64*1024*1024).hex()
def valid_password(p,h):
    try:
        salt,digest=h.split(':'); return hmac.compare_digest(digest,hashlib.scrypt(p.encode(),salt=bytes.fromhex(salt),n=2**15,r=8,p=1,maxmem=64*1024*1024).hex())
    except Exception: return False

def field(d,k,lo=1,hi=200):
    v=d.get(k,'');
    if not isinstance(v,str) or not lo<=len(v.strip())<=hi: fail(f'{k.replace("_"," ").capitalize()} must have {lo}–{hi} characters.')
    return v.strip()
async def body(r):
    try:
        chunks=[]; size=0
        async for chunk in r.stream():
            size+=len(chunk)
            if size>6_000_000: fail('Upload is too large.',413)
            chunks.append(chunk)
        import json
        d=json.loads(b''.join(chunks))
        if not isinstance(d,dict): fail('Invalid request.')
        return d
    except HTTPException: raise
    except Exception: fail('Invalid request.')

def user(r,required=True,admin=False):
    raw=r.cookies.get('idle_session','')
    with tx() as c: u=c.execute('SELECT u.* FROM users u JOIN sessions s ON u.id=s.user_id WHERE s.token=? AND s.expires>? AND u.verified=1',(tokenhash(raw),now())).fetchone() if raw else None
    if required and not u: fail('Sign in to continue.',401)
    if admin and (not u or not ADMIN or u['email']!=ADMIN): fail('Not authorized.',403)
    return u

def limit(r,action,n=10,period=900):
    ip=r.client.host if r.client else 'unknown'; key=action+':'+ip
    with tx(True) as c:
        c.execute('DELETE FROM limits WHERE expires<=?',(now(),)); row=c.execute('SELECT * FROM limits WHERE bucket=?',(key,)).fetchone()
        if row and row['count']>=n: fail('Too many attempts. Try again later.',429)
        if row: c.execute('UPDATE limits SET count=count+1 WHERE bucket=?',(key,))
        else: c.execute('INSERT INTO limits VALUES(?,?,?)',(key,1,now()+period))

def send_mail(to,subject,content):
    host=os.environ.get('SMTP_HOST'); sender=os.environ.get('SMTP_FROM'); login=os.environ.get('SMTP_USER'); pwd=os.environ.get('SMTP_PASSWORD')
    if not host or not sender: fail('Email service is not configured. Registration is unavailable.',503)
    m=EmailMessage(); m['From']=sender; m['To']=to; m['Subject']=subject; m.set_content(content)
    try:
        port=int(os.environ.get('SMTP_PORT','587'))
        if port==465:
            with smtplib.SMTP_SSL(host,port,timeout=12,context=ssl.create_default_context()) as s:
                if login: s.login(login,pwd or '')
                s.send_message(m)
        else:
            with smtplib.SMTP(host,port,timeout=12) as s:
                s.starttls(context=ssl.create_default_context());
                if login: s.login(login,pwd or '')
                s.send_message(m)
    except Exception: logging.exception('Email delivery failure'); fail('Email delivery failed. Please try again later.',503)

def email_token(uid,email,kind):
    raw=secrets.token_urlsafe(32)
    with tx(True) as c:
        c.execute('DELETE FROM email_tokens WHERE expires<=? OR (user_id=? AND kind=?)',(now(),uid,kind)); c.execute('INSERT INTO email_tokens VALUES(?,?,?,?)',(tokenhash(raw),uid,kind,now()+3600))
    send_mail(email,'Lelo — '+('verify your email' if kind=='verify' else 'reset your password'),f'Open this link within one hour: {BASE}/?action={kind}&token={raw}\nIf you did not request this, ignore this email.')

@app.middleware('http')
async def security(r,call_next):
    if r.method not in ('GET','HEAD','OPTIONS'):
        # Strict same-origin plus non-simple header: protects cookie-authenticated mutations.
        origin=r.headers.get('origin'); expected=BASE if PROD else str(r.base_url).rstrip('/')
        if r.headers.get('x-idle-request')!='1' or (origin and origin!=expected): return JSONResponse({'detail':'Invalid request origin.'},403)
        try: length=int(r.headers.get('content-length','0') or '0')
        except ValueError: return JSONResponse({'detail':'Invalid content length.'},400)
        if length>6_000_000: return JSONResponse({'detail':'Request too large.'},413)
    response=await call_next(r)
    response.headers['X-Content-Type-Options']='nosniff'; response.headers['X-Frame-Options']='DENY'; response.headers['Referrer-Policy']='no-referrer'
    response.headers['Content-Security-Policy']="default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' blob:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
    response.headers['Permissions-Policy']='camera=(), microphone=(), geolocation=()'
    if PROD: response.headers['Strict-Transport-Security']='max-age=31536000'
    if r.url.path.startswith('/api'): response.headers['Cache-Control']='no-store'
    return response

@app.get('/health')
def health():
    with tx() as c: c.execute('SELECT 1')
    return {'status':'ok'}
@app.get('/api/me')
def me(r:Request):
    u=user(r,False); return {'user':{'id':u['id'],'name':u['name'],'email':u['email'],'admin':bool(ADMIN and u['email']==ADMIN)} if u else None,'email_ready':bool(os.environ.get('SMTP_HOST') and os.environ.get('SMTP_FROM')),'support':SUPPORT,'operator':OPERATOR}
@app.post('/api/register')
async def register(r:Request):
    limit(r,'register',5); d=await body(r); name=field(d,'name',2,80); email=field(d,'email',5,254).lower(); p=field(d,'password',12,128); phone=field(d,'phone',10,18)
    if not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+',email) or not re.fullmatch(r'\+?[0-9]{10,15}',phone): fail('Enter a valid email and phone number (digits, optional +).')
    if d.get('consent') is not True: fail('Accept the terms and privacy notice.')
    if not os.environ.get('SMTP_HOST') or not os.environ.get('SMTP_FROM'): fail('Email service is not configured. Registration is unavailable.',503)
    if PROD and (not ADMIN or not SUPPORT or not OPERATOR or not BASE.startswith('https://')): fail('Launch configuration is incomplete. Registration is unavailable.',503)
    with tx(True) as c:
        old=c.execute('SELECT * FROM users WHERE email=?',(email,)).fetchone()
        if old: fail('An account already exists. Use sign in or resend verification.',409)
        uid=c.execute('INSERT INTO users(name,email,password,phone,created) VALUES(?,?,?,?,?)',(name,email,password_hash(p),phone,now())).lastrowid
    await asyncio.to_thread(email_token,uid,email,'verify'); return {'message':'Check your email for your verification link.'}
@app.post('/api/resend')
async def resend(r:Request):
    limit(r,'resend',5); d=await body(r); email=field(d,'email',5,254).lower()
    with tx() as c: u=c.execute('SELECT * FROM users WHERE email=? AND verified=0',(email,)).fetchone()
    if u: await asyncio.to_thread(email_token,u['id'],email,'verify')
    return {'message':'If an unverified account exists, a link has been sent.'}
@app.post('/api/forgot')
async def forgot(r:Request):
    limit(r,'forgot',5); d=await body(r); email=field(d,'email',5,254).lower()
    with tx() as c: u=c.execute('SELECT * FROM users WHERE email=? AND verified=1',(email,)).fetchone()
    if u: await asyncio.to_thread(email_token,u['id'],email,'reset')
    return {'message':'If a verified account exists, a reset link has been sent.'}
@app.post('/api/email-action')
async def email_action(r:Request):
    limit(r,'email-action',20); d=await body(r); raw=field(d,'token',20,100); kind=d.get('kind')
    if kind not in ('verify','reset'): fail('Invalid action.')
    p=field(d,'password',12,128) if kind=='reset' else None
    with tx(True) as c:
        row=c.execute('SELECT * FROM email_tokens WHERE token=? AND kind=? AND expires>?',(tokenhash(raw),kind,now())).fetchone()
        if not row: fail('This link is invalid or expired.')
        if kind=='verify': c.execute('UPDATE users SET verified=1 WHERE id=?',(row['user_id'],))
        else:
            c.execute('UPDATE users SET password=? WHERE id=?',(password_hash(p),row['user_id'])); c.execute('DELETE FROM sessions WHERE user_id=?',(row['user_id'],))
        c.execute('DELETE FROM email_tokens WHERE token=?',(tokenhash(raw),))
    return {'message':'Email verified. Sign in now.' if kind=='verify' else 'Password changed. Sign in now.'}
@app.post('/api/login')
async def login(r:Request):
    limit(r,'login',12); d=await body(r); email=field(d,'email',5,254).lower(); p=field(d,'password',1,128)
    with tx() as c: u=c.execute('SELECT * FROM users WHERE email=?',(email,)).fetchone()
    if not u or not valid_password(p,u['password']): fail('Email or password is incorrect.',401)
    if not u['verified']: fail('Verify your email before signing in.',403)
    raw=secrets.token_urlsafe(32)
    with tx(True) as c:
        c.execute('DELETE FROM sessions WHERE expires<=? OR token=?',(now(),tokenhash(r.cookies.get('idle_session','')))); c.execute('INSERT INTO sessions VALUES(?,?,?)',(tokenhash(raw),u['id'],now()+7*86400))
    res=JSONResponse({'message':'Signed in.'}); res.set_cookie('idle_session',raw,httponly=True,secure=PROD,samesite='lax',max_age=7*86400,path='/'); return res
@app.post('/api/logout')
def logout(r:Request):
    with tx(True) as c: c.execute('DELETE FROM sessions WHERE token=?',(tokenhash(r.cookies.get('idle_session','')),))
    res=JSONResponse({'message':'Signed out.'}); res.delete_cookie('idle_session',path='/'); return res

PUBLIC='l.id,l.title,l.category,l.city,l.area,l.description,l.price,l.open_time,l.close_time,l.status,l.created,u.name AS host'
@app.get('/api/listings')
def listings(r:Request,q:str='',category:str='',date:str='',start:str=''):
    q=q[:100].strip(); category=category[:50]; pattern='%'+q.replace('%','').replace('_','')+'%'
    condition=''; args=[category,category,pattern,pattern,pattern]
    if start and not date: fail('Select a date before choosing a time.')
    if date:
        try:
            if not re.fullmatch(r'\d{4}-\d{2}-\d{2}',date): raise ValueError()
            day=datetime.strptime(date,'%Y-%m-%d').replace(tzinfo=IST)
        except ValueError: fail('Invalid date.')
        if day.date()<datetime.now(IST).date() or day.date()>(datetime.now(IST)+timedelta(days=90)).date(): fail('Choose a date within the next 90 days.')
        if start and not re.fullmatch(r'(?:[01]\d|2[0-2]):00',start): fail('Choose a valid whole-hour start time.')
        hours=range(23) if not start else [int(start[:2])]
        slots=[(f'{h:02}:00',f'{h+1:02}:00',int((day+timedelta(hours=h)).timestamp()),int((day+timedelta(hours=h+1)).timestamp())) for h in hours if (day+timedelta(hours=h)).timestamp()>now() and (day+timedelta(hours=h)).timestamp()<=now()+90*86400]
        if not slots: return {'listings':[]}
        condition=" AND ("+" OR ".join(["(l.open_time<=? AND l.close_time>=? AND NOT EXISTS (SELECT 1 FROM bookings b WHERE b.listing_id=l.id AND b.status='confirmed' AND b.end>? AND b.start<?))"]*len(slots))+")"
        for slot in slots: args.extend(slot)
    with tx() as c:
        rows=c.execute(f"SELECT {PUBLIC} FROM listings l JOIN users u ON u.id=l.owner_id WHERE l.status='active' AND (?='' OR l.category=?) AND (l.title LIKE ? OR l.city LIKE ? OR l.area LIKE ?){condition} ORDER BY l.created DESC LIMIT 100",args).fetchall()
    return {'listings':[dict(x) for x in rows]}
@app.get('/api/listings/{lid}/photo')
def photo(lid:int,r:Request):
    from fastapi.responses import Response
    u=user(r,False)
    with tx() as c:
        l=c.execute('SELECT photo,status,owner_id FROM listings WHERE id=?',(lid,)).fetchone()
        if not l or (l['status']!='active' and not (u and (u['id']==l['owner_id'] or ADMIN and u['email']==ADMIN))): fail('Not found.',404)
    return Response(l['photo'],media_type='image/jpeg',headers={'Cache-Control':'private, no-store'})

def photo_bytes(data):
    if not isinstance(data,str) or not data: fail('Upload a real photo of your resource.')
    try:
        raw=base64.b64decode(data.split(',',1)[-1],validate=True)
        if len(raw)>4_000_000: fail('Photo must be under 4 MB.')
        img=Image.open(io.BytesIO(raw)); img=ImageOps.exif_transpose(img); img.thumbnail((1400,1000)); out=io.BytesIO(); img.convert('RGB').save(out,'JPEG',quality=86); return out.getvalue()
    except HTTPException: raise
    except Exception: fail('Invalid image. Use JPG, PNG or WebP.')
def listing_values(d):
    cat=field(d,'category',2,40)
    if cat not in CATEGORIES: fail('Choose a category.')
    price=d.get('price');
    if type(price)!=int or not 1<=price<=100000: fail('Hourly price must be a whole number from ₹1 to ₹100,000.')
    ot=field(d,'open_time',5,5); ct=field(d,'close_time',5,5)
    if not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',ot) or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',ct) or ot>=ct or ot[3:]!='00' or ct[3:]!='00': fail('Set valid same-day whole-hour availability.')
    if d.get('permission') is not True: fail('Confirm that you have permission to rent this resource.')
    return (field(d,'title',5,100),cat,field(d,'city',2,80),field(d,'area',2,100),field(d,'address',8,300),field(d,'description',15,1000),price,ot,ct)
@app.post('/api/listings')
async def create_listing(r:Request):
    u=user(r); limit(r,'listing',20,3600); d=await body(r); vals=listing_values(d); pic=photo_bytes(d.get('photo'))
    with tx(True) as c:
        lid=c.execute('INSERT INTO listings(owner_id,title,category,city,area,address,description,price,open_time,close_time,photo,created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(u['id'],*vals,pic,now())).lastrowid
    return {'id':lid,'message':'Submitted for review. Your listing is not public yet.'}
@app.get('/api/host')
def host(r:Request):
    u=user(r)
    with tx() as c:
        rows=c.execute('SELECT id,title,category,city,area,address,description,price,open_time,close_time,status FROM listings WHERE owner_id=? AND status!=\'deleted\' ORDER BY id DESC',(u['id'],)).fetchall()
        b=c.execute('''SELECT b.*,l.title,u.name renter,u.phone renter_phone FROM bookings b JOIN listings l ON l.id=b.listing_id JOIN users u ON u.id=b.renter_id WHERE l.owner_id=? ORDER BY b.start DESC''',(u['id'],)).fetchall()
    return {'listings':[dict(x) for x in rows],'bookings':[booking_view(x,True) for x in b]}
@app.post('/api/listings/{lid}/edit')
async def edit_listing(lid:int,r:Request):
    u=user(r); d=await body(r); vals=listing_values(d); pic=photo_bytes(d['photo']) if d.get('photo') else None
    with tx(True) as c:
        l=c.execute('SELECT * FROM listings WHERE id=? AND owner_id=?',(lid,u['id'])).fetchone()
        if not l or l['status']=='deleted': fail('Not found.',404)
        if c.execute("SELECT 1 FROM bookings WHERE listing_id=? AND status='confirmed' AND end>?",(lid,now())).fetchone(): fail('Cannot edit while future or active reservations exist.',409)
        c.execute("UPDATE listings SET title=?,category=?,city=?,area=?,address=?,description=?,price=?,open_time=?,close_time=?,photo=?,status='pending' WHERE id=?",(*vals,pic if pic else l['photo'],lid))
    return {'message':'Changes submitted for review.'}
@app.post('/api/listings/{lid}/status')
async def listing_status(lid:int,r:Request):
    u=user(r); d=await body(r); status=d.get('status')
    with tx(True) as c:
        l=c.execute('SELECT * FROM listings WHERE id=? AND owner_id=?',(lid,u['id'])).fetchone()
        if not l or l['status']=='deleted': fail('Not found.',404)
        if status=='paused' and l['status']=='active': pass
        elif status=='pending' and l['status'] in ('paused','rejected'): pass
        elif status=='deleted':
            if c.execute("SELECT 1 FROM bookings WHERE listing_id=? AND status='confirmed' AND end>?",(lid,now())).fetchone(): fail('Resolve future reservations before removing this listing.',409)
        else: fail('Invalid status change.')
        c.execute('UPDATE listings SET status=? WHERE id=?',(status,lid))
    return {'message':'Listing updated.'}

def interval(d):
    date=field(d,'date',10,10); start=field(d,'start',5,5); end=field(d,'end',5,5)
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}',date) or not all(re.fullmatch(r'(?:[01]\d|2[0-3]):00',t) for t in (start,end)): fail('Use valid whole-hour times.')
    try:
        a=datetime.strptime(date+' '+start,'%Y-%m-%d %H:%M').replace(tzinfo=IST); b=datetime.strptime(date+' '+end,'%Y-%m-%d %H:%M').replace(tzinfo=IST)
    except ValueError: fail('Invalid date or time.')
    if a.minute or b.minute: fail('Bookings use whole-hour slots.')
    if a.timestamp()<=now() or b<=a or a.timestamp()>now()+90*86400: fail('Choose future hours within 90 days.')
    return int(a.timestamp()),int(b.timestamp()),start,end
@app.get('/api/listings/{lid}/availability')
def availability(lid:int,date:str):
    try: a=datetime.strptime(date,'%Y-%m-%d').replace(tzinfo=IST); start=int(a.timestamp()); end=start+86400
    except ValueError: fail('Invalid date.')
    with tx() as c:
        l=c.execute("SELECT id,open_time,close_time FROM listings WHERE id=? AND status='active'",(lid,)).fetchone()
        if not l: fail('Listing unavailable.',404)
        rows=c.execute("SELECT start,end FROM bookings WHERE listing_id=? AND status='confirmed' AND start<? AND end>?",(lid,end,start)).fetchall()
    if a.date()<datetime.now(IST).date() or a.date()> (datetime.now(IST)+timedelta(days=90)).date(): fail('Choose a date within the next 90 days.')
    return {'server_now':now(),'open_time':l['open_time'],'close_time':l['close_time'],'reserved':[{'start':datetime.fromtimestamp(x['start'],IST).strftime('%H:%M'),'end':datetime.fromtimestamp(x['end'],IST).strftime('%H:%M')} for x in rows]}
@app.post('/api/bookings')
async def book(r:Request):
    u=user(r); limit(r,'booking',30,3600); d=await body(r); a,b,st,en=interval(d); lid=d.get('listing_id')
    if type(lid)!=int or d.get('accept') is not True: fail('Confirm booking and direct payment terms.')
    with tx(True) as c:
        l=c.execute("SELECT * FROM listings WHERE id=? AND status='active'",(lid,)).fetchone()
        if not l: fail('Listing unavailable.',404)
        if l['owner_id']==u['id']: fail('You cannot book your own listing.')
        if st<l['open_time'] or en>l['close_time']: fail('Choose hours within host availability.')
        if c.execute("SELECT 1 FROM bookings WHERE listing_id=? AND status='confirmed' AND start<? AND end>?",(lid,b,a)).fetchone(): fail('This time is already reserved. Choose another slot.',409)
        total=l['price']*((b-a)//3600)
        if type(d.get('expected_total'))!=int or d.get('expected_total')!=total: fail('Price changed. Refresh and review the total.',409)
        bid=c.execute('INSERT INTO bookings(listing_id,renter_id,start,end,total,created) VALUES(?,?,?,?,?,?)',(lid,u['id'],a,b,total,now())).lastrowid
    return {'id':bid,'message':'Reservation confirmed. Pay the host directly at the time of use.'}
def booking_view(x,host=False):
    d=dict(x); d.pop('renter_id',None)
    if d['status']!='confirmed':
        for key in ('address','host_phone','renter_phone'): d.pop(key,None)
    return d
@app.get('/api/bookings')
def bookings(r:Request):
    u=user(r)
    with tx() as c: rows=c.execute('''SELECT b.*,l.title,l.address,l.area,l.city,u.name host,u.phone host_phone FROM bookings b JOIN listings l ON l.id=b.listing_id JOIN users u ON u.id=l.owner_id WHERE b.renter_id=? ORDER BY b.start DESC''',(u['id'],)).fetchall()
    return {'bookings':[booking_view(x) for x in rows]}
@app.post('/api/bookings/{bid}/cancel')
def cancel(bid:int,r:Request):
    u=user(r)
    with tx(True) as c:
        x=c.execute('SELECT b.*,l.owner_id FROM bookings b JOIN listings l ON l.id=b.listing_id WHERE b.id=?',(bid,)).fetchone()
        if not x or u['id'] not in (x['renter_id'],x['owner_id']): fail('Not found.',404)
        if x['status']!='confirmed' or x['start']<=now(): fail('Only future reservations can be cancelled.')
        c.execute("UPDATE bookings SET status='cancelled' WHERE id=?",(bid,))
    return {'message':'Reservation cancelled. No platform payment was collected.'}
@app.post('/api/bookings/{bid}/received')
def received(bid:int,r:Request):
    u=user(r)
    with tx(True) as c:
        x=c.execute('SELECT b.*,l.owner_id FROM bookings b JOIN listings l ON l.id=b.listing_id WHERE b.id=?',(bid,)).fetchone()
        if not x or x['owner_id']!=u['id']: fail('Not found.',404)
        if x['status']!='confirmed' or x['start']>now(): fail('Payment can be reported only once the reservation begins.')
        c.execute("UPDATE bookings SET payment='host_reported_received' WHERE id=?",(bid,))
    return {'message':'Recorded as host-reported payment, not independently verified.'}
@app.get('/api/saved')
def saved(r:Request):
    u=user(r)
    with tx() as c: rows=c.execute(f"SELECT {PUBLIC} FROM saved s JOIN listings l ON l.id=s.listing_id JOIN users u ON l.owner_id=u.id WHERE s.user_id=? AND l.status='active'",(u['id'],)).fetchall()
    return {'listings':[dict(x) for x in rows]}
@app.post('/api/saved/{lid}')
def toggle_saved(lid:int,r:Request):
    u=user(r)
    with tx(True) as c:
        if not c.execute("SELECT 1 FROM listings WHERE id=? AND status='active'",(lid,)).fetchone(): fail('Listing unavailable.',404)
        if c.execute('SELECT 1 FROM saved WHERE user_id=? AND listing_id=?',(u['id'],lid)).fetchone(): c.execute('DELETE FROM saved WHERE user_id=? AND listing_id=?',(u['id'],lid)); s=False
        else: c.execute('INSERT INTO saved VALUES(?,?)',(u['id'],lid)); s=True
    return {'saved':s}
@app.post('/api/report/{lid}')
async def report(lid:int,r:Request):
    u=user(r); limit(r,'report',10,3600); d=await body(r); reason=field(d,'reason',10,500)
    with tx(True) as c:
        if not c.execute('SELECT 1 FROM listings WHERE id=?',(lid,)).fetchone(): fail('Not found.',404)
        c.execute('INSERT INTO reports(user_id,listing_id,reason,created) VALUES(?,?,?,?)',(u['id'],lid,reason,now()))
    return {'message':'Report submitted for review.'}
@app.get('/api/admin')
def admin(r:Request):
    user(r,admin=True)
    with tx() as c:
        ls=c.execute('SELECT l.id,l.title,l.category,l.city,l.area,l.address,l.description,l.status,u.name,u.email,u.phone FROM listings l JOIN users u ON u.id=l.owner_id WHERE l.status!=\'deleted\' ORDER BY l.id DESC LIMIT 200').fetchall()
        rs=c.execute("SELECT r.*,l.title FROM reports r JOIN listings l ON l.id=r.listing_id WHERE r.status='open' ORDER BY r.id DESC LIMIT 200").fetchall()
    return {'listings':[dict(x) for x in ls],'reports':[dict(x) for x in rs]}
@app.post('/api/admin/listings/{lid}')
async def moderate(lid:int,r:Request):
    user(r,admin=True); d=await body(r); s=d.get('status')
    if s not in ('active','rejected','paused'): fail('Invalid action.')
    with tx(True) as c:
        l=c.execute('SELECT status FROM listings WHERE id=?',(lid,)).fetchone()
        if not l or l['status']=='deleted': fail('Not found.',404)
        c.execute('UPDATE listings SET status=? WHERE id=?',(s,lid))
    return {'message':'Moderation saved.'}
@app.post('/api/admin/reports/{rid}')
def close_report(rid:int,r:Request):
    user(r,admin=True)
    with tx(True) as c: c.execute("UPDATE reports SET status='closed' WHERE id=?",(rid,))
    return {'message':'Report closed.'}

@app.get('/')
def home(): return FileResponse(ROOT/'static'/'index.html',headers={'Cache-Control':'no-cache'})
@app.get('/{asset}')
def root_asset(asset:str):
    if asset not in ('style.css','app.js','neighbourhood.svg','hero.webp'): fail('Not found.',404)
    return FileResponse(ROOT/'static'/asset,headers={'Cache-Control':'no-cache'})
app.mount('/static',StaticFiles(directory=ROOT/'static'),name='static')
