from __future__ import annotations

import hashlib
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import select, update

from spectarr.config import get_settings
from spectarr.database import SessionLocal
from spectarr.maintenance import maintenance_lock, sweep_storage, upload_lock
from spectarr.models import Artifact, Experiment, Job, ProcessingBatch, Project, Run, UploadSession, UploadState
from spectarr.storage import LocalArtifactStorage

from test_platform import bootstrap

pytestmark = pytest.mark.anyio


async def post(client, path, headers, **kwargs):
    response = await client.post('/api/v1' + path, headers=headers, **kwargs)
    assert response.status_code < 400, response.text
    return response.json()


async def secured_run(client, headers, name):
    project = await post(client, '/projects', headers, json={'name': name})
    experiment = await post(client, '/experiments', headers, json={'project_id': project['id'], 'name': name})
    run = await post(client, '/runs', headers, json={'experiment_id': experiment['id'], 'name': name})
    artifact = await post(client, f'/runs/{run["id"]}/artifacts/upload', headers, files={'file': (name + '.mgf', name.encode())})
    return project, experiment, run, artifact


async def test_visibility_applies_to_collections_aggregates_batches_and_read_queries(client, password_auth):
    _, admin = await bootstrap(client)
    visible = await secured_run(client, admin, 'Visible')
    hidden = await secured_run(client, admin, 'Hidden')
    user = await post(client, '/users', admin, json={'username': 'reader', 'password': 'reader-test-password', 'role': 'viewer'})
    await post(client, f'/projects/{visible[0]["id"]}/memberships', admin, json={'user_id': user['id'], 'role': 'viewer'})
    login = await post(client, '/auth/login', None, json={'username': 'reader', 'password': 'reader-test-password'})
    viewer = {'Authorization': 'Bearer ' + login['access_token']}
    with SessionLocal() as session:
        batches = [ProcessingBatch(scope_type='project', scope_ids=[record[0]['id']], mode='ensure', label=record[0]['name']) for record in (visible, hidden)]
        session.add_all(batches)
        session.commit()
        hidden_batch = batches[1].id
    for endpoint, expected in [('/projects', visible[0]['id']), ('/experiments', visible[1]['id']), ('/runs', visible[2]['id']), ('/artifacts', visible[3]['id'])]:
        response = await client.get('/api/v1' + endpoint, headers=viewer)
        assert response.status_code == 200
        assert [item['id'] for item in response.json()] == [expected]
    assert (await client.get('/api/v1/experiments', params={'project_id': hidden[0]['id']}, headers=viewer)).json() == []
    overview = (await client.get('/api/v1/overview', headers=viewer)).json()
    assert overview['stats']['runs'] == 1
    assert [run['id'] for run in overview['runs']] == [visible[2]['id']]
    jobs = (await client.get('/api/v1/jobs', headers=viewer)).json()
    assert all(job['input_artifact_id'] == visible[3]['id'] for job in jobs)
    events = (await client.get('/api/v1/events/outbox', headers=viewer)).json()
    assert events and all(event['payload']['project_id'] == visible[0]['id'] for event in events)
    assert len((await client.get('/api/v1/processing-batches', headers=viewer)).json()) == 1
    assert (await client.get('/api/v1/processing-batches/' + hidden_batch, headers=viewer)).status_code == 403
    for artifact, expected in [(visible[3], 409), (hidden[3], 403)]:
        response = await client.post(f'/api/v1/artifacts/{artifact["id"]}/spectra/query', headers=viewer, json={})
        assert response.status_code == expected
        if expected == 409:
            assert 'catalog' in response.json()['detail']
    # A read-scoped API key uses the same semantic read check as a session.
    token = await post(client, '/tokens', admin, json={'user_id': user['id'], 'name': 'reader token', 'scopes': ['library:read']})
    response = await client.post(f'/api/v1/artifacts/{visible[3]["id"]}/spectra/query', headers={'Authorization': 'Bearer ' + token['token']}, json={})
    assert response.status_code == 409


