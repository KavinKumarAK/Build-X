from datetime import timedelta
from tempfile import TemporaryDirectory

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from registration.models import Registration

from .models import Contest, ContestCompletion, Problem
from .services import create_problem_test_case


class ContestAccessTests(TestCase):
    """Requirement 9: Ongoing contest access."""

    def setUp(self):
        root = self.enterContext(TemporaryDirectory())

        self.enterContext(
            override_settings(
                CACHE_DIR=root,
                PROBLEMS_ROOT=root,
                BUILD_X_PYTHON_ENGINE='local',
                BUILD_X_TRUST_JUDGE=False,
                BUILD_X_ASYNC_SUBMISSIONS=False,
            )
        )

        self.now = timezone.now()

        User = get_user_model()

        self.student = User.objects.create_user(
            username='Student_01',
            email=''
        )

        self.other_student = User.objects.create_user(
            username='Student_02',
            email=''
        )

        self.contest = Contest.objects.create(
            Contest_Name='Live Coding Contest',
            Contest_Date=self.now,
            Contest_State=True,
            Contest_Link='',
            is_internal=True,
            allow_direct_entry=True,
            allowed_languages='python',
            start_time=self.now - timedelta(hours=1),
            end_time=self.now + timedelta(hours=1),
        )

        self.problem = Problem.objects.create(
            contest=self.contest,
            title='Double Number',
            description='Read an integer and print twice its value.',
            is_active=True,
        )

        create_problem_test_case(
            self.problem,
            '3',
            '6',
            30,
            True
        )

        self.list_url = reverse('contests')

        self.arena_url = reverse(
            'arena',
            args=[self.contest.pk]
        )

    def register(self, contest=None, user=None):
        contest = contest or self.contest
        user = user or self.student

        return Registration.objects.create(
            contest=contest,
            Event_Name=contest.Contest_Name,
            Reg_No=user.username.split('_')[-1],
            Name=user.username,
            Email_id=user.email,
        )

    def entry_marker(self, contest=None):
        contest = contest or self.contest

        return f'data-contest-entry="{contest.pk}"'

    def test_anonymous_user_cannot_see_entry(self):
        response = self.client.get(self.list_url)

        self.assertEqual(response.status_code, 200)

        self.assertNotContains(
            response,
            self.entry_marker()
        )

        self.assertEqual(
            self.client.get(self.arena_url).status_code,
            302
        )

    def test_registered_live_participant_sees_entry(self):
        self.register()

        self.client.force_login(self.student)

        response = self.client.get(self.list_url)

        self.assertContains(
            response,
            self.entry_marker()
        )

        self.assertContains(response, 'Enter Contest')

        self.assertIn(
            self.contest.pk,
            response.context['direct_entry_contest_ids']
        )

    def test_registered_participant_can_open_arena(self):
        self.register()

        self.client.force_login(self.student)

        response = self.client.get(self.arena_url)

        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            response.context['problem'].pk,
            self.problem.pk
        )

    def test_unregistered_participant_cannot_enter(self):
        self.register(user=self.other_student)

        self.client.force_login(self.student)

        response = self.client.get(self.list_url)

        self.assertNotContains(
            response,
            self.entry_marker()
        )

        self.assertEqual(
            self.client.get(self.arena_url).status_code,
            403
        )

    def test_upcoming_contest_has_no_entry(self):
        self.register()

        self.contest.start_time = (
            self.now + timedelta(hours=1)
        )

        self.contest.end_time = (
            self.now + timedelta(hours=2)
        )

        self.contest.save()

        self.client.force_login(self.student)

        response = self.client.get(self.list_url)

        self.assertContains(response, 'Upcoming')

        self.assertNotContains(
            response,
            self.entry_marker()
        )

        self.assertEqual(
            self.client.get(self.arena_url).status_code,
            403
        )

    def test_future_legacy_contest_has_no_entry(self):
        self.register()

        self.contest.start_time = None

        self.contest.Contest_Date = (
            self.now + timedelta(hours=1)
        )

        self.contest.end_time = (
            self.now + timedelta(hours=2)
        )

        self.contest.save()

        self.client.force_login(self.student)

        response = self.client.get(self.list_url)

        self.assertContains(response, 'Upcoming')

        self.assertNotContains(
            response,
            self.entry_marker()
        )

        self.assertEqual(
            self.client.get(self.arena_url).status_code,
            403
        )

    def test_ended_contest_has_no_entry(self):
        self.register()

        self.contest.end_time = (
            self.now - timedelta(minutes=1)
        )

        self.contest.save()

        self.client.force_login(self.student)

        response = self.client.get(self.list_url)

        self.assertContains(response, 'Ended')

        self.assertNotContains(
            response,
            self.entry_marker()
        )

        self.assertEqual(
            self.client.get(self.arena_url).status_code,
            403
        )

    def test_closed_contest_has_no_entry(self):
        self.register()

        self.contest.Contest_State = False
        self.contest.save()

        self.client.force_login(self.student)

        response = self.client.get(self.list_url)

        self.assertNotContains(
            response,
            self.entry_marker()
        )

        self.assertEqual(
            self.client.get(self.arena_url).status_code,
            403
        )

    def test_finished_participant_cannot_submit_again(self):
        self.register()

        ContestCompletion.objects.create(
            contest=self.contest,
            user=self.student,
        )

        self.client.force_login(self.student)

        response = self.client.get(self.list_url)

        self.assertContains(
            response,
            'Contest Submitted'
        )

        self.assertNotContains(
            response,
            self.entry_marker()
        )

        submit_url = reverse(
            'arena_submit',
            args=[self.problem.pk]
        )

        result = self.client.post(
            submit_url,
            {
                'language': 'python',
                'source_code': 'print(int(input()) * 2)',
            },
            content_type='application/json'
        )

        self.assertEqual(result.status_code, 403)

    def test_disabled_direct_entry_hides_button(self):
        self.register()

        self.contest.allow_direct_entry = False
        self.contest.save()

        self.client.force_login(self.student)

        response = self.client.get(self.list_url)

        self.assertNotContains(
            response,
            self.entry_marker()
        )

        self.assertContains(
            response,
            'Direct contest entry is currently disabled.'
        )

    def test_external_contest_preserves_external_link(self):
        self.register()

        self.contest.is_internal = False

        self.contest.Contest_Link = (
            'https://example.com/contest'
        )

        self.contest.save()

        self.client.force_login(self.student)

        response = self.client.get(self.list_url)

        self.assertContains(
            response,
            'https://example.com/contest'
        )

        self.assertContains(
            response,
            'External Contest'
        )

        self.assertNotContains(
            response,
            self.entry_marker()
        )

    def test_legacy_registration_case_insensitive_match(self):
        registration = self.register()

        Registration.objects.filter(
            pk=registration.pk
        ).update(
            contest=None,
            Event_Name=self.contest.Contest_Name.lower()
        )

        self.client.force_login(self.student)

        response = self.client.get(self.list_url)

        self.assertContains(
            response,
            self.entry_marker()
        )

        self.assertEqual(
            self.client.get(self.arena_url).status_code,
            200
        )

    def test_registration_for_another_contest_is_not_reused(self):
        other_contest = Contest.objects.create(
            Contest_Name='Another Coding Contest',
            Contest_Date=self.now,
            Contest_State=True,
            is_internal=True,
            start_time=self.now - timedelta(hours=1),
            end_time=self.now + timedelta(hours=1),
        )

        registration = self.register(
            contest=other_contest
        )

        Registration.objects.filter(
            pk=registration.pk
        ).update(
            Event_Name=self.contest.Contest_Name
        )

        self.client.force_login(self.student)

        response = self.client.get(self.list_url)

        self.assertNotContains(
            response,
            self.entry_marker()
        )

        self.assertEqual(
            self.client.get(self.arena_url).status_code,
            403
        )

    def test_multiple_live_contests_independent_access(self):
        other_contest = Contest.objects.create(
            Contest_Name='Second Live Contest',
            Contest_Date=self.now,
            Contest_State=True,
            Contest_Link='',
            is_internal=True,
            allow_direct_entry=True,
            start_time=self.now - timedelta(hours=1),
            end_time=self.now + timedelta(hours=1),
        )

        self.register()

        self.client.force_login(self.student)

        response = self.client.get(self.list_url)

        self.assertContains(
            response,
            self.entry_marker(self.contest)
        )

        self.assertNotContains(
            response,
            self.entry_marker(other_contest)
        )

        self.register(contest=other_contest)

        response = self.client.get(self.list_url)

        self.assertContains(
            response,
            self.entry_marker(self.contest)
        )

        self.assertContains(
            response,
            self.entry_marker(other_contest)
        )

    def test_closed_registration_does_not_block_registered_user(self):
        self.register()

        self.contest.registration_deadline = (
            self.now - timedelta(hours=2)
        )

        self.contest.save()

        self.client.force_login(self.student)

        response = self.client.get(self.list_url)

        self.assertContains(
            response,
            self.entry_marker()
        )

        self.assertEqual(
            self.client.get(self.arena_url).status_code,
            200
        )