"""Private local code execution across Python (WASI) and installed host compilers."""
import json
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

from .judge import JudgeUnavailable
from .services import _normalize_judge_output

WORKER = Path(__file__).resolve().parents[1] / 'judge_runtime' / 'worker.py'
logger = logging.getLogger(__name__)
OUTPUT_LIMIT_BYTES = 128 * 1024
COMPILE_TIMEOUT_SECONDS = 20

_CREATE_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)

_BINARY_FALLBACKS = {
    'gcc': (r'D:\msys64\ucrt64\bin\gcc.exe', r'C:\msys64\ucrt64\bin\gcc.exe', r'C:\msys64\mingw64\bin\gcc.exe'),
    'g++': (r'D:\msys64\ucrt64\bin\g++.exe', r'C:\msys64\ucrt64\bin\g++.exe', r'C:\msys64\mingw64\bin\g++.exe'),
    'javac': (),
    'java': (),
    'node': (),
}


def _find_binary(name):
    """Resolve an installed compiler/runtime executable path on PATH or common Windows toolchains."""
    found = shutil.which(name)
    if found:
        return found
    for candidate in _BINARY_FALLBACKS.get(name, ()):
        if os.path.exists(candidate):
            return candidate
    return None


def _detect_java_main_class(source):
    """Choose the Java source filename and entry class from public or main-containing class definitions."""
    pub = re.search(r'\bpublic\s+class\s+([A-Za-z_][A-Za-z0-9_]*)', source)
    if pub:
        cls_name = pub.group(1)
        return f'{cls_name}.java', cls_name

    # Match class holding `static void main`, fallback to `Main` or first declared class
    classes = list(re.finditer(r'\bclass\s+([A-Za-z_][A-Za-z0-9_]*)', source))
    if classes:
        main_pos = re.search(r'\bpublic\s+static\s+void\s+main\b|\bstatic\s+public\s+void\s+main\b', source)
        if main_pos:
            before = [m.group(1) for m in classes if m.start() < main_pos.start()]
            if before:
                return 'Main.java', before[-1]
        for m in classes:
            if m.group(1) == 'Main':
                return 'Main.java', 'Main'
        return 'Main.java', classes[0].group(1)
    return 'Main.java', 'Main'


LOCAL_COMPILER_LANGS = ('c', 'cpp', 'java', 'javascript')

_REQUIRED_TOOLS = {
    'c': ('gcc',),
    'cpp': ('g++',),
    'java': ('javac', 'java'),
    'javascript': ('node',),
}


def has_compiler(language):
    """Return True if all required local tools exist for the given language."""
    tools = _REQUIRED_TOOLS.get(language)
    if not tools:
        return False
    return all(_find_binary(tool) for tool in tools)


def _prepare_and_compile(language, source, workdir):
    """
    Write source files and compile/syntax-check once per submission.
    Returns (run_command_list, extra_env, compiler_error_text).
    """
    wpath = Path(workdir)
    env = os.environ.copy()
    path_dirs = []

    if language in ('c', 'cpp'):
        tool_name = 'gcc' if language == 'c' else 'g++'
        compiler = _find_binary(tool_name)
        if not compiler:
            raise JudgeUnavailable(f'{language.upper()} compiler unavailable')
        path_dirs.append(str(Path(compiler).parent))
        src_name = 'main.c' if language == 'c' else 'main.cpp'
        exe_name = 'solution.exe' if os.name == 'nt' else 'solution'
        std_flag = '-std=c11' if language == 'c' else '-std=c++17'
        (wpath / src_name).write_text(source, encoding='utf-8')
        compile_cmd = [compiler, std_flag, '-O2', src_name, '-o', exe_name]
        run_cmd = [str(wpath / exe_name)]
    elif language == 'java':
        javac = _find_binary('javac')
        java = _find_binary('java')
        if not javac or not java:
            raise JudgeUnavailable('Java compiler unavailable')
        path_dirs.extend([str(Path(javac).parent), str(Path(java).parent)])
        src_name, cls_name = _detect_java_main_class(source)
        (wpath / src_name).write_text(source, encoding='utf-8')
        compile_cmd = [javac, '-encoding', 'UTF-8', src_name]
        run_cmd = [java, '-cp', str(wpath), cls_name]
    elif language == 'javascript':
        node = _find_binary('node')
        if not node:
            raise JudgeUnavailable('Node.js runtime unavailable')
        path_dirs.append(str(Path(node).parent))
        (wpath / 'main.js').write_text(source, encoding='utf-8')
        compile_cmd = [node, '--check', 'main.js']
        run_cmd = [node, str(wpath / 'main.js')]
    else:
        raise JudgeUnavailable(f'Unsupported local language: {language}')

    if path_dirs:
        env['PATH'] = os.pathsep.join(dict.fromkeys(path_dirs)) + os.pathsep + env.get('PATH', '')

    comp = subprocess.run(
        compile_cmd,
        cwd=workdir,
        env=env,
        capture_output=True,
        timeout=COMPILE_TIMEOUT_SECONDS,
        creationflags=_CREATE_NO_WINDOW,
    )
    if comp.returncode != 0:
        err_msg = (comp.stderr or comp.stdout or b'Compilation failed.').decode('utf-8', 'replace').strip()
        return None, env, err_msg[:2000] or 'Compilation failed.'
    return run_cmd, env, ''


