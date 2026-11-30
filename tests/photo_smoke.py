"""Live smoke test; run from host. Generates a real PNG with stdlib only."""
import struct, zlib, httpx

def chunk(kind, data):
    return struct.pack('>I',len(data))+kind+data+struct.pack('>I',zlib.crc32(kind+data)&0xffffffff)

def png():
    w=h=512
    rows=b''.join(b'\0'+bytes(v for x in range(w) for v in ((x*3+y)%256,(x+y*2)%256,(x*y)%256)) for y in range(h))
    return b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',w,h,8,2,0,0,0))+chunk(b'IDAT',zlib.compress(rows))+chunk(b'IEND',b'')

with httpx.Client(base_url='http://localhost:8080',timeout=30,trust_env=False) as c:
    health=c.get('/healthz'); print('health:',health.status_code,health.text); assert health.status_code==200
    r=c.post('/photos',content=png(),headers={'Content-Type':'image/png'}); print('upload:',r.status_code,r.text); assert r.status_code==201
    path='/photos/'+r.json()['id']
    try:
        full=c.get(path,params={'size':'full'}); thumb=c.get(path,params={'size':'thumb'})
        for response in (full,thumb):
            assert response.status_code==200, response.text
            assert response.headers['Content-Type'].startswith('image/')
        print('full / thumb bytes:',len(full.content),len(thumb.content)); assert len(thumb.content)<len(full.content)
        again=c.get(path); print('repeat cache:',again.headers.get('X-Cache')); assert again.status_code==200 and again.content==full.content and again.headers.get('X-Cache')=='HIT'
        metrics=c.get('/metrics'); assert metrics.status_code==200
        assert 'haystack_cache_hits_total{' in metrics.text and 'haystack_cache_misses_total{' in metrics.text
    finally:
        deleted=c.delete(path); print('delete:',deleted.status_code,deleted.headers.get('X-Pending-Targets')); assert deleted.status_code==204
    for size in ('full','thumb'):
        r=c.get(path,params={'size':size}); print('deleted',size,r.status_code); assert r.status_code==404
    assert c.delete(path).status_code==204
    assert c.get('/photos/'+'0'*32).status_code==404
    print('PHOTO SMOKE TEST PASSED')