async def test_run_search_and_pagination_cover_older_projects_and_literal_search(client, hierarchy):
    with SessionLocal() as session:
        project = Project(name='Other project')
        experiment = Experiment(project=project, name='Other experiment')
        session.add(experiment)
        session.flush()
        session.add_all(Run(experiment=experiment, name=f'Newer {i}') for i in range(110))
        oldest = session.get(Run, hierarchy['run_id'])
        oldest.name = 'Old_100%'
        session.commit()
    first = (await client.get('/api/v1/runs?page=true&limit=50')).json()
    second = (await client.get('/api/v1/runs?page=true&limit=50&offset=50')).json()
    assert first['total'] == second['total'] == 111
    assert first['next_offset'] == 50
    assert not {r['id'] for r in first['items']} & {r['id'] for r in second['items']}
    for params in [{'project_id': hierarchy['project_id']}, {'query': 'HeLa'}, {'query': '_100%'}]:
        page = (await client.get('/api/v1/runs', params={'page': 'true', **params})).json()
        assert [run['id'] for run in page['items']] == [hierarchy['run_id']]
        assert page['total'] == 1
        assert page['next_offset'] is None
    assert (await client.get('/api/v1/runs?offset=-1')).status_code == 422


async def agent_upload(client, admin, run_id, content, key):
    agent = await post(client, '/agents/register', admin, json={'name': 'Agent ' + key})
    headers = {'Authorization': 'Bearer ' + agent['token'], 'Idempotency-Key': key}
    payload = {'run_id': run_id, 'filename': key + '.raw', 'format': 'RAW', 'total_size': len(content), 'sha256': hashlib.sha256(content).hexdigest()}
    upload = await post(client, '/upload-sessions', headers, json=payload)
    return headers, payload, upload


async def test_upload_expiry_cleanup_and_interrupted_verification_are_recoverable(client, password_auth):
    _, admin = await bootstrap(client)
    _, _, run, _ = await secured_run(client, admin, 'Uploads')
    content = b'recoverable upload data'
    headers, payload, upload = await agent_upload(client, admin, run['id'], content, 'recover')
    path = '/api/v1/upload-sessions/' + upload['id']
    with SessionLocal() as session:
        record = session.get(UploadSession, upload['id'])
        record.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        session.commit()
    assert (await client.get(path, headers=headers)).status_code == 410
    resumed = await post(client, '/upload-sessions', headers, json=payload)
    assert resumed['id'] == upload['id'] and resumed['state'] == 'open'
    response = await client.patch(path, headers={**headers, 'Upload-Offset': '0'}, content=content)
    assert response.status_code == 204
    with SessionLocal() as session:
        record = session.get(UploadSession, upload['id'])
        record.state = UploadState.VERIFYING
        staging = Path(record.temporary_path)
        session.commit()
    with upload_lock(upload['id']):
        assert (await client.get(path, headers=headers)).status_code == 409
    assert (await client.get(path, headers=headers)).json()['state'] == 'open'
    completed = await post(client, '/upload-sessions/' + upload['id'] + '/complete', headers)
    assert not staging.exists()
    repeated = await post(client, '/upload-sessions/' + upload['id'] + '/complete', headers)
    assert repeated['artifact']['id'] == completed['artifact']['id']
    assert (await client.patch(path, headers={**headers, 'Upload-Offset': '0'}, content=content)).status_code == 409
    assert (await client.post('/api/v1/upload-sessions', headers=headers, json={**payload, 'sha256': '0' * 64})).status_code == 409


async def test_recovery_reuses_artifact_committed_before_session_completion(client, password_auth):
    _, admin = await bootstrap(client)
    _, _, run, _ = await secured_run(client, admin, 'Committed')
    content = b'committed before interruption'
    headers, payload, upload = await agent_upload(client, admin, run['id'], content, 'committed')
    artifact = await post(client, f'/runs/{run["id"]}/artifacts/upload', admin,
        files={'file': ('committed.raw', content)}, data={'metadata_json': '{"upload_session_id": "' + upload['id'] + '"}'})
    with SessionLocal() as session:
        record = session.get(UploadSession, upload['id'])
        record.state = UploadState.VERIFYING
        session.commit()
    recovered = await post(client, '/upload-sessions/' + upload['id'] + '/complete', headers)
    assert recovered['artifact']['id'] == artifact['id']
    with SessionLocal() as session:
        assert len(list(session.scalars(select(Artifact).where(Artifact.sha256 == payload['sha256'])))) == 1


