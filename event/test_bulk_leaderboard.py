
from datetime import timedelta
from tempfile import TemporaryDirectory
from time import perf_counter

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from registration.models import Registration

from .models import (
    Contest,
    Problem,
    Submission,
    LeaderboardEntry,
)

from .services import (
    _find_matching_registration,
    _find_matching_registrations_bulk,
    recalculate_contest_leaderboard,
)


class BulkLeaderboardTests(TestCase):

    def setUp(self):

        root = self.enterContext(TemporaryDirectory())

        self.enterContext(override_settings(
            PROBLEMS_ROOT=root,
            CACHE_DIR=root
        ))

        self.now = timezone.now()
        User = get_user_model()

        self.alice = User.objects.create_user(
            username='Alice_24C101',
            email='alice@example.com'
        )

        self.bob = User.objects.create_user(
            username='Bob_24C102',
            email='bob@example.com'
        )

        self.contest = Contest.objects.create(
            Contest_Name='Bulk Leaderboard Test',
            start_time=self.now - timedelta(hours=1),
            end_time=self.now + timedelta(hours=1)
        )

        self.problem = Problem.objects.create(
            contest=self.contest,
            title='Bulk Test Problem',
            description='Bulk leaderboard testing'
        )

    def submit(self, user, score, status='ACCEPTED',
               submitted_at=None):

        return Submission.objects.create(
            contest=self.contest,
            problem=self.problem,
            user=user,
            language='python',
            source_code='print(1)',
            score=score,
            max_score=100,
            status=status,
            submitted_at=submitted_at or self.now
        )

    def recalculate(self, respect_freeze=False):

        return recalculate_contest_leaderboard(
            self.contest,
            respect_freeze=respect_freeze
        )

    def entry(self, user):

        return LeaderboardEntry.objects.get(
            contest=self.contest,
            user=user
        )

    # 1. Bulk creation

    def test_initial_creation(self):

        self.submit(self.alice, 30)
        self.submit(self.bob, 20)

        self.assertEqual(self.recalculate(), 2)

        self.assertEqual(self.entry(self.alice).rank, 1)
        self.assertEqual(self.entry(self.bob).rank, 2)
        self.assertEqual(
            self.entry(self.alice).total_score, 30
        )

    # 2. Improved score

    def test_score_improvement(self):

        self.submit(self.alice, 20)
        self.recalculate()

        original_id = self.entry(self.alice).pk

        self.submit(self.alice, 50)
        self.recalculate()

        entry = self.entry(self.alice)

        self.assertEqual(entry.pk, original_id)
        self.assertEqual(entry.total_score, 50)
        self.assertEqual(entry.submissions_count, 2)

    # 3. Best score preservation

    def test_lower_score_preserves_best(self):

        self.submit(self.alice, 50)
        self.recalculate()

        self.submit(
            self.alice, 10,
            status='WRONG_ANSWER'
        )

        self.recalculate()

        entry = self.entry(self.alice)

        self.assertEqual(entry.total_score, 50)
        self.assertEqual(entry.problems_solved, 1)
        self.assertEqual(entry.submissions_count, 2)

    # 4. Rank changes

    def test_rank_changes(self):

        self.submit(self.alice, 30)
        self.submit(self.bob, 20)
        self.recalculate()

        self.submit(self.bob, 60)
        self.recalculate()

        self.assertEqual(self.entry(self.bob).rank, 1)
        self.assertEqual(self.entry(self.alice).rank, 2)

    # 5. Stale entry removal

    def test_disqualified_entry_removed(self):

        self.submit(self.alice, 30)
        submission = self.submit(self.bob, 20)

        self.recalculate()

        Submission.objects.filter(
            pk=submission.pk
        ).update(status='DISQUALIFIED')

        self.assertEqual(self.recalculate(), 1)

        self.assertFalse(
            LeaderboardEntry.objects.filter(
                contest=self.contest,
                user=self.bob
            ).exists()
        )

    # 6. Empty contest cleanup

    def test_empty_contest_cleanup(self):

        self.submit(self.alice, 30)
        self.recalculate()

        Submission.objects.filter(
            contest=self.contest
        ).delete()

        self.assertEqual(self.recalculate(), 0)

        self.assertFalse(
            LeaderboardEntry.objects.filter(
                contest=self.contest
            ).exists()
        )

    # 7. Registration number matching

    def test_registration_number_matching(self):

        Registration.objects.create(
            contest=self.contest,
            Reg_No='24c101'
        )

        self.submit(self.alice, 30)
        self.recalculate()

        self.assertEqual(
            self.entry(self.alice).reg_no,
            '24c101'
        )

    # 8. Email matching

    def test_email_matching(self):

        Registration.objects.create(
            contest=self.contest,
            Reg_No='EMAIL101',
            Email_id='ALICE@EXAMPLE.COM'
        )

        self.submit(self.alice, 30)
        self.recalculate()

        self.assertEqual(
            self.entry(self.alice).reg_no,
            'EMAIL101'
        )

    # 9. Legacy contest-name matching

    def test_legacy_registration_matching(self):

        Registration.objects.create(
            contest=None,
            Event_Name=self.contest.Contest_Name.lower(),
            Reg_No='24c101'
        )

        self.submit(self.alice, 30)
        self.recalculate()

        self.assertEqual(
            self.entry(self.alice).reg_no,
            '24c101'
        )

    # 10. Duplicate registration precedence

    def test_newest_registration_selected(self):

        Registration.objects.create(
            contest=self.contest,
            Reg_No='24C101'
        )

        newest = Registration.objects.create(
            contest=self.contest,
            Reg_No='NEW101',
            Email_id=self.alice.email
        )

        matches = _find_matching_registrations_bulk(
            self.contest, [self.alice]
        )

        self.assertEqual(
            matches[self.alice.pk].pk,
            newest.pk
        )

        self.submit(self.alice, 30)
        self.recalculate()

        self.assertEqual(
            self.entry(self.alice).reg_no,
            'NEW101'
        )

    # 11. Contest isolation

    def test_other_contest_registration_excluded(self):

        other = Contest.objects.create(
            Contest_Name='Other Contest',
            start_time=self.now - timedelta(hours=1),
            end_time=self.now + timedelta(hours=1)
        )

        Registration.objects.create(
            contest=other,
            Reg_No='WRONG101',
            Email_id=self.alice.email
        )

        self.submit(self.alice, 30)
        self.recalculate()

        self.assertEqual(
            self.entry(self.alice).reg_no,
            '24C101'
        )

    # 12. Changed-entry timestamp

    def test_changed_entry_timestamp(self):

        self.submit(self.alice, 20)
        self.recalculate()

        old_time = self.now - timedelta(days=1)

        LeaderboardEntry.objects.filter(
            contest=self.contest,
            user=self.alice
        ).update(updated_at=old_time)

        self.submit(self.alice, 50)
        self.recalculate()

        self.assertGreater(
            self.entry(self.alice).updated_at,
            old_time
        )

    # 13. Unchanged-entry timestamp

    def test_unchanged_entry_timestamp(self):

        self.submit(self.alice, 30)
        self.recalculate()

        old_time = self.entry(self.alice).updated_at

        self.recalculate()

        self.assertEqual(
            self.entry(self.alice).updated_at,
            old_time
        )

    # 14. Persisted freeze boundary

    def test_freeze_boundary(self):

        freeze = self.now - timedelta(minutes=5)

        self.contest.freeze_leaderboard_at = freeze
        self.contest.save()

        self.submit(
            self.alice, 30,
            submitted_at=freeze - timedelta(seconds=1)
        )

        self.submit(
            self.bob, 50,
            submitted_at=freeze
        )

        self.assertEqual(
            self.recalculate(respect_freeze=True), 1
        )

        self.assertEqual(self.entry(self.alice).rank, 1)

        self.assertFalse(
            LeaderboardEntry.objects.filter(
                contest=self.contest,
                user=self.bob
            ).exists()
        )

        self.assertEqual(
            self.recalculate(respect_freeze=False), 2
        )

        self.assertEqual(self.entry(self.bob).rank, 1)

    # 15. Compare original and bulk matching

    def test_registration_matching_equivalence(self):

        Registration.objects.create(
            contest=self.contest,
            Reg_No='24c101'
        )

        Registration.objects.create(
            contest=None,
            Event_Name=self.contest.Contest_Name,
            Reg_No='LEGACY102',
            Email_id='BOB@EXAMPLE.COM'
        )

        users = [self.alice, self.bob]

        matches = _find_matching_registrations_bulk(
            self.contest, users
        )

        for user in users:

            with self.subTest(user=user.username):

                original = _find_matching_registration(
                    self.contest, user
                )

                bulk = matches[user.pk]

                self.assertEqual(
                    original.pk if original else None,
                    bulk.pk if bulk else None
                )

    # 16. Changed-score scalability benchmark

    def test_changed_score_scalability(self):

        User = get_user_model()
        users = []
        submissions = []

        for i in range(200):

            reg_no = f'24C{i:04d}'

            user = User.objects.create_user(
                username=f'Benchmark_{reg_no}'
            )

            users.append(user)

            submissions.append(
                Submission(
                    contest=self.contest,
                    problem=self.problem,
                    user=user,
                    language='python',
                    source_code='print(1)',
                    score=10,
                    max_score=100,
                    status='ACCEPTED',
                    submitted_at=self.now
                )
            )

        Registration.objects.bulk_create([
            Registration(
                contest=self.contest,
                Reg_No=user.username.split('_')[-1]
            )
            for user in users
        ])

        Submission.objects.bulk_create(
            submissions,
            batch_size=100
        )

        self.assertEqual(self.recalculate(), 200)

        # Improve every participant's score.
        # Every existing leaderboard entry must change.

        Submission.objects.bulk_create([
            Submission(
                contest=self.contest,
                problem=self.problem,
                user=user,
                language='python',
                source_code='print(2)',
                score=20 + i % 80,
                max_score=100,
                status='ACCEPTED',
                submitted_at=self.now + timedelta(seconds=1)
            )
            for i, user in enumerate(users)
        ], batch_size=100)

        with CaptureQueriesContext(connection) as queries:

            start = perf_counter()
            count = self.recalculate()
            elapsed = (perf_counter() - start) * 1000

        query_count = len(queries)

        self.assertEqual(count, 200)

        entries = LeaderboardEntry.objects.filter(
            contest=self.contest
        )

        self.assertEqual(entries.count(), 200)

        self.assertFalse(
            entries.exclude(submissions_count=2).exists()
        )

        for i, user in enumerate(users):

            self.assertEqual(
                self.entry(user).total_score,
                20 + i % 80
            )

        self.assertEqual(
            list(
                entries.order_by('rank')
                .values_list('rank', flat=True)
            ),
            list(range(1, 201))
        )

        self.assertEqual(
            entries.order_by('rank').first().total_score,
            99
        )

        print("\n" + "=" * 60)
        print("CHANGED-SCORE SCALABILITY BENCHMARK")
        print("Participants: 200")
        print("Updated entries: 200")
        print(f"Database queries: {query_count}")
        print(f"Recalculation time: {elapsed:.2f} ms")
        print("=" * 60)

        self.assertLessEqual(query_count, 20)
    def test_unicode_registration_equivalence(self):

        User = get_user_model()

        user = User.objects.create_user(
            username='Student_É101',
            email='student@example.com'
        )

        Registration.objects.create(
            contest=self.contest,
            Reg_No='é101'
        )

        original = _find_matching_registration(
            self.contest, user
        )

        bulk = _find_matching_registrations_bulk(
            self.contest, [user]
        )[user.pk]

        self.assertEqual(
            original.pk if original else None,
            bulk.pk if bulk else None
        )