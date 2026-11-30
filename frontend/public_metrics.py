from fastapi import HTTPException, Request, Response
from prometheus_client import generate_latest, CONTENT_TYPE_LATEST
import httpx

_NAMES = ('haystack_cache_hits_total', 'haystack_cache_misses_total')

async def public_metrics(request: Request):
    local = generate_latest()
    headers = {'Content-Type': CONTENT_TYPE_LATEST, 'X-Photo-Metrics': 'unavailable'}
    try:
        upstream = await request.app.state.internal.request('photo_access', 'GET', '/metrics',
            request.state.request_id, timeout=httpx.Timeout(0.8))
        if upstream.status_code == 200:
            lines = []
            present = set()
            for line in upstream.text.splitlines():
                for name in _NAMES:
                    if line.startswith((name+'{', name+' ')):
                        lines.append(line)
                        present.add(name)
                        break
                    if line.startswith(('# HELP '+name+' ', '# TYPE '+name+' ')):
                        lines.append(line)
                        break
            if present == set(_NAMES):
                local += ('\n'.join(lines)+'\n').encode()
                headers['X-Photo-Metrics'] = 'available'
    except HTTPException:
        pass
    return Response(content=local, headers=headers)
