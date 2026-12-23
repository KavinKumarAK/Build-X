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
            Contest_Description='Algorithmic contest on HackerRank.',
            Contest_Link='https://www.hackerrank.com/codesprint-sep-2026',
            Contest_State=True
        )

    def test_home_page_renders(self):
        """Verify homepage renders successfully."""
        response = self.client.get(reverse('home'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Algo Geeks Club')
        self.assertContains(response, 'Create. Build. Innovate.')
        self.assertContains(response, 'https://www.tce.edu/academics/departments/computer-science-engineering')

    def test_events_view_lists_events(self):
        """Verify events page displays scheduled events."""
        response = self.client.get(reverse('events'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Web3 and Smart Contracts Workshop')
        self.assertContains(response, 'Upcoming')

    def test_contests_view_lists_contests(self):
        """Verify contests page displays scheduled contests and links."""
        response = self.client.get(reverse('contests'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'CodeSprint September 2026')
        self.assertContains(response, 'https://www.hackerrank.com/codesprint-sep-2026')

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
            'allowed_languages': 'python,ruby',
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
        self.assertTrue(reg2.Attendance)
        self.assertEqual(reg2.problem_solved, 0)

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