def _run_compiled_case(run_cmd, env, workdir, stdin_path, ms):
    """Execute one compiled/checked local test case against stdin_path within time limit."""
    timeout_s = max(0.2, ms / 1000.0 + 0.1)
    start = time.monotonic()
    try:
        with open(stdin_path, 'rb') as sin:
            res = subprocess.run(
                run_cmd,
                cwd=workdir,
                env=env,
                stdin=sin,
                capture_output=True,
                timeout=timeout_s,
                creationflags=_CREATE_NO_WINDOW,
            )
    except subprocess.TimeoutExpired:
        return dict(verdict='TIME_LIMIT_EXCEEDED', ms=ms, kb=None, output='', error='')

    elapsed_ms = round((time.monotonic() - start) * 1000)
    if elapsed_ms > ms:
        return dict(verdict='TIME_LIMIT_EXCEEDED', ms=ms, kb=None, output='', error='')
    if len(res.stdout) > OUTPUT_LIMIT_BYTES:
        return dict(verdict='RUNTIME_ERROR', ms=elapsed_ms, kb=None, output='', error='Output limit exceeded.')

    out = res.stdout.decode('utf-8', 'replace')
    err = res.stderr.decode('utf-8', 'replace')
    verdict = 'OK' if res.returncode == 0 else 'RUNTIME_ERROR'
    return dict(verdict=verdict, ms=elapsed_ms, kb=None, output=out, error=err)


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


def evaluate_language(problem, language, source, cases):
    """Compile and evaluate a non-Python submission using installed local toolchain."""
    ms, mb = problem.time_limit_ms, problem.memory_limit_mb
    if not (1 <= ms <= 30000 and 40 <= mb <= 1024):
        raise JudgeUnavailable('Unsupported local problem limits')

    results = []
    compiler = ''
    try:
        with tempfile.TemporaryDirectory(prefix='buildx-lang-', ignore_cleanup_errors=True) as workdir:
            run_cmd, env, compile_err = _prepare_and_compile(language, source, workdir)
            if language == 'java' and run_cmd is not None:
                # Apply heap limit matching problem memory_limit_mb after -cp args
                run_cmd = [run_cmd[0], f'-Xmx{mb}m', *run_cmd[1:]]

            if compile_err:
                has_public = any(c['is_public'] for c in cases)
                compiler = compile_err if has_public else 'Compilation failed.'
                for case in cases:
                    results.append(dict(
                        test_case_id=case['id'],
                        verdict='COMPILATION_ERROR',
                        marks_awarded=0,
                        execution_time_ms=None,
                        memory_used_kb=None,
                        actual_output='',
                        error_output='',
                    ))
                return results, compiler

            stdin_path = Path(workdir) / '_stdin.txt'
            for case in cases:
                stdin_path.write_bytes(case['input_data'].encode('utf-8'))
                row = _run_compiled_case(run_cmd, env, workdir, stdin_path, ms)
                status = row['verdict']
                if status == 'OK':
                    passed = _normalize_judge_output(row['output']) == _normalize_judge_output(case['expected_output'])
                    status = 'ACCEPTED' if passed else 'WRONG_ANSWER'
                results.append(dict(
                    test_case_id=case['id'],
                    verdict=status,
                    marks_awarded=case['marks'] if status == 'ACCEPTED' else 0,
                    execution_time_ms=row['ms'],
                    memory_used_kb=row['kb'],
                    actual_output=row['output'][:4096] if case['is_public'] else '',
                    error_output=row['error'][:2048] if case['is_public'] else '',
                ))
    except JudgeUnavailable:
        raise
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        logger.warning('Local %s compiler failure (%s)', language, type(exc).__name__)
        raise JudgeUnavailable(f'Local {language} compiler unavailable') from exc
    return results, compiler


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