async def test_backup_lock_allows_reads_and_rejects_writes_without_blocking(client, hierarchy):
    with maintenance_lock(get_settings().storage_root, exclusive=True):
        assert (await client.get('/api/v1/runs')).status_code == 200
        response = await client.post('/api/v1/projects', json={'name': 'During backup'})
        assert response.status_code == 503
        assert response.headers['retry-after'] == '10'
    assert (await client.post('/api/v1/projects', json={'name': 'After backup'})).status_code == 201


async def test_lock_reported_as_permission_denied_by_a_network_share_is_retryable(client, hierarchy, monkeypatch):
    import errno
    import fcntl

    def busy(_descriptor, _operation):
        raise PermissionError(errno.EACCES, 'Permission denied')

    monkeypatch.setattr(fcntl, 'flock', busy)
    response = await client.post('/api/v1/projects', json={'name': 'Busy share'})
    assert response.status_code == 503
    assert response.headers['retry-after'] == '10'


async def test_maintenance_preserves_active_uploads_and_referenced_objects(client, password_auth):
    import io
    import os

    _, admin = await bootstrap(client)
    _, _, run, artifact = await secured_run(client, admin, 'Sweeper')
    _, _, abandoned = await agent_upload(client, admin, run['id'], b'abandoned', 'abandoned')
    _, _, active = await agent_upload(client, admin, run['id'], b'active', 'active')
    storage = LocalArtifactStorage(get_settings().storage_root)
    old_orphan = storage.ingest_stream(io.BytesIO(b'old orphan'))
    recent_orphan = storage.ingest_stream(io.BytesIO(b'recent orphan'))
    old = time.time() - 2 * 86400
    os.utime(storage.resolve(old_orphan.key), (old, old))
    with SessionLocal() as session:
        abandoned_row = session.get(UploadSession, abandoned['id'])
        abandoned_row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        abandoned_path = Path(abandoned_row.temporary_path)
        active_path = Path(session.get(UploadSession, active['id']).temporary_path)
        source_path = storage.resolve(session.get(Artifact, artifact['id']).storage_key)
        os.utime(source_path, (old, old))
        session.commit()
    with maintenance_lock(storage.root, exclusive=False):
        assert sweep_storage() == {'uploads': 0, 'objects': 0}
    assert abandoned_path.exists()
    result = sweep_storage()
    assert result['uploads'] >= 1 and result['objects'] == 1
    assert not abandoned_path.exists()
    assert active_path.exists() and source_path.exists()
    assert storage.resolve(recent_orphan.key).exists()
    assert not storage.resolve(old_orphan.key).exists()
    # An expired session can also restart after its staging payload was reclaimed.
    with SessionLocal() as session:
        assert session.get(UploadSession, abandoned['id']).state == 'expired'


