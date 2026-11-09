"""Bounded, read-only staging probe. No auth, providers, retries or database writes."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import statistics
import time
from urllib.parse import urlsplit

import httpx


def probe(origin, *, count=12, interval=0.5, close=False, path='/health'):
    if not 1 <= count <= 20 or not 0.25 <= interval <= 5 or path not in {'/health','/ready','/me'}:
        raise ValueError('Probe requires 1..20 requests, 0.25..5 second spacing and a read-only path.')
    parsed=urlsplit(origin)
    if parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in {'','/'}:
        raise ValueError('An origin without credentials or URL parameters is required.')
    if parsed.scheme!='https' or not parsed.hostname:
        raise ValueError('Verified HTTPS is required.')
    rows=[]
    with httpx.Client(base_url=origin,timeout=10,trust_env=False,follow_redirects=False,
                      headers={'Connection':'close'} if close else {}) as client:
        for number in range(count):
            started=time.monotonic()
            row={'sequence':number+1,'at_utc':datetime.now(timezone.utc).isoformat()}
            try:
                response=client.get(path)
                row.update(status=response.status_code,content_type=response.headers.get('content-type'),
                    request_id=response.headers.get('x-railway-request-id'),
                    server=response.headers.get('server'),body_bytes=len(response.content))
                # Never record arbitrary server bodies, headers, URLs or exception values.
                body=response.content.strip()
                row['body_class']=('uvicorn_service_unavailable' if body==b'Service Unavailable' else
                    'json' if response.headers.get('content-type','').startswith('application/json') else 'other')
                row['body_sha256']=hashlib.sha256(body).hexdigest()
            except httpx.HTTPError as error:
                row['network_error']=type(error).__name__
            row['elapsed_ms']=round((time.monotonic()-started)*1000,2)
            rows.append(row)
            if number+1<count:time.sleep(interval)
    latencies=sorted(r['elapsed_ms'] for r in rows)
    return {'origin':origin,'path':path,'concurrency':1,'spacing_seconds':interval,'connection_close':close,
        'counts':dict(Counter(str(r.get('status',r.get('network_error'))) for r in rows)),
        'timing_ms':{'median':statistics.median(latencies),'maximum':max(latencies)},'requests':rows}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url',required=True)
    parser.add_argument('--requests',type=int,default=12)
    parser.add_argument('--interval',type=float,default=0.5)
    parser.add_argument('--close',action='store_true')
    parser.add_argument('--path',choices=['/health','/ready','/me'],default='/health')
    parser.add_argument('--output',type=Path)
    args=parser.parse_args()
    result=probe(args.url,count=args.requests,interval=args.interval,close=args.close,path=args.path)
    if args.output:args.output.write_text(json.dumps(result,indent=2)+'\n',encoding='utf8')
    print(json.dumps(result,indent=2))


if __name__=='__main__':main()
