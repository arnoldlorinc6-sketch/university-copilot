import json
import httpx
import pytest
from backend_phase8a5_reliability_smoke import probe


@pytest.mark.parametrize('options',[
    {'count':21},{'count':0},{'interval':0},{'interval':.1},{'path':'/activate-device'}])
def test_probe_rejects_unsafe_budgets_and_mutating_paths(options):
    with pytest.raises(ValueError):probe('https://fixture.invalid',**options)


@pytest.mark.parametrize('origin',['http://fixture.invalid','https://u:p@fixture.invalid',
    'https://fixture.invalid?token=synthetic','https://fixture.invalid/path'])
def test_probe_rejects_plaintext_credentials_and_non_origin_urls(origin):
    with pytest.raises(ValueError):probe(origin)


def test_probe_uses_only_unauthenticated_get_and_never_records_arbitrary_body(monkeypatch):
    original=httpx.Client
    def respond(request):
        assert request.method=='GET' and request.url.path=='/health'
        assert 'authorization' not in request.headers
        return httpx.Response(503,text='synthetic-private-response',headers={
            'x-railway-request-id':'synthetic-request-id','set-cookie':'synthetic-private-cookie'})
    monkeypatch.setattr(httpx,'Client',lambda **kwargs:original(transport=httpx.MockTransport(respond),**kwargs))
    result=probe('https://fixture.invalid',count=1,interval=.25)
    assert result['counts']=={'503':1}
    assert result['requests'][0]['request_id']=='synthetic-request-id'
    assert 'synthetic-private' not in json.dumps(result)
