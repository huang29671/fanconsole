#!/usr/bin/env python3
"""Check source, run offline tests and optionally compare a release FPK."""
import argparse
import ast
import hashlib
import io
import json
import re
import tarfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOOKS = ['main'] + [f'{action}_{stage}' for action in
                    ('config', 'install', 'upgrade', 'uninstall') for stage in ('init', 'callback')]
APP_FILES = ('engine.py control.py overlay/pwm1-fan.dtbo ui/config ui/images/icon_64.png '
             'ui/images/icon_256.png www/index.html www/app.css www/app.js www/icon.svg '
             'www/icon-64.png www/icon-256.png www/manifest.webmanifest').split()
ICONS = {'ICON.PNG': 'ui/images/icon_64.png', 'ICON_256.PNG': 'ui/images/icon_256.png'}


def check(value, reason):
    if not value:
        raise ValueError(reason)


def read(path):
    return (ROOT / path).read_text(encoding='utf-8')


def manifest(raw):
    data = {}
    for line in raw.splitlines():
        if not line.strip() or line.startswith('#'):
            continue
        key, eq, value = line.partition('=')
        key = key.strip()
        check(eq and key and key not in data, 'Invalid or duplicate manifest field')
        data[key] = value.strip()
    return data


def validate_source():
    m = manifest(read('manifest'))
    for key, value in dict(appname='fanconsole', platform='arm', desktop_uidir='ui',
                           desktop_applaunchname='fanconsole.Application').items():
        check(m.get(key) == value, key)
    v = m['version']
    check(re.fullmatch(r'\d+\.\d+\.\d+', v) and m['changelog'].startswith(v), 'version')
    check('## ' + v in read('CHANGELOG.md'), 'missing release notes')
    check('checksum' not in m and 'service_port' not in m, 'stale checksum or listener')
    ui = json.loads(read('app/ui/config'))['.url'][m['desktop_applaunchname']]
    for key, value in dict(url='/app/fanconsole/', gatewayPrefix='/app/fanconsole',
                           gatewaySocket='app.sock', type='iframe', icon='images/icon_{0}.png').items():
        check(ui.get(key) == value, key)
    check(ui.get('allUsers') is False and 'port' not in ui, 'check gateway permissions')
    check(json.loads(read('config/privilege'))['defaults']['run-as'] == 'root', 'privilege')
    for path in ('config/resource', 'app/www/manifest.webmanifest'):
        json.loads(read(path))
    for path in APP_FILES:
        check((ROOT / 'app' / path).stat().st_size > 0, path)
        if path.endswith('.py'):
            ast.parse(read('app/' + path), filename=path)
    for hook in HOOKS:
        raw = (ROOT / 'cmd' / hook).read_bytes()
        check(raw.startswith(b'#!') and b'\r' not in raw, 'invalid hook ' + hook)
    engine = read('app/engine.py')
    check(f"VERSION = '{v}'" in engine, 'engine version')
    for token in ('ThreadingUnixStreamServer', 'SOCKET.chmod(0o600)', 'X-Trim-Userid',
                  'X-Trim-Isadmin', 'X-Fan-CSRF', 'apply(100)'):
        check(token in engine, 'missing ' + token)
    return m


def members(archive):
    files = {}
    for member in archive:
        if member.isdir():
            continue
        check(member.isfile() and member.name not in files, 'unexpected archive entry')
        files[member.name] = archive.extractfile(member).read()
    return files


def validate_fpk(path, m):
    with tarfile.open(path, 'r:gz') as package:
        for h in HOOKS:
            check(package.getmember('cmd/' + h).mode & 0o111, 'not executable: ' + h)
        outer = members(package)
    packed = manifest(outer.pop('manifest').decode('utf-8'))
    payload = outer.pop('app.tgz')
    # fnpack's internal field. SHA-256 is distributed separately with the release.
    check(packed.pop('checksum') == hashlib.md5(payload).hexdigest(), 'fnpack checksum')
    check(packed == m, 'manifest mismatch')
    expected = {'cmd/' + h: (ROOT / 'cmd' / h).read_bytes() for h in HOOKS}
    config = {p: (ROOT / p).read_bytes() for p in ('config/privilege', 'config/resource')}
    expected.update(config)
    expected.update({name: (ROOT / 'app' / p).read_bytes() for name, p in ICONS.items()})
    check(outer == expected, 'FPK files differ from source')
    with tarfile.open(fileobj=io.BytesIO(payload), mode='r:gz') as app:
        inner = members(app)
    expected = {p: (ROOT / 'app' / p).read_bytes() for p in APP_FILES}
    expected.update(config)
    check(inner == expected, 'app.tgz files differ from source')
    print('FPK matches source:', hashlib.sha256(path.read_bytes()).hexdigest())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('-v', '--verbose', action='store_true')
    parser.add_argument('--fpk', type=Path)
    args = parser.parse_args()
    metadata = validate_source()
    print('fanconsole', metadata['version'])
    if args.fpk:
        validate_fpk(args.fpk, metadata)
    suite = unittest.defaultTestLoader.discover(str(ROOT / 'tests'))
    check(suite.countTestCases() > 0, 'no tests discovered')
    result = unittest.TextTestRunner(verbosity=2 if args.verbose else 1).run(suite)
    raise SystemExit(0 if result.wasSuccessful() else 1)
