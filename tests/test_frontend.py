"""Check UI serving independently of the database and legacy assets."""
from fastapi.testclient import TestClient
import pytest

from promptstrike import app as web
from promptstrike.main import app as manual_app


@pytest.fixture
def client():
    with TestClient(web.app) as client:
        yield client


def test_root_redirects_to_svelte(client):
    response = client.get('/', follow_redirects=False)
    assert response.status_code == 307
    assert response.headers['location'] == '/svelte/'


@pytest.mark.parametrize('path', ['/svelte', '/svelte/', '/svelte/projects/123/results'])
def test_spa_entry_and_direct_navigation(client, tmp_path, monkeypatch, path):
    html = '<!doctype html><title>PromptStrike test build</title>'
    (tmp_path / 'index.html').write_text(html)
    monkeypatch.setattr(web, 'SVELTE_BUILD', tmp_path)
    response = client.get(path)
    assert response.status_code == 200
    assert response.headers['content-type'].startswith('text/html')
    assert response.text == html


def test_missing_build_keeps_api_available(client, tmp_path, monkeypatch):
    monkeypatch.setattr(web, 'SVELTE_BUILD', tmp_path / 'missing')
    assert client.get('/svelte/').status_code == 503
    assert client.get('/').status_code == 503
    assert client.get('/openapi.json').status_code == 200


def test_built_assets_and_missing_asset(client):
    assets = web.SVELTE_BUILD / '_app'
    if not assets.is_dir():
        pytest.skip('Run npm run build to check production static assets')
    asset = next(assets.rglob('*.js'))
    response = client.get('/svelte/' + asset.relative_to(web.SVELTE_BUILD).as_posix())
    assert response.status_code == 200
    assert 'javascript' in response.headers['content-type']
    assert client.get('/svelte/_app/missing.js').status_code == 404


@pytest.mark.parametrize('path', ['/js/api.js', '/css/base.css'])
def test_removed_assets_are_not_served(client, path):
    assert client.get(path).status_code == 404


def test_manual_api_starts_without_legacy_frontend():
    with TestClient(manual_app) as client:
        assert client.get('/health').json() == {'status': 'ok'}
