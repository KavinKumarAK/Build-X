import csv
import io
import re
import uuid

from django.core.exceptions import ValidationError
from django.db import connection,transaction
from django.db.models import Count, Max, Q, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from registration.models import Registration
from registration.views import extract_reg_no, generate_unique_cert_no

from .languages import ACTIVE_CHOICES
from .models import (
    Contest,
    Event,
    LeaderboardEntry,
    Problem,
    ProblemStarterCode,
    Submission,
    TestCase,
    get_test_case_limits,
)
from .testcase_storage import (
    get_public_sample_cases,
    normalize_io_text,
    read_disk_test_cases,
    rebuild_problem_directory_staged,
    write_single_test_case_files,
)


EVALUATED_EXCLUDE_STATUSES = (
    'PENDING',
    'RUNNING',
    'SYSTEM_ERROR',
    'DISQUALIFIED',
)
VALID_DIFFICULTIES = {code for code, _ in Problem.DIFFICULTY_CHOICES}


def annotate_event_metrics(queryset):
    """Annotate event querysets with participant and attendance counts."""
    return queryset.annotate(
        participant_count=Count('registrations', distinct=True),
        attended_count=Count(
            'registrations',
            filter=Q(registrations__Attendance=True),
            distinct=True,
        ),
    )


def sync_event_registrations(event):
    """Keep linked Registration event names synchronized after event edits."""
    return Registration.objects.filter(event=event).update(
        Event_Name=event.Event_Name,
    )


_DEPT_ALIAS_MAP = {
    'cse': 'Computer Science and Engineering',
    'computer_science': 'Computer Science and Engineering',
    'computer_science_and_engineering': 'Computer Science and Engineering',
    'computer_science_engineering': 'Computer Science and Engineering',
    'cs': 'Computer Science and Engineering',
    'csbs': 'Computer Science and Business Systems',
    'computer_science_and_business_systems': 'Computer Science and Business Systems',
    'it': 'Information Technology',
    'information_technology': 'Information Technology',
    'ece': 'Electronics and Communication Engineering',
    'electronics_and_communication_engineering': 'Electronics and Communication Engineering',
    'ds': 'Data Science',
    'data_science': 'Data Science',
    'mca': 'Master of Computer Applications',
    'master_of_computer_applications': 'Master of Computer Applications',
    'eee': 'Electrical and Electronics Engineering',
    'electrical_and_electronics_engineering': 'Electrical and Electronics Engineering',
    'mech': 'Mechanical Engineering',
    'mechanical': 'Mechanical Engineering',
    'mechanical_engineering': 'Mechanical Engineering',
    'mechatronics': 'Mechatronics',
    'civil': 'Civil Engineering',
    'civil_engineering': 'Civil Engineering',
}


def _normalize_csv_header(header):
    """Convert arbitrary Google Form / spreadsheet headers into normalized lookup tokens."""
    return re.sub(r'[^a-z0-9]+', '_', (header or '').strip().lower()).strip('_')


def _pick_csv_column(col_map, exact_aliases, contains_tokens=(), exclude_tokens=()):
    """Match a CSV column key by exact alias first, then unambiguous token containment."""
    for alias in exact_aliases:
        if alias in col_map:
            return col_map[alias]
    for norm_key, orig_header in col_map.items():
        if any(ex in norm_key for ex in exclude_tokens):
            continue
        if any(tok in norm_key for tok in contains_tokens):
            return orig_header
    return None


def _clean_imported_cell(val):
    """Trim whitespace and strip single-quote spreadsheet prefix escaping when re-importing CSVs."""
    text = str(val or '').strip()
    if len(text) >= 2 and text[0] == "'" and text[1] in ('=', '+', '-', '@'):
        return text[1:].strip()
    return text


def _normalize_department(raw_dept):
    """Map common department abbreviations or names to canonical Registration choices."""
    cleaned = _clean_imported_cell(raw_dept)
    if not cleaned:
        return 'Computer Science and Engineering'
    norm = _normalize_csv_header(cleaned)
    return _DEPT_ALIAS_MAP.get(norm, cleaned[:80])


