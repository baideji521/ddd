#!/usr/bin/env python3
# Muse relay: PC and cloud both connect out to here. Cloud cmd -> PC, result by id back.
import socket, threading, hashlib, base64, struct, json, os, sys
PORT=int(os.environ.get('RELAY_PORT','8443'))
KEY=open(os.environ.get('RELAY_KEY_FILE','/opt/muse-relay/relay.key')).read().strip()
GUID='258EAFA5-E914-47DA-95CA-C5AB0DC85B11'
pc=None; pending={}; lock=threading.Lock(); clouds=set()  # a08 20261222: 云端守护连接集,PC事件广播用
def send(ws,payload):
    data=payload.encode() if isinstance(payload,str) else payload
    hdr=bytearray([0x81]); n=len(data)
    if n<126: hdr.append(n)
    elif n<65536: hdr.append(126); hdr+=struct.pack('>H',n)
    else: hdr.append(127); hdr+=struct.pack('>Q',n)
    with ws[1]: ws[0].sendall(bytes(hdr)+data)
def recv_exact(c,n):
    b=b''
    while len(b)<n:
        x=c.recv(n-len(b))
        if not x: raise ConnectionError
        b+=x
    return b
def handle(c,addr):
    global pc
    ws=(c,threading.Lock()); role=None
    try:
        req=b''
        while b'\r\n\r\n' not in req: req+=c.recv(4096)
        key=[l.split(':',1)[1].strip() for l in req.decode(errors='ignore').split('\r\n') if l.lower().startswith('sec-websocket-key')][0]
        acc=base64.b64encode(hashlib.sha1((key+GUID).encode()).digest()).decode()
        c.sendall(f'HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: {acc}\r\n\r\n'.encode())
        frag=b''
        while True:
            h=recv_exact(c,2); fin=h[0]&0x80; op=h[0]&0xf; masked=h[1]&0x80; n=h[1]&0x7f
            if n==126: n=struct.unpack('>H',recv_exact(c,2))[0]
            elif n==127: n=struct.unpack('>Q',recv_exact(c,8))[0]
            mask=recv_exact(c,4) if masked else b'\0'*4
            data=bytearray(recv_exact(c,n))
            for i in range(n): data[i]^=mask[i%4]
            if op==8: break
            if op==9:
                with ws[1]: c.sendall(bytes([0x8a,len(data)])+bytes(data))
                continue
            frag+=bytes(data)
            if not fin: continue
            msg=frag.decode(); frag=b''
            try: m=json.loads(msg)
            except: continue
            if role is None:
                if m.get('key')!=KEY or m.get('role') not in ('pc','cloud'): break
                role=m['role']
                if role=='pc':
                    with lock: pc=ws
                if role=='cloud':
                    with lock: clouds.add(ws)
                send(ws,json.dumps({'type':'auth_ok','role':role}))
                continue
            if role=='cloud':
                if m.get('type')=='ping': send(ws,json.dumps({'type':'pong','t':m.get('t')})); continue  # a08: 云端ping由中转直接回,不扰PC
                with lock: target=pc; pending[m.get('id')]=ws
                if not target: send(ws,json.dumps({'id':m.get('id'),'ok':False,'error':'PC未连接'}))
                else: send(target,msg)
            else:
                if m.get('type')=='event':  # a08 20261222: PC推上来的事件广播给所有云端守护
                    with lock: _tg=list(clouds)
                    for _t in _tg:
                        try: send(_t,msg)
                        except Exception: pass
                    continue
                with lock: target=pending.pop(m.get('id'),None)
                if target: send(target,msg)
    except Exception: pass
    finally:
        with lock:
            if pc is ws: pc=None
            clouds.discard(ws)
        try: c.close()
        except: pass
s=socket.socket(); s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
s.bind(('0.0.0.0',PORT)); s.listen(50)
print('relay on',PORT,flush=True)
while True:
    c,a=s.accept(); threading.Thread(target=handle,args=(c,a),daemon=True).start()
