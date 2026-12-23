import csv
import io

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Max, Q, Sum
from django.db.models.functions import Coalesce

from registration.models import Registration
from registration.views import extract_reg_no, generate_unique_cert_no

from .models import Contest, LeaderboardEntry, Problem, Submission, TestCase, get_test_case_limits
from .testcase_storage import (
    get_public_sample_cases,
    normalize_io_text,
    read_disk_test_cases,
    rebuild_problem_directory_staged,
    write_single_test_case_files,
)


EVALUATED_EXCLUDE_STATUSES = ('PENDING', 'RUNNING', 'DISQUALIFIED')
VALID_DIFFICULTIES = {code for code, _ in Problem.DIFFICULTY_CHOICES}


def annotate_contest_metrics(queryset):
    """Annotate contest querysets with participant, attendance, and problem counts."""
    return queryset.annotate(
        participant_count=Count('registrations', distinct=True),
        attended_count=Count(
            'registrations',
            filter=Q(registrations__Attendance=True),
            distinct=True,
        ),
        problems_total=Count('problems', distinct=True),
    )


def annotate_problem_metrics(queryset):
    """Annotate problem querysets with public/hidden test-case counts and total marks."""
    return queryset.annotate(
        pub_cases=Count('test_cases', filter=Q(test_cases__is_public=True), distinct=True),
        hid_cases=Count('test_cases', filter=Q(test_cases__is_public=False), distinct=True),
        sum_marks=Coalesce(Sum('test_cases__marks'), 0),
    )


def get_contest_problems(contest, difficulty='all', search_query=''):
    """Return ordered, annotated problems for a contest with optional difficulty/search filters."""
    qs = annotate_problem_metrics(contest.problems.all()).order_by('order', 'id')
    if difficulty in VALID_DIFFICULTIES:
        qs = qs.filter(difficulty=difficulty)
    if search_query:
        qs = qs.filter(
            Q(title__icontains=search_query)
            | Q(slug__icontains=search_query)
            | Q(description__icontains=search_query)
        )
    return qs


def get_next_problem_order(contest):
    """Return the next sequential order number for a new problem inside contest."""
    max_order = contest.problems.aggregate(max_order=Max('order'))['max_order']
    return (max_order or 0) + 1


def get_problem_deletion_impact(problem):
    """Summarize dependent records affected before deleting a problem."""
    return {
        'test_case_count': problem.test_cases.count(),
        'submission_count': problem.submissions.count(),
    }


def sync_contest_registrations(contest):
    """Keep linked Registration contest name and link synchronized after contest edits."""
    return Registration.objects.filter(contest=contest).update(
        Event_Name=contest.Contest_Name,
        contest_link=contest.Contest_Link or '',
    )


def _find_matching_registration(contest, user):
    """Find a Registration record for user in contest by FK or legacy Event_Name."""
    reg_no = extract_reg_no(user.username)
    contest_q = Q(contest=contest) | Q(contest__isnull=True, Event_Name__iexact=contest.Contest_Name)
    user_q = Q(Reg_No__iexact=reg_no)
    if user.email:
        user_q |= Q(Email_id__iexact=user.email)
    return Registration.objects.filter(contest_q).filter(user_q).first()


@transaction.atomic
def recalculate_contest_leaderboard(contest, respect_freeze=False):
    """
    Recompute rank, total_score, problems_solved, and penalty seconds for a contest.
    Designed for both Django Admin actions and teammate judge/leaderboard integration.
    """
    submissions = Submission.objects.filter(contest=contest).exclude(
        status='DISQUALIFIED'
    ).select_related('user', 'problem').order_by('submitted_at', 'id')

    if respect_freeze and contest.freeze_leaderboard_at:
        submissions = submissions.filter(submitted_at__lte=contest.freeze_leaderboard_at)

    per_user = {}
    start_ref = contest.effective_start

    for sub in submissions:
        uid = sub.user_id
        bucket = per_user.setdefault(uid, {
            'user': sub.user,
            'problems': {},
            'submissions_count': 0,
            'last_submission_at': None,
        })
        bucket['submissions_count'] += 1
        bucket['last_submission_at'] = sub.submitted_at

        if sub.status in EVALUATED_EXCLUDE_STATUSES:
            continue

        prob_state = bucket['problems'].setdefault(sub.problem_id, {
            'best_score': 0,
            'solved': False,
            'first_ac_at': None,
        })
        if sub.score > prob_state['best_score']:
            prob_state['best_score'] = sub.score
        if sub.status == 'ACCEPTED':
            prob_state['solved'] = True
            if prob_state['first_ac_at'] is None:
                prob_state['first_ac_at'] = sub.submitted_at

    # Remove stale entries for users with zero remaining non-disqualified submissions
    LeaderboardEntry.objects.filter(contest=contest).exclude(user_id__in=per_user.keys()).delete()

    entries = []
    for uid, data in per_user.items():
        total_score = sum(p['best_score'] for p in data['problems'].values())
        problems_solved = sum(1 for p in data['problems'].values() if p['solved'])
        total_penalty_seconds = 0
        for p in data['problems'].values():
            if p['solved'] and p['first_ac_at'] and start_ref:
                total_penalty_seconds += max(0, int((p['first_ac_at'] - start_ref).total_seconds()))

        reg = _find_matching_registration(contest, data['user'])
        reg_no = (reg.Reg_No if reg and reg.Reg_No else extract_reg_no(data['user'].username))[:20]

        entry, _ = LeaderboardEntry.objects.update_or_create(
            contest=contest,
            user=data['user'],
            defaults={
                'reg_no': reg_no,
                'total_score': total_score,
                'problems_solved': problems_solved,
                'total_penalty_seconds': total_penalty_seconds,
                'submissions_count': data['submissions_count'],
                'last_submission_at': data['last_submission_at'],
            },
        )
        entries.append(entry)

    entries.sort(
        key=lambda e: (
            -e.total_score,
            -e.problems_solved,
            e.total_penalty_seconds,
            e.last_submission_at.timestamp() if e.last_submission_at else float('inf'),
            e.user_id,
        )
    )

    for idx, entry in enumerate(entries, start=1):
        if entry.rank != idx:
            entry.rank = idx
            entry.save(update_fields=['rank'])

    return len(entries)


@transaction.atomic
def sync_leaderboard_to_registrations(contest):
    """
    Propagate solved problem counts, attendance, and certificate IDs to Registration records.
    """
    updated = 0
    entries = LeaderboardEntry.objects.filter(contest=contest).select_related('user')
    for entry in entries:
        reg = _find_matching_registration(contest, entry.user)
        if not reg:
            continue
        changed_fields = []
        if reg.contest_id is None:
            reg.contest = contest
            changed_fields.append('contest')
        if reg.problem_solved != entry.problems_solved:
            reg.problem_solved = entry.problems_solved
            changed_fields.append('problem_solved')
        if entry.submissions_count > 0 and not reg.Attendance:
            reg.Attendance = True
            changed_fields.append('Attendance')
        if reg.Attendance and not reg.Certificate_No:
            reg.Certificate_No = generate_unique_cert_no(reg.Reg_No, reg.Event_Name)
            changed_fields.append('Certificate_No')
        if changed_fields:
            reg.save(update_fields=changed_fields)
            updated += 1
    return updated


def get_next_test_case_order(problem):
    """Return auto-generated next sequential Test Case number for problem."""
    return problem.test_cases.count() + 1


def renumber_problem_test_cases(problem):
    """Ensure DB test case order values are contiguous 1..N without changing case priority."""
    cases = list(problem.test_cases.order_by('order', 'id'))
    changed = []
    for idx, tc in enumerate(cases, start=1):
        if tc.order != idx:
            tc.order = idx
            changed.append(tc)
    if changed:
        TestCase.objects.bulk_update(changed, ['order'])
    return len(cases)


@transaction.atomic
def create_problem_test_case(problem, input_data, expected_output, marks, is_public):
    """Create a validated TestCase row, write <N>.in/.out, and update init.yml."""
    next_order = get_next_test_case_order(problem)
    tc = TestCase(
        problem=problem,
        order=next_order,
        input_data=normalize_io_text(input_data),
        expected_output=normalize_io_text(expected_output),
        marks=int(marks),
        is_public=bool(is_public),
    )
    tc.full_clean()
    tc.save()
    write_single_test_case_files(problem, tc)
    return tc


@transaction.atomic
def update_problem_test_case(problem, test_case, input_data, expected_output, marks, is_public):
    """Update a single TestCase row plus ONLY its <order>.in, <order>.out, and init.yml."""
    test_case.input_data = normalize_io_text(input_data)
    test_case.expected_output = normalize_io_text(expected_output)
    test_case.marks = int(marks)
    test_case.is_public = bool(is_public)
    test_case.full_clean()
    test_case.save()
    write_single_test_case_files(problem, test_case)
    return test_case


@transaction.atomic
def delete_problem_test_case(problem, test_case):
    """
    Delete test_case, renumber remaining cases 1..N-1 cleanly in DB, and rebuild
    <problem_dir> via temporary staging directory to prevent overwriting sibling files.
    """
    deleted_order = test_case.order
    test_case.delete()
    remaining_count = renumber_problem_test_cases(problem)
    rebuild_problem_directory_staged(problem)
    return deleted_order, remaining_count


def parse_test_case_csv(file_obj):
    """
    Parse uploaded CSV into validated test case dicts.
    Expected columns (case-insensitive aliases supported): input, expected_output, marks, visibility.
    """
    raw_bytes = file_obj.read()
    try:
        decoded = raw_bytes.decode('utf-8-sig')
    except UnicodeDecodeError as exc:
        raise ValidationError("CSV file must be UTF-8 encoded.") from exc

    reader = csv.DictReader(io.StringIO(decoded))
    if not reader.fieldnames:
        raise ValidationError("CSV file is empty or missing a header row.")

    col_map = {h.strip().lower().replace(' ', '_'): h for h in reader.fieldnames if h and h.strip()}
    input_key = next((col_map[k] for k in ('input', 'input_data', 'stdin') if k in col_map), None)
    output_key = next(
        (col_map[k] for k in ('expected_output', 'output', 'expected', 'stdout') if k in col_map),
        None,
    )
    marks_key = next((col_map[k] for k in ('marks', 'points', 'score') if k in col_map), None)
    vis_key = next((col_map[k] for k in ('visibility', 'is_public', 'public') if k in col_map), None)

    if output_key is None or marks_key is None:
        raise ValidationError("CSV header must include 'input', 'expected_output', 'marks', and 'visibility' columns.")

    parsed_rows = []
    for row_num, row in enumerate(reader, start=2):
        # Skip completely blank lines
        if not any((v or '').strip() for v in row.values()):
            continue
        raw_input = row.get(input_key, '') if input_key else ''
        raw_output = row.get(output_key, '')
        if not str(raw_output).strip():
            raise ValidationError(f"Row {row_num}: Expected Output cannot be empty.")

        raw_marks = str(row.get(marks_key, '')).strip()
        try:
            marks_val = int(raw_marks)
        except ValueError as exc:
            raise ValidationError(f"Row {row_num}: Marks '{raw_marks}' must be a non-negative integer.") from exc
        if marks_val < 0:
            raise ValidationError(f"Row {row_num}: Marks cannot be negative.")

        vis_raw = str(row.get(vis_key, 'hidden')).strip().lower() if vis_key else 'hidden'
        if vis_raw in ('public', 'sample', 'true', '1', 'yes'):
            is_public = True
        elif vis_raw in ('hidden', 'private', 'false', '0', 'no', ''):
            is_public = False
        else:
            raise ValidationError(f"Row {row_num}: Visibility '{vis_raw}' must be 'public' or 'hidden'.")

        parsed_rows.append({
            'input_data': normalize_io_text(raw_input),
            'expected_output': normalize_io_text(raw_output),
            'marks': marks_val,
            'is_public': is_public,
        })

    if not parsed_rows:
        raise ValidationError("No valid test case rows were found in the uploaded CSV.")
    return parsed_rows