def parse_event_participants_csv(file_obj):
    """
    Parse exported Google Forms or spreadsheet CSV rows into participant dicts.
    Accepts flexible column names for Name, Reg No, Department, Email, Phone, and Attendance.
    """
    raw_bytes = file_obj.read()
    decoded = None
    for encoding in ('utf-8-sig', 'cp1252'):
        try:
            decoded = raw_bytes.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if decoded is None:
        raise ValidationError("CSV file must be UTF-8 encoded.")

    reader = csv.DictReader(io.StringIO(decoded))
    if not reader.fieldnames:
        raise ValidationError("CSV file is empty or missing a header row.")

    col_map = {_normalize_csv_header(h): h for h in reader.fieldnames if h and _normalize_csv_header(h)}
    name_key = _pick_csv_column(
        col_map,
        ('name', 'full_name', 'student_name', 'participant_name', 'your_name'),
        contains_tokens=('name',),
        exclude_tokens=('event_name', 'contest', 'user_name', 'username', 'hacker'),
    )
    reg_key = _pick_csv_column(
        col_map,
        ('reg_no', 'regno', 'register_no', 'register_number', 'registration_no', 'registration_number', 'roll_no', 'roll_number'),
        contains_tokens=('reg_no', 'register_no', 'register_number', 'registration_no', 'registration_number', 'roll_no', 'roll_number'),
    )
    dept_key = _pick_csv_column(
        col_map,
        ('department', 'dept', 'branch', 'stream'),
        contains_tokens=('department', 'dept', 'branch'),
    )
    email_key = _pick_csv_column(
        col_map,
        ('email_id', 'email', 'email_address', 'college_email', 'college_mail_id', 'mail_id'),
        contains_tokens=('email', 'mail'),
    )
    phone_key = _pick_csv_column(
        col_map,
        ('phone_no', 'phone', 'phone_number', 'mobile', 'mobile_no', 'mobile_number', 'contact', 'contact_number'),
        contains_tokens=('phone', 'mobile', 'contact'),
    )
    attendance_key = _pick_csv_column(
        col_map,
        ('attendance', 'attended', 'present', 'status'),
    )

    if name_key is None or reg_key is None:
        raise ValidationError(
            "CSV header must include columns for Name and Reg No (e.g., Name, Reg_No or Register Number)."
        )

    valid_rows = []
    skipped_invalid = 0
    invalid_examples = []

    for row_num, row in enumerate(reader, start=2):
        if not any((v or '').strip() for v in row.values()):
            continue
        name = _clean_imported_cell(row.get(name_key))
        reg_no = _clean_imported_cell(row.get(reg_key)).upper()
        if not name or not reg_no:
            skipped_invalid += 1
            if len(invalid_examples) < 3:
                invalid_examples.append(str(row_num))
            continue

        raw_att = _clean_imported_cell(row.get(attendance_key)).lower() if attendance_key else ''
        row_attended = raw_att in ('yes', 'true', '1', 'attended', 'present')

        valid_rows.append({
            'Name': name[:100],
            'Reg_No': reg_no[:20],
            'Department': _normalize_department(row.get(dept_key)) if dept_key else 'Computer Science and Engineering',
            'Email_id': _clean_imported_cell(row.get(email_key))[:100] if email_key else '',
            'Phone_No': _clean_imported_cell(row.get(phone_key))[:50] if phone_key else '',
            'Attendance': row_attended,
        })

    if not valid_rows:
        raise ValidationError("No valid participant rows with both Name and Reg No were found in the CSV.")

    return valid_rows, skipped_invalid, invalid_examples


@transaction.atomic
def bulk_import_event_participants(event_obj, uploaded_file, mark_attended=False):
    """
    Import Google Form or spreadsheet participant CSV rows into an event,
    avoiding duplicates and preserving Certificate_No uniqueness.
    """
    valid_rows, skipped_invalid, invalid_examples = parse_event_participants_csv(uploaded_file)

    existing_qs = Registration.objects.filter(
        Q(event=event_obj) | Q(event__isnull=True, contest__isnull=True, Event_Name__iexact=event_obj.Event_Name)
    )
    seen_reg_nos = {r.strip().upper() for r in existing_qs.values_list('Reg_No', flat=True) if r}
    existing_certs = set(
        Registration.objects.exclude(Certificate_No__isnull=True)
        .exclude(Certificate_No='')
        .values_list('Certificate_No', flat=True)
    )

    year = (event_obj.Event_Date.year if event_obj.Event_Date else None) or 2026
    to_create = []
    skipped_duplicates = 0

    for item in valid_rows:
        reg_no = item['Reg_No']
        if reg_no in seen_reg_nos:
            skipped_duplicates += 1
            continue
        seen_reg_nos.add(reg_no)

        # Generate collision-free Certificate_No matching portal format
        cert_no = generate_unique_cert_no(reg_no, event_obj.Event_Name)
        while cert_no in existing_certs:
            cert_no = f"TCE-CC-{year}-{uuid.uuid4().hex[:6].upper()}"
        existing_certs.add(cert_no)

        to_create.append(
            Registration(
                event=event_obj,
                contest=None,
                Event_Name=event_obj.Event_Name,
                Name=item['Name'],
                Reg_No=reg_no,
                Department=item['Department'],
                Email_id=item['Email_id'],
                Phone_No=item['Phone_No'],
                Attendance=bool(mark_attended or item['Attendance']),
                Certificate_No=cert_no,
            )
        )

    if to_create:
        Registration.objects.bulk_create(to_create)

    return {
        'created': len(to_create),
        'skipped_duplicates': skipped_duplicates,
        'skipped_invalid': skipped_invalid,
        'invalid_examples': invalid_examples,
    }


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
    user_q = Q(Reg_No__iexact=reg_no) if reg_no else Q(pk__in=[])
    if user.email:
        user_q |= Q(Email_id__iexact=user.email)
    return Registration.objects.filter(contest_q).filter(user_q).first()


def _find_matching_registrations_bulk(contest, users):
    """Find matching registrations without querying once per user
    for ordinary ASCII registrations on SQLite.
    """

    contest_q = (
        Q(contest=contest)
        | Q(
            contest__isnull=True,
            Event_Name__iexact=contest.Contest_Name
        )
    )

    registrations = Registration.objects.filter(
        contest_q
    ).only(
        'id', 'Reg_No', 'Email_id'
    ).order_by('-id')

    users = list(users)
    registrations = list(registrations)

    # Preserve database-specific case matching semantics.
    if (
        connection.vendor != 'sqlite'
        or any(
            not (reg.Reg_No or '').isascii()
            or not (reg.Email_id or '').isascii()
            for reg in registrations
        )
    ):
        return {
            user.pk: _find_matching_registration(contest, user)
            for user in users
        }

    by_reg_no = {}
    by_email = {}

    for reg in registrations:

        if reg.Reg_No:
            by_reg_no.setdefault(
                reg.Reg_No.lower(), reg
            )

        if reg.Email_id:
            by_email.setdefault(
                reg.Email_id.lower(), reg
            )

    matches = {}

    for user in users:

        reg_no = extract_reg_no(user.username)

        # Preserve matching behaviour for non-ASCII identifiers.
        if (
            not (reg_no or '').isascii()
            or not (user.email or '').isascii()
        ):
            matches[user.pk] = _find_matching_registration(
                contest, user
            )
            continue

        reg_match = (
            by_reg_no.get(reg_no.lower())
            if reg_no else None
        )

        email_match = (
            by_email.get(user.email.lower())
            if user.email else None
        )

        candidates = [
            reg for reg in (reg_match, email_match)
            if reg is not None
        ]

        matches[user.pk] = max(
            candidates,
            key=lambda reg: reg.pk,
            default=None
        )

    return matches



