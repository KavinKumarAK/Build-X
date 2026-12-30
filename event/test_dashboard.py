"""Dashboard integration and access-control tests."""

from datetime import timedelta
from tempfile import TemporaryDirectory

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from registration.models import Registration

from .models import (
    Contest,
    Problem,
    Submission,
    SubmissionJob,
)

from .services import create_problem_test_case


class DashboardIntegrationTests(TestCase):

    def setUp(self):

        root = self.enterContext(
            TemporaryDirectory()
        )

        self.enterContext(
            override_settings(
                CACHE_DIR=root,
                PROBLEMS_ROOT=root,
            )
        )

        users = get_user_model().objects

        self.staff = users.create_user(
            username='Coordinator',
            is_staff=True,
        )

        self.student = users.create_user(
            username='Student_01',
        )

        self.other = users.create_user(
            username='Student_02',
        )

        now = timezone.now()

        self.contest = Contest.objects.create(
            Contest_Name='Dashboard Test Contest',
            Contest_Date=now,
            Contest_State=True,
            Contest_Link='',
            start_time=now - timedelta(hours=1),
            end_time=now + timedelta(hours=1),
        )

        self.problem = Problem.objects.create(
            contest=self.contest,
            title='Dashboard Problem',
            description='Test problem.',
        )

        create_problem_test_case(
            self.problem,
            '3',
            '6',
            30,
            True,
        )

        self.problem.refresh_from_db()

        self.own_registration = Registration.objects.create(
            contest=self.contest,
            Reg_No='01',
            Email_id='',
            Event_Name=self.contest.Contest_Name,
        )

        self.other_registration = Registration.objects.create(
            contest=self.contest,
            Reg_No='02',
            Email_id='',
            Event_Name=self.contest.Contest_Name,
        )

        self.accepted = Submission.objects.create(
            contest=self.contest,
            problem=self.problem,
            user=self.student,
            language='python',
            source_code='PRIVATE-STUDENT-SOURCE',
            status='ACCEPTED',
            score=30,
            max_score=30,
        )

        self.other_submission = Submission.objects.create(
            contest=self.contest,
            problem=self.problem,
            user=self.other,
            language='python',
            source_code='PRIVATE-OTHER-SOURCE',
            status='WRONG_ANSWER',
            score=0,
            max_score=30,
        )

        self.pending = Submission.objects.create(
            contest=self.contest,
            problem=self.problem,
            user=self.student,
            language='python',
            source_code='PRIVATE-PENDING-SOURCE',
            status='PENDING',
            score=0,
            max_score=30,
        )

        SubmissionJob.objects.create(
            submission=self.pending,
            engine='local',
            state='QUEUED',
            problem_revision=self.problem.updated_at,
            case_fingerprint='a' * 64,
        )

        self.dashboard_url = reverse(
            'dashboard'
        )

        self.monitor_url = reverse(
            'evaluation_dashboard'
        )

    def test_staff_dashboard_navigation(self):

        self.client.force_login(
            self.staff
        )

        response = self.client.get(
            self.dashboard_url
        )

        self.assertEqual(
            response.status_code,
            200,
        )

        self.assertContains(
            response,
            'Coding Contest Management',
        )

        self.assertContains(
            response,
            self.monitor_url,
        )

        self.assertContains(
            response,
            reverse('boards'),
        )

        self.assertContains(
            response,
            reverse(
                'manage_contest_problems',
                args=[self.contest.pk],
            ),
        )

        self.assertContains(
            response,
            reverse(
                'manage_problem_test_cases',
                args=[
                    self.contest.pk,
                    self.problem.pk,
                ],
            ),
        )

    def test_staff_dashboard_counts(self):

        self.client.force_login(
            self.staff
        )

        response = self.client.get(
            self.dashboard_url
        )

        data = response.context['coding_staff']

        self.assertEqual(
            data['overview']['contests'],
            1,
        )

        self.assertEqual(
            data['overview']['live_contests'],
            1,
        )

        self.assertEqual(
            data['overview']['problems'],
            1,
        )

        self.assertEqual(
            data['overview']['test_cases'],
            1,
        )

        self.assertEqual(
            data['submissions']['total'],
            3,
        )

        self.assertEqual(
            data['submissions']['evaluated'],
            2,
        )

        self.assertEqual(
            data['queue']['queued'],
            1,
        )

    def test_student_activity_is_private(self):

        self.client.force_login(
            self.student
        )

        response = self.client.get(
            self.dashboard_url
        )

        data = response.context['coding_student']

        self.assertEqual(
            data['stats']['total'],
            2,
        )

        self.assertEqual(
            data['stats']['accepted'],
            1,
        )

        self.assertEqual(
            data['stats']['pending'],
            1,
        )

        returned_ids = {
            item['id']
            for item in data['recent']
        }

        self.assertEqual(
            returned_ids,
            {
                self.accepted.pk,
                self.pending.pk,
            },
        )

        self.assertNotContains(
            response,
            'PRIVATE-OTHER-SOURCE',
        )

    def test_student_cannot_see_staff_dashboard(self):

        self.client.force_login(
            self.student
        )

        response = self.client.get(
            self.dashboard_url
        )

        self.assertContains(
            response,
            'My Coding Activity',
        )

        self.assertNotContains(
            response,
            'Recent Submissions',
        )

        self.assertNotContains(
            response,
            'Coding Contest Management',
        )

        self.assertNotContains(
            response,
            self.monitor_url,
        )

    def test_anonymous_monitor_access(self):

        response = self.client.get(
            self.monitor_url
        )

        self.assertEqual(
            response.status_code,
            302,
        )

    def test_student_monitor_access_denied(self):

        self.client.force_login(
            self.student
        )

        response = self.client.get(
            self.monitor_url
        )

        self.assertRedirects(
            response,
            self.dashboard_url,
            fetch_redirect_response=False,
        )

    def test_staff_monitor_access(self):

        self.client.force_login(
            self.staff
        )

        response = self.client.get(
            self.monitor_url
        )

        self.assertEqual(
            response.status_code,
            200,
        )

        self.assertEqual(
            response.context[
                'page_obj'
            ].paginator.count,
            3,
        )

        self.assertNotContains(
            response,
            'PRIVATE-STUDENT-SOURCE',
        )

        self.assertNotContains(
            response,
            'PRIVATE-OTHER-SOURCE',
        )

        self.assertNotContains(
            response,
            'PRIVATE-PENDING-SOURCE',
        )

    def test_monitor_filters(self):

        self.client.force_login(
            self.staff
        )

        response = self.client.get(
            self.monitor_url,
            {
                'contest': self.contest.pk,
                'status': 'ACCEPTED',
                'q': 'Student_01',
            }
        )

        self.assertEqual(
            response.status_code,
            200,
        )

        rows = response.context['rows']

        self.assertEqual(
            len(rows),
            1,
        )

        self.assertEqual(
            rows[0]['id'],
            self.accepted.pk,
        )

    def test_blank_email_registration_isolation(self):

        self.client.force_login(
            self.student
        )

        response = self.client.get(
            self.dashboard_url
        )

        registration_ids = set(
            response.context['registrations']
            .values_list('pk', flat=True)
        )

        self.assertIn(
            self.own_registration.pk,
            registration_ids,
        )

        self.assertNotIn(
            self.other_registration.pk,
            registration_ids,
        )