"""Run from the Build-X project root with the existing project Python."""
import os
from pathlib import Path
import re
import subprocess
import sys


def main():
    if not Path('manage.py').is_file():
        sys.exit('Open PowerShell in Build-X, where manage.py is located.')
    if sys.argv[1:] not in (['check'], ['start'], ['verify']):
        sys.exit('Use check, verify or start.')
    url = 'http://127.0.0.1:2358'
    token = subprocess.check_output([
        'ssh', '-o', 'StrictHostKeyChecking=yes', '-p', '2222', 'buildx@127.0.0.1',
        "sed -n 's/^AUTHN_TOKEN=//p' ~/judge-kit/judge0.conf"
    ], text=True).strip()
    if not re.fullmatch('[0-9a-f]{64}', token):
        sys.exit('Missing judge token. Check VM setup.')
    env = dict(os.environ, JUDGE_URL=url, JUDGE_TOKEN=token,
               BUILD_X_TRUST_JUDGE='1', BUILD_X_SAMPLE_ENGINE='',
               BUILD_X_PYTHON_ENGINE='judge0', RAPIDAPI_KEY='',
               BUILD_X_WANDBOX_DEMO_PROBLEM='', NO_PROXY='127.0.0.1,localhost',
               no_proxy='127.0.0.1,localhost')
    if sys.argv[1] == 'verify':
        # Django tests use an isolated SQLite database with synthetic registrations.
        env.update(BUILD_X_VERIFY_VM='1', DATABASE_URL='', ALLOWED_HOSTS='testserver,127.0.0.1,localhost')
        args = ['test', 'event.test_contest_flow', '--verbosity=2', '--noinput']
    elif sys.argv[1] == 'check':
        args = ['check_languages']
    else:
        args = ['runserver', '127.0.0.1:8000', '--noreload']
    sys.exit(subprocess.call([sys.executable, 'manage.py', *args], env=env))


if __name__ == '__main__':
    main()