@transaction.atomic
def bulk_import_problem_test_cases(problem, uploaded_file, replace_existing=False):
    """Validate and save CSV test cases to DB and staged .in/.out + init.yml storage."""
    rows = parse_test_case_csv(uploaded_file)
    max_total, max_public, max_hidden = get_test_case_limits()

    if replace_existing:
        existing_cases = []
        problem.test_cases.all().delete()
    else:
        renumber_problem_test_cases(problem)
        existing_cases = list(problem.test_cases.order_by('order', 'id'))

    cur_public = sum(1 for tc in existing_cases if tc.is_public)
    cur_hidden = len(existing_cases) - cur_public
    add_public = sum(1 for r in rows if r['is_public'])
    add_hidden = len(rows) - add_public

    if len(existing_cases) + len(rows) > max_total:
        raise ValidationError(
            f"Importing {len(rows)} case(s) would exceed the maximum of {max_total} test cases "
            f"({len(existing_cases)} already configured)."
        )
    if cur_public + add_public > max_public:
        raise ValidationError(
            f"Importing {add_public} public case(s) exceeds the maximum of {max_public} public cases."
        )
    if cur_hidden + add_hidden > max_hidden:
        raise ValidationError(
            f"Importing {add_hidden} hidden case(s) exceeds the maximum of {max_hidden} hidden cases."
        )

    start_order = len(existing_cases) + 1
    created_objects = [
        TestCase(
            problem=problem,
            order=start_order + idx,
            input_data=item['input_data'],
            expected_output=item['expected_output'],
            marks=item['marks'],
            is_public=item['is_public'],
        )
        for idx, item in enumerate(rows)
    ]
    TestCase.objects.bulk_create(created_objects)
    rebuild_problem_directory_staged(problem)
    return len(created_objects)


def get_problem_sample_cases(problem):
    """Return auto-generated Public sample cases read directly from disk .in/.out files."""
    return get_public_sample_cases(problem)


VALID_EXECUTION_MODES = ('run_code', 'run_test', 'submit')


def get_execution_test_cases(problem, mode='run_code'):
    """
    Return disk test cases permitted for the requested execution mode:
      - run_code: Public sample test cases only
      - run_test / submit: All configured Public + Hidden test cases
    """
    if mode not in VALID_EXECUTION_MODES:
        raise ValueError(f"Unsupported execution mode: {mode}")
    all_cases = read_disk_test_cases(problem)
    if mode == 'run_code':
        return [c for c in all_cases if c['is_public']]
    return all_cases


def _normalize_judge_output(text):
    """Normalize stdout for standard line-by-line comparison."""
    lines = normalize_io_text(text).split('\n')
    while lines and not lines[-1].strip():
        lines.pop()
    return '\n'.join(line.rstrip() for line in lines)


def evaluate_execution_outputs(problem, actual_outputs_by_case, mode='submit'):
    """
    Evaluate judge outputs against disk .in/.out cases according to execution rules:
      - run_code: executes public cases only; returns public I/O and pass/fail.
      - run_test: executes all cases; returns verdicts without leaking hidden I/O.
      - submit: executes all cases; computes individual marks & total score without leaking hidden I/O.
    """
    selected_cases = get_execution_test_cases(problem, mode=mode)
    student_results = []
    total_score = 0
    max_score = 0
    passed_count = 0

    for case in selected_cases:
        case_num = case['case']
        marks = int(case['marks'])
        is_public = bool(case['is_public'])
        raw_actual = actual_outputs_by_case.get(case_num, '')
        passed = _normalize_judge_output(raw_actual) == _normalize_judge_output(case['expected_output'])
        awarded = marks if passed else 0
        max_score += marks
        total_score += awarded
        if passed:
            passed_count += 1

        entry = {
            'case': case_num,
            'visibility': 'Public' if is_public else 'Hidden',
            'is_public': is_public,
            'verdict': 'PASSED' if passed else 'WRONG_ANSWER',
            'passed': passed,
            'marks_awarded': awarded if mode == 'submit' else None,
            'max_marks': marks,
            # Strictly protect hidden input, expected output, and raw student output comparison
            'input_data': case['input_data'] if is_public else None,
            'expected_output': case['expected_output'] if is_public else None,
            'actual_output': normalize_io_text(raw_actual) if is_public else None,
        }
        student_results.append(entry)

    return {
        'mode': mode,
        'total_score': total_score if mode == 'submit' else None,
        'max_score': max_score,
        'passed_count': passed_count,
        'total_count': len(selected_cases),
        'results': student_results,
    }
