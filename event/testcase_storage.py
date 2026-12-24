"""
Filesystem storage engine for coding problem test cases.

Each Problem gets an isolated directory under settings.PROBLEMS_ROOT containing:
  - Numbered .in and .out files (1.in, 1.out, 2.in, 2.out, ...)
  - init.yml with problem limits, totals, and per-case metadata
"""

import json
import os
import re
import shutil
import tempfile
from pathlib import Path

from django.conf import settings


SAFE_FOLDER_RE = re.compile(r'[^a-zA-Z0-9_-]+')


def get_problems_root():
    """Return resolved Path for PROBLEMS_ROOT directory."""
    return Path(getattr(settings, 'PROBLEMS_ROOT', Path(settings.BASE_DIR) / 'problems')).resolve()


def normalize_io_text(value):
    """Normalize line endings to Unix LF so judge files match cleanly across OSes."""
    if value is None:
        return ''
    return str(value).replace('\r\n', '\n').replace('\r', '\n')


def _safe_folder_segment(raw_name, fallback_id):
    cleaned = SAFE_FOLDER_RE.sub('-', str(raw_name or '')).strip('-')
    return cleaned or f'problem-{fallback_id}'


def get_problem_dir(problem):
    """Return the validated problem storage directory inside PROBLEMS_ROOT."""
    root = get_problems_root()
    segment = _safe_folder_segment(getattr(problem, 'folder_name', None) or problem.slug, problem.pk)
    target = (root / segment).resolve()
    if root not in target.parents:
        raise ValueError("Unsafe problem storage path outside PROBLEMS_ROOT.")
    return target


def _yaml_scalar(value):
    """Format a scalar cleanly as valid YAML without external dependencies."""
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, int):
        return str(value)
    text = '' if value is None else str(value)
    if text == '' or re.search(r'[:#\{\}\[\],&*?|<>=!%@`"\'\n\r]|^\s|\s$', text):
        return json.dumps(text, ensure_ascii=False)
    if text.lower() in ('true', 'false', 'null', 'none', 'yes', 'no', 'on', 'off'):
        return json.dumps(text, ensure_ascii=False)
    return text


def render_init_yml(problem, ordered_cases):
    """Serialize problem configuration and numbered test case metadata to YAML."""
    public_count = sum(1 for tc in ordered_cases if tc.is_public)
    total_count = len(ordered_cases)
    hidden_count = total_count - public_count
    total_marks = sum(int(tc.marks or 0) for tc in ordered_cases)

    lines = [
        f"problem_id: {int(problem.pk)}",
        f"contest_id: {int(problem.contest_id)}",
        f"slug: {_yaml_scalar(problem.slug)}",
        f"title: {_yaml_scalar(problem.title)}",
        f"is_active: {'true' if getattr(problem, 'is_active', True) else 'false'}",
        f"time_limit_ms: {int(problem.time_limit_ms)}",
        f"memory_limit_mb: {int(problem.memory_limit_mb)}",
        f"total_test_cases: {total_count}",
        f"public_test_cases: {public_count}",
        f"hidden_test_cases: {hidden_count}",
        f"total_marks: {total_marks}",
    ]
    if not ordered_cases:
        lines.append("test_cases: []")
    else:
        lines.append("test_cases:")
        for tc in ordered_cases:
            vis = "public" if tc.is_public else "hidden"
            lines.extend([
                f"  - case: {int(tc.order)}",
                f"    in: {int(tc.order)}.in",
                f"    out: {int(tc.order)}.out",
                f"    marks: {int(tc.marks)}",
                f"    visibility: {vis}",
            ])
    return "\n".join(lines) + "\n"


def _unquote_yaml_value(raw_val):
    val = raw_val.strip()
    if val.startswith('"') and val.endswith('"'):
        try:
            return json.loads(val)
        except Exception:
            return val[1:-1]
    if val.startswith("'") and val.endswith("'"):
        return val[1:-1].replace("''", "'")
    if re.fullmatch(r'-?\d+', val):
        return int(val)
    if val == 'true':
        return True
    if val == 'false':
        return False
    return val


def parse_init_yml(yml_path):
    """Parse init.yml into metadata dict using PyYAML when present or deterministic fallback."""
    content = Path(yml_path).read_text(encoding='utf-8')
    try:
        import yaml  # type: ignore
        loaded = yaml.safe_load(content)
        if isinstance(loaded, dict):
            return loaded
    except ImportError:
        pass

    data = {'test_cases': []}
    current_case = None
    in_cases = False
    for raw_line in content.splitlines():
        if not raw_line.strip() or raw_line.lstrip().startswith('#'):
            continue
        if raw_line.strip() == 'test_cases: []':
            data['test_cases'] = []
            in_cases = False
            continue
        if raw_line.strip() == 'test_cases:':
            in_cases = True
            continue
        if in_cases and raw_line.startswith('  - '):
            current_case = {}
            data['test_cases'].append(current_case)
            k, _, v = raw_line[4:].partition(':')
            current_case[k.strip()] = _unquote_yaml_value(v)
        elif in_cases and raw_line.startswith('    ') and current_case is not None:
            k, _, v = raw_line.strip().partition(':')
            current_case[k.strip()] = _unquote_yaml_value(v)
        elif ':' in raw_line and not raw_line.startswith(' '):
            in_cases = False
            k, _, v = raw_line.partition(':')
            data[k.strip()] = _unquote_yaml_value(v)
    return data


def _atomic_write_text(file_path, text_content):
    """Write UTF-8 text with LF endings safely via temp file + atomic replace."""
    file_path = Path(file_path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(file_path.parent), prefix=f".{file_path.name}.")
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as handle:
            handle.write(normalize_io_text(text_content))
        os.replace(tmp_name, file_path)
    except Exception:
        if os.path.exists(tmp_name):
            os.remove(tmp_name)
        raise


