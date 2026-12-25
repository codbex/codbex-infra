#!/usr/bin/env python3
"""Moves codbex-platform-parent and the products to a Dirigible release and releases them.

  products-release.py bump <parent|product> <folder> <version>   edits the pom.xml, prints whether it changed
  products-release.py release <repository> <version>             bumps main, starts release.yaml and waits for it

Used by .github/workflows/products-release.yaml. Safe to run again: what is released is left alone.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import time

ORG = 'codbex'
PARENT = 'codbex-platform-parent'


def run(*cmd, cwd=None, check=True):
    done = subprocess.run(cmd, cwd=cwd, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if check and done.returncode:
        sys.exit(f"::error::{' '.join(cmd[:4])} failed: {done.stderr.strip()[-600:]}")
    return done


def key(version):
    return [int(n) for n in version.split('.')]


def bump(kind, folder, version):
    path = os.path.join(folder, 'pom.xml')
    with open(path, newline='') as f:
        text = f.read()
    if kind == 'parent':
        pattern = r'(<dirigible\.version>)([^<]+)(</dirigible\.version>)'
    else:
        pattern = r'(<parent>\s*<groupId>com\.codbex\.platform</groupId>\s*<artifactId>codbex-platform-parent</artifactId>\s*<version>)([^<]+)(</version>)'
    found = re.findall(pattern, text)
    if len(found) != 1:
        sys.exit(f'::error::{path}: expected one version to change, found {len(found)}')
    current = found[0][1]
    if current == version:
        return False
    if key(current) > key(version):
        sys.exit(f'::error::{path} is already on {current}, newer than {version}')
    with open(path, 'w', newline='') as f:
        f.write(re.sub(pattern, lambda m: m[1] + version + m[3], text))
    return True


def snapshot_version(folder):
    with open(os.path.join(folder, 'pom.xml')) as f:
        text = re.sub(r'<parent>.*?</parent>', '', f.read(), flags=re.S)
    return re.search(r'<version>([^<]+)</version>', text)[1]


def runs(repo):
    out = run('gh', 'run', 'list', '-R', repo, '-w', 'release.yaml', '-e', 'workflow_dispatch', '--limit', '20',
              '--json', 'databaseId,url').stdout
    return {r['databaseId']: r['url'] for r in json.loads(out)}


def release(name, version):
    repo = f'{ORG}/{name}'
    if run('gh', 'release', 'view', f'v{version}', '-R', repo, check=False).returncode == 0:
        print(f'::notice::{name} {version} is already released')
        return
    if run('gh', 'api', f'repos/{repo}/branches/{version}', check=False).returncode == 0:
        sys.exit(f"::error::{name} {version} is half released: complete its run with 'Re-run failed jobs'")

    with tempfile.TemporaryDirectory() as folder:
        # git asks gh for the token, so it is in no URL and no log
        run('gh', 'auth', 'setup-git')
        run('git', 'clone', '-q', '--depth', '1', '--branch', 'main', f'https://github.com/{repo}.git', folder)
        if bump('parent' if name == PARENT else 'product', folder, version):
            run('git', 'config', 'user.name', os.environ['GIT_USER'], cwd=folder)
            run('git', 'config', 'user.email', os.environ['GIT_EMAIL'], cwd=folder)
            run('git', 'commit', '-q', '-a', '-m', version, cwd=folder)
            run('git', 'push', '-q', 'origin', 'HEAD:main', cwd=folder)
        snapshot = snapshot_version(folder)

    before = set(runs(repo))
    run('gh', 'workflow', 'run', 'release.yaml', '-R', repo, '--ref', 'main',
        '-f', f'release-version={version}', '-f', f'snapshot-version={snapshot}')
    for _ in range(30):
        time.sleep(5)
        new = {i: url for i, url in runs(repo).items() if i not in before}
        if new:
            break
    else:
        sys.exit(f'::error::the release of {name} did not start')
    number, url = max(new.items())
    print(f'::notice::{name} {version}: {url}', flush=True)
    while True:
        state = run('gh', 'run', 'view', str(number), '-R', repo, '--json', 'status,conclusion', check=False)
        if state.returncode == 0:
            state = json.loads(state.stdout)
            if state['status'] == 'completed':
                break
        time.sleep(30)
    if state['conclusion'] != 'success':
        sys.exit(f"::error::{name} {version}: the release ended with {state['conclusion']} - {url}")


if __name__ == '__main__':
    args = sys.argv[1:]
    if len(args) == 4 and args[0] == 'bump' and args[1] in ('parent', 'product'):
        print('changed' if bump(*args[1:]) else 'unchanged')
    elif len(args) == 3 and args[0] == 'release':
        release(*args[1:])
    else:
        sys.exit(__doc__)