def contest_scores(contest, respect_freeze=False):
    """Read-only standings for participant views and persisted admin rankings."""
    submissions = Submission.objects.filter(contest=contest).exclude(
        status__in=EVALUATED_EXCLUDE_STATUSES
    ).select_related('user').only(
        'user__username', 'user__email', 'problem_id', 'status', 'score', 'submitted_at'
    ).order_by('submitted_at', 'id')

    if respect_freeze and contest.freeze_leaderboard_at:
        submissions = submissions.filter(submitted_at__lt=contest.freeze_leaderboard_at)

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

    for uid, data in per_user.items():
        total_score = sum(p['best_score'] for p in data['problems'].values())
        problems_solved = sum(1 for p in data['problems'].values() if p['solved'])
        total_penalty_seconds = 0
        for p in data['problems'].values():
            if p['solved'] and p['first_ac_at'] and start_ref:
                total_penalty_seconds += max(0, int((p['first_ac_at'] - start_ref).total_seconds()))

        data.update(total_score=total_score, problems_solved=problems_solved,
                    total_penalty_seconds=total_penalty_seconds)
    return per_user



@transaction.atomic
def recalculate_contest_leaderboard(contest, respect_freeze=False):
    """Recompute leaderboard entries using batched database operations."""

    # Serialize recalculations for the same contest on databases
    # supporting row-level locks.
    Contest.objects.select_for_update().get(pk=contest.pk)

    per_user = contest_scores(contest, respect_freeze)

    # Remove stale leaderboard entries.
    LeaderboardEntry.objects.filter(
        contest=contest
    ).exclude(
        user_id__in=per_user.keys()
    ).delete()

    if not per_user:
        return 0

    # Retrieve matching registrations in one query.
    registrations = _find_matching_registrations_bulk(
        contest,
        [data['user'] for data in per_user.values()]
    )

    # Retrieve all existing leaderboard entries together.
    existing_entries = {
        entry.user_id: entry
        for entry in LeaderboardEntry.objects.filter(
            contest=contest
        )
    }

    # Preserve the existing ranking rules.
    ranked_users = sorted(
        per_user,
        key=lambda uid: (
            -per_user[uid]['total_score'],
            -per_user[uid]['problems_solved'],
            per_user[uid]['total_penalty_seconds'],
            (
                per_user[uid]['last_submission_at'].timestamp()
                if per_user[uid]['last_submission_at']
                else float('inf')
            ),
            uid,
        )
    )

    to_create = []
    to_update = []
    update_fields = [
    'reg_no',
    'total_score',
    'problems_solved',
    'total_penalty_seconds',
    'submissions_count',
    'last_submission_at',
    'rank',
    'updated_at',
]
    for rank, uid in enumerate(ranked_users, start=1):

        data = per_user[uid]
        reg = registrations.get(uid)

        reg_no = (
            reg.Reg_No
            if reg and reg.Reg_No
            else extract_reg_no(data['user'].username)
        )[:20]

        values = {
            'reg_no': reg_no,
            'total_score': data['total_score'],
            'problems_solved': data['problems_solved'],
            'total_penalty_seconds': data[
                'total_penalty_seconds'
            ],
            'submissions_count': data['submissions_count'],
            'last_submission_at': data['last_submission_at'],
            'rank': rank,
        }

        entry = existing_entries.get(uid)

        if entry is None:

            to_create.append(
                LeaderboardEntry(
                    contest=contest,
                    user_id=uid,
                    **values
                )
            )

        else:

            changed = False

            for field, value in values.items():
                if getattr(entry, field) != value:
                    setattr(entry, field, value)
                    changed = True

            if changed:
                entry.updated_at = timezone.now()
                to_update.append(entry)

    # Insert new entries in batches.
    if to_create:
        LeaderboardEntry.objects.bulk_create(
            to_create,
            batch_size=100
        )

    # Update only entries whose values have changed.
    if to_update:
        LeaderboardEntry.objects.bulk_update(
            to_update,
            update_fields,
            batch_size=100
        )

    return len(ranked_users)

