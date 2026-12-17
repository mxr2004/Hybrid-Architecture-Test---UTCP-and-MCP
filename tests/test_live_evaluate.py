import pytest
from live_evaluate import evaluate, percentile

class Executor:
    async def get_tools(self):
        return [{'name':'github_get_repo'}]
    async def call(self, name, args):
        return {'status':'ok','result':{'full_name':'Test/Repository'}}
    async def close(self): pass

def factory(variant):
    if variant == 'hybrid':
        return {'mcp': Executor(), 'utcp': Executor()}
    return {variant: Executor()}

@pytest.mark.asyncio
async def test_read_only_evaluation(monkeypatch):
    monkeypatch.setenv('GITHUB_REPOSITORY','test/repository')
    monkeypatch.setenv('GITHUB_TOKEN','secret-test-token')
    report = await evaluate(2, seed=5, factory=factory)
    assert len(report['trials']) == 6
    assert all(v['semantic_successes'] == 2 for v in report['summary'].values())
    assert 'secret-test-token' not in repr(report)
    assert report['method']['mode'] == 'read-only'
    assert all(t['path'] == ('utcp' if t['variant'] == 'hybrid' else t['variant']) and t['path_expected'] for t in report['trials'])
    assert percentile([0,10], .95) == 9.5

@pytest.mark.asyncio
async def test_repetitions_are_bounded(monkeypatch):
    with pytest.raises(ValueError):
        await evaluate(21, factory=factory)
