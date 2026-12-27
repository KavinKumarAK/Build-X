"""Judge0 batch adapter. Only the isolated judge executes participant programs."""
import logging
import os
import re
import time
import requests
from django.conf import settings
from .services import _normalize_judge_output


class JudgeUnavailable(Exception):
    pass


RAPID_HOST = "judge0-ce.p.rapidapi.com"
logger = logging.getLogger(__name__)


def _headers(base):
    if base == "https://" + RAPID_HOST:
        key = os.getenv("RAPIDAPI_KEY", "").strip()
        if not key:
            raise JudgeUnavailable("Missing RAPIDAPI_KEY in .env")
        return {"X-RapidAPI-Key": key, "X-RapidAPI-Host": RAPID_HOST}
    if os.getenv("RAPIDAPI_KEY", "").strip():
        raise JudgeUnavailable("Check JUDGE_URL or remove RAPIDAPI_KEY for direct Judge0.")
    return {"X-Auth-Token": settings.JUDGE_TOKEN} if settings.JUDGE_TOKEN else {}


def _check(response):
    if response.is_redirect is True:
        raise JudgeUnavailable("Unexpected redirect. Check JUDGE_URL.")
    try:
        response.raise_for_status()
    except requests.HTTPError as exc:
        status = response.status_code
        hint = {401: "check API key", 403: "check subscription and API access",
                429: "check quota or rate limit", 422: "check language IDs and limits",
                502: "upstream gateway failure"}.get(status, "check judge availability")
        raise JudgeUnavailable(f"HTTP {status} - {hint}") from exc


def batch(problem, language, source, cases):
    url = settings.JUDGE_URL.rstrip('/') + '/submissions/batch'
    if not settings.JUDGE_URL:
        raise JudgeUnavailable
    payload = [{
        'language_id': settings.JUDGE_LANGUAGES[language],
        'source_code': source, 'stdin': case['input_data'],
        'cpu_time_limit': problem.time_limit_ms / 1000,
        'memory_limit': problem.memory_limit_mb * 1024,
        'enable_network': False,
    } for case in cases]
    with requests.Session() as session:
        session.headers.update(_headers(settings.JUDGE_URL.rstrip('/')))
        response = session.post(url, json={'submissions': payload}, timeout=(5, 20), allow_redirects=False)
        _check(response)
        tokens = [item['token'] for item in response.json()]
        if len(tokens) != len(cases) or len(set(tokens)) != len(cases):
            raise JudgeUnavailable
        # Retrying retrieval is safe. Reposting a batch could duplicate executions.
        budget = min(120, max(45, 20 + len(cases) * (problem.time_limit_ms / 1000 + 2)))
        deadline = time.monotonic() + budget
        params = {
            'tokens': ','.join(tokens),
            'fields': 'token,status,stdout,stderr,compile_output,message,time,memory,exit_code,exit_signal',
        }
        while (remaining := deadline - time.monotonic()) > 0:
            try:
                response = session.get(url, params=params, timeout=(min(5, remaining),
                                       min(12, remaining)), allow_redirects=False)
            except requests.Timeout:
                time.sleep(.5)
                continue
            _check(response)
            indexed = {r['token']: r for r in response.json()['submissions']}
            rows = [indexed[token] for token in tokens]
            if all(row['status']['id'] not in (1, 2) for row in rows):
                return rows
            time.sleep(.5)
    raise JudgeUnavailable('Result polling deadline exceeded')


def verdict(row, case, limit_kb, language=None):
    code = row['status']['id']
    if code in (13, 14):
        raise JudgeUnavailable
    if code == 6:
        return 'COMPILATION_ERROR'
    if code == 5:
        return 'TIME_LIMIT_EXCEEDED'
    evidence = ' '.join(str(s or '') for s in (
        row['status'].get('description'), row.get('message'))).lower()
    # Only judge metadata is authoritative. A program can write anything to stderr.
    memory = float(row.get('memory') or 0)
    if any(marker in evidence for marker in ('memory limit exceeded', 'out of memory', 'oom-kill')) or memory > limit_kb:
        return 'MEMORY_LIMIT_EXCEEDED'
    if code in range(7, 13):
        # The shell can report 137 when its child is killed. A kill alone
        # does not establish OOM. Require corroborating peak memory usage.
        killed = row.get('exit_signal') == 9 or row.get('exit_code') == 137
        if killed and limit_kb > 0 and memory >= 0.98 * limit_kb:
            return 'MEMORY_LIMIT_EXCEEDED'
        # Judge0 runs Python as a script. Only match the initial parser
        # diagnostic, not a runtime traceback from eval/exec or an import.
        stderr = (row.get('stderr') or '').strip()
        if (language == 'python' and not row.get('stdout')
                and re.match(r'File "([^"]*/)?script[.]py", line [0-9]+', stderr)
                and re.match(r'(SyntaxError|TabError|IndentationError):', stderr.splitlines()[-1])):
            return 'COMPILATION_ERROR'
        return 'RUNTIME_ERROR'
    if code not in (3, 4):
        raise JudgeUnavailable
    correct = _normalize_judge_output(row.get('stdout') or '') == _normalize_judge_output(case['expected_output'])
    return 'ACCEPTED' if code == 3 and correct else 'WRONG_ANSWER'


def evaluate(problem, language, source, cases):
    try:
        rows = batch(problem, language, source, cases)
        results = []
        for case, row in zip(cases, rows, strict=True):
            status = verdict(row, case, problem.memory_limit_mb * 1024, language)
            if status == 'RUNTIME_ERROR' and (row.get('exit_code') == 137 or
                    row.get('exit_signal') == 9 or 'Killed' in (row.get('stderr') or '')):
                logger.warning('Unconfirmed kill: status=%s exit=%s signal=%s memory_kb=%s limit_kb=%s',
                               row['status']['id'], row.get('exit_code'), row.get('exit_signal'),
                               row.get('memory'), problem.memory_limit_mb * 1024)
            results.append(dict(
                test_case_id=case['id'], verdict=status,
                marks_awarded=case['marks'] if status == 'ACCEPTED' else 0,
                execution_time_ms=round(float(row.get('time') or 0) * 1000),
                memory_used_kb=int(float(row.get('memory') or 0)),
                actual_output=(row.get('stdout') or '')[:4096] if case['is_public'] else '',
                error_output=(row.get('stderr') or '')[:2048] if case['is_public'] and status != 'COMPILATION_ERROR' else '',
            ))
        compiler = next((r.get('compile_output') or r.get('stderr') or ''
                         for r, c, result in zip(rows, cases, results)
                         if c['is_public'] and result['verdict'] == 'COMPILATION_ERROR'), '')
        return results, (compiler or '')[:4096]
    except JudgeUnavailable as exc:
        logger.warning("Judge0: %s", str(exc) or "Check configuration, worker status and timing")
        raise
    except (requests.RequestException, ValueError, TypeError, KeyError, AttributeError, OverflowError) as exc:
        logger.warning("Judge0 request or response failure: %s", type(exc).__name__)
        raise JudgeUnavailable from exc
