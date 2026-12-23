import urllib.request, json, time, sys
def call(tool, args=None, timeout=60):
    data=json.dumps({'tool':tool,'args':args or {}}).encode()
    req=urllib.request.Request('http://127.0.0.1:17699/',data=data,headers={'Content-Type':'application/json'})
    try:
        with urllib.request.urlopen(req,timeout=timeout) as r:
            return json.loads(r.read().decode())
    except Exception as e:
        return {'ok':False,'error':str(e)}
def snap_text():
    r=call('snapshot')
    return r
sites=[('Gemini','https://gemini.google.com/app'),('ChatGPT','https://chatgpt.com'),('DeepSeek','https://chat.deepseek.com'),('Grok','https://grok.com')]
msg='你好，我是Ha的助手，来打个招呼，请简单回一句。'
for name,url in sites:
    t0=time.time()
    print('===',name,flush=True)
    print('goto',json.dumps(call('goto',{'url':url}),ensure_ascii=False)[:300],flush=True)
    time.sleep(4)
    s=snap_text()
    print('snap1',json.dumps(s,ensure_ascii=False)[:2500],flush=True)
    # find textbox ref
    ref=None
    def walk(o):
        global ref
        if isinstance(o,dict):
            role=str(o.get('role','')).lower()
            if role in ('textbox','combobox','searchbox') and o.get('ref') is not None:
                return o.get('ref')
            for v in o.values():
                x=walk(v)
                if x is not None: return x
        elif isinstance(o,list):
            for v in o:
                x=walk(v)
                if x is not None: return x
        return None
    ref=walk(s)
    print('textbox_ref',ref,flush=True)
    if ref is None:
        print(name,'NO_TEXTBOX',round(time.time()-t0,1),flush=True); continue
    print('type',json.dumps(call('type',{'ref':ref,'text':msg}),ensure_ascii=False)[:300],flush=True)
    time.sleep(1)
    print('press',json.dumps(call('press',{'key':'Enter'}),ensure_ascii=False)[:300],flush=True)
    time.sleep(10)
    s2=snap_text()
    print('snap2',json.dumps(s2,ensure_ascii=False)[:4000],flush=True)
    print(name,'DONE',round(time.time()-t0,1),flush=True)
