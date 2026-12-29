
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from .models import Contest, Problem, Submission


class LeaderboardTests(TestCase):

    def setUp(self):
        User = get_user_model()
        self.now = timezone.now()

        self.staff = User.objects.create_user(
            username='LeaderboardAdmin',
            is_staff=True
        )

        self.alice = User.objects.create_user(username='Alice')
        self.bob = User.objects.create_user(username='Bob')
        self.charlie = User.objects.create_user(username='Charlie')

        self.contest = Contest.objects.create(
            Contest_Name='Leaderboard Test',
            start_time=self.now - timedelta(hours=1),
            end_time=self.now + timedelta(hours=1)
        )

        self.problem = Problem.objects.create(
            contest=self.contest,
            title='Test Problem',
            description='Leaderboard testing'
        )

        self.url = (
            f'/api/contests/{self.contest.pk}/leaderboard/'
        )

        self.overall_url = '/api/leaderboard/'

        self.create_submission(self.alice, 30)
        self.create_submission(self.bob, 20)
        self.create_submission(self.charlie, 10)

        self.client.force_login(self.staff)

    def create_submission(
        self, user, score, submitted_at=None,
        contest=None, problem=None
    ):
        submission = Submission.objects.create(
            contest=contest or self.contest,
            problem=problem or self.problem,
            user=user,
            score=score,
            max_score=score,
            status='ACCEPTED',
            source_code='print(1)'
        )

        if submitted_at is not None:
            Submission.objects.filter(
                pk=submission.pk
            ).update(submitted_at=submitted_at)

            submission.refresh_from_db()

        return submission

    # 1. Default leaderboard ordering

    def test_default_ranking(self):
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)

        rows = response.json()['rows']

        self.assertEqual(
            [row['name'] for row in rows],
            ['Alice', 'Bob', 'Charlie']
        )

        self.assertEqual(
            [row['rank'] for row in rows],
            [1, 2, 3]
        )

    # 2. Case-insensitive search

    def test_case_insensitive_search(self):
        data = self.client.get(
            self.url,
            {'search': 'aLiCe'}
        ).json()

        self.assertEqual(len(data['rows']), 1)
        self.assertEqual(data['rows'][0]['name'], 'Alice')
        self.assertEqual(data['filtered_count'], 1)

    # 3. Empty search results

    def test_empty_search_results(self):
        data = self.client.get(
            self.url,
            {'search': 'nonexistent'}
        ).json()

        self.assertEqual(data['rows'], [])
        self.assertEqual(data['filtered_count'], 0)

    # 4. Rank preservation after filtering

    def test_rank_preservation(self):
        data = self.client.get(
            self.url,
            {'search': 'Charlie'}
        ).json()

        self.assertEqual(len(data['rows']), 1)
        self.assertEqual(data['rows'][0]['rank'], 3)

    # 5. Multiple-page pagination

    def test_pagination(self):
        first = self.client.get(
            self.url,
            {'page': 1, 'page_size': 2}
        ).json()

        second = self.client.get(
            self.url,
            {'page': 2, 'page_size': 2}
        ).json()

        self.assertEqual(len(first['rows']), 2)
        self.assertEqual(len(second['rows']), 1)

        self.assertEqual(
            first['pagination']['total_pages'], 2
        )

        self.assertTrue(first['pagination']['has_next'])
        self.assertFalse(first['pagination']['has_previous'])

        self.assertFalse(second['pagination']['has_next'])
        self.assertTrue(second['pagination']['has_previous'])

        self.assertEqual(second['rows'][0]['name'], 'Charlie')
        self.assertEqual(second['rows'][0]['rank'], 3)

    # 6. Invalid page size

    def test_invalid_page_size(self):
        data = self.client.get(
            self.url,
            {'page_size': 'invalid'}
        ).json()

        self.assertEqual(
            data['pagination']['page_size'], 25
        )

    # 7. Maximum page size

    def test_maximum_page_size(self):
        data = self.client.get(
            self.url,
            {'page_size': 1000}
        ).json()

        self.assertEqual(
            data['pagination']['page_size'], 100
        )

    # 8. Minimum page size

    def test_minimum_page_size(self):
        data = self.client.get(
            self.url,
            {'page_size': 0}
        ).json()

        self.assertEqual(
            data['pagination']['page_size'], 1
        )

    # 9. Summary statistics

    def test_statistics(self):
        data = self.client.get(self.url).json()

        stats = data['statistics']

        self.assertEqual(stats['total_participants'], 3)
        self.assertEqual(stats['highest_score'], 30)
        self.assertEqual(stats['average_score'], 20.0)
        self.assertEqual(stats['total_solved'], 3)

    # 10. Statistics unaffected by search

    def test_filtered_statistics(self):
        data = self.client.get(
            self.url,
            {'search': 'Bob'}
        ).json()

        self.assertEqual(data['filtered_count'], 1)

        self.assertEqual(
            data['statistics']['total_participants'], 3
        )

        self.assertEqual(
            data['statistics']['highest_score'], 30
        )

        self.assertEqual(
            data['statistics']['average_score'], 20.0
        )

    # 11. Unauthenticated access

    def test_unauthenticated_access(self):
        self.client.logout()

        for url in (self.url, self.overall_url):
            self.assertEqual(
                self.client.get(url).status_code, 401
            )

    # 12. Student access restriction

    def test_student_access(self):
        self.client.force_login(self.alice)

        for url in (self.url, self.overall_url):
            self.assertEqual(
                self.client.get(url).status_code, 403
            )

    # 13. Contest-specific and overall rankings

    def test_contest_scope(self):
        past = Contest.objects.create(
            Contest_Name='Previous Contest',
            Contest_State=False,
            start_time=self.now - timedelta(days=2),
            end_time=self.now - timedelta(days=1)
        )

        problem = Problem.objects.create(
            contest=past,
            title='Previous Problem',
            description='Previous contest problem'
        )

        self.create_submission(
            self.bob,
            40,
            submitted_at=past.start_time + timedelta(minutes=1),
            contest=past,
            problem=problem
        )

        current = self.client.get(self.url).json()['rows']

        overall = self.client.get(
            self.overall_url
        ).json()['rows']

        self.assertEqual(current[0]['name'], 'Alice')
        self.assertEqual(current[0]['score'], 30)

        self.assertEqual(overall[0]['name'], 'Bob')
        self.assertEqual(overall[0]['score'], 60)

    # 14. Deterministic freeze boundary

    def test_freeze_boundary(self):
        freeze = self.now - timedelta(minutes=5)

        Submission.objects.filter(
            contest=self.contest,
            user=self.alice
        ).update(
            submitted_at=freeze - timedelta(seconds=1)
        )

        Submission.objects.filter(
            contest=self.contest,
            user=self.bob
        ).update(
            submitted_at=freeze
        )

        Submission.objects.filter(
            contest=self.contest,
            user=self.charlie
        ).update(
            submitted_at=freeze + timedelta(seconds=1)
        )

        self.contest.freeze_leaderboard_at = freeze
        self.contest.save()

        for url in (self.url, self.overall_url):
            data = self.client.get(url).json()

            self.assertEqual(len(data['rows']), 1)
            self.assertEqual(
                data['rows'][0]['name'], 'Alice'
            )

        # Verify unfreezing restores all results

        self.contest.freeze_leaderboard_at = None
        self.contest.save()

        data = self.client.get(self.url).json()

        self.assertEqual(len(data['rows']), 3)
