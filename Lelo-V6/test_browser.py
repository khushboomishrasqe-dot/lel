"""Isolated UI regression via a TestClient bridge. No production data or fake public listings."""
import os,tempfile,re,base64,io,sys,json
from pathlib import Path
from datetime import datetime,timedelta
from PIL import Image
from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright,expect
ROOT=Path(__file__).parent
os.environ['IDLE_DATA_DIR']=tempfile.mkdtemp(prefix='idle-browser-')
os.environ['IDLE_ADMIN_EMAIL']='admin@example.test'
os.environ['SMTP_HOST']='capture.test';os.environ['SMTP_FROM']='idle@example.test'
import app
mail={};app.send_mail=lambda to,subject,content:mail.update({to:re.search(r'token=([^\s]+)',content).group(1)})
H={'X-Idle-Request':'1'}
html=(ROOT/'static/index.html').read_text().replace('<link rel="stylesheet" href="style.css">','').replace('<script defer src="app.js"></script>','').replace('hero.webp','data:image/webp;base64,'+base64.b64encode((ROOT/'static/hero.webp').read_bytes()).decode())
js=(ROOT/'static/app.js').read_text();css=(ROOT/'static/style.css').read_text()
password='SecurePass12345'; errors=[]; checks=[]
def check(label):checks.append(label);print('PASS',label,flush=True)
with sync_playwright() as p:
 b=p.chromium.launch(executable_path=os.environ.get('CHROMIUM_PATH','/usr/bin/chromium'),args=['--no-sandbox','--disable-dev-shm-usage']); ctx=b.new_context(viewport={'width':1440,'height':1000});page=ctx.new_page();page.set_default_timeout(6000);client=TestClient(app.app)
 def bridge(source,path,opts):
  r=client.request(opts.get('method','GET'),path,headers=opts.get('headers',{}),content=opts.get('body'));return {'status':r.status_code,'data':r.json()}
 page.expose_binding('idleBridge',bridge);page.on('pageerror',lambda e:errors.append(str(e)));page.set_content(html);page.add_style_tag(content=css);page.evaluate("()=>{window.fetch=async (path,opts={})=>{const r=await window.idleBridge(path,opts);return {ok:r.status>=200&&r.status<300,status:r.status,json:async()=>r.data}};}");page.add_script_tag(content=js)
 expect(page.locator('#listings')).to_contain_text('Be the first to share.');check('Empty production state / no seed listings')
 page.screenshot(path=str(ROOT/'test-desktop.png'),full_page=True)
 page.set_viewport_size({'width':390,'height':844});page.screenshot(path=str(ROOT/'test-mobile.png'),full_page=True);page.set_viewport_size({'width':1440,'height':1000})
 page.locator('#signup').click();expect(page.locator('#modal-content')).to_contain_text('Join the neighbourhood.');page.locator('#close-dialog').click();check('Header sign-up opens registration')
 page.locator('#promo-host').click();expect(page.locator('#auth-form')).to_be_visible();page.locator('#close-dialog').click();check('New host promotion opens real authentication')
 def login(email):
  page.locator('#account').click();page.locator('#f-email').fill(email);page.locator('#f-password').fill(password);page.locator('#auth-form button[type=submit]').click();expect(page.locator('#account')).to_have_text('Account');expect(page.locator('#dialog')).not_to_be_visible()
 def logout():
  page.locator('#account').click();page.locator('#logout').click();expect(page.locator('#account')).to_have_text('Sign in')
 def register(email):
  page.locator('#account').click();page.get_by_role('button',name='Create account',exact=True).click();page.locator('#f-name').fill(email.split('@')[0]);page.locator('#f-email').fill(email);page.locator('#f-phone').fill('9876543210');page.locator('#f-password').fill(password);page.locator('input[name=consent]').check();page.locator('#auth-form button[type=submit]').click();expect(page.locator('#modal-content')).to_contain_text('Check your inbox.');assert client.post('/api/email-action',json={'kind':'verify','token':mail[email]},headers=H).status_code==200;page.locator('#close-dialog').click();login(email)
 register('host@example.test');check('Registration form, email token verification and sign-in')
 page.locator('#host-button').click();expect(page.locator('#dash-title')).to_contain_text('neighbourhood business');page.locator('#dash-action').click()
 for key,value in {'title':'Private covered parking','city':'Hyderabad','area':'Kukatpally','address':'Private test address 123','description':'Covered parking with access through the gate.','price':'30'}.items():page.locator('#f-'+key).fill(value)
 im=Image.new('RGB',(180,100),'#668477');buf=io.BytesIO();im.save(buf,'PNG');page.locator('#photo').set_input_files({'name':'test.png','mimeType':'image/png','buffer':buf.getvalue()});page.locator('input[name=permission]').check();page.locator('#listing-form button[type=submit]').click();expect(page.locator('#dash-content')).to_contain_text('pending');check('Host photo upload and listing submission')
 logout();register('admin@example.test');page.locator('#account').click();page.get_by_role('button',name='Moderation').click();expect(page.locator('#dash-content')).to_contain_text('Private covered parking');page.get_by_role('button',name='Publish',exact=True).click();page.locator('#confirm-form button').click();expect(page.locator('#dash-content')).to_contain_text('active');check('Admin review and publication')
 logout();register('renter@example.test');page.locator('a[href="#explore"]').first.click();expect(page.locator('#listings')).to_contain_text('Private covered parking');page.locator('#query').fill('missing');page.locator('#search button').click();expect(page.locator('#listings')).to_contain_text('No matching');page.locator('#query').fill('Kukatpally');page.locator('#search button').click();expect(page.locator('#listings')).to_contain_text('Private covered parking');check('Search filters actual database listings')
 page.locator('[data-nav-cat=Tools]').click();expect(page.locator('#listings')).to_contain_text('No matching');page.locator('[data-cat=Parking]').click();expect(page.locator('#listings')).to_contain_text('Private covered parking');check('Navigation and category cards filter listings')
 search_day=(datetime.now(app.IST)+timedelta(days=1)).date().isoformat();page.locator('#search-date').fill(search_day);page.locator('#search-time').select_option('20:00');page.locator('#search button').click();expect(page.locator('#listings')).to_contain_text('No matching');page.locator('#search-time').select_option('10:00');page.locator('#search button').click();expect(page.locator('#listings')).to_contain_text('Private covered parking');page.locator('#search-date').fill('');page.locator('#search button').click();expect(page.locator('#listings')).to_contain_text('Private covered parking');check('Real date and time availability search and reset')
 page.locator('[data-save]').click();expect(page.locator('#toast')).to_contain_text('Saved listing');page.locator('a[href="#saved"]').click();expect(page.locator('#dash-title')).to_contain_text('Worth keeping.');expect(page.locator('#dashboard')).to_be_visible();expect(page.locator('#dash-content')).to_contain_text('Private covered parking');check('Saved listings')
 page.locator('#saved-grid [data-detail]').click();tomorrow=(datetime.now(app.IST)+timedelta(days=1)).date().isoformat();page.locator('#f-date').fill(tomorrow);expect(page.locator('#availability')).to_contain_text('Choose from available');page.locator('#start').select_option('10:00');page.locator('#end').select_option('12:00');expect(page.locator('#total')).to_have_text('₹60');page.locator('input[name=accept]').check();page.locator('#booking-form button[type=submit]').click();expect(page.locator('#dash-content')).to_contain_text('Private test address');check('Hourly reservation and address reveal after booking')
 page.locator('a[href="#explore"]').first.click();expect(page.locator('#listings')).to_contain_text('Private covered parking');page.locator('[data-detail]:visible').click();page.locator('#f-date').fill(tomorrow);expect(page.locator('#availability')).to_contain_text('10:00–12:00')
 assert page.locator('#start').evaluate("e=>[...e.options].find(o=>o.value==='10:00').disabled");check('Reserved hours disabled in UI');page.locator('#close-dialog').click();page.locator('a[href="#bookings"]').click();page.get_by_role('button',name='Cancel reservation').click();page.locator('#confirm-form button').click();expect(page.locator('#dash-content')).to_contain_text('cancelled');expect(page.locator('#dash-content')).not_to_contain_text('Private test address');check('Cancellation releases reservation and hides private address')
 logout();page.locator('a[href="#explore"]').first.click();expect(page.locator('#listings')).to_contain_text('Private covered parking');
 for width in [320,390,768,1440]:
  page.set_viewport_size({'width':width,'height':900});page.wait_for_timeout(120);assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'),f'Overflow {width}';check(f'No horizontal overflow at {width}px')
 page.set_viewport_size({'width':390,'height':844});page.locator('#query').fill('no results');page.locator('#search button').click();expect(page.locator('#listings')).to_contain_text('No matching');assert not errors,errors;check('No JavaScript page errors');b.close()
print(f'{len(checks)} browser checks passed. Browser-to-API bridge used; native navigation and cookie transport not verified.')
