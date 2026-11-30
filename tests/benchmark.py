"""Run from repository root with the full Haystack stack healthy.
Only cache1 is stopped; it is restored in finally. No FLUSHALL or volume deletion.
"""
import argparse
import concurrent.futures as cf
import csv
import hashlib
import json
import math
from pathlib import Path
import random
import statistics
import struct
import subprocess
import time
import zlib
from datetime import datetime, timezone

import httpx
from prometheus_client.parser import text_string_to_metric_families


def png(seed):
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xffffffff)
    w = h = 512
    rows = b''.join(b'\0' + bytes(v for x in range(w) for v in ((x*3+y+seed)%256, (x+y*2+seed)%256, (x*y+seed)%256)) for y in range(h))
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB',w,h,8,2,0,0,0)) + chunk(b'IDAT',zlib.compress(rows)) + chunk(b'IEND',b'')


def docker(*args):
    return subprocess.run(['docker', *args], check=True, capture_output=True, text=True, timeout=120).stdout.strip()


# Query actual source counters directly, not duplicated gateway-forwarded copies.
TARGETS = ('photo_access', 'store1', 'store2')
COUNTERS = ('haystack_cache_hits_total','haystack_cache_misses_total','haystack_photo_reads_total','haystack_photo_disk_ops_total','haystack_store_disk_reads_total','haystack_photo_cache_errors_total','process_start_time_seconds')


def snapshot():
    code = "import json, urllib.request; print(json.dumps({s:urllib.request.urlopen('http://'+s+':8000/metrics',timeout=5).read().decode() for s in ['photo_access','store1','store2']}))"
    sources = json.loads(docker('exec','frontend','python','-c',code))
    result = {}
    for source, body in sources.items():
        values = {}
        for family in text_string_to_metric_families(body):
            for sample in family.samples:
                if sample.name in COUNTERS:
                    values[sample.name] = values.get(sample.name,0) + sample.value
        required = ('haystack_cache_hits_total','haystack_cache_misses_total','haystack_photo_reads_total','haystack_photo_disk_ops_total') if source == 'photo_access' else ('haystack_store_disk_reads_total',)
        for name in (*required,'process_start_time_seconds'):
            if name not in values:
                raise RuntimeError(f'Missing metric: {source}/{name}')
        result[source] = values
    return result


def delta(before,after,source,name):
    if before[source]['process_start_time_seconds'] != after[source]['process_start_time_seconds']:
        raise RuntimeError(f'{source} restarted during measurement')
    diff = after[source].get(name,0)-before[source].get(name,0)
    if diff < 0:
        raise RuntimeError(f'Counter reset: {source}/{name}')
    return int(diff)


def quantile(values,q):
    # Linear interpolation between sorted measurements (inclusive endpoints).
    values=sorted(values)
    if not values: return None
    idx=(len(values)-1)*q
    lo=math.floor(idx); hi=math.ceil(idx)
    return values[lo]+(idx-lo)*(values[hi]-values[lo])


def save_csv(path, rows):
    if not rows: return
    with path.open('w',newline='',encoding='utf-8') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)


def read_one(client, photo_id, phase, trial):
    start=time.perf_counter()
    try:
        response=client.get(f'/photos/{photo_id}',params={'size':'full'})
        elapsed=(time.perf_counter()-start)*1000
        ok=response.status_code==200 and response.headers.get('content-type','').startswith('image/') and bool(response.content)
        return dict(trial=trial,phase=phase,photo_id=photo_id,status=response.status_code,ok=ok,latency_ms=round(elapsed,4),cache=response.headers.get('X-Cache',''),replica=response.headers.get('X-Served-By',''),bytes=len(response.content),sha256=hashlib.sha256(response.content).hexdigest() if ok else '',error='' if ok else response.text[:150])
    except httpx.HTTPError as e:
        return dict(trial=trial,phase=phase,photo_id=photo_id,status=0,ok=False,latency_ms=round((time.perf_counter()-start)*1000,4),cache='',replica='',bytes=0,sha256='',error=str(e))


