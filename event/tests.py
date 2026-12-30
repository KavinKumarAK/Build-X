import io
import os
import shutil
import tempfile
from datetime import timedelta
from pathlib import Path

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, Client, override_settings
from django.urls import reverse
from django.utils import timezone

from registration.models import Registration
from .models import (
    Contest,
    Event,
    LeaderboardEntry,
    Problem,
    ProblemStarterCode,
    Submission,
    TestCase as ContestTestCase,
    TestCaseResult,
)
from .services import (
    evaluate_execution_outputs,
    get_execution_test_cases,
    get_problem_sample_cases,
    recalculate_contest_leaderboard,
    sync_leaderboard_to_registrations,
)
from .testcase_storage import get_problem_dir, parse_init_yml


class _IsolatedProblemsRootMixin:
    """Redirect PROBLEMS_ROOT into a temporary directory per test class."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._problems_tmp_dir = tempfile.mkdtemp(prefix='agc_test_problems_')
        cls._problems_override = override_settings(PROBLEMS_ROOT=Path(cls._problems_tmp_dir))
        cls._problems_override.enable()

    @classmethod
    def tearDownClass(cls):
        cls._problems_override.disable()
        shutil.rmtree(cls._problems_tmp_dir, ignore_errors=True)
        super().tearDownClass()


class EventAndContestViewTests(TestCase):
    def setUp(self):
        self.client = Client()
        self.event1 = Event.objects.create(
            Event_Name='Web3 and Smart Contracts Workshop',
            Event_Description='Hands-on session on Ethereum and Solidity.',
            Event_Link='https://meet.google.com/xyz-abc',
            Event_State=True
        )
        self.contest1 = Contest.objects.create(
            Contest_Name='CodeSprint September 2026',
            Contest_Description='External algorithmic contest.',
            Contest_Link='https://example.com/codesprint-sep-2026',
            is_internal=False,
            Contest_State=True
        )
        self.internal_contest = Contest.objects.create(
            Contest_Name='TCE Built-in Monthly Round',
            Contest_Description='Built-in coding arena round.',
            Contest_State=True,
            is_internal=True,
        )

    def test_home_page_renders(self):
        """Verify homepage renders successfully."""
        response = self.client.get(reverse('home'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Algo Geeks Club')
        self.assertContains(response, 'Create. Build. Innovate.')
        self.assertContains(response, 'https://www.tce.edu/academics/departments/computer-science-engineering')
        self.assertNotContains(response, 'HackerRank')

    def test_events_view_lists_events(self):
        """Verify events page displays scheduled events."""
        response = self.client.get(reverse('events'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Web3 and Smart Contracts Workshop')
        self.assertContains(response, 'Upcoming')

    def test_contests_view_lists_contests(self):
        """Verify built-in contests have no HackerRank redirect while external contests show External Contest."""
        self.assertEqual(self.internal_contest.Contest_Link, '')
        response = self.client.get(reverse('contests'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'CodeSprint September 2026')
        self.assertContains(response, 'https://example.com/codesprint-sep-2026')
        self.assertContains(response, 'External Contest')
        self.assertContains(response, 'TCE Built-in Monthly Round')
        self.assertNotContains(response, reverse('boards'))
        self.assertNotContains(response, 'HackerRank')

    def test_model_str_methods(self):
        """Verify models return their names for __str__."""
        self.assertEqual(str(self.event1), 'Web3 and Smart Contracts Workshop')
        self.assertEqual(str(self.contest1), 'CodeSprint September 2026')


class ContestManagementTests(_IsolatedProblemsRootMixin, TestCase):
    def setUp(self):
        self.client = Client()
        self.staff_user = User.objects.create_user(
            username='coordinator_admin',
            email='coord@tce.edu',
            password='CoordPassword123!',
            is_staff=True,
        )
        self.student_user = User.objects.create_user(
            username='student_22C101',
            email='student@student.tce.edu',
            password='StudentPassword123!',
            is_staff=False,
        )
        now = timezone.localtime(timezone.now())
        self.contest = Contest.objects.create(
            Contest_Name='April Coding Contest',
            Contest_Description='Monthly DSA challenge',
            Contest_State=True,
            is_internal=True,
            Contest_Link='',
            start_time=now + timedelta(days=1),
            end_time=now + timedelta(days=1, hours=2),
            registration_deadline=now + timedelta(hours=20),
            max_participants=50,
            created_by=self.staff_user,
        )

    def test_manage_contests_access_control(self):
        """Only authenticated staff (admins / club coordinators) can access management views."""
        url = reverse('manage_contests')

        anon_res = self.client.get(url)
        self.assertEqual(anon_res.status_code, 302)
        self.assertIn('/sign-in/', anon_res.url)

        self.client.login(username='student_22C101', password='StudentPassword123!')
        student_res = self.client.get(url)
        self.assertEqual(student_res.status_code, 302)
        self.assertEqual(student_res.url, reverse('dashboard'))

        self.client.login(username='coordinator_admin', password='CoordPassword123!')
        staff_res = self.client.get(url)
        self.assertEqual(staff_res.status_code, 200)
        self.assertContains(staff_res, 'April Coding Contest')

    def test_coordinator_create_edit_and_delete_contest(self):
        """Coordinators can create, edit (syncing linked registrations), and delete contests."""
        self.client.login(username='coordinator_admin', password='CoordPassword123!')

        # Create
        create_payload = {
            'Contest_Name': 'May DSA Marathon',
            'Contest_State': 'on',
            'is_internal': 'on',
            'allow_direct_entry': 'on',
            'allowed_languages': ' Python , CPP , python ',
            'start_time': '2027-01-10T10:00',
            'end_time': '2027-01-10T13:00',
            'registration_deadline': '2027-01-10T09:30',
            'freeze_leaderboard_at': '2027-01-10T12:30',
            'max_participants': '100',
            'Contest_Description': 'Three-hour competitive programming contest.',
            'rules': 'No plagiarism.',
        }
        create_res = self.client.post(reverse('contest_create'), data=create_payload)
        self.assertEqual(create_res.status_code, 302)
        created = Contest.objects.get(Contest_Name='May DSA Marathon')
        self.assertEqual(created.created_by, self.staff_user)
        self.assertEqual(created.Contest_Link, '')
        self.assertEqual(created.max_participants, 100)
        self.assertTrue(created.allow_direct_entry)
        self.assertEqual(created.allowed_languages, 'python,cpp')
        self.assertIsNotNone(created.freeze_leaderboard_at)

        # Link a registration and edit contest name
        reg = Registration.objects.create(
            Name='Arjun Kumar',
            Reg_No='22C110',
            Email_id='arjun@student.tce.edu',
            contest=created,
            Event_Name=created.Contest_Name,
        )

        edit_payload = dict(create_payload, Contest_Name='May DSA Marathon Finals')
        edit_res = self.client.post(reverse('contest_edit', args=[created.pk]), data=edit_payload)
        self.assertEqual(edit_res.status_code, 302)
        created.refresh_from_db()
        reg.refresh_from_db()
        self.assertEqual(created.Contest_Name, 'May DSA Marathon Finals')
        self.assertEqual(reg.Event_Name, 'May DSA Marathon Finals')

        # Delete contest preserves historical registration row
        delete_get = self.client.get(reverse('contest_delete', args=[created.pk]))
        self.assertEqual(delete_get.status_code, 200)
        self.assertContains(delete_get, 'Linked Registrations')

        delete_post = self.client.post(reverse('contest_delete', args=[created.pk]))
        self.assertEqual(delete_post.status_code, 302)
        self.assertFalse(Contest.objects.filter(pk=created.pk).exists())
        reg.refresh_from_db()
        self.assertIsNone(reg.contest)
        self.assertEqual(reg.Event_Name, 'May DSA Marathon Finals')

    def test_contest_form_rejects_invalid_schedule_and_missing_external_url(self):
        """Contest form validates end_time > start_time and external URL requirement."""
        self.client.login(username='coordinator_admin', password='CoordPassword123!')

        bad_time_res = self.client.post(reverse('contest_create'), data={
            'Contest_Name': 'Invalid Time Contest',
            'Contest_State': 'on',
            'is_internal': 'on',
            'start_time': '2027-01-10T14:00',
            'end_time': '2027-01-10T12:00',
        })
        self.assertEqual(bad_time_res.status_code, 200)
        self.assertIn('end_time', bad_time_res.context['form'].errors)

        bad_url_res = self.client.post(reverse('contest_create'), data={
            'Contest_Name': 'External Without URL',
            'Contest_State': 'on',
            # is_internal omitted -> False
            'Contest_Link': '',
        })
        self.assertEqual(bad_url_res.status_code, 200)
        self.assertIn('Contest_Link', bad_url_res.context['form'].errors)

        bad_lang_res = self.client.post(reverse('contest_create'), data={
            'Contest_Name': 'Unsupported Language Contest',
            'Contest_State': 'on',
            'is_internal': 'on',
            'allowed_languages': 'python,unsupported',
        })
        self.assertEqual(bad_lang_res.status_code, 200)
        self.assertIn('allowed_languages', bad_lang_res.context['form'].errors)

    def test_ended_contest_renders_closed_badge_and_admin_edit_syncs_registrations(self):
        """Ended contests show closed styling and renaming via Django Admin syncs Registration rows."""
        ended_contest = Contest.objects.create(
            Contest_Name='Finished Contest',
            Contest_State=True,
            is_internal=True,
            start_time=timezone.now() - timedelta(days=2),
            end_time=timezone.now() - timedelta(days=1),
        )
        contests_res = self.client.get(reverse('contests'))
        self.assertEqual(contests_res.status_code, 200)
        self.assertContains(contests_res, 'badge-closed')
        self.assertContains(contests_res, 'Ended')

        reg = Registration.objects.create(
            Name='Admin Sync Student',
            Reg_No='22C301',
            Email_id='sync@student.tce.edu',
            contest=self.contest,
            Event_Name=self.contest.Contest_Name,
        )
        admin_user = User.objects.create_superuser(
            username='super_coord',
            email='super@tce.edu',
            password='SuperPassword123!',
        )
        self.client.login(username='super_coord', password='SuperPassword123!')
        admin_add = self.client.get(reverse('admin:event_contest_add'))
        self.assertEqual(admin_add.status_code, 200)
        self.assertContains(admin_add, 'toggleAdminContestLink')
        change_url = reverse('admin:event_contest_change', args=[self.contest.pk])
        res = self.client.post(change_url, {
            'Contest_Name': 'Renamed Via Admin',
            'Contest_State': 'on',
            'is_internal': 'on',
            'allow_direct_entry': 'on',
            'Contest_Date_0': '2026-12-20',
            'Contest_Date_1': '10:00:00',
            'allowed_languages': 'python,cpp',
            'problems-TOTAL_FORMS': '0',
            'problems-INITIAL_FORMS': '0',
            'problems-MIN_NUM_FORMS': '0',
            'problems-MAX_NUM_FORMS': '1000',
            'registrations-TOTAL_FORMS': '1',
            'registrations-INITIAL_FORMS': '1',
            'registrations-MIN_NUM_FORMS': '0',
            'registrations-MAX_NUM_FORMS': '1000',
            'registrations-0-id': str(reg.pk),
            'registrations-0-contest': str(self.contest.pk),
        })
        self.assertEqual(res.status_code, 302)
        reg.refresh_from_db()
        self.assertEqual(reg.Event_Name, 'Renamed Via Admin')

    def test_contest_participants_view_attendance_toggle_and_csv_export(self):
        """Participants page lists linked & legacy registrations, toggles attendance, and exports sanitized CSV."""
        reg_fk = Registration.objects.create(
            Name='=cmd|calc',
            Reg_No='22C120',
            Email_id='kavya@student.tce.edu',
            Department='Computer Science and Engineering',
            contest=self.contest,
            Event_Name=self.contest.Contest_Name,
            Attendance=False,
        )
        Registration.objects.create(
            Name='Legacy Participant',
            Reg_No='22C121',
            Email_id='legacy@student.tce.edu',
            Event_Name=self.contest.Contest_Name,
            Attendance=True,
        )

        self.client.login(username='coordinator_admin', password='CoordPassword123!')
        url = reverse('contest_participants', args=[self.contest.pk])
        res = self.client.get(url)
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, '22C120')
        self.assertContains(res, '22C121')

        # Filter attendance=pending
        pending_res = self.client.get(url, {'attendance': 'pending'})
        self.assertContains(pending_res, '22C120')
        self.assertNotContains(pending_res, '22C121')

        # Toggle attendance via POST
        toggle_url = reverse('toggle_participant_attendance', args=[self.contest.pk, reg_fk.pk])
        toggle_res = self.client.post(toggle_url)
        self.assertEqual(toggle_res.status_code, 302)
        reg_fk.refresh_from_db()
        self.assertTrue(reg_fk.Attendance)
        self.assertTrue(bool(reg_fk.Certificate_No))

        # CSV export sanitizes formula characters
        csv_res = self.client.get(reverse('export_contest_participants_csv', args=[self.contest.pk]))
        self.assertEqual(csv_res.status_code, 200)
        self.assertIn("'=cmd|calc", csv_res.content.decode('utf-8'))

    def test_contest_registration_respects_capacity_and_deadline(self):
        """Registration rejects submissions once contest capacity is reached or deadline passed."""
        tight_contest = Contest.objects.create(
            Contest_Name='Limited Seat Contest',
            Contest_State=True,
            is_internal=True,
            max_participants=1,
            registration_deadline=timezone.now() + timedelta(hours=2),
        )
        reg_url = reverse('Contest_Registration')
        res1 = self.client.post(reg_url, data={
            'contest': tight_contest.pk,
            'Name': 'First Student',
            'Reg_No': '22C201',
            'Email_id': 'first@student.tce.edu',
            'Department': 'Computer Science and Engineering',
        })
        self.assertEqual(res1.status_code, 302)
        self.assertEqual(tight_contest.registrations.count(), 1)

        # Second student hits capacity
        res2 = self.client.post(reg_url, data={
            'contest': tight_contest.pk,
            'Name': 'Second Student',
            'Reg_No': '22C202',
            'Email_id': 'second@student.tce.edu',
            'Department': 'Computer Science and Engineering',
        })
        self.assertEqual(res2.status_code, 200)
        self.assertIn('maximum participant capacity', res2.content.decode('utf-8'))
        self.assertEqual(tight_contest.registrations.count(), 1)

        # Expired deadline test
        expired_contest = Contest.objects.create(
            Contest_Name='Past Deadline Contest',
            Contest_State=True,
            is_internal=True,
            registration_deadline=timezone.now() - timedelta(minutes=10),
        )
        res3 = self.client.post(reg_url, data={
            'contest': expired_contest.pk,
            'Name': 'Late Student',
            'Reg_No': '22C203',
            'Email_id': 'late@student.tce.edu',
            'Department': 'Computer Science and Engineering',
        })
        self.assertEqual(res3.status_code, 200)
        self.assertIn('registration deadline', res3.content.decode('utf-8'))
        self.assertEqual(expired_contest.registrations.count(), 0)


class ContestPlatformAdminTests(_IsolatedProblemsRootMixin, TestCase):
    def setUp(self):
        self.client = Client()
        self.admin_user = User.objects.create_superuser(
            username='admin_coord',
            email='admin_coord@tce.edu',
            password='AdminPassword123!',
        )
        self.student1 = User.objects.create_user(
            username='Priya_22C101',
            email='priya@student.tce.edu',
            password='StudentPassword123!',
        )
        self.student2 = User.objects.create_user(
            username='Karthik_22C102',
            email='karthik@student.tce.edu',
            password='StudentPassword123!',
        )
        now = timezone.now()
        self.contest = Contest.objects.create(
            Contest_Name='Admin Integration Contest',
            Contest_State=True,
            is_internal=True,
            allow_direct_entry=True,
            start_time=now - timedelta(hours=1),
            end_time=now + timedelta(hours=2),
            created_by=self.admin_user,
        )
        self.problem1 = Problem.objects.create(
            contest=self.contest,
            order=1,
            title='Two Sum Variant',
            difficulty='easy',
            description='<p>Find indices summing to target.</p>',
            input_format='N followed by N integers',
            output_format='Two 0-based indices',
            constraints='1 <= N <= 10^5',
            explanation='Example walkthrough',
            time_limit_ms=1500,
            memory_limit_mb=128,
        )
        self.problem2 = Problem.objects.create(
            contest=self.contest,
            order=2,
            title='Shortest Grid Path',
            difficulty='hard',
            description='<p>BFS shortest path.</p>',
        )
        self.public_tc = ContestTestCase.objects.create(
            problem=self.problem1,
            order=1,
            input_data='4 9\n2 7 11 15',
            expected_output='0 1',
            is_public=True,
            marks=20,
        )
        self.hidden_tc = ContestTestCase.objects.create(
            problem=self.problem1,
            order=2,
            input_data='3 6\n3 2 4',
            expected_output='1 2',
            is_public=False,
            marks=30,
        )
        ProblemStarterCode.objects.create(
            problem=self.problem1,
            language='python',
            starter_code='def solve():\n    pass\n',
        )

    def test_all_contest_admin_pages_render_for_superuser(self):
        """All Req 1-9 admin changelist and problem add views render cleanly with portal quick links."""
        self.client.login(username='admin_coord', password='AdminPassword123!')
        admin_urls = [
            reverse('admin:index'),
            reverse('admin:event_contest_changelist'),
            reverse('admin:event_contest_change', args=[self.contest.pk]),
            reverse('admin:event_problem_changelist'),
            reverse('admin:event_problem_add'),
            reverse('admin:event_problem_change', args=[self.problem1.pk]),
            reverse('admin:event_testcase_changelist'),
            reverse('admin:event_problemstartercode_changelist'),
            reverse('admin:event_submission_changelist'),
            reverse('admin:event_testcaseresult_changelist'),
            reverse('admin:event_leaderboardentry_changelist'),
            reverse('admin:registration_registration_changelist'),
        ]
        for url in admin_urls:
            res = self.client.get(url)
            self.assertEqual(res.status_code, 200, f"Expected 200 on {url}, got {res.status_code}")

        index_res = self.client.get(reverse('admin:index'))
        self.assertContains(index_res, 'Coordinator Contest Manager')
        self.assertContains(index_res, 'Club Dashboard')

    def test_problem_slug_marks_and_configurable_test_case_cap(self):
        """Problem calculates total_marks and TestCase enforces 3 public + 7 hidden (10 total) caps."""
        self.assertEqual(self.problem1.slug, 'two-sum-variant')
        self.assertEqual(self.problem1.total_marks, 50)
        self.assertEqual(self.problem1.public_test_cases.count(), 1)
        self.assertEqual(self.problem1.hidden_test_cases.count(), 1)

        # Fill remaining 2 public (total 3) and 6 hidden (total 7) -> 10 total allowed
        for i in range(2, 4):
            ContestTestCase.objects.create(
                problem=self.problem1, order=i, input_data='1', expected_output='1', is_public=True, marks=5
            )
        for i in range(4, 10):
            ContestTestCase.objects.create(
                problem=self.problem1, order=i, input_data='1', expected_output='1', is_public=False, marks=5
            )
        self.assertEqual(self.problem1.public_test_cases.count(), 3)
        self.assertEqual(self.problem1.hidden_test_cases.count(), 7)
        self.assertEqual(self.problem1.test_cases.count(), 10)

        # Adding 4th public or 11th total case is rejected
        extra_public = ContestTestCase(
            problem=self.problem1, order=11, input_data='1', expected_output='1', is_public=True, marks=5
        )
        with self.assertRaises(ValidationError):
            extra_public.full_clean()

        # Flipping an existing hidden case to public when 3 public already exist is also rejected
        self.hidden_tc.is_public = True
        with self.assertRaises(ValidationError):
            self.hidden_tc.full_clean()
        self.hidden_tc.refresh_from_db()

        # Separate problem checks per-bucket caps independently (3 public max, 7 hidden max)
        for i in range(1, 4):
            ContestTestCase.objects.create(
                problem=self.problem2, order=i, input_data='1', expected_output='1', is_public=True, marks=10
            )
        fourth_public = ContestTestCase(
            problem=self.problem2, order=4, input_data='1', expected_output='1', is_public=True, marks=10
        )
        with self.assertRaises(ValidationError):
            fourth_public.full_clean()

    def test_submission_admin_inline_and_actions(self):
        """SubmissionAdmin handles rejudge, requeue, score recalculation, and disqualification."""
        other_contest = Contest.objects.create(Contest_Name='Other Contest')
        invalid_sub = Submission(
            contest=other_contest,
            problem=self.problem1,
            user=self.student1,
            language='python',
            source_code='print("hi")',
        )
        with self.assertRaises(ValidationError):
            invalid_sub.full_clean()

        sub = Submission.objects.create(
            contest=self.contest,
            problem=self.problem1,
            user=self.student1,
            language='python',
            source_code='print("0 1")',
            status='ACCEPTED',
            score=0,
        )
        TestCaseResult.objects.create(
            submission=sub,
            test_case=self.public_tc,
            verdict='ACCEPTED',
            marks_awarded=20,
            execution_time_ms=12,
        )
        TestCaseResult.objects.create(
            submission=sub,
            test_case=self.hidden_tc,
            verdict='ACCEPTED',
            marks_awarded=30,
            execution_time_ms=18,
        )

        self.client.login(username='admin_coord', password='AdminPassword123!')
        changelist_url = reverse('admin:event_submission_changelist')

        # Recalculate submission scores action
        self.client.post(changelist_url, {
            'action': 'recalculate_submission_scores_action',
            '_selected_action': [str(sub.pk)],
        })
        sub.refresh_from_db()
        self.assertEqual(sub.score, 50)
        self.assertEqual(sub.max_score, 50)
        self.assertEqual(LeaderboardEntry.objects.get(contest=self.contest, user=self.student1).total_score, 50)

        # Mark pending for re-judge action
        self.client.post(changelist_url, {
            'action': 'mark_submissions_for_rejudge',
            '_selected_action': [str(sub.pk)],
        })
        sub.refresh_from_db()
        self.assertEqual(sub.status, 'PENDING')
        self.assertEqual(sub.score, 0)

        # Requeue stuck submission action
        self.client.post(changelist_url, {
            'action': 'requeue_stuck_submissions',
            '_selected_action': [str(sub.pk)],
        })
        sub.refresh_from_db()
        self.assertEqual(sub.attempt_count, 1)

        # Disqualify action
        self.client.post(changelist_url, {
            'action': 'disqualify_submissions',
            '_selected_action': [str(sub.pk)],
        })
        sub.refresh_from_db()
        self.assertEqual(sub.status, 'DISQUALIFIED')
        self.assertFalse(LeaderboardEntry.objects.filter(contest=self.contest, user=self.student1).exists())

    def test_leaderboard_recalculation_and_registration_sync_actions(self):
        """Leaderboard recalculation ranks participants and syncs solved counts/attendance to Registration."""
        reg1 = Registration.objects.create(
            Name='Priya',
            Reg_No='22C101',
            Email_id='priya@student.tce.edu',
            contest=self.contest,
            Event_Name=self.contest.Contest_Name,
            Attendance=False,
        )
        reg2 = Registration.objects.create(
            Name='Karthik',
            Reg_No='22C102',
            Email_id='karthik@student.tce.edu',
            contest=self.contest,
            Event_Name=self.contest.Contest_Name,
            Attendance=False,
        )

        # student1 solves both problems (50 + 40 = 90)
        Submission.objects.create(
            contest=self.contest,
            problem=self.problem1,
            user=self.student1,
            language='python',
            source_code='pass',
            status='ACCEPTED',
            score=50,
            max_score=50,
        )
        Submission.objects.create(
            contest=self.contest,
            problem=self.problem2,
            user=self.student1,
            language='cpp',
            source_code='int main(){}',
            status='ACCEPTED',
            score=40,
            max_score=40,
        )
        # student2 gets partial marks on problem1 (20)
        Submission.objects.create(
            contest=self.contest,
            problem=self.problem1,
            user=self.student2,
            language='python',
            source_code='pass',
            status='WRONG_ANSWER',
            score=20,
            max_score=50,
        )

        count = recalculate_contest_leaderboard(self.contest)
        self.assertEqual(count, 2)

        entry1 = LeaderboardEntry.objects.get(contest=self.contest, user=self.student1)
        entry2 = LeaderboardEntry.objects.get(contest=self.contest, user=self.student2)
        self.assertEqual(entry1.rank, 1)
        self.assertEqual(entry1.total_score, 90)
        self.assertEqual(entry1.problems_solved, 2)
        self.assertEqual(entry2.rank, 2)
        self.assertEqual(entry2.total_score, 20)
        self.assertEqual(entry2.problems_solved, 0)

        self.client.login(username='admin_coord', password='AdminPassword123!')
        lb_url = reverse('admin:event_leaderboardentry_changelist')
        self.client.post(lb_url, {
            'action': 'sync_selected_entries_to_registrations',
            '_selected_action': [str(entry1.pk), str(entry2.pk)],
        })
        reg1.refresh_from_db()
        reg2.refresh_from_db()
        self.assertTrue(reg1.Attendance)
        self.assertEqual(reg1.problem_solved, 2)
        self.assertTrue(bool(reg1.Certificate_No))
        self.assertEqual(reg1.achievement_rank, 1)
        self.assertTrue(bool(reg1.achievement_certificate_no))
        self.assertTrue(reg2.Attendance)
        self.assertEqual(reg2.problem_solved, 0)
        self.assertEqual(reg2.achievement_rank, 2)
        self.assertTrue(bool(reg2.achievement_certificate_no))

        # ContestAdmin bulk close/activate actions
        contest_changelist = reverse('admin:event_contest_changelist')
        self.client.post(contest_changelist, {
            'action': 'close_contests',
            '_selected_action': [str(self.contest.pk)],
        })
        self.contest.refresh_from_db()
        self.assertFalse(self.contest.Contest_State)

        self.client.post(contest_changelist, {
            'action': 'activate_contests',
            '_selected_action': [str(self.contest.pk)],
        })
        self.contest.refresh_from_db()
        self.assertTrue(self.contest.Contest_State)

    def test_coordinator_assign_and_clear_achievement_rank_for_contest_and_event(self):
        """Verify coordinators can award and clear 1st/2nd/3rd Place ranks on contests and events."""
        reg = Registration.objects.create(
            Name='Winner Student',
            Reg_No='22C801',
            Email_id='winner801@student.tce.edu',
            Event_Name=self.contest.Contest_Name,
            contest=self.contest,
        )
        # Non-staff user is blocked
        self.client.login(username=self.student1.username, password='StudentPassword123!')
        unauth = self.client.post(
            reverse('set_contest_participant_achievement', args=[self.contest.pk, reg.pk]),
            {'achievement_rank': '1'},
        )
        self.assertEqual(unauth.status_code, 302)
        reg.refresh_from_db()
        self.assertIsNone(reg.achievement_rank)

        # Coordinator assigns 1st Place then clears
        self.client.login(username='admin_coord', password='AdminPassword123!')
        res = self.client.post(
            reverse('set_contest_participant_achievement', args=[self.contest.pk, reg.pk]),
            {'achievement_rank': '1'},
        )
        self.assertEqual(res.status_code, 302)
        reg.refresh_from_db()
        self.assertTrue(reg.Attendance)
        self.assertEqual(reg.achievement_rank, 1)
        self.assertTrue(reg.achievement_certificate_no.startswith('TCE-ACH-'))

        self.client.post(
            reverse('set_contest_participant_achievement', args=[self.contest.pk, reg.pk]),
            {'achievement_rank': ''},
        )
        reg.refresh_from_db()
        self.assertIsNone(reg.achievement_rank)

        # Event participant rank assignment
        ev = Event.objects.create(Event_Name='AI Hackathon', Event_State=True)
        ev_reg = Registration.objects.create(
            Name='Event Runner Up',
            Reg_No='22C802',
            Email_id='runner802@student.tce.edu',
            Event_Name=ev.Event_Name,
            event=ev,
        )
        ev_res = self.client.post(
            reverse('set_event_participant_achievement', args=[ev.pk, ev_reg.pk]),
            {'achievement_rank': '3'},
        )
        self.assertEqual(ev_res.status_code, 302)
        ev_reg.refresh_from_db()
        self.assertTrue(ev_reg.Attendance)
        self.assertEqual(ev_reg.achievement_rank, 3)
        self.assertTrue(ev_reg.achievement_certificate_no.startswith('TCE-ACH-'))


class ProblemManagementTests(_IsolatedProblemsRootMixin, TestCase):
    def setUp(self):
        self.client = Client()
        self.staff_user = User.objects.create_user(
            username='problem_coord',
            email='pcoord@tce.edu',
            password='CoordPassword123!',
            is_staff=True,
        )
        self.student_user = User.objects.create_user(
            username='student_22C501',
            email='student501@student.tce.edu',
            password='StudentPassword123!',
            is_staff=False,
        )
        self.contest = Contest.objects.create(
            Contest_Name='June Algorithmic Cup',
            Contest_State=True,
            is_internal=True,
            created_by=self.staff_user,
        )
        self.other_contest = Contest.objects.create(
            Contest_Name='July Sprint',
            Contest_State=True,
            is_internal=True,
            created_by=self.staff_user,
        )

    def test_problem_management_access_control(self):
        """Only authenticated staff can access portal problem management views."""
        list_url = reverse('manage_contest_problems', args=[self.contest.pk])
        add_url = reverse('problem_create', args=[self.contest.pk])

        anon_res = self.client.get(list_url)
        self.assertEqual(anon_res.status_code, 302)
        self.assertIn('/sign-in/', anon_res.url)

        self.client.login(username='student_22C501', password='StudentPassword123!')
        student_res = self.client.get(add_url)
        self.assertEqual(student_res.status_code, 302)
        self.assertEqual(student_res.url, reverse('dashboard'))

        self.client.login(username='problem_coord', password='CoordPassword123!')
        self.assertEqual(self.client.get(list_url).status_code, 200)
        self.assertEqual(self.client.get(add_url).status_code, 200)

    def test_coordinator_create_edit_filter_and_delete_problem(self):
        """Coordinators can add, edit, filter, scope-check, and delete contest problems."""
        self.client.login(username='problem_coord', password='CoordPassword123!')
        add_url = reverse('problem_create', args=[self.contest.pk])
        list_url = reverse('manage_contest_problems', args=[self.contest.pk])

        # Verify default order starts at 1
        get_add = self.client.get(add_url)
        self.assertEqual(get_add.context['form'].initial['order'], 1)

        create_res = self.client.post(add_url, data={
            'order': '1',
            'title': 'Maximum Subarray Sum',
            'slug': '',
            'difficulty': 'medium',
            'time_limit_ms': '1500',
            'memory_limit_mb': '256',
            'description': '<p>Find the contiguous subarray with the largest sum.</p>',
            'input_format': 'First line N, second line N integers.',
            'output_format': 'Single integer maximum sum.',
            'constraints': '1 <= N <= 10^5',
            'explanation': 'Subarray [4, -1, 2, 1] has sum 6.',
        })
        self.assertEqual(create_res.status_code, 302)
        self.assertEqual(create_res.url, list_url)

        problem = Problem.objects.get(contest=self.contest, title='Maximum Subarray Sum')
        self.assertEqual(problem.slug, 'maximum-subarray-sum')
        self.assertEqual(problem.time_limit_ms, 1500)

        # Next problem auto-defaults order to 2
        get_add_second = self.client.get(add_url)
        self.assertEqual(get_add_second.context['form'].initial['order'], 2)

        # Attach test cases and check annotated summary on list page
        ContestTestCase.objects.create(
            problem=problem, order=1, input_data='5\n1 2 3 4 5', expected_output='15', is_public=True, marks=25
        )
        ContestTestCase.objects.create(
            problem=problem, order=2, input_data='3\n-1 -2 -3', expected_output='-1', is_public=False, marks=75
        )

        list_res = self.client.get(list_url)
        self.assertEqual(list_res.status_code, 200)
        self.assertContains(list_res, 'Maximum Subarray Sum')
        self.assertContains(list_res, '1</span> public')
        self.assertContains(list_res, '1</span> hidden')
        self.assertEqual(list_res.context['total_marks'], 100)

        # Filter by difficulty and query
        self.assertNotContains(self.client.get(list_url, {'difficulty': 'hard'}), 'Maximum Subarray Sum')
        self.assertContains(self.client.get(list_url, {'q': 'Subarray'}), 'Maximum Subarray Sum')

        # Cross-contest scoping returns 404
        wrong_edit_url = reverse('problem_edit', args=[self.other_contest.pk, problem.pk])
        self.assertEqual(self.client.get(wrong_edit_url).status_code, 404)

        # Edit problem
        edit_url = reverse('problem_edit', args=[self.contest.pk, problem.pk])
        self.assertEqual(self.client.get(edit_url).status_code, 200)
        edit_res = self.client.post(edit_url, data={
            'order': '1',
            'title': 'Maximum Subarray Sum Updated',
            'slug': 'max-subarray-updated',
            'difficulty': 'hard',
            'time_limit_ms': '2500',
            'memory_limit_mb': '512',
            'description': '<p>Updated problem statement.</p>',
            'input_format': 'Updated input format.',
            'output_format': 'Updated output format.',
            'constraints': '1 <= N <= 2*10^5',
            'explanation': 'Updated explanation.',
        })
        self.assertEqual(edit_res.status_code, 302)
        problem.refresh_from_db()
        self.assertEqual(problem.title, 'Maximum Subarray Sum Updated')
        self.assertEqual(problem.slug, 'max-subarray-updated')
        self.assertEqual(problem.difficulty, 'hard')
        self.assertEqual(problem.memory_limit_mb, 512)

        # Delete confirmation shows test case impact, POST deletes
        delete_url = reverse('problem_delete', args=[self.contest.pk, problem.pk])
        del_get = self.client.get(delete_url)
        self.assertEqual(del_get.status_code, 200)
        self.assertContains(del_get, 'Attached Test Cases')
        self.assertEqual(del_get.context['test_case_count'], 2)

        del_post = self.client.post(delete_url)
        self.assertEqual(del_post.status_code, 302)
        self.assertFalse(Problem.objects.filter(pk=problem.pk).exists())

    def test_problem_form_validates_limits_and_contest_unique_slug(self):
        """ProblemManageForm validates positive limits and contest-scoped slug uniqueness."""
        Problem.objects.create(
            contest=self.contest,
            order=1,
            title='Binary Search',
            slug='binary-search',
            description='<p>Search sorted array.</p>',
        )
        self.client.login(username='problem_coord', password='CoordPassword123!')

        # Duplicate slug in same contest is rejected
        dup_res = self.client.post(reverse('problem_create', args=[self.contest.pk]), data={
            'order': '0',
            'title': 'Another Binary Search',
            'slug': 'binary-search',
            'difficulty': 'easy',
            'time_limit_ms': '50',
            'memory_limit_mb': '8',
            'description': '<p>Desc</p>',
        })
        self.assertEqual(dup_res.status_code, 200)
        errors = dup_res.context['form'].errors
        self.assertIn('slug', errors)
        self.assertIn('order', errors)
        self.assertIn('time_limit_ms', errors)
        self.assertIn('memory_limit_mb', errors)

        # Same slug in a different contest is allowed
        other_res = self.client.post(reverse('problem_create', args=[self.other_contest.pk]), data={
            'order': '1',
            'title': 'Binary Search',
            'slug': 'binary-search',
            'difficulty': 'easy',
            'time_limit_ms': '1000',
            'memory_limit_mb': '128',
            'description': '<p>Search sorted array.</p>',
        })
        self.assertEqual(other_res.status_code, 302)
        self.assertTrue(Problem.objects.filter(contest=self.other_contest, slug='binary-search').exists())


class DynamicTestCaseManagementTests(_IsolatedProblemsRootMixin, TestCase):
    def setUp(self):
        self.client = Client()
        self.staff_user = User.objects.create_user(
            username='tc_coord',
            email='tccoord@tce.edu',
            password='CoordPassword123!',
            is_staff=True,
        )
        self.student_user = User.objects.create_user(
            username='student_22C601',
            email='student601@student.tce.edu',
            password='StudentPassword123!',
            is_staff=False,
        )
        self.contest = Contest.objects.create(
            Contest_Name='Autumn Challenge',
            Contest_State=True,
            is_internal=True,
            created_by=self.staff_user,
        )
        self.problem = Problem.objects.create(
            contest=self.contest,
            order=1,
            title='Sum of Two Numbers',
            difficulty='easy',
            description='<p>Given two integers A and B, print their sum.</p>',
            input_format='Two space-separated integers A and B.',
            output_format='Single integer A + B.',
            time_limit_ms=1000,
            memory_limit_mb=128,
        )

    def test_test_case_portal_access_control(self):
        """Only authenticated staff can access Manage Test Cases, Edit, Delete, and Preview routes."""
        tc = ContestTestCase.objects.create(
            problem=self.problem, order=1, input_data='1 2', expected_output='3', is_public=True, marks=1
        )
        protected_urls = [
            reverse('manage_problem_test_cases', args=[self.contest.pk, self.problem.pk]),
            reverse('test_case_edit', args=[self.contest.pk, self.problem.pk, tc.pk]),
            reverse('test_case_delete', args=[self.contest.pk, self.problem.pk, tc.pk]),
            reverse('problem_preview', args=[self.contest.pk, self.problem.pk]),
        ]
        for url in protected_urls:
            anon_res = self.client.get(url)
            self.assertEqual(anon_res.status_code, 302)
            self.assertIn('/sign-in/', anon_res.url)

        self.client.login(username='student_22C601', password='StudentPassword123!')
        for url in protected_urls:
            student_res = self.client.get(url)
            self.assertEqual(student_res.status_code, 302)
            self.assertEqual(student_res.url, reverse('dashboard'))

    def test_add_edit_delete_renumbering_and_init_yml_sync(self):
        """Verify adding, editing only target files, deleting case 3 of 10 with safe renumbering, and zero/negative marks."""
        self.client.login(username='tc_coord', password='CoordPassword123!')
        manage_url = reverse('manage_problem_test_cases', args=[self.contest.pk, self.problem.pk])
        pdir = get_problem_dir(self.problem)
        self.assertTrue((pdir / 'init.yml').exists())

        # Create 10 cases: cases 1..3 Public (marks 0, 1, 2), cases 4..10 Hidden (marks 3 each)
        sample_cases = [
            ('0 0\r\n', '0', 0, 'True'),
            ('5 10', '15', 1, 'True'),
            ('10 20', '30', 2, 'True'),
        ] + [
            (f'{i} {i * 2}', f'{i * 3}', 3, 'False')
            for i in range(4, 11)
        ]
        for idx, (inp, out, marks, is_pub) in enumerate(sample_cases, start=1):
            get_res = self.client.get(manage_url)
            self.assertEqual(get_res.context['next_case_number'], idx)
            post_res = self.client.post(manage_url, {
                'action': 'add_case',
                'input_data': inp,
                'expected_output': out,
                'marks': str(marks),
                'is_public': is_pub,
            })
            self.assertEqual(post_res.status_code, 302)
            self.assertEqual((pdir / f'{idx}.in').read_text(encoding='utf-8'), inp.replace('\r\n', '\n'))
            self.assertEqual((pdir / f'{idx}.out').read_text(encoding='utf-8'), out)

        meta = parse_init_yml(pdir / 'init.yml')
        self.assertEqual(meta['total_test_cases'], 10)
        self.assertEqual(meta['public_test_cases'], 3)
        self.assertEqual(meta['hidden_test_cases'], 7)
        self.assertEqual(meta['total_marks'], 24)
        self.assertEqual(len(meta['test_cases']), 10)

        # Confirm UI table omits legacy Type column
        table_res = self.client.get(manage_url)
        self.assertContains(table_res, '0 0')
        self.assertNotContains(table_res, '<th>Type</th>', html=False)

        # Validation rejects negative marks and >10 cases
        neg_res = self.client.post(manage_url, {
            'action': 'add_case',
            'input_data': '1 1',
            'expected_output': '2',
            'marks': '-5',
            'is_public': 'False',
        })
        self.assertEqual(neg_res.status_code, 200)
        self.assertIn('marks', neg_res.context['form'].errors)

        # Edit Case 3: only 3.in, 3.out, and init.yml change (other files stay untouched)
        case_1_mtime_before = (pdir / '1.in').stat().st_mtime_ns
        case_4_mtime_before = (pdir / '4.in').stat().st_mtime_ns
        case3 = ContestTestCase.objects.get(problem=self.problem, order=3)
        edit_url = reverse('test_case_edit', args=[self.contest.pk, self.problem.pk, case3.pk])
        edit_res = self.client.post(edit_url, {
            'input_data': '100 250',
            'expected_output': '350',
            'marks': '5',
            'is_public': 'True',
        })
        self.assertEqual(edit_res.status_code, 302)
        self.assertEqual((pdir / '3.in').read_text(encoding='utf-8'), '100 250')
        self.assertEqual((pdir / '3.out').read_text(encoding='utf-8'), '350')
        self.assertEqual((pdir / '1.in').stat().st_mtime_ns, case_1_mtime_before)
        self.assertEqual((pdir / '4.in').stat().st_mtime_ns, case_4_mtime_before)

        # Delete Case 3 from 10-case problem -> remaining 1..9 cleanly renumbered, 10.in removed
        del_url = reverse('test_case_delete', args=[self.contest.pk, self.problem.pk, case3.pk])
        self.assertEqual(self.client.get(del_url).status_code, 200)
        del_res = self.client.post(del_url)
        self.assertEqual(del_res.status_code, 302)

        self.assertFalse((pdir / '10.in').exists())
        self.assertFalse((pdir / '10.out').exists())
        orders = list(self.problem.test_cases.order_by('order').values_list('order', flat=True))
        self.assertEqual(orders, list(range(1, 10)))
        # Old Case 4 ("4 8" -> "12") must now be 3.in / 3.out without data loss
        self.assertEqual((pdir / '3.in').read_text(encoding='utf-8'), '4 8')
        self.assertEqual((pdir / '3.out').read_text(encoding='utf-8'), '12')
        # Old Case 10 ("10 20" -> "30") must now be 9.in / 9.out
        self.assertEqual((pdir / '9.in').read_text(encoding='utf-8'), '10 20')
        self.assertEqual((pdir / '9.out').read_text(encoding='utf-8'), '30')

        meta_after = parse_init_yml(pdir / 'init.yml')
        self.assertEqual(meta_after['total_test_cases'], 9)
        self.assertEqual(meta_after['public_test_cases'], 2)
        self.assertEqual(meta_after['hidden_test_cases'], 7)
        self.assertEqual(meta_after['total_marks'], 22)

    def test_public_samples_preview_and_execution_mode_visibility(self):
        """Public samples read from disk .in/.out files, exclude hidden data, and enforce Run Code / Run Test / Submit rules."""
        self.client.login(username='tc_coord', password='CoordPassword123!')
        manage_url = reverse('manage_problem_test_cases', args=[self.contest.pk, self.problem.pk])
        self.client.post(manage_url, {
            'action': 'add_case', 'input_data': '5 10', 'expected_output': '15', 'marks': '1', 'is_public': 'True',
        })
        self.client.post(manage_url, {
            'action': 'add_case', 'input_data': '-99 4', 'expected_output': '-95', 'marks': '4', 'is_public': 'False',
        })

        # Problem preview displays public samples cleanly and never leaks hidden I/O
        preview_url = reverse('problem_preview', args=[self.contest.pk, self.problem.pk])
        preview_res = self.client.get(preview_url)
        self.assertEqual(preview_res.status_code, 200)
        self.assertContains(preview_res, 'Sample Input')
        self.assertContains(preview_res, '5 10')
        self.assertContains(preview_res, '15')
        self.assertNotContains(preview_res, '-99 4')
        self.assertNotContains(preview_res, '-95')

        # Edit public case -> preview sample updates immediately from 1.in/1.out
        pub_tc = ContestTestCase.objects.get(problem=self.problem, order=1)
        self.client.post(reverse('test_case_edit', args=[self.contest.pk, self.problem.pk, pub_tc.pk]), {
            'input_data': '12 8',
            'expected_output': '20',
            'marks': '1',
            'is_public': 'True',
        })
        self.assertEqual(get_problem_sample_cases(self.problem)[0]['input_data'], '12 8')
        preview_res2 = self.client.get(preview_url)
        self.assertContains(preview_res2, '12 8')
        self.assertNotContains(preview_res2, '5 10')

        # Execution mode checks
        self.assertEqual([c['case'] for c in get_execution_test_cases(self.problem, 'run_code')], [1])
        self.assertEqual([c['case'] for c in get_execution_test_cases(self.problem, 'run_test')], [1, 2])
        self.assertEqual([c['case'] for c in get_execution_test_cases(self.problem, 'submit')], [1, 2])

        # Evaluate partial score (case 1 passes 1pt, case 2 fails 0pt) & verify hidden I/O stays masked
        run_code_res = evaluate_execution_outputs(self.problem, {1: '20'}, mode='run_code')
        self.assertEqual(run_code_res['passed_count'], 1)
        self.assertEqual(run_code_res['results'][0]['input_data'], '12 8')

        run_test_res = evaluate_execution_outputs(self.problem, {1: '20', 2: '-95'}, mode='run_test')
        self.assertEqual(run_test_res['passed_count'], 2)
        self.assertIsNone(run_test_res['results'][1]['input_data'])
        self.assertIsNone(run_test_res['results'][1]['expected_output'])

        submit_res = evaluate_execution_outputs(self.problem, {1: '20', 2: 'wrong'}, mode='submit')
        self.assertEqual(submit_res['total_score'], 1)
        self.assertEqual(submit_res['max_score'], 5)
        self.assertEqual(submit_res['results'][0]['marks_awarded'], 1)
        self.assertEqual(submit_res['results'][1]['marks_awarded'], 0)
        self.assertIsNone(submit_res['results'][1]['input_data'])
        self.assertIsNone(submit_res['results'][1]['expected_output'])

    def test_bulk_csv_upload_and_slug_rename_and_delete_cleanup(self):
        """CSV bulk import creates .in/.out + init.yml; problem slug rename moves directory; delete cleans folder."""
        self.client.login(username='tc_coord', password='CoordPassword123!')
        manage_url = reverse('manage_problem_test_cases', args=[self.contest.pk, self.problem.pk])

        # Download sample CSV
        sample_res = self.client.get(reverse('download_testcase_csv_sample', args=[self.contest.pk, self.problem.pk]))
        self.assertEqual(sample_res.status_code, 200)
        self.assertIn('expected_output', sample_res.content.decode('utf-8'))

        csv_body = "input,expected_output,marks,visibility\n1 2,3,1,public\n4 5,9,2,hidden\n-1 1,0,3,hidden\n"
        uploaded = SimpleUploadedFile('cases.csv', csv_body.encode('utf-8'), content_type='text/csv')
        res = self.client.post(manage_url, {
            'action': 'import_csv',
            'csv_file': uploaded,
        })
        self.assertEqual(res.status_code, 302)
        pdir = get_problem_dir(self.problem)
        self.assertEqual((pdir / '2.in').read_text(encoding='utf-8'), '4 5')
        self.assertEqual(parse_init_yml(pdir / 'init.yml')['total_marks'], 6)

        # Reject invalid CSV (exceeding public limit)
        bad_csv = "input,expected_output,marks,visibility\n1,1,1,public\n2,2,1,public\n3,3,1,public\n"
        bad_upload = SimpleUploadedFile('bad.csv', bad_csv.encode('utf-8'), content_type='text/csv')
        bad_res = self.client.post(manage_url, {'action': 'import_csv', 'csv_file': bad_upload})
        self.assertEqual(bad_res.status_code, 200)
        self.assertEqual(self.problem.test_cases.count(), 3)

        # Rename slug moves folder cleanly
        old_dir = pdir
        self.problem.slug = 'sum-of-two-numbers-v2'
        self.problem.save()
        new_dir = get_problem_dir(self.problem)
        self.assertFalse(old_dir.exists())
        self.assertTrue((new_dir / '1.in').exists())
        self.assertTrue((new_dir / 'init.yml').exists())

        # Deleting problem removes directory cleanly
        self.problem.delete()
        self.assertFalse(new_dir.exists())


class ProblemSelectAndConfigureTests(_IsolatedProblemsRootMixin, TestCase):
    def setUp(self):
        self.client = Client()
        self.staff_user = User.objects.create_user(
            username='cfg_coord',
            email='cfgcoord@tce.edu',
            password='CoordPassword123!',
            is_staff=True,
        )
        self.student_user = User.objects.create_user(
            username='student_22C701',
            email='student701@student.tce.edu',
            password='StudentPassword123!',
            is_staff=False,
        )
        self.source_contest = Contest.objects.create(
            Contest_Name='Archive Contest 2026',
            Contest_State=True,
            is_internal=True,
            created_by=self.staff_user,
        )
        self.target_contest = Contest.objects.create(
            Contest_Name='December Contest 2026',
            Contest_State=True,
            is_internal=True,
            allowed_languages='python,cpp',
            created_by=self.staff_user,
        )
        self.source_problem = Problem.objects.create(
            contest=self.source_contest,
            order=1,
            title='Factorial of a Number',
            difficulty='easy',
            description='<p>Compute N factorial.</p>',
            input_format='Single integer N',
            output_format='Integer N!',
            constraints='0 <= N <= 12',
            time_limit_ms=1500,
            memory_limit_mb=128,
        )
        ContestTestCase.objects.create(
            problem=self.source_problem, order=1, input_data='5', expected_output='120', is_public=True, marks=2
        )
        ContestTestCase.objects.create(
            problem=self.source_problem, order=2, input_data='0', expected_output='1', is_public=False, marks=3
        )
        ProblemStarterCode.objects.create(
            problem=self.source_problem, language='python', starter_code='def fact(n):\n    pass\n'
        )
        self.target_prob_one = Problem.objects.create(
            contest=self.target_contest,
            order=1,
            title='Warmup Echo',
            difficulty='easy',
            description='<p>Print input.</p>',
        )

    def test_select_and_import_existing_problem_and_configure_options(self):
        """Coordinators can import an existing problem into a contest and configure order, visibility, limits, and starter code."""
        self.client.login(username='cfg_coord', password='CoordPassword123!')

        # Edit Contest page includes both problem switcher and existing-problem selector
        contest_edit_res = self.client.get(reverse('contest_edit', args=[self.target_contest.pk]))
        self.assertEqual(contest_edit_res.status_code, 200)
        self.assertContains(contest_edit_res, 'Select &amp; Configure Contest Problems')
        self.assertContains(contest_edit_res, 'Factorial of a Number')

        # Import source_problem into target_contest
        import_url = reverse('problem_import', args=[self.target_contest.pk])
        import_res = self.client.post(import_url, {
            'source_problem': str(self.source_problem.pk),
            'is_active': 'on',
        })
        self.assertEqual(import_res.status_code, 302)

        cloned = Problem.objects.get(contest=self.target_contest, title='Factorial of a Number')
        self.assertEqual(import_res.url, reverse('problem_configure', args=[self.target_contest.pk, cloned.pk]))
        self.assertEqual(cloned.order, 2)
        self.assertNotEqual(cloned.folder_name, self.source_problem.folder_name)
        self.assertEqual(cloned.test_cases.count(), 2)
        self.assertEqual(cloned.total_marks, 5)
        self.assertEqual(cloned.starter_codes.get(language='python').starter_code, 'def fact(n):\n    pass\n')

        cloned_dir = get_problem_dir(cloned)
        self.assertEqual((cloned_dir / '1.in').read_text(encoding='utf-8'), '5')
        self.assertEqual((cloned_dir / '2.out').read_text(encoding='utf-8'), '1')

        # Configure options on cloned problem: update order, disable is_active, tune limits & starter code
        cfg_url = reverse('problem_configure', args=[self.target_contest.pk, cloned.pk])
        cfg_res = self.client.post(cfg_url, {
            'order': '3',
            'difficulty': 'medium',
            'time_limit_ms': '3000',
            'memory_limit_mb': '512',
            # is_active omitted -> False
            'starter_python': 'n = int(input())\nprint(n)\n',
            'starter_cpp': '#include <iostream>\nint main() { return 0; }\n',
            'starter_c': '',
            'starter_java': '',
        })
        self.assertEqual(cfg_res.status_code, 302)

        cloned.refresh_from_db()
        self.assertEqual(cloned.order, 3)
        self.assertFalse(cloned.is_active)
        self.assertEqual(cloned.difficulty, 'medium')
        self.assertEqual(cloned.time_limit_ms, 3000)
        self.assertEqual(cloned.memory_limit_mb, 512)
        self.assertEqual(cloned.starter_codes.count(), 2)
        self.assertEqual(cloned.starter_codes.get(language='python').starter_code, 'n = int(input())\nprint(n)\n')
        self.assertTrue(cloned.starter_codes.filter(language='cpp').exists())

        cloned_meta = parse_init_yml(cloned_dir / 'init.yml')
        self.assertFalse(cloned_meta['is_active'])
        self.assertEqual(cloned_meta['time_limit_ms'], 3000)
        self.assertEqual(cloned_meta['memory_limit_mb'], 512)

        # Ensure source problem in Archive Contest remained completely untouched
        self.source_problem.refresh_from_db()
        self.assertTrue(self.source_problem.is_active)
        self.assertEqual(self.source_problem.time_limit_ms, 1500)
        self.assertEqual(
            self.source_problem.starter_codes.get(language='python').starter_code,
            'def fact(n):\n    pass\n',
        )

    def test_problem_switcher_and_empty_contest_configure_redirect(self):
        """Contest problem configure selector switches between contest problems and protects non-staff."""
        switch_url = reverse('contest_problem_configure', args=[self.target_contest.pk])

        # Non-staff cannot access configure or import endpoints
        self.client.login(username='student_22C701', password='StudentPassword123!')
        self.assertEqual(self.client.get(switch_url).url, reverse('dashboard'))
        self.assertEqual(
            self.client.post(reverse('problem_import', args=[self.target_contest.pk]), {}).url,
            reverse('dashboard'),
        )

        # Staff can switch to selected problem cleanly
        self.client.login(username='cfg_coord', password='CoordPassword123!')
        res = self.client.get(switch_url, {'problem': str(self.target_prob_one.pk)})
        self.assertEqual(res.status_code, 302)
        self.assertEqual(
            res.url,
            reverse('problem_configure', args=[self.target_contest.pk, self.target_prob_one.pk]),
        )

        # Empty contest gracefully redirects to manage_contest_problems
        empty_contest = Contest.objects.create(Contest_Name='Empty Contest', Contest_State=True, is_internal=True)
        empty_res = self.client.get(reverse('contest_problem_configure', args=[empty_contest.pk]))
        self.assertEqual(empty_res.status_code, 302)
        self.assertEqual(empty_res.url, reverse('manage_contest_problems', args=[empty_contest.pk]))


class EventManagementTests(TestCase):
    """Verify coordinator Manage Events CRUD, participant isolation, and Event vs Contest separation."""

    def setUp(self):
        from django.contrib.auth import get_user_model

        User = get_user_model()
        self.coordinator = User.objects.create_user(
            username='evt_coord',
            email='evt_coord@example.com',
            password='CoordPassword123!',
            is_staff=True,
        )
        self.superuser = User.objects.create_superuser(
            username='evt_admin',
            email='evt_admin@example.com',
            password='AdminPassword123!',
        )
        self.student = User.objects.create_user(
            username='evt_student',
            email='evt_student@example.com',
            password='StudentPassword123!',
            is_staff=False,
        )

    def test_manage_events_access_control(self):
        from event.models import Event

        evt = Event.objects.create(
            Event_Name='Access Check Event',
            Event_State=True,
            Event_Date=timezone.now(),
        )

        # Anonymous users are redirected to login
        for url in [
            reverse('manage_events'),
            reverse('event_create'),
            reverse('event_participants', args=[evt.pk]),
        ]:
            res = self.client.get(url)
            self.assertEqual(res.status_code, 302)
            self.assertIn('/sign-in/', res.url)

        # Non-staff students are redirected away from coordinator views
        self.client.login(username='evt_student', password='StudentPassword123!')
        for url in [
            reverse('manage_events'),
            reverse('event_create'),
            reverse('event_participants', args=[evt.pk]),
        ]:
            res = self.client.get(url)
            self.assertEqual(res.status_code, 302)
            self.assertEqual(res.url, reverse('dashboard'))

        # Staff coordinators have full portal access
        self.client.login(username='evt_coord', password='CoordPassword123!')
        for url in [
            reverse('manage_events'),
            reverse('event_create'),
            reverse('event_participants', args=[evt.pk]),
        ]:
            res = self.client.get(url)
            self.assertEqual(res.status_code, 200)

    def test_coordinator_create_edit_and_delete_event(self):
        from event.models import Event
        from registration.models import Registration

        self.client.login(username='evt_coord', password='CoordPassword123!')

        # Create active event via Manage Events portal (leaving GForm blank to use portal registration)
        create_res = self.client.post(
            reverse('event_create'),
            {
                'Event_Name': 'AI Coding Workshop',
                'Event_State': 'on',
                'Event_Date': '2026-12-30',
                'start_time': '09:30',
                'end_time': '12:00',
                'venue': 'CSE Main Lab',
                'Event_Link': '',
                'Event_Description': 'Introductory AI coding workshop',
                'Event_Rich_Description': 'Detailed workshop agenda and prerequisites.',
                'additional_details': 'Speakers: Club Mentors',
            },
        )
        self.assertEqual(create_res.status_code, 302)
        self.assertEqual(create_res.url, reverse('manage_events'))

        evt = Event.objects.get(Event_Name='AI Coding Workshop')

        # Manage Events filters and search work, and public /events/ shows Manage Events for staff
        list_active = self.client.get(reverse('manage_events'), {'status': 'active', 'q': 'Workshop'})
        self.assertEqual(list_active.status_code, 200)
        self.assertContains(list_active, 'AI Coding Workshop')

        list_closed = self.client.get(reverse('manage_events'), {'status': 'closed'})
        self.assertEqual(list_closed.status_code, 200)
        self.assertNotContains(list_closed, 'AI Coding Workshop')

        events_page = self.client.get(reverse('events'))
        self.assertEqual(events_page.status_code, 200)
        self.assertContains(events_page, 'AI Coding Workshop')
        self.assertContains(events_page, reverse('manage_events'))

        # Student registers via ?event=<id>
        self.client.login(username='evt_student', password='StudentPassword123!')
        reg_get = self.client.get(reverse('Event_Registration'), {'event': str(evt.pk)})
        self.assertEqual(reg_get.status_code, 200)
        self.assertEqual(reg_get.context['selected_event'], evt)

        reg_post = self.client.post(
            reverse('Event_Registration'),
            {
                'event': evt.pk,
                'Event_Name': evt.Event_Name,
                'Name': 'Ada Lovelace',
                'Reg_No': '25C001',
                'Email_id': 'ada@student.tce.edu',
                'Phone_No': '9876543210',
                'Department': 'Computer Science and Engineering',
            },
        )
        self.assertEqual(reg_post.status_code, 302)
        self.assertEqual(Registration.objects.filter(event=evt).count(), 1)
        reg = Registration.objects.get(event=evt, Reg_No='25C001')
        self.assertEqual(reg.Event_Name, 'AI Coding Workshop')
        self.assertIsNone(reg.contest)

        # Duplicate registration for the same student and event is blocked
        dup_post = self.client.post(
            reverse('Event_Registration'),
            {
                'event': evt.pk,
                'Event_Name': evt.Event_Name,
                'Name': 'Ada Lovelace',
                'Reg_No': '25C001',
                'Email_id': 'ada@student.tce.edu',
                'Phone_No': '9876543210',
                'Department': 'Computer Science and Engineering',
            },
        )
        self.assertEqual(Registration.objects.filter(event=evt, Reg_No='25C001').count(), 1)
        self.assertNotEqual(dup_post.status_code, 500)

        # Closed event registration is rejected
        closed_evt = Event.objects.create(
            Event_Name='Archived Summit',
            Event_State=False,
            Event_Date=timezone.now(),
        )
        closed_post = self.client.post(
            reverse('Event_Registration'),
            {
                'event': closed_evt.pk,
                'Event_Name': closed_evt.Event_Name,
                'Name': 'Grace Hopper',
                'Reg_No': '25C002',
                'Email_id': 'grace@student.tce.edu',
                'Phone_No': '9876543211',
                'Department': 'Computer Science and Engineering',
            },
        )
        self.assertEqual(Registration.objects.filter(Reg_No='25C002').count(), 0)
        self.assertNotEqual(closed_post.status_code, 302)

        # Coordinator renames the event -> Registration.Event_Name syncs
        self.client.login(username='evt_coord', password='CoordPassword123!')
        edit_res = self.client.post(
            reverse('event_edit', args=[evt.pk]),
            {
                'Event_Name': 'AI Coding Workshop Updated',
                'Event_State': 'on',
                'Event_Date': '2026-12-30',
                'start_time': '10:00',
                'end_time': '13:00',
                'venue': 'CSE Main Lab',
                'Event_Link': '',
                'Event_Description': 'Updated description',
                'Event_Rich_Description': 'Updated rich agenda',
                'additional_details': 'Updated instructions',
            },
        )
        self.assertEqual(edit_res.status_code, 302)
        evt.refresh_from_db()
        reg.refresh_from_db()
        self.assertEqual(evt.Event_Name, 'AI Coding Workshop Updated')
        self.assertEqual(reg.Event_Name, 'AI Coding Workshop Updated')
        self.assertEqual(reg.event_id, evt.pk)

        # Coordinator deletes event via confirmation view -> Event deleted, Registration preserved
        del_get = self.client.get(reverse('event_delete', args=[evt.pk]))
        self.assertEqual(del_get.status_code, 200)
        self.assertContains(del_get, 'AI Coding Workshop Updated')

        del_post = self.client.post(reverse('event_delete', args=[evt.pk]))
        self.assertEqual(del_post.status_code, 302)
        self.assertEqual(del_post.url, reverse('manage_events'))
        self.assertFalse(Event.objects.filter(pk=evt.pk).exists())

        reg.refresh_from_db()
        self.assertIsNone(reg.event)
        self.assertEqual(reg.Event_Name, 'AI Coding Workshop Updated')

    def test_event_participants_isolation_attendance_csv_and_admin_sync(self):
        from django.contrib import admin
        from django.test import RequestFactory
        from event.models import Event
        from registration.models import Registration

        evt = Event.objects.create(
            Event_Name='Cloud Bootcamp',
            Event_State=True,
            Event_Date=timezone.now(),
        )
        contest = Contest.objects.create(
            Contest_Name='Cloud Bootcamp',
            Contest_State=True,
            is_internal=True,
        )

        event_reg = Registration.objects.create(
            Name='Student One',
            Reg_No='25C010',
            Email_id='s1@student.tce.edu',
            Phone_No='9000000010',
            Department='Computer Science and Engineering',
            Event_Name=evt.Event_Name,
            event=evt,
            Attendance=False,
        )
        formula_reg = Registration.objects.create(
            Name='=cmd|calc',
            Reg_No='25C011',
            Email_id='s2@student.tce.edu',
            Phone_No='9000000011',
            Department='Information Technology',
            Event_Name=evt.Event_Name,
            event=evt,
            Attendance=False,
        )
        contest_reg = Registration.objects.create(
            Name='Contest Only Participant',
            Reg_No='25C999',
            Email_id='racer@student.tce.edu',
            Phone_No='9000000999',
            Department='Computer Science and Engineering',
            Event_Name=contest.Contest_Name,
            contest=contest,
            Attendance=False,
        )

        self.client.login(username='evt_coord', password='CoordPassword123!')

        # Event participants view strictly excludes contest registrations even with matching names
        participants_res = self.client.get(reverse('event_participants', args=[evt.pk]))
        self.assertEqual(participants_res.status_code, 200)
        self.assertContains(participants_res, 'Student One')
        self.assertNotContains(participants_res, 'Contest Only Participant')

        # Contest participants view likewise excludes event registrations
        contest_part_res = self.client.get(reverse('contest_participants', args=[contest.pk]))
        self.assertEqual(contest_part_res.status_code, 200)
        self.assertContains(contest_part_res, 'Contest Only Participant')
        self.assertNotContains(contest_part_res, 'Student One')

        # Filter by pending/attended and search query
        pending_res = self.client.get(reverse('event_participants', args=[evt.pk]), {'attendance': 'pending', 'q': '25C010'})
        self.assertContains(pending_res, 'Student One')
        self.assertNotContains(pending_res, '=cmd|calc')

        attended_before = self.client.get(reverse('event_participants', args=[evt.pk]), {'attendance': 'attended'})
        self.assertNotContains(attended_before, 'Student One')

        # Toggle attendance generates Certificate_No and sets Attendance=True
        toggle_res = self.client.post(
            reverse('toggle_event_participant_attendance', args=[evt.pk, event_reg.pk])
        )
        self.assertEqual(toggle_res.status_code, 302)
        event_reg.refresh_from_db()
        self.assertTrue(event_reg.Attendance)
        self.assertTrue(bool(event_reg.Certificate_No))

        attended_after = self.client.get(reverse('event_participants', args=[evt.pk]), {'attendance': 'attended'})
        self.assertContains(attended_after, 'Student One')

        # CSV export sanitizes formula prefixes and excludes contest participants
        csv_res = self.client.get(reverse('export_event_participants_csv', args=[evt.pk]))
        self.assertEqual(csv_res.status_code, 200)
        self.assertIn('text/csv', csv_res['Content-Type'])
        csv_body = csv_res.content.decode('utf-8')
        self.assertIn("'=cmd|calc", csv_body)
        self.assertIn('Student One', csv_body)
        self.assertNotIn('Contest Only Participant', csv_body)

        # Django Admin Event change page loads cleanly and save_model syncs linked Event_Name
        self.client.login(username='evt_admin', password='AdminPassword123!')
        admin_get = self.client.get(reverse('admin:event_event_change', args=[evt.pk]))
        self.assertEqual(admin_get.status_code, 200)

        rf = RequestFactory()
        admin_req = rf.post(reverse('admin:event_event_change', args=[evt.pk]))
        admin_req.user = self.superuser
        evt.Event_Name = 'Cloud Bootcamp Admin Renamed'
        admin.site._registry[Event].save_model(admin_req, evt, form=None, change=True)

        event_reg.refresh_from_db()
        formula_reg.refresh_from_db()
        contest_reg.refresh_from_db()
        self.assertEqual(event_reg.Event_Name, 'Cloud Bootcamp Admin Renamed')
        self.assertEqual(formula_reg.Event_Name, 'Cloud Bootcamp Admin Renamed')
        self.assertEqual(contest_reg.Event_Name, 'Cloud Bootcamp')

    def test_event_schedule_venue_poster_upload_and_gform_option_a(self):
        import io
        from pathlib import Path
        from PIL import Image
        from django.core.files.uploadedfile import SimpleUploadedFile
        from event.models import Event

        def _make_png_file(name):
            buf = io.BytesIO()
            Image.new('RGB', (16, 16), color=(124, 4, 27)).save(buf, format='PNG')
            return SimpleUploadedFile(name, buf.getvalue(), content_type='image/png')

        tmp_media_dir = tempfile.mkdtemp(prefix='agc_test_media_')
        try:
            with override_settings(MEDIA_ROOT=tmp_media_dir):
                self.client.login(username='evt_coord', password='CoordPassword123!')

                # Invalid time range (end_time <= start_time) is rejected
                invalid_res = self.client.post(
                    reverse('event_create'),
                    {
                        'Event_Name': 'Invalid Time Event',
                        'Event_State': 'on',
                        'Event_Date': '2026-12-30',
                        'start_time': '14:00',
                        'end_time': '13:00',
                        'venue': 'Auditorium',
                    },
                )
                self.assertEqual(invalid_res.status_code, 200)
                self.assertContains(invalid_res, 'End time must be after start time.')
                self.assertFalse(Event.objects.filter(Event_Name='Invalid Time Event').exists())

                # Meeting link (Google Meet) is rejected in Create Event & model validation
                gmeet_res = self.client.post(
                    reverse('event_create'),
                    {
                        'Event_Name': 'Blocked Meet Event',
                        'Event_State': 'on',
                        'Event_Date': '2026-12-30',
                        'start_time': '10:00',
                        'Event_Link': 'https://meet.google.com/abc-defg-hij',
                    },
                )
                self.assertEqual(gmeet_res.status_code, 200)
                self.assertContains(gmeet_res, 'not a meeting link')
                self.assertFalse(Event.objects.filter(Event_Name='Blocked Meet Event').exists())

                # Create GForm event with normal cover image URL + device poster upload + venue + time range + additional details
                poster1 = _make_png_file('poster_v1.png')
                create_res = self.client.post(
                    reverse('event_create'),
                    {
                        'Event_Name': 'GenAI Hands-On Day',
                        'Event_State': 'on',
                        'Event_Date': '2026-12-30',
                        'start_time': '10:00',
                        'end_time': '12:30',
                        'venue': 'CSE Seminar Hall',
                        'Event_Link': 'https://forms.gle/tce-ai-bootcamp',
                        'Event_Poster': 'https://images.unsplash.com/photo-1517694712202-14dd9538aa97?w=600',
                        'Event_Description': 'Hands-on LLM and RAG session.',
                        'Event_Rich_Description': '<p>Full architecture walkthrough.</p>',
                        'additional_details': 'Bring a charged laptop.',
                        'poster_image': poster1,
                    },
                )
                self.assertEqual(create_res.status_code, 302)
                gform_evt = Event.objects.get(Event_Name='GenAI Hands-On Day')
                self.assertEqual(gform_evt.venue, 'CSE Seminar Hall')
                self.assertEqual(gform_evt.formatted_time_range, '10:00 AM – 12:30 PM')
                self.assertEqual(
                    gform_evt.cover_image_url,
                    'https://images.unsplash.com/photo-1517694712202-14dd9538aa97?w=600',
                )
                self.assertTrue(bool(gform_evt.poster_image.name))
                old_poster_path = Path(tmp_media_dir) / gform_evt.poster_image.name
                self.assertTrue(old_poster_path.exists())

                # Legacy event with a Google Meet link in DB must NOT send Register to Google Meet
                legacy_evt = Event.objects.create(
                    Event_Name='Algo Club Meetup',
                    Event_State=True,
                    venue='CSE Lab 2',
                    Event_Link='https://meet.google.com/legacy-room',
                )

                # User /events/ shows cover image at top, Poster button modal for uploaded poster, Details modal, GForm Register, and no Google Meet link
                events_res = self.client.get(reverse('events'))
                self.assertEqual(events_res.status_code, 200)
                self.assertContains(events_res, 'GenAI Hands-On Day')
                self.assertContains(events_res, '10:00 AM – 12:30 PM')
                self.assertContains(events_res, 'CSE Seminar Hall')
                self.assertContains(events_res, 'Hands-on LLM and RAG session.')
                self.assertContains(events_res, 'Full architecture walkthrough.')
                self.assertContains(events_res, 'Bring a charged laptop.')
                self.assertContains(events_res, 'https://images.unsplash.com/photo-1517694712202-14dd9538aa97?w=600')
                self.assertContains(events_res, f'#posterModal{gform_evt.id}')
                self.assertContains(events_res, f'#detailsModal{gform_evt.id}')
                self.assertContains(events_res, gform_evt.poster_url)
                self.assertContains(events_res, 'https://forms.gle/tce-ai-bootcamp')
                self.assertContains(events_res, f"{reverse('Event_Registration')}?event={legacy_evt.id}")
                self.assertNotContains(events_res, f'#posterModal{legacy_evt.id}')
                self.assertNotContains(events_res, 'https://meet.google.com/legacy-room')
                self.assertNotContains(events_res, 'Join Link')
                self.assertNotContains(events_res, 'Event Registration Form')

                # Replace poster image removes old file cleanly
                poster2 = _make_png_file('poster_v2.png')
                edit_res = self.client.post(
                    reverse('event_edit', args=[gform_evt.pk]),
                    {
                        'Event_Name': 'GenAI Hands-On Day',
                        'Event_State': 'on',
                        'Event_Date': '2026-12-30',
                        'start_time': '10:00',
                        'end_time': '12:30',
                        'venue': 'CSE Seminar Hall',
                        'Event_Link': 'https://forms.gle/tce-ai-bootcamp',
                        'Event_Description': 'Hands-on LLM and RAG session.',
                        'Event_Rich_Description': '<p>Full architecture walkthrough.</p>',
                        'additional_details': 'Bring a charged laptop.',
                        'poster_image': poster2,
                    },
                )
                self.assertEqual(edit_res.status_code, 302)
                gform_evt.refresh_from_db()
                new_poster_path = Path(tmp_media_dir) / gform_evt.poster_image.name
                self.assertFalse(old_poster_path.exists())
                self.assertTrue(new_poster_path.exists())

                # Deleting event removes uploaded poster from storage
                del_res = self.client.post(reverse('event_delete', args=[gform_evt.pk]))
                self.assertEqual(del_res.status_code, 302)
                self.assertFalse(new_poster_path.exists())
        finally:
            shutil.rmtree(tmp_media_dir, ignore_errors=True)

    def test_online_and_offline_event_modes(self):
        from event.models import Event

        self.client.login(username='evt_coord', password='CoordPassword123!')

        # Create an Online event -> venue should be cleared and not required
        online_res = self.client.post(
            reverse('event_create'),
            {
                'Event_Name': 'Cloud Architecture Webinar',
                'event_mode': 'online',
                'Event_State': 'on',
                'Event_Date': '2027-01-12',
                'start_time': '18:00',
                'end_time': '19:30',
                'venue': 'Should Be Cleared',
                'Event_Link': 'https://forms.gle/cloud-webinar-reg',
                'Event_Description': 'Live system design and Kubernetes walkthrough.',
            },
        )
        self.assertEqual(online_res.status_code, 302)
        online_evt = Event.objects.get(Event_Name='Cloud Architecture Webinar')
        self.assertEqual(online_evt.event_mode, Event.MODE_ONLINE)
        self.assertTrue(online_evt.is_online)
        self.assertEqual(online_evt.venue, '')

        # Create an Offline event -> keeps venue as before
        offline_res = self.client.post(
            reverse('event_create'),
            {
                'Event_Name': 'On-Campus DSA Workshop',
                'event_mode': 'offline',
                'Event_State': 'on',
                'Event_Date': '2027-01-15',
                'start_time': '10:00',
                'end_time': '12:00',
                'venue': 'Main Auditorium',
                'Event_Description': 'Hands-on problem solving on campus.',
            },
        )
        self.assertEqual(offline_res.status_code, 302)
        offline_evt = Event.objects.get(Event_Name='On-Campus DSA Workshop')
        self.assertEqual(offline_evt.event_mode, Event.MODE_OFFLINE)
        self.assertFalse(offline_evt.is_online)
        self.assertEqual(offline_evt.venue, 'Main Auditorium')

        # Public /events/ shows Online and Offline badges alongside Upcoming, and hides venue for online event
        events_res = self.client.get(reverse('events'))
        self.assertEqual(events_res.status_code, 200)
        self.assertContains(events_res, 'badge-online')
        self.assertContains(events_res, 'Online')
        self.assertContains(events_res, 'badge-offline')
        self.assertContains(events_res, 'Offline')
        self.assertContains(events_res, 'Main Auditorium')
        self.assertNotContains(events_res, 'Should Be Cleared')

        # Admin event add page loads with event_mode selector and venue toggle script
        self.client.login(username='evt_admin', password='AdminPassword123!')
        admin_add = self.client.get(reverse('admin:event_event_add'))
        self.assertEqual(admin_add.status_code, 200)
        self.assertContains(admin_add, 'id_event_mode')
        self.assertContains(admin_add, 'toggleAdminVenue')

    def test_event_participants_csv_import_from_google_form(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from event.models import Event
        from registration.models import Registration

        evt = Event.objects.create(
            Event_Name='Django GForm Workshop',
            Event_State=True,
            Event_Link='https://forms.gle/django-ws',
            Event_Date=timezone.now(),
        )
        Registration.objects.create(
            Name='Existing Student',
            Reg_No='25C001',
            Email_id='existing@student.tce.edu',
            Department='Computer Science and Engineering',
            Event_Name=evt.Event_Name,
            event=evt,
        )

        self.client.login(username='evt_coord', password='CoordPassword123!')

        # Download sample CSV works
        sample_res = self.client.get(reverse('download_event_participants_csv_sample', args=[evt.pk]))
        self.assertEqual(sample_res.status_code, 200)
        self.assertIn('text/csv', sample_res['Content-Type'])
        self.assertIn('Name,Reg_No,Department,Email_id,Phone_No', sample_res.content.decode('utf-8'))

        # Google Form style CSV with duplicate DB row, in-CSV duplicate, and short dept names
        csv_text = (
            "Timestamp,Email Address,Full Name,Register Number,Department,Phone Number\n"
            "2026/12/23 10:00:00 AM,existing@student.tce.edu,Existing Student,25c001,CSE,9000000001\n"
            "2026/12/23 10:05:00 AM,karthik@student.tce.edu,Karthik R,25c012,IT,9000000012\n"
            "2026/12/23 10:06:00 AM,divya@student.tce.edu,Divya S,25C013,ECE,9000000013\n"
            "2026/12/23 10:07:00 AM,karthik@student.tce.edu,Karthik Duplicate,25C012,IT,9000000012\n"
            "2026/12/23 10:08:00 AM,noname@student.tce.edu,,25C014,CSE,9000000014\n"
        )
        csv_upload = SimpleUploadedFile('gform_responses.csv', csv_text.encode('utf-8-sig'), content_type='text/csv')
        import_res = self.client.post(
            reverse('event_participants', args=[evt.pk]),
            {'csv_file': csv_upload, 'mark_attended': 'on'},
        )
        self.assertEqual(import_res.status_code, 302)
        self.assertEqual(evt.registration_count, 3)

        karthik = Registration.objects.get(event=evt, Reg_No='25C012')
        self.assertEqual(karthik.Name, 'Karthik R')
        self.assertEqual(karthik.Department, 'Information Technology')
        self.assertTrue(karthik.Attendance)
        self.assertTrue(bool(karthik.Certificate_No))

        divya = Registration.objects.get(event=evt, Reg_No='25C013')
        self.assertEqual(divya.Department, 'Electronics and Communication Engineering')
        self.assertTrue(divya.Attendance)
        self.assertNotEqual(karthik.Certificate_No, divya.Certificate_No)

        # Manage Events page reflects updated participant count immediately
        manage_res = self.client.get(reverse('manage_events'))
        self.assertEqual(manage_res.status_code, 200)
        self.assertContains(manage_res, 'Django GForm Workshop')
        evt_annotated = next(e for e in manage_res.context['events'] if e.pk == evt.pk)
        self.assertEqual(evt_annotated.participant_count, 3)
        self.assertEqual(evt_annotated.attended_count, 2)

        # Invalid CSV missing required columns shows inline error cleanly without 500
        bad_csv = SimpleUploadedFile('bad.csv', b'Foo,Bar\n1,2\n', content_type='text/csv')
        bad_res = self.client.post(
            reverse('event_participants', args=[evt.pk]),
            {'csv_file': bad_csv},
        )
        self.assertEqual(bad_res.status_code, 200)
        self.assertContains(bad_res, 'Name and Reg No')




class ArenaEnhancementsTests(_IsolatedProblemsRootMixin, TestCase):
    def setUp(self):
        from .testcase_storage import rebuild_problem_directory_staged

        self.user = User.objects.create_user(
            username='arena_student',
            email='arena@student.tce.edu',
            password='StudentPassword123!',
            first_name='Student',
        )
        now = timezone.now()
        self.contest = Contest.objects.create(
            Contest_Name='Ctrl-Alt-Code Test Round',
            Contest_State=True,
            is_internal=True,
            start_time=now - timedelta(minutes=15),
            end_time=now + timedelta(hours=2),
            allowed_languages='python,cpp,java',
        )
        self.problem = Problem.objects.create(
            contest=self.contest,
            order=1,
            title='Sample Sum',
            description='<p>Add two numbers.</p>',
            difficulty='easy',
            is_active=True,
        )
        ContestTestCase.objects.create(
            problem=self.problem,
            order=1,
            input_data='2 3\n',
            expected_output='5\n',
            marks=5,
            is_public=True,
        )
        rebuild_problem_directory_staged(self.problem)
        Registration.objects.create(
            Name='Student One',
            Reg_No='25C099',
            Email_id='arena@student.tce.edu',
            Department='Computer Science and Engineering',
            Event_Name=self.contest.Contest_Name,
            contest=self.contest,
        )
        self.client = Client()
        self.client.force_login(self.user)

    @override_settings(JUDGE_URL='', BUILD_X_TRUST_JUDGE=False, BUILD_X_SAMPLE_ENGINE='')
    def test_arena_renders_integrity_controls_dark_mode_and_hidden_lang_note(self):
        response = self.client.get(reverse('arena', args=[self.contest.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context['languages']), ['python'])
        self.assertEqual(response.context['hidden_languages'], ['C++', 'Java'])
        self.assertContains(response, 'id="theme-toggle"')
        self.assertContains(response, 'id="paste-warning"')
        self.assertContains(response, 'id="tabWarningModal"')
        self.assertContains(response, 'id="tab-warning-pill"')
        self.assertContains(response, 'id="submit-all"')
        self.assertContains(response, 'id="finishContestModal"')
        self.assertContains(response, 'id="confirm-finish-contest"')
        self.assertContains(response, 'Compile and Run')
        self.assertContains(response, 'Submit Code')
        self.assertContains(response, 'Click Compile and Run to test your output before submitting.')
        self.assertNotContains(response, 'awaiting judge server')
        self.assertNotContains(response, 'value="cpp"')

    @override_settings(JUDGE_URL='http://127.0.0.1:2358', BUILD_X_TRUST_JUDGE=True, BUILD_X_SAMPLE_ENGINE='')
    def test_arena_shows_multi_languages_when_judge0_enabled(self):
        response = self.client.get(reverse('arena', args=[self.contest.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context['languages']), ['python', 'cpp', 'java'])
        self.assertEqual(response.context['hidden_languages'], [])
        self.assertNotContains(response, 'awaiting judge server')

    def test_submit_all_ends_contest_only_for_submitting_user(self):
        other = User.objects.create_user(
            username='other_student',
            email='other@student.tce.edu',
            password='StudentPassword123!',
        )
        Registration.objects.create(
            Name='Student Two',
            Reg_No='25C100',
            Email_id='other@student.tce.edu',
            Department='Computer Science and Engineering',
            Event_Name=self.contest.Contest_Name,
            contest=self.contest,
        )
        finish_url = reverse('arena_finish', args=[self.contest.pk])
        # Tab-limit auto-submit reason redirects cleanly to auto-submitted screen
        auto_res = self.client.post(
            finish_url,
            {'reason': 'tab_limit'},
            content_type='application/json',
        )
        self.assertEqual(auto_res.status_code, 200)
        auto_payload = auto_res.json()
        self.assertTrue(auto_payload['completed'])
        self.assertIn('reason=tab_limit', auto_payload['redirect_url'])

        auto_page = self.client.get(auto_payload['redirect_url'])
        self.assertEqual(auto_page.status_code, 200)
        self.assertContains(auto_page, 'Contest Auto-Submitted')
        self.assertContains(auto_page, 'more than 3 tab switches')
        self.assertNotContains(auto_page, 'id="source"')

        # Standard manual finish still works idempotently and shows submitted banner
        other2 = User.objects.create_user(
            username='student3_25C102',
            email='other2@student.tce.edu',
            password='StudentPassword123!',
        )
        Registration.objects.create(
            Name='Student Three',
            Reg_No='25C102',
            Email_id='other2@student.tce.edu',
            Department='Computer Science and Engineering',
            Event_Name=self.contest.Contest_Name,
            contest=self.contest,
        )
        self.client.force_login(other2)
        res = self.client.post(finish_url)
        self.assertEqual(res.status_code, 200)
        payload = res.json()
        self.assertTrue(payload['completed'])
        self.assertIn('?submitted=1', payload['redirect_url'])

        # Repeat call stays idempotent
        again = self.client.post(finish_url)
        self.assertEqual(again.status_code, 200)
        self.assertTrue(again.json()['completed'])

        # Editor page shows completion screen without code editor
        done_page = self.client.get(payload['redirect_url'])
        self.assertEqual(done_page.status_code, 200)
        self.assertContains(done_page, 'Contest Submitted Successfully')
        self.assertNotContains(done_page, 'id="source"')

        # Run and Submit endpoints deny further attempts for finished user
        run_res = self.client.post(
            reverse('arena_run', args=[self.problem.pk]),
            {'language': 'python', 'source_code': 'print(5)'},
            content_type='application/json',
        )
        self.assertEqual(run_res.status_code, 403)
        sub_res = self.client.post(
            reverse('arena_submit', args=[self.problem.pk]),
            {'language': 'python', 'source_code': 'print(5)'},
            content_type='application/json',
        )
        self.assertEqual(sub_res.status_code, 403)

        # Contests & history hide Open editor for finished user
        contests_page = self.client.get(reverse('contests'))
        self.assertContains(contests_page, 'Contest Submitted')
        self.assertNotContains(contests_page, f'/contests/{self.contest.pk}/code/')
        history_page = self.client.get(reverse('arena_history', args=[self.contest.pk]))
        self.assertContains(history_page, 'Contest Submitted')
        self.assertNotContains(history_page, 'Open editor')

        # Other registered student still has live editor access
        self.client.force_login(other)
        other_editor = self.client.get(reverse('arena', args=[self.contest.pk]))
        self.assertEqual(other_editor.status_code, 200)
        self.assertContains(other_editor, 'id="source"')

    def test_arena_static_assets_use_official_wording_and_integrity_rules(self):
        base_dir = Path(__file__).resolve().parent / 'static' / 'arena'
        editor_js = (base_dir / 'editor.js').read_text(encoding='utf-8')
        contest_css = (base_dir / 'contest.css').read_text(encoding='utf-8')

        self.assertIn('Compiler started running…', editor_js)
        self.assertNotIn('Starting the Python sandbox', editor_js)
        self.assertNotIn('Unscored sample run', editor_js)
        self.assertIn('This cannot be pasted from an external source.', editor_js)
        self.assertIn('Tab Switch Warning', editor_js)
        self.assertIn('Tab Switch Limit Exceeded', editor_js)
        self.assertIn('MAX_TAB_WARNINGS = 3', editor_js)
        self.assertIn('More than \' + MAX_TAB_WARNINGS + \' tab switches will automatically submit your contest.', editor_js)
        self.assertIn('triggerTabLimitAutoSubmit', editor_js)
        self.assertIn('AUTO_PAIRS', editor_js)
        self.assertIn("editor.addKeyMap", editor_js)
        self.assertIn("localStorage.getItem('arena:theme')", editor_js)
        self.assertIn('Submitting Contest…', editor_js)

        arena_html = (Path(__file__).resolve().parent / 'templates' / 'arena.html').read_text(encoding='utf-8')
        self.assertIn('More than 3 tab switches will automatically submit your contest.', arena_html)

        self.assertIn('body.arena-dark', contest_css)
        self.assertIn('.paste-warning', contest_css)
        self.assertIn('.arena-tab-alert', contest_css)
        self.assertIn('.arena-finish-modal', contest_css)

    def test_admin_theme_supports_light_and_dark_toggle(self):
        base_dir = Path(__file__).resolve().parent.parent / 'registration'
        admin_css = (base_dir / 'static' / 'registration' / 'admin_modern.css').read_text(encoding='utf-8')
        admin_base = (base_dir / 'templates' / 'admin' / 'base_site.html').read_text(encoding='utf-8')

        self.assertIn('html[data-theme="light"]', admin_css)
        self.assertIn('html[data-theme="dark"]', admin_css)
        self.assertNotIn(':root, [data-theme="dark"], [data-theme="light"]', admin_css)
        self.assertIn("localStorage.getItem('theme')", admin_base)
        self.assertIn('.object-tools a', admin_css)
        self.assertIn('justify-content: center !important', admin_css)

        main_css = (base_dir / 'static' / 'registration' / 'main.css').read_text(encoding='utf-8')
        contest_css = (Path(__file__).resolve().parent / 'static' / 'arena' / 'contest.css').read_text(encoding='utf-8')
        self.assertIn('.btn-tce', main_css)
        self.assertIn('justify-content: center;', main_css)
        self.assertIn('align-items: center;', main_css)
        self.assertIn('.problem-tabs a', contest_css)
        self.assertIn('justify-content:center', contest_css)
        self.assertIn(".theme-toggle", admin_base)
        self.assertIn("var next = current === 'dark' ? 'light' : 'dark';", admin_base)

    def test_leaderboard_restricted_to_admin_side_only(self):
        # Student cannot see Leaderboard links in contests, arena, history, or access standings URLs
        for user_url in (
            reverse('contests'),
            reverse('arena', args=[self.contest.pk]),
            reverse('arena_history', args=[self.contest.pk]),
        ):
            res = self.client.get(user_url)
            self.assertEqual(res.status_code, 200)
            self.assertNotContains(res, reverse('boards'))

        boards_res = self.client.get(reverse('boards'))
        self.assertEqual(boards_res.status_code, 302)
        self.assertEqual(boards_res.url, reverse('dashboard'))

        for api_url in (reverse('overall'), reverse('standings', args=[self.contest.pk])):
            self.assertEqual(self.client.get(api_url).status_code, 403)

        # Admin / staff user can view standings & see Leaderboard links in coordinator/admin pages
        staff = User.objects.create_user(
            username='lb_admin',
            email='lbadm@tce.edu',
            password='AdminPassword123!',
            is_staff=True,
        )
        self.client.force_login(staff)
        self.assertContains(self.client.get(reverse('boards')), 'Penalty (Time)')
        self.assertEqual(self.client.get(reverse('overall')).status_code, 200)
        self.assertContains(self.client.get(reverse('manage_contests')), reverse('boards'))
        self.assertContains(self.client.get(reverse('contest_edit', args=[self.contest.pk])), reverse('boards'))
        self.assertContains(self.client.get(reverse('admin:index')), reverse('boards'))