def set_registration_achievement_rank(reg, rank):
    """Assign (1, 2, 3) or clear (None) a winner rank on a Registration and return changed fields."""
    changed_fields = []
    if rank in Registration.ACHIEVEMENT_RANK_LABELS:
        if reg.achievement_rank != rank:
            reg.achievement_rank = rank
            changed_fields.append('achievement_rank')
        if not reg.Attendance:
            reg.Attendance = True
            changed_fields.append('Attendance')
        if not reg.Certificate_No:
            reg.Certificate_No = generate_unique_cert_no(reg.Reg_No, reg.Event_Name)
            changed_fields.append('Certificate_No')
        if not reg.achievement_certificate_no:
            reg.achievement_certificate_no = generate_unique_cert_no(
                reg.Reg_No, reg.Event_Name, prefix='TCE-ACH'
            )
            changed_fields.append('achievement_certificate_no')
    else:
        if reg.achievement_rank is not None:
            reg.achievement_rank = None
            changed_fields.append('achievement_rank')
        if reg.achievement_certificate_no:
            reg.achievement_certificate_no = None
            changed_fields.append('achievement_certificate_no')
    return changed_fields


@transaction.atomic
def sync_leaderboard_to_registrations(contest):
    """
    Propagate solved problem counts, attendance, winner ranks, and certificate IDs
    to Registration records.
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
        if entry.rank in (1, 2, 3) and entry.total_score > 0:
            changed_fields.extend(set_registration_achievement_rank(reg, entry.rank))
        if changed_fields:
            reg.save(update_fields=list(dict.fromkeys(changed_fields)))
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


def get_importable_problems_for_contest(contest):
    """Return existing problems from other contests available to select & import."""
    return annotate_problem_metrics(
        Problem.objects.exclude(contest=contest).select_related('contest')
    ).order_by('-contest__Contest_Date', 'order', 'id')


@transaction.atomic
def import_problem_to_contest(source_problem, target_contest, is_active=True):
    """
    Clone an existing problem (statement, limits, starter codes, and .in/.out test cases)
    into target_contest with its own isolated storage directory and init.yml.
    """
    if source_problem.contest_id == target_contest.pk:
        raise ValidationError("Selected problem is already in this contest.")

    cloned = Problem.objects.create(
        contest=target_contest,
        order=get_next_problem_order(target_contest),
        title=source_problem.title,
        slug=Problem.build_unique_slug(target_contest, source_problem.title),
        difficulty=source_problem.difficulty,
        description=source_problem.description,
        input_format=source_problem.input_format,
        output_format=source_problem.output_format,
        constraints=source_problem.constraints,
        explanation=source_problem.explanation,
        time_limit_ms=source_problem.time_limit_ms,
        memory_limit_mb=source_problem.memory_limit_mb,
        is_active=bool(is_active),
    )

    starter_rows = [
        ProblemStarterCode(
            problem=cloned,
            language=sc.language,
            starter_code=sc.starter_code,
        )
        for sc in source_problem.starter_codes.all()
    ]
    if starter_rows:
        ProblemStarterCode.objects.bulk_create(starter_rows)

    disk_cases = read_disk_test_cases(source_problem)
    if disk_cases:
        tc_rows = [
            TestCase(
                problem=cloned,
                order=idx,
                input_data=normalize_io_text(case['input_data']),
                expected_output=normalize_io_text(case['expected_output']),
                is_public=bool(case['is_public']),
                marks=int(case['marks']),
                explanation=case.get('explanation') or '',
            )
            for idx, case in enumerate(disk_cases, start=1)
        ]
    else:
        tc_rows = [
            TestCase(
                problem=cloned,
                order=idx,
                input_data=normalize_io_text(tc.input_data),
                expected_output=normalize_io_text(tc.expected_output),
                is_public=tc.is_public,
                marks=tc.marks,
                explanation=tc.explanation,
            )
            for idx, tc in enumerate(source_problem.test_cases.order_by('order', 'id'), start=1)
        ]

    if tc_rows:
        TestCase.objects.bulk_create(tc_rows)
    rebuild_problem_directory_staged(cloned)
    return cloned


@transaction.atomic
def update_problem_starter_codes(problem, starter_code_map):
    """Save or clear per-language starter templates configured for a problem."""
    for lang_code, _ in ACTIVE_CHOICES:
        raw = starter_code_map.get(lang_code) or ''
        normalized = normalize_io_text(raw)
        if normalized.strip():
            ProblemStarterCode.objects.update_or_create(
                problem=problem,
                language=lang_code,
                defaults={'starter_code': normalized},
            )
        else:
            ProblemStarterCode.objects.filter(problem=problem, language=lang_code).delete()
