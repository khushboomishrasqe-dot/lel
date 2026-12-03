import os,tempfile,unittest,base64,io,re,concurrent.futures
from datetime import datetime,timedelta
from PIL import Image
from fastapi.testclient import TestClient
os.environ['IDLE_DATA_DIR']=tempfile.mkdtemp(prefix='idle-test-')
os.environ['IDLE_ADMIN_EMAIL']='admin@example.test'
os.environ['SMTP_HOST']='unused.test';os.environ['SMTP_FROM']='idle@example.test'
import app
MAIL={}
app.send_mail=lambda to,subject,content: MAIL.update({to:re.search(r'token=([^\s]+)',content).group(1)})
H={'X-Idle-Request':'1'}

def new_user(email):
    c=TestClient(app.app);p={'name':email.split('@')[0],'email':email,'phone':'9876543210','password':'SecurePass12345','consent':True}
    assert c.post('/api/register',json=p,headers=H).status_code==200
    assert c.post('/api/login',json=p,headers=H).status_code==403
    assert c.post('/api/email-action',json={'kind':'verify','token':MAIL[email]},headers=H).status_code==200
    assert c.post('/api/login',json=p,headers=H).status_code==200
    return c

class Flow(unittest.TestCase):
    def test_marketplace(self):
        a=new_user('admin@example.test');h=new_user('host@example.test');r=new_user('renter@example.test');s=new_user('other@example.test');anon=TestClient(app.app)
        self.assertEqual(anon.get('/api/listings').json()['listings'],[])
        im=Image.new('RGB',(60,40),'green');buf=io.BytesIO();im.save(buf,'PNG')
        d={'title':'Private parking space','category':'Parking','city':'Hyderabad','area':'Kukatpally','address':'Private exact address 123','description':'Covered parking space, access through gate.','price':30,'open_time':'09:00','close_time':'18:00','photo':base64.b64encode(buf.getvalue()).decode(),'permission':True}
        self.assertEqual(anon.post('/api/listings',json=d,headers=H).status_code,401)
        self.assertEqual(h.post('/api/listings',json=d).status_code,403)
        z=h.post('/api/listings',json=d,headers=H);self.assertEqual(z.status_code,200,z.text);lid=z.json()['id']
        self.assertEqual(anon.get('/api/listings').json()['listings'],[])
        self.assertEqual(anon.get(f'/api/listings/{lid}/photo').status_code,404)
        self.assertEqual(r.post(f'/api/admin/listings/{lid}',json={'status':'active'},headers=H).status_code,403)
        self.assertEqual(a.post(f'/api/admin/listings/{lid}',json={'status':'active'},headers=H).status_code,200)
        pub=anon.get('/api/listings?q=Kukatpally&category=Parking').json()['listings'][0];self.assertNotIn('address',pub);self.assertNotIn('phone',pub)
        self.assertEqual(anon.get(f'/api/listings/{lid}/photo').headers['content-type'],'image/jpeg')
        date=(datetime.now(app.IST)+timedelta(days=1)).date().isoformat()
        self.assertEqual(len(anon.get(f'/api/listings?date={date}&start=10:00').json()['listings']),1)
        self.assertEqual(anon.get(f'/api/listings?date={date}&start=20:00').json()['listings'],[])
        self.assertEqual(anon.get('/api/listings?start=10:00').status_code,400)
        self.assertEqual(anon.get('/api/listings?date=2020-01-01').status_code,400)
        b={'listing_id':lid,'date':date,'start':'10:00','end':'12:00','expected_total':60,'accept':True}
        self.assertEqual(h.post('/api/bookings',json=b,headers=H).status_code,400)
        for change in [{'start':'9:000'},{'start':'09:30'},{'end':'19:00'},{'date':'2020-01-01'},{'date':'2099-01-01'},{'end':'09:00'},{'expected_total':60.0}]:
            self.assertIn(r.post('/api/bookings',json={**b,**change},headers=H).status_code,(400,409),change)
        self.assertEqual(anon.get(f'/api/listings/{lid}/availability?date=2020-01-01').status_code,400)
        self.assertEqual(anon.get(f'/api/listings/{lid}/availability?date=2099-01-01').status_code,400)
        self.assertEqual(r.post('/api/bookings',json=b,headers={**H,'Origin':'https://evil.example'}).status_code,403)
        self.assertEqual(anon.get('/').status_code,200)
        for asset in ('style.css','app.js','neighbourhood.svg','hero.webp'):
            self.assertEqual(anon.get('/'+asset).status_code,200)
        self.assertEqual(anon.get('/health').json()['status'],'ok')
        self.assertEqual(r.post('/api/bookings',json={**b,'expected_total':1},headers=H).status_code,409)
        with concurrent.futures.ThreadPoolExecutor() as pool:
            results=list(pool.map(lambda c:c.post('/api/bookings',json=b,headers=H),[r,s]))
        self.assertEqual(sorted(x.status_code for x in results),[200,409]);winner=r if results[0].status_code==200 else s;loser=s if winner is r else r;bid=next(x.json()['id'] for x in results if x.status_code==200)
        self.assertEqual(winner.get('/api/bookings').json()['bookings'][0]['address'],d['address']);self.assertEqual(loser.get('/api/bookings').json()['bookings'],[])
        self.assertEqual(anon.get(f'/api/listings/{lid}/availability?date={date}').json()['reserved'],[{'start':'10:00','end':'12:00'}])
        self.assertEqual(anon.get(f'/api/listings?date={date}&start=10:00').json()['listings'],[])
        self.assertEqual(len(anon.get(f'/api/listings?date={date}&start=12:00').json()['listings']),1)
        self.assertEqual(h.post(f'/api/listings/{lid}/edit',json=d,headers=H).status_code,409)
        self.assertEqual(loser.post(f'/api/bookings/{bid}/cancel',json={},headers=H).status_code,404)
        self.assertEqual(h.post(f'/api/bookings/{bid}/received',json={},headers=H).status_code,400)
        self.assertEqual(winner.post(f'/api/bookings/{bid}/cancel',json={},headers=H).status_code,200)
        self.assertNotIn('address',winner.get('/api/bookings').json()['bookings'][0])
        self.assertEqual(loser.post('/api/bookings',json=b,headers=H).status_code,200)
        self.assertTrue(r.post(f'/api/saved/{lid}',json={},headers=H).json()['saved']);self.assertEqual(len(r.get('/api/saved').json()['listings']),1)
        self.assertEqual(r.post(f'/api/report/{lid}',json={'reason':'Please review access permission.'},headers=H).status_code,200);self.assertEqual(len(a.get('/api/admin').json()['reports']),1)
        self.assertEqual(h.post(f'/api/listings/{lid}/status',json={'status':'paused'},headers=H).status_code,200);self.assertEqual(anon.get('/api/listings').json()['listings'],[])
        self.assertEqual(r.post('/api/forgot',json={'email':'renter@example.test'},headers=H).status_code,200);self.assertEqual(r.post('/api/email-action',json={'kind':'reset','token':MAIL['renter@example.test'],'password':'NewPassword1234'},headers=H).status_code,200);self.assertIsNone(r.get('/api/me').json()['user'])
        # Separate connection confirms persisted booking state.
        with app.tx() as db:self.assertEqual(db.execute('SELECT count(*) FROM bookings').fetchone()[0],2)

if __name__=='__main__':unittest.main()