def measure(client, ids, phase, trial, workers, expected):
    before=snapshot()
    started=datetime.now(timezone.utc).isoformat()
    with cf.ThreadPoolExecutor(max_workers=workers) as pool:
        start=time.perf_counter()
        rows=list(pool.map(lambda pid: read_one(client,pid,phase,trial),ids))
        elapsed=time.perf_counter()-start
    ended=datetime.now(timezone.utc).isoformat()
    after=snapshot()
    lat=[r['latency_ms'] for r in rows if r['ok']]
    successes=len(lat)
    hits=delta(before,after,'photo_access','haystack_cache_hits_total')
    misses=delta(before,after,'photo_access','haystack_cache_misses_total')
    reads=delta(before,after,'photo_access','haystack_photo_reads_total')
    ops=delta(before,after,'photo_access','haystack_photo_disk_ops_total')
    preads=sum(delta(before,after,s,'haystack_store_disk_reads_total') for s in TARGETS[1:])
    errors=delta(before,after,'photo_access','haystack_photo_cache_errors_total')
    valid=successes==len(ids)==reads==hits+misses and all(r['cache']==expected for r in rows) and (hits==successes if expected=='HIT' else misses==successes) and (errors>0 if phase=='cache_unavailable' else errors==0)
    summary=dict(trial=trial,phase=phase,started_utc=started,ended_utc=ended,requests=len(ids),workers=workers,successful=successes,failed=len(ids)-successes,success_pct=100*successes/len(ids),duration_s=round(elapsed,4),throughput_rps=round(successes/elapsed,4),mean_ms=statistics.mean(lat) if lat else None,p50_ms=quantile(lat,.5),p99_ms=quantile(lat,.99),cache_hits=hits,cache_misses=misses,cache_hit_pct=100*hits/(hits+misses) if hits+misses else None,coordinator_disk_ops=ops,store_pread_calls=preads,disk_ops_per_read=preads/successes if successes else None,cache_errors=errors,response_bytes=sum(r['bytes'] for r in rows if r['ok']),valid=valid)
    print(json.dumps(summary,indent=2),flush=True)
    return summary,rows,dict(before=before,after=after)


def wait_cache():
    deadline=time.monotonic()+60
    while time.monotonic()<deadline:
        try:
            if docker('exec','cache1','redis-cli','ping')=='PONG': return
        except subprocess.SubprocessError:
            pass
        time.sleep(1)
    raise RuntimeError('cache1 did not recover; run docker compose up -d --wait cache1')


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--base',default='http://localhost:8080')
    p.add_argument('--photos',type=int,default=50)
    p.add_argument('--workers',type=int,default=8)
    p.add_argument('--trials',type=int,default=1)
    p.add_argument('--out',default='benchmark_results')
    a=p.parse_args()
    if not 1<=a.photos<=200 or not 1<=a.workers<=32 or not 1<=a.trials<=10:
        p.error('photos 1..200, workers 1..32, trials 1..10')
    out=Path(a.out);out.mkdir(parents=True,exist_ok=True)
    summaries=[];raw=[];snapshots=[]
    def persist():
        save_csv(out/'summary.csv',summaries);save_csv(out/'requests.csv',raw)
        (out/'snapshots.json').write_text(json.dumps(snapshots,indent=2),encoding='utf-8')
    with httpx.Client(base_url=a.base,timeout=60,trust_env=False,limits=httpx.Limits(max_connections=a.workers,max_keepalive_connections=a.workers)) as client:
        client.get('/healthz').raise_for_status();wait_cache();snapshot()
        for trial in range(1,a.trials+1):
            ids=[];cache_stopped=False; reference={}
            try:
                print(f'Trial {trial}: uploading {a.photos} test photos',flush=True)
                for i in range(a.photos):
                    r=client.post('/photos',content=png(i),headers={'Content-Type':'image/png'})
                    if r.status_code!=201: raise RuntimeError(f'Upload failed: {r.status_code} {r.text[:200]}')
                    ids.append(r.json()['id'])
                    (out/'active_test_ids.json').write_text(json.dumps(ids),encoding='utf-8')
                # Warm directory metadata equally before the first measured full read.
                for pid in ids:
                    r=client.get(f'/photos/{pid}',params={'size':'thumb'});r.raise_for_status()
                random.Random(42).shuffle(ids)
                for phase,expected in [('cold','MISS'),('warm','HIT'),('cache_unavailable','MISS')]:
                    if phase=='cache_unavailable':
                        cache_stopped=True
                        docker('compose','stop','cache1')
                    print(f'Running {phase}',flush=True)
                    summary,rows,snap=measure(client,ids,phase,trial,a.workers,expected)
                    if phase=='cold': reference={r['photo_id']:r['sha256'] for r in rows if r['ok']}
                    else: summary['valid']=summary['valid'] and all(r['sha256']==reference.get(r['photo_id']) for r in rows)
                    summaries.append(summary);raw.extend(rows);snapshots.append(dict(trial=trial,phase=phase,**snap));persist()
            finally:
                try:
                    if cache_stopped:
                        print('Restoring cache1',flush=True)
                        docker('compose','start','cache1');wait_cache()
                finally:
                    remaining=[]
                    for pid in ids:
                        try:
                            r=client.delete(f'/photos/{pid}')
                            if r.status_code not in (200,204): remaining.append(pid)
                        except httpx.HTTPError: remaining.append(pid)
                    (out/'active_test_ids.json').write_text(json.dumps(remaining),encoding='utf-8')
                    if remaining: print('WARNING: test photos need manual cleanup:',remaining)
    print(f'Results saved to {out.resolve()}')
    if not all(s['valid'] for s in summaries):
        raise SystemExit('One or more phases did not meet controlled-workload expectations; inspect CSV before using results.')


if __name__=='__main__': main()
