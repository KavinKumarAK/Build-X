"""Private Python grading. The host runs only the fixed Wasmtime driver."""
import json
import logging
from pathlib import Path
import subprocess
import sys
import tempfile

from .judge import JudgeUnavailable
from .services import _normalize_judge_output

WORKER = Path(__file__).resolve().parents[1] / 'judge_runtime' / 'worker.py'
logger = logging.getLogger(__name__)


def run_case(source, stdin, ms, mb):
    # The parent owns the input so a forced stop can't leave a test file behind.
    with tempfile.TemporaryDirectory(prefix='buildx-') as temp:
        path = Path(temp) / 'in'
        path.write_bytes(stdin.encode('utf-8'))
        payload = json.dumps(dict(source=source, stdin_path=str(path), ms=ms, mb=mb))
        job = subprocess.run([sys.executable, '-E', '-P', '-B', str(WORKER)],
                             input=payload.encode('ascii'), capture_output=True, cwd=temp,
                             timeout=90 + ms / 1000)
    if job.returncode == 124:
        return dict(verdict='TIME_LIMIT_EXCEEDED', ms=ms, kb=None, output='', error='')
    if job.returncode == 125:
        return dict(verdict='RUNTIME_ERROR', ms=None, kb=None, output='', error='Output limit exceeded.')
    if job.returncode:
        logger.warning('Python WASI worker exited with code %s. Run manage.py check_judge.', job.returncode)
        raise JudgeUnavailable('Python worker unavailable')
    return json.loads(job.stdout)


def evaluate(problem, source, cases):
    ms, mb = problem.time_limit_ms, problem.memory_limit_mb
    if not (1 <= ms <= 30000 and 40 <= mb <= 1024):
        raise JudgeUnavailable('Unsupported WASI problem limits')
    results = []
    compiler = ''
    try:
        for case in cases:
            if compiler:
                # A source syntax failure is independent of stdin.
                row = dict(verdict='COMPILATION_ERROR', ms=None, kb=None, output='', error='')
            else:
                row = run_case(source, case['input_data'], ms, mb)
            status = row['verdict']
            if status == 'OK':
                passed = _normalize_judge_output(row['output']) == _normalize_judge_output(case['expected_output'])
                status = 'ACCEPTED' if passed else 'WRONG_ANSWER'
            if status == 'COMPILATION_ERROR' and not compiler:
                compiler = row['error'][:2000] if case['is_public'] else 'Python syntax error.'
            results.append(dict(
                test_case_id=case['id'], verdict=status,
                marks_awarded=case['marks'] if status == 'ACCEPTED' else 0,
                execution_time_ms=row['ms'], memory_used_kb=row['kb'],
                actual_output=row['output'][:4096] if case['is_public'] else '',
                error_output=row['error'][:2048] if case['is_public'] and not compiler else '',
            ))
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        logger.warning('Python WASI failure (%s). Run manage.py check_judge.', type(exc).__name__)
        raise JudgeUnavailable('Local worker failed') from exc
    return results, compiler
