"""Native Google Gemini transport; credentials remain in the user-owned file.

The project ledger counts every attempted generation across channels by model
and Hong Kong calendar date. Credentials never enter URLs or saved artifacts;
key-free source/draft payloads and responses are retained for project review.
"""
import os
import datetime as dt
import hashlib
import json
import re
import sqlite3
import urllib.request
import urllib.error
from pathlib import Path
from phase1_inventory import ROOT

BASE='https://generativelanguage.googleapis.com/v1beta'
WORK=ROOT/'work/retranslation_api'

def credentials():
    key_file=os.environ.get('GEMINI_API_KEYS_FILE')
    if not key_file:
        raise RuntimeError('Set GEMINI_API_KEYS_FILE to a local key file')
    config=Path(key_file)
    lines=[s.strip() for s in config.read_text('utf-8-sig').splitlines()[:3] if s.strip()]
    result={}
    for i,line in enumerate(lines):
        # Extract an entire opaque ASCII value; never cut at periods or key prefixes.
        tokens=re.findall(r'[A-Za-z0-9_./+=-]+',line)
        values=[s for s in tokens if len(s)>=20]
        if len(values)!=1:raise ValueError(f'Private configuration field {i+1} is ambiguous')
        result[f'G{i+1}']=values[0]
    if not result:raise ValueError('No configured Google channels')
    return result

def safe(value):
    s=str(value)
    for key in credentials().values():s=s.replace(key,'<REDACTED>')
    return s

def save(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    text=safe(json.dumps(value,ensure_ascii=False,indent=2))+'\n'
    temp=path.with_suffix(path.suffix+'.tmp');temp.write_text(text,'utf-8');temp.replace(path)

def now():return dt.datetime.now(dt.timezone(dt.timedelta(hours=8),'Asia/Hong_Kong'))

def database():
    WORK.mkdir(parents=True,exist_ok=True)
    db=sqlite3.connect(WORK/'requests.sqlite3',timeout=30)
    db.execute('CREATE TABLE IF NOT EXISTS requests(id INTEGER PRIMARY KEY, day TEXT, model TEXT, channel TEXT, batch TEXT, status TEXT, ts TEXT, http_status INTEGER, usage_json TEXT)')
    return db

def reserve(model,channel,batch):
    day=now().date().isoformat()
    with database() as db:
        db.execute('BEGIN IMMEDIATE')
        n=db.execute('SELECT count(*) FROM requests WHERE day=? AND model=?',(day,model)).fetchone()[0]
        if n>=500:raise RuntimeError('LOCAL_DAILY_MODEL_LIMIT')
        cur=db.execute('INSERT INTO requests(day,model,channel,batch,status,ts) VALUES(?,?,?,?,?,?)',(day,model,channel,batch,'reserved',now().isoformat()))
        return cur.lastrowid

def request(channel,path,payload=None,timeout=60):
    key=credentials()[channel]
    headers={'x-goog-api-key':key,'Content-Type':'application/json'}
    body=json.dumps(payload,ensure_ascii=False).encode('utf-8') if payload is not None else None
    req=urllib.request.Request(BASE+path,body,headers)
    # The shell's inherited proxy points at a disabled local port; use direct TLS.
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req,timeout=timeout) as response:
            data=json.load(response)
            return {'ok':True,'http_status':response.status,'data':data}
    except urllib.error.HTTPError as e:
        try:data=json.loads(e.read().decode('utf-8'))
        except (ValueError,UnicodeError):data={}
        error=data.get('error',{})
        return {'ok':False,'http_status':e.code,'error_status':error.get('status'),
            'error_message':safe(error.get('message',''))[:800],
            'retry_after':e.headers.get('Retry-After')}
    except (urllib.error.URLError,TimeoutError,OSError) as e:
        return {'ok':False,'http_status':None,'error_status':type(e).__name__}

def models(channel='G1'):
    r=request(channel,'/models?pageSize=1000',timeout=35)
    if r['ok']:
        r['data']={'models':[{k:m.get(k) for k in ('name','displayName','inputTokenLimit','outputTokenLimit','supportedGenerationMethods','thinking')} for m in r['data'].get('models',[])],
          'nextPageToken':r['data'].get('nextPageToken')}
    return r

def generate(channel,model,batch,payload,timeout=75):
    ident=reserve(model,channel,batch)
    # Future calls retain the exact key-free request body as well as the frozen
    # corpus. Do not reconstruct or relabel payloads for earlier requests.
    wire=json.dumps(payload,ensure_ascii=False,sort_keys=True).encode('utf-8')
    save(WORK/'requests'/f'{ident:06d}_{batch}.json',{'request_id':ident,'model':model,
        'channel':channel,'batch':batch,'payload_sha256':hashlib.sha256(wire).hexdigest(),'payload':payload})
    result=request(channel,'/models/'+model+':generateContent',payload,timeout)
    with database() as db:
        usage=result.get('data',{}).get('usageMetadata')
        db.execute('UPDATE requests SET status=?,http_status=?,usage_json=? WHERE id=?',
            ('success' if result['ok'] else result.get('error_status','error'),result.get('http_status'),json.dumps(usage),ident))
    result['request_id']=ident
    return result

def main():
    r=models();save(WORK/'models_probe.json',r)
    if r['ok']:
        selected=[m for m in r['data']['models'] if any(x in m['name'] for x in ('3.5-flash-lite','3.1-flash-lite'))]
        print(json.dumps({'ok':True,'channels':list(credentials()),'preferred_models':selected,'model_count':len(r['data']['models'])},ensure_ascii=False))
    else:print(json.dumps(r,ensure_ascii=False))

if __name__=='__main__':main()
