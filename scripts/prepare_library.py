"""Validate and seed a fresh SQLite volume from trusted local Spleeter Web libraries."""
import argparse
from contextlib import closing
import filecmp
from pathlib import Path
import shutil
import sqlite3
import tempfile
from uuid import UUID

import django
from django.conf import settings
from django.core.management import call_command
from django.db import connection

DB = 'spleeter-web.sqlite3'
MEDIA = Path('/library/media')
EXTRA = Path('/extra/media')
TABLES = ('api_ytaudiodownloadtask', 'api_sourcefile', 'api_sourcetrack',
          'api_staticmix', 'api_dynamicmix', 'api_dynamicmixstem')


def snapshot(source, target):
    with closing(sqlite3.connect(f'file:{source}?mode=ro', uri=True)) as src, \
            closing(sqlite3.connect(target)) as dst:
        src.backup(dst)
        if dst.execute('PRAGMA quick_check').fetchall() != [('ok',)]:
            raise RuntimeError('Source database failed SQLite quick_check')


def media_files(db, schema, root):
    paths = set()
    for table in TABLES:
        if table in ('api_ytaudiodownloadtask', 'api_staticmix', 'api_dynamicmix'):
            if db.execute(f'SELECT 1 FROM {schema}.{table} WHERE status IN (0, 1) LIMIT 1').fetchone():
                raise RuntimeError('Drain pending uploads and separations before importing')
        fields = [r[1] for r in db.execute(f'PRAGMA main.table_info({table})')
                  if r[1] == 'file' or r[1].endswith('_file')]
        owner = 'mix_id' if table == 'api_dynamicmixstem' else 'id'
        folder = 'uploads' if table == 'api_sourcefile' else 'separate'
        for field in fields:
            for pk, name in db.execute(f'SELECT {owner}, {field} FROM {schema}.{table} WHERE {field} != ?', ('',)):
                path = Path(name)
                if (path.parent != Path(folder, str(UUID(pk))) or (root / path).resolve() != root / path
                        or not (root / path).is_file() or (root / path).stat().st_size == 0):
                    raise RuntimeError(f'Missing or unsafe media in {schema}.{table}, record {pk}')
                paths.add(path)
    print(f'{schema} verified {len(paths)} files')
    return paths


def merge(db):
    existing = media_files(db, 'main', MEDIA)
    if not (EXTRA.parent / 'sqlite').exists():
        return set()
    db.execute('ATTACH DATABASE ? AS extra', (f'file:/extra/sqlite/{DB}?mode=ro',))
    migrations = "SELECT name FROM {}.django_migrations WHERE app = 'api' ORDER BY name"
    if db.execute(migrations.format('main')).fetchall() != db.execute(migrations.format('extra')).fetchall():
        raise RuntimeError('The additional library needs the same app schema as the new build')
    incoming = media_files(db, 'extra', EXTRA)
    if existing & incoming:
        raise RuntimeError('Both databases reference the same media. Reconcile them manually.')
    for path in incoming:
        target = MEDIA / path
        if target.resolve() != target or (target.exists() and not filecmp.cmp(target, EXTRA / path, shallow=False)):
            raise RuntimeError('Conflicting destination file or symlink. No files replaced.')
    # Preserve UUIDs, timestamps and pickled settings. Only child row IDs are local counters.
    with db:
        for table in TABLES:
            names = [r[1] for r in db.execute(f'PRAGMA main.table_info({table})')]
            if table == 'api_dynamicmixstem':
                names.remove('id')
            columns = ', '.join(f'"{name}"' for name in names)
            db.execute(f'INSERT INTO main.{table} ({columns}) SELECT {columns} FROM extra.{table}')
        if db.execute('PRAGMA main.foreign_key_check').fetchone():
            raise RuntimeError('Merged database contains a broken relation')
    return incoming


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['check', 'prepare'])
    prepare = parser.parse_args().action == 'prepare'
    destination = Path('/destination', DB)
    if prepare and destination.exists():
        raise RuntimeError('Refusing to overwrite an existing destination database')
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp, DB)
        snapshot(Path('/library/sqlite', DB), path)
        settings.DATABASES['default']['NAME'] = str(path)
        django.setup()
        call_command('migrate', interactive=False, verbosity=0)
        connection.close()
        with closing(sqlite3.connect(path, uri=True)) as db:
            db.execute('PRAGMA foreign_keys=ON')
            incoming = merge(db)

        from api.models import SourceTrack, StaticMix, DynamicMix
        from django.test import Client
        response = Client().get('/api/source-track/', HTTP_HOST='localhost')
        tracks = response.json() if response.status_code == 200 else []
        if (response.status_code != 200 or len(tracks) != SourceTrack.objects.count()
                or sum(len(track['dynamic']) for track in tracks) != DynamicMix.objects.count()
                or sum(len(track['static']) for track in tracks) != StaticMix.objects.count()):
            raise RuntimeError('Track list verification failed')
        print('Library verified:', SourceTrack.objects.count(), 'tracks,', StaticMix.objects.count(),
              'static mixes,', DynamicMix.objects.count(), 'dynamic mixes')
        connection.close()
        if prepare:
            # Publish the new database only after all additional media are in place.
            for relative in incoming:
                target = MEDIA / relative
                if not target.exists():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with (EXTRA / relative).open('rb') as src, target.open('xb') as dst:
                        shutil.copyfileobj(src, dst)
            with tempfile.NamedTemporaryFile(dir=destination.parent) as staged:
                with closing(sqlite3.connect(path)) as src, closing(sqlite3.connect(staged.name)) as dst:
                    src.backup(dst)
                destination.hardlink_to(staged.name)
            print('Prepared the new library. Original databases preserved.')


if __name__ == '__main__':
    main()
