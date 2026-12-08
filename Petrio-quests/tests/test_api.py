import json, urllib.request, sys
B='http://127.0.0.1:8099'
def call(m,p,body=None,key=None):
    if isinstance(body,str): key,body=body,None
    r=urllib.request.Request(B+p,method=m,data=json.dumps(body).encode() if body is not None else None)
    r.add_header('Content-Type','application/json')
    if key: r.add_header('Authorization','Bearer '+key)
    try:
        with urllib.request.urlopen(r) as x: return x.status,json.loads(x.read() or b'null')
    except urllib.error.HTTPError as e: return e.code,json.loads(e.read())
failed=[]
def ok(c,msg):
    print(('PASS ' if c else 'FAIL ')+msg)
    if not c: failed.append(msg)
s,j=call('GET','/api/health');ok(s==200 and j['app']=='petrio-quests','health')
s,j=call('GET','/api/tasks?date=2026-12-01','readkey');ok(s==200 and any(t['id']=='legacy1' and t['created_at']==1000 for t in j['tasks']),'legacy SQLite schema migrates without losing tasks')
s,j=call('GET','/api/summary');ok(s==401,'summary needs key')
s,j=call('POST','/api/tasks',{'title':'x'},'readkey');ok(s==403,'read key cannot write')
s,j=call('POST','/api/tasks',{'title':'Fix the bridge','difficulty':'epic','recurrence':'weekly','journal_ref':'atlas:2026-12-08'},'aikey');ok(s==201 and j['xp']==30 and j['source']=='api' and j['recurrence']=='weekly' and j['journal_ref']=='atlas:2026-12-08' and j['created_at']>0,'AI creates quest with recurrence and journal reference');tid=j['id']
s,j=call('POST','/api/tasks',{'title':''},'aikey');ok(s==400,'empty title rejected')
s,j=call('POST','/api/tasks',{'title':'x','difficulty':'huge'},'aikey');ok(s==400,'bad difficulty rejected')
s,j=call('POST','/api/tasks/bulk',{'tasks':[{'title':'A'},{'title':'B','difficulty':'normal'}]},'aikey');ok(s==201 and j['count']==2,'bulk create')
s,j=call('GET','/api/tasks?status=open','readkey');ok(j['count']==4,'list open: %s'%j['count'])
s,j=call('PATCH','/api/tasks/'+tid,{'done':True},'aikey');ok(s==200 and j['done'] and j['completed_at']>0,'mark done and record completion time')
s,j=call('GET','/api/tasks/'+tid+'/history','readkey');ok(s==200 and [e['event'] for e in j['events']]==['created','completed'],'task event history is retained')
s,j=call('GET','/api/summary','readkey');ok(j['xp']==30 and j['level']==1 and j['streak']==1 and j['today']['done']==1 and j['today']['total']==3,'summary %s'%{k:j[k] for k in('xp','level','streak')})
s,j=call('GET','/api/ai/tools','aikey');ok(len(j['tools'])==6,'tool manifest')
# sync as the web app
s,j=call('POST','/api/sync',{'tasks':[{'id':'web1','title':'From app','date':'2026-12-01','xp':20,'done':True,'u':1000}],'deleted':[],'awards':[{'id':'3@2026-12-01','xp':30}],'avatar':{'player':{'gold':120}},'avatar_u':5},'adminkey')
ok(s==200 and len(j['tasks'])==5 and j['awards'][0]['xp']==30 and j['avatar']['u']==5,'sync merges app data + keeps API tasks')
s,j=call('POST','/api/sync',{'tasks':[{'id':'web1','title':'Old edit','date':'2026-12-01','xp':20,'done':False,'u':500}]},'adminkey')
ok([t for t in j['tasks'] if t['id']=='web1'][0]['title']=='From app','older update ignored')
s,j=call('POST','/api/sync',{'deleted':[tid]},'adminkey');ok(all(t['id']!=tid for t in j['tasks']),'delete via sync')
s,j=call('GET','/api/tasks/'+tid+'/history','readkey');ok(s==200 and j['events'][-1]['event']=='archived','archived task history remains queryable')
s,j=call('GET','/api/summary','readkey');ok(j['gold']==120 and j['xp']==50,'gold and awards in summary: %s xp'%j['xp'])
s,j=call('POST','/api/sync',{'reset':True},'adminkey');ok(s==409,'destructive full reset is rejected')
s,j=call('GET','/api/tasks','readkey');ok(j['count']==4,'tasks remain after rejected reset')
s,j=call('GET','/api/summary','readkey');ok(j['xp']==50,'XP and awards remain after rejected reset')
s,j=call('DELETE','/api/tasks/nope','aikey');ok(s==404,'404 on unknown')
r=urllib.request.urlopen(B+'/');ok(b'<h1>' in r.read(),'static index served')
try: urllib.request.urlopen(B+'/..%2f..%2fetc/passwd');ok(False,'traversal')
except urllib.error.HTTPError as e: ok(e.code==404,'path traversal blocked')

if failed:
    print('FAILED:', len(failed), 'checks')
    sys.exit(1)
print('All API checks passed')