def write_single_test_case_files(problem, test_case):
    """
    Create or update only <order>.in, <order>.out, and init.yml for one test case
    without modifying any sibling test case files when the directory is already initialized.
    """
    problem_dir = get_problem_dir(problem)
    init_path = problem_dir / 'init.yml'
    if not problem_dir.exists() or not init_path.exists():
        return rebuild_problem_directory_staged(problem)

    ordered_cases = list(problem.test_cases.order_by('order', 'id'))
    _atomic_write_text(problem_dir / f"{test_case.order}.in", test_case.input_data)
    _atomic_write_text(problem_dir / f"{test_case.order}.out", test_case.expected_output)
    _atomic_write_text(init_path, render_init_yml(problem, ordered_cases))
    return problem_dir


def rebuild_problem_directory_staged(problem, old_folder_name=None):
    """
    Write all test case .in/.out files and init.yml into a temporary staging directory first,
    then swap into place so renumbering (e.g. deleting case 3 of 10) never overwrites files mid-step.
    """
    root = get_problems_root()
    root.mkdir(parents=True, exist_ok=True)
    target_dir = get_problem_dir(problem)
    ordered_cases = list(problem.test_cases.order_by('order', 'id'))

    staging_dir = Path(tempfile.mkdtemp(dir=str(root), prefix=f".staging_p{problem.pk}_"))
    backup_dir = None
    try:
        for tc in ordered_cases:
            (staging_dir / f"{tc.order}.in").write_text(normalize_io_text(tc.input_data), encoding='utf-8')
            (staging_dir / f"{tc.order}.out").write_text(normalize_io_text(tc.expected_output), encoding='utf-8')
        (staging_dir / 'init.yml').write_text(render_init_yml(problem, ordered_cases), encoding='utf-8')

        if target_dir.exists():
            backup_dir = Path(tempfile.mkdtemp(dir=str(root), prefix=f".backup_p{problem.pk}_"))
            shutil.rmtree(backup_dir)
            shutil.move(str(target_dir), str(backup_dir))

        shutil.move(str(staging_dir), str(target_dir))

        if backup_dir and backup_dir.exists():
            shutil.rmtree(backup_dir, ignore_errors=True)
    except Exception:
        if not target_dir.exists() and backup_dir and backup_dir.exists():
            shutil.move(str(backup_dir), str(target_dir))
        if staging_dir.exists():
            shutil.rmtree(staging_dir, ignore_errors=True)
        raise

    if old_folder_name:
        old_segment = _safe_folder_segment(old_folder_name, problem.pk)
        old_dir = (root / old_segment).resolve()
        if root in old_dir.parents and old_dir != target_dir and old_dir.exists():
            shutil.rmtree(old_dir, ignore_errors=True)

    return target_dir


def remove_problem_directory(problem):
    """Remove a problem's disk folder cleanly when the problem is deleted."""
    if not problem or not problem.pk:
        return
    try:
        problem_dir = get_problem_dir(problem)
    except ValueError:
        return
    if problem_dir.exists():
        shutil.rmtree(problem_dir, ignore_errors=True)


def sync_problem_directory_if_needed(problem):
    """Ensure disk folder matches DB when a legacy problem lacks init.yml or case files."""
    if not problem or not problem.pk:
        return None
    problem_dir = get_problem_dir(problem)
    init_path = problem_dir / 'init.yml'
    if not init_path.exists():
        return rebuild_problem_directory_staged(problem)
    return problem_dir


def read_disk_test_cases(problem):
    """
    Load ordered test cases directly from init.yml and .in/.out files on disk.
    Falls back to syncing disk from DB if a legacy problem directory has not been materialized yet.
    """
    if not problem or not problem.pk:
        return []
    problem_dir = sync_problem_directory_if_needed(problem)
    init_path = problem_dir / 'init.yml'
    meta = parse_init_yml(init_path)
    explanations = {tc.order: tc.explanation for tc in problem.test_cases.all()}
    db_ids = {tc.order: tc.pk for tc in problem.test_cases.all()}

    loaded_cases = []
    for entry in meta.get('test_cases', []):
        case_num = int(entry['case'])
        in_name = entry.get('in') or f"{case_num}.in"
        out_name = entry.get('out') or f"{case_num}.out"
        in_path = (problem_dir / in_name).resolve()
        out_path = (problem_dir / out_name).resolve()
        if problem_dir not in in_path.parents or problem_dir not in out_path.parents:
            continue
        if not in_path.exists() or not out_path.exists():
            # Self-heal directory if any file was deleted externally
            rebuild_problem_directory_staged(problem)
        input_text = in_path.read_text(encoding='utf-8') if in_path.exists() else ''
        output_text = out_path.read_text(encoding='utf-8') if out_path.exists() else ''
        is_public = str(entry.get('visibility', 'hidden')).strip().lower() == 'public'
        marks = int(entry.get('marks', 0) or 0)
        loaded_cases.append({
            'id': db_ids.get(case_num),
            'case': case_num,
            'in_file': in_name,
            'out_file': out_name,
            'input_data': input_text,
            'expected_output': output_text,
            'marks': marks,
            'is_public': is_public,
            'visibility': 'Public' if is_public else 'Hidden',
            'explanation': explanations.get(case_num, ''),
        })
    return loaded_cases


def get_public_sample_cases(problem):
    """
    Generate Sample Input / Sample Output entries directly from Public disk .in/.out files.
    Hidden test cases are strictly excluded.
    """
    return [case for case in read_disk_test_cases(problem) if case['is_public']]