async def test_failed_upload_restarts_only_for_its_agent_and_still_checks_the_checksum(client, password_auth):
    _, admin = await bootstrap(client)
    _, _, run, _ = await secured_run(client, admin, 'Failed uploads')
    content = b'correct content'
    headers, payload, upload = await agent_upload(client, admin, run['id'], content, 'failing')
    path = '/api/v1/upload-sessions/' + upload['id']

    async def send(data):
        response = await client.patch(path, headers={**headers, 'Upload-Offset': '0'}, content=data)
        assert response.status_code == 204, response.text
        return await client.post(path + '/complete', headers=headers)

    for _ in range(2):
        assert (await send(b'damaged content')).status_code == 422
        assert (await client.get(path, headers=headers)).status_code == 410
        restarted = await post(client, '/upload-sessions', headers, json=payload)
        assert (restarted['id'], restarted['state'], restarted['offset']) == (upload['id'], 'open', 0)
    assert (await send(b'damaged content')).status_code == 422

    # The same key from another agent opens its own session and leaves this one alone.
    other = await post(client, '/agents/register', admin, json={'name': 'Other agent'})
    other_headers = {'Authorization': 'Bearer ' + other['token'], 'Idempotency-Key': 'failing'}
    assert (await post(client, '/upload-sessions', other_headers, json=payload))['id'] != upload['id']
    assert (await client.get(path, headers=other_headers)).status_code == 403
    with SessionLocal() as session:
        assert session.get(UploadSession, upload['id']).state == 'failed'
    changed = {**payload, 'sha256': 'a' * 64}
    assert (await client.post('/api/v1/upload-sessions', headers=headers, json=changed)).status_code == 409

    await post(client, '/upload-sessions', headers, json=payload)
    completed = await send(content)
    assert completed.status_code == 200, completed.text
    assert completed.json()['artifact']['sha256'] == payload['sha256']


async def test_failed_bundle_upload_restarts_every_file(client, password_auth):
    _, admin = await bootstrap(client)
    _, _, run, _ = await secured_run(client, admin, 'Failed bundles')
    agent = await post(client, '/agents/register', admin, json={'name': 'Bundle agent'})
    headers = {'Authorization': 'Bearer ' + agent['token'], 'Idempotency-Key': 'bundle'}
    contents = {'one.bin': b'first', 'sub/two.bin': b'second'}
    files = [{'path': name, 'size': len(data), 'sha256': hashlib.sha256(data).hexdigest()} for name, data in contents.items()]
    payload = {'run_id': run['id'], 'filename': 'run.d', 'format': 'vendor_directory', 'bundle_manifest': {'root_name': 'run.d', 'files': files}}
    for damaged in (True, False):
        upload = await post(client, '/upload-sessions', headers, json=payload)
        path = '/api/v1/upload-sessions/' + upload['id']
        assert upload['state'] == 'open' and all(part['offset'] == 0 for part in upload['files'])
        for name, data in contents.items():
            sent = b'x' * len(data) if damaged else data
            response = await client.patch(f'{path}/files/{name}', headers={**headers, 'Upload-Offset': '0'}, content=sent)
            assert response.status_code == 204, response.text
        assert (await client.post(path + '/complete', headers=headers)).status_code == (422 if damaged else 200)


async def test_upload_completes_when_the_recorded_offset_is_behind_the_file(client, password_auth):
    _, admin = await bootstrap(client)
    _, _, run, _ = await secured_run(client, admin, 'Stale offset')
    content = b'fully received'
    headers, _, upload = await agent_upload(client, admin, run['id'], content, 'stale')
    # The server stopped after writing the bytes but before saving the offset.
    with SessionLocal() as session:
        Path(session.get(UploadSession, upload['id']).temporary_path).write_bytes(content)
    completed = await client.post(f'/api/v1/upload-sessions/{upload["id"]}/complete', headers=headers)
    assert completed.status_code == 200, completed.text


async def test_zero_byte_agent_upload_completes_and_deduplicates(client, password_auth):
    _, admin = await bootstrap(client)
    _, _, run, _ = await secured_run(client, admin, 'Empty file')
    headers, payload, upload = await agent_upload(client, admin, run['id'], b'', 'empty')
    completed = await client.post(f'/api/v1/upload-sessions/{upload["id"]}/complete', headers=headers)
    assert completed.status_code == 200, completed.text
    assert completed.json()['artifact']['byte_size'] == 0
    repeated = await post(client, '/upload-sessions', {**headers, 'Idempotency-Key': 'empty again'}, json=payload)
    assert (repeated['state'], repeated['total_size']) == ('completed', 0)


