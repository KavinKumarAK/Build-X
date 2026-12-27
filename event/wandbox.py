"""Public samples and explicitly opted-in local demo submissions only."""
import logging
import os
import time

import requests

from django.conf import settings

from .services import _normalize_judge_output

logger = logging.getLogger(__name__)
URL = 'https://wandbox.org/api/compile.json'
COMPILERS = {'c': 'gcc-13.2.0-c', 'cpp': 'gcc-13.2.0', 'java': 'openjdk-jdk-21+35',
             'python': 'cpython-3.12.16'}


class SampleError(Exception):
    pass


def enabled():
    return os.getenv('BUILD_X_SAMPLE_ENGINE', '').strip().lower() == 'wandbox'


def _compiler(language):
    return os.getenv('WANDBOX_' + language.upper(), COMPILERS[language])


def demo_enabled(problem):
    return bool(problem and settings.DEBUG and enabled() and
                os.getenv('BUILD_X_WANDBOX_DEMO_PROBLEM', '').strip() == str(problem.pk))


def evaluate(language, source, cases):
    if not cases or any(c.get('is_public') is not True for c in cases):
        raise SampleError('Only public samples can be sent to Wandbox.')
    if language not in COMPILERS:
        raise SampleError('Unsupported Wandbox language.')
    def result(case, verdict, output='', error=''):
        return dict(test_case_id=case['id'], verdict=verdict,
                    marks_awarded=case['marks'] if verdict == 'ACCEPTED' else 0,
                    actual_output=output[:4096] if case['is_public'] else '',
                    error_output=error[:2048] if case['is_public'] else '',
                    execution_time_ms=None, memory_used_kb=None)

    results = []
    deadline = time.monotonic() + 50
    with requests.Session() as session:
        for case in cases:
            remaining = deadline - time.monotonic()
            if remaining < 1:
                raise SampleError('Sample request timed out. Try again later.')
            try:
                response = session.post(URL, json={
                    'compiler': _compiler(language), 'code': source,
                    'stdin': case['input_data'], 'save': False,
                }, allow_redirects=False, timeout=(5, min(20, remaining)))
                if response.status_code != 200:
                    raise SampleError(f'Wandbox returned HTTP {response.status_code}. Check service and compiler availability.')
                row = response.json()
                if (not isinstance(row, dict) or 'program_output' not in row
                        or not (str(row.get('status')).isdigit() or row.get('signal'))):
                    raise SampleError('Unexpected Wandbox response.')
                out = row.get('program_output', '')
                err = row.get('program_error', '') or row.get('signal', '')
                compiler = row.get('compiler_error', '')
                if not all(isinstance(x, str) for x in (out, err, compiler)):
                    raise SampleError('Invalid Wandbox output.')
            except (requests.RequestException, ValueError) as exc:
                logger.warning('Wandbox request failed (%s)', type(exc).__name__)
                raise SampleError('Wandbox connection or response failed. Try again later.') from exc
            status = 'WRONG_ANSWER'
            if row.get('signal') or str(row.get('status')) != '0':
                if compiler and not err and not out:
                    return [result(c, 'COMPILATION_ERROR') for c in cases], (
                        compiler[:4096] if case['is_public'] else 'Compilation failed.')
                status = 'RUNTIME_ERROR'
            elif _normalize_judge_output(out) == _normalize_judge_output(case['expected_output']):
                status = 'ACCEPTED'
            results.append(result(case, status, out, err))
    return results, ''