@pytest.mark.parametrize('removal_fails', [False, True])
async def test_deleting_an_experiment_removes_only_its_upload_staging(client, password_auth, monkeypatch, removal_fails):
    _, admin = await bootstrap(client)
    _, experiment, run, _ = await secured_run(client, admin, 'Deleted')
    _, _, other_run, _ = await secured_run(client, admin, 'Kept')
    _, _, upload = await agent_upload(client, admin, run['id'], b'partial', 'deleted')
    _, _, other = await agent_upload(client, admin, other_run['id'], b'other', 'kept')
    staging = LocalArtifactStorage(get_settings().storage_root).staging / 'uploads'
    with SessionLocal() as session:
        session.execute(update(Job).values(state='canceled'))
        session.commit()
    if removal_fails:
        def refuse(path):
            raise PermissionError(path)

        monkeypatch.setattr('spectarr.maintenance.shutil.rmtree', refuse)
    response = await client.delete(f'/api/v1/experiments/{experiment["id"]}', params={'confirmation': 'Deleted'}, headers=admin)
    assert response.status_code == 200, response.text
    assert (staging / upload['id']).exists() == removal_fails
    assert (staging / other['id']).exists()
    with SessionLocal() as session:
        assert session.get(Experiment, experiment['id']) is None


async def test_large_ingestion_does_not_block_health_requests(client, hierarchy, monkeypatch):
    import asyncio
    import threading

    started = threading.Event()
    release = threading.Event()
    original = LocalArtifactStorage.ingest_stream

    def slow_ingest(storage, stream):
        started.set()
        assert release.wait(5), 'Test did not release ingestion'
        return original(storage, stream)

    monkeypatch.setattr(LocalArtifactStorage, 'ingest_stream', slow_ingest)
    upload = asyncio.create_task(client.post(
        f'/api/v1/runs/{hierarchy["run_id"]}/artifacts/upload',
        files={'file': ('slow.raw', b'payload')},
    ))
    try:
        for _ in range(100):
            if started.is_set():
                break
            await asyncio.sleep(0.01)
        assert started.is_set()
        response = await asyncio.wait_for(client.get('/health'), timeout=0.5)
        assert response.status_code == 200
    finally:
        release.set()
    assert (await upload).status_code == 201


async def test_restore_mode_rejects_mutation_and_disables_cleanup(client, hierarchy, monkeypatch):
    monkeypatch.setenv('SPECTARR_RESTORE_MODE', 'true')
    get_settings.cache_clear()
    try:
        assert (await client.get('/api/v1/runs')).status_code == 200
        response = await client.post('/api/v1/projects', json={'name': 'Unexpected restore mutation'})
        assert response.status_code == 503
        assert sweep_storage() == {'uploads': 0, 'objects': 0}
    finally:
        get_settings.cache_clear()


async def test_api_lifespan_initializes_profiles_and_stops_maintenance(monkeypatch):
    import spectarr.main as main
    import asyncio

    monkeypatch.setattr(main, 'run_migrations', lambda: None)
    completed = []
    monkeypatch.setattr(main, 'sweep_storage', lambda: completed.append(True))
    async with main.lifespan(main.app):
        for _ in range(100):
            if completed:
                break
            await asyncio.sleep(0.01)
        assert completed
    with SessionLocal() as session:
        assert session.scalar(select(Project.id)) is None


async def test_run_page_loads_related_data_with_bounded_query_count(client, hierarchy):
    from sqlalchemy import event
    from spectarr.database import engine
    from spectarr.models import ArtifactRole, ArtifactState, Job

    with SessionLocal() as session:
        for index in range(60):
            run = Run(experiment_id=hierarchy['experiment_id'], sample_id=hierarchy['sample_id'], name=f'Catalog {index}')
            artifact = Artifact(run=run, role=ArtifactRole.SOURCE, state=ArtifactState.READY,
                format='RAW', original_filename=f'{index}.raw', storage_key=f'catalog-{index}', byte_size=0, sha256='0' * 64)
            session.add(Job(kind='extract_metadata', input_artifact=artifact))
        session.commit()
    queries = []
    def record_query(_conn, _cursor, statement, _parameters, _context, _many):
        if statement.lstrip().upper().startswith('SELECT'):
            queries.append(statement)
    event.listen(engine, 'before_cursor_execute', record_query)
    try:
        response = await client.get('/api/v1/runs?page=true&limit=50')
    finally:
        event.remove(engine, 'before_cursor_execute', record_query)
    assert response.status_code == 200
    assert len(response.json()['items']) == 50
    assert len(queries) < 15


async def test_run_lists_never_read_or_send_full_extraction_payloads(client, hierarchy):
    from sqlalchemy import event, select
    from spectarr.database import engine
    from spectarr.models import ArtifactRole, ArtifactState, ExtractionResult

    points = [{'retention_time_seconds': index, 'intensity': index} for index in range(3000)]
    payload = {'spectrum_count': 7, 'qc_summary': {
        'spectra_by_ms_level': {'1': 2, '2': 5}, 'acquisition_duration_seconds': 120,
        'chromatogram_preview': {'tic': points}, 'dia': {'window_count': 3, 'windows': points}}}
    with SessionLocal() as session:
        for index in range(20):
            run = Run(experiment_id=hierarchy['experiment_id'], name=f'Large {index}', assignment_status='needs_assignment')
            artifact = Artifact(run=run, role=ArtifactRole.SOURCE, state=ArtifactState.READY, format='RAW',
                original_filename=f'{index}.raw', storage_key=f'large-{index}', byte_size=0, sha256='0' * 64,
                metadata_json={'latest_extraction': payload})
            session.add(ExtractionResult(artifact=artifact, schema_version='1.0', extractor='fixture',
                extractor_version='1', result_type='metadata', payload=payload))
        session.commit()
        run_id = session.scalar(select(Run.id).where(Run.name == 'Large 0'))
    queries = []
    def record_query(_conn, _cursor, statement, _parameters, _context, _many):
        queries.append(statement)
    event.listen(engine, 'before_cursor_execute', record_query)
    try:
        responses = [await client.get('/api/v1' + path) for path in ('/runs?page=true&limit=50', '/inbox', '/overview')]
    finally:
        event.remove(engine, 'before_cursor_execute', record_query)
    assert not [query for query in queries if 'extraction_results.payload' in query or 'artifacts.metadata_json' in query]
    assert len(queries) < 60
    for response in responses:
        assert response.status_code == 200
        assert len(response.content) < 100_000
        data = response.json()
        rows = data if isinstance(data, list) else data.get('items') or data['runs']
        row = next(row for row in rows if row['name'].startswith('Large'))
        assert (row['spectraCount'], row['ms2Count'], row['durationMinutes']) == (7, 5, 2)
        summary = row['latest_extraction']['payload']['qc_summary']
        assert summary['chromatogram_preview'] == {'tic': None}
        assert summary['dia'] == {'window_count': 3, 'windows': None}
    detail = (await client.get(f'/api/v1/runs/{run_id}')).json()
    assert detail['latest_extraction']['payload'] == payload


def test_migration_summarizes_existing_payloads_without_changing_them(tmp_path):
    import json
    import sqlite3
    from alembic import command
    from alembic.config import Config
    from spectarr.extraction_summary import summarize_payload
    from spectarr.migrations import migration_root

    path = tmp_path / 'library.db'
    config = Config()
    config.set_main_option('script_location', str(migration_root() / 'alembic'))
    config.set_main_option('sqlalchemy.url', f'sqlite:///{path}')
    command.upgrade(config, '0015')
    payload = {'spectrum_count': 7, 'qc_summary': {'ms2_count': 5, 'chromatogram_preview': {'tic': list(range(3000))}}}
    old = '2026-01-01 00:00:00'
    database = sqlite3.connect(path)
    database.execute('INSERT INTO extraction_results (id, artifact_id, schema_version, extractor, extractor_version, result_type, '
        'payload, warnings, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        ('result', 'artifact', '1.0', 'fixture', '1', 'metadata', json.dumps(payload), '[]', old, old))
    database.commit()
    command.upgrade(config, 'head')
    stored, summary, updated = database.execute('SELECT payload, summary, updated_at FROM extraction_results').fetchone()
    database.close()
    assert json.loads(stored) == payload
    assert json.loads(summary) == summarize_payload(payload)
    assert json.loads(summary)['qc_summary'] == {'ms2_count': 5, 'chromatogram_preview': {'tic': None}}
    assert updated == old


def test_migration_requeues_wrong_indexes_and_refreshes_unfinished_conversions(tmp_path):
    import json
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import MetaData, create_engine, select
    from spectarr.api import recipe_fingerprint
    from spectarr.migrations import migration_root
    from spectarr.models import ConversionRecipe

    url = f"sqlite:///{tmp_path / 'library.db'}"
    config = Config()
    config.set_main_option('script_location', str(migration_root() / 'alembic'))
    config.set_main_option('sqlalchemy.url', url)
    command.upgrade(config, '0016')
    database = create_engine(url)
    tables = MetaData()
    tables.reflect(database)
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    stamps = {'created_at': now, 'updated_at': now}
    large = {'spectrum_count': 7, 'qc_summary': {'tic': list(range(3000))}}
    parameters = {'filters': [], 'compression': 'zlib'}
    with database.begin() as connection:
        for name, extractor, count, state in (
            ('raw', 'openmassspec', 5, 'ready'),
            ('purged', 'openmassspec', 5, 'missing'),
            ('empty-mgf', 'spectarr-mgf', 0, 'ready'),
            ('good-mgf', 'spectarr-mgf', 5, 'ready'),
        ):
            connection.execute(tables.tables['artifacts'].insert().values(
                id=name, run_id='run', role='source', state=state, format='raw', original_filename=name,
                storage_key=name, byte_size=1, sha256='a' * 64, immutable=True,
                metadata_json={'kept': 1, 'latest_extraction': large}, **stamps))
            connection.execute(tables.tables['spectrum_catalogs'].insert().values(
                id=name, artifact_id=name, schema_version=1, status='ready', extractor=extractor,
                extractor_version='1', source_sha256='a' * 64, spectrum_count=count, **stamps))
        connection.execute(tables.tables['conversion_recipes'].insert().values(
            id='recipe', name='mzml', converter='rawbridge', output_format='mzML', parameters=parameters,
            revision=2, enabled=True, **stamps))
        for state in ('failed', 'succeeded'):
            connection.execute(tables.tables['jobs'].insert().values(
                id=state, kind='convert', state=state, input_artifact_id='raw', recipe_id='recipe', progress=0,
                attempts=1, max_attempts=3, parameters={
                    'recipe_fingerprint': 'old', 'recipe_revision': 1, 'compression': 'none',
                    'recipe_snapshot': {'name': 'mzml', 'converter': 'msconvert', 'converter_version': '3.0'},
                }, **stamps))
    command.upgrade(config, 'head')
    with database.connect() as connection:
        jobs = {row.id: row for row in connection.execute(select(tables.tables['jobs']))}
        metadata = connection.execute(select(tables.tables['artifacts'].c.metadata_json)).scalars().all()
    database.dispose()
    queued = [job for job in jobs.values() if job.kind == 'extract_metadata']
    assert {job.input_artifact_id for job in queued} == {'raw', 'empty-mgf'}
    assert all(job.state == 'queued' and job.parameters['schema_version'] == '1.0' for job in queued)
    assert metadata == [{'kept': 1, 'latest_extraction': {'spectrum_count': 7, 'qc_summary': {'tic': None}}}] * 4
    refreshed = jobs['failed'].parameters
    recipe = ConversionRecipe(converter='rawbridge', converter_version=None, output_format='mzML', parameters=parameters)
    assert refreshed['recipe_fingerprint'] == recipe_fingerprint('a' * 64, recipe, {'compression': 'none'})
    assert refreshed['recipe_snapshot']['converter'] == 'rawbridge'
    assert refreshed['recipe_snapshot']['converter_version'] is None
    assert refreshed['recipe_revision'] == 2
    assert json.dumps(jobs['succeeded'].parameters).count('msconvert') == 1
