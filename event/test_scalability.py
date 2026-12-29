
from statistics import median
from datetime import timedelta
from tempfile import TemporaryDirectory
from time import perf_counter

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from registration.models import Registration

from .models import Contest, Problem, Submission, LeaderboardEntry
from .services import (
    contest_scores,
    recalculate_contest_leaderboard,
)


class ScalabilityBenchmark(TestCase):

    def setUp(self):
        root = self.enterContext(TemporaryDirectory())

        self.enterContext(override_settings(
            PROBLEMS_ROOT=root,
            CACHE_DIR=root
        ))

        self.now = timezone.now()

        self.staff = get_user_model().objects.create_user(
            username='BenchmarkAdmin',
            is_staff=True
        )

        self.client.force_login(self.staff)

    def create_workload(self, participant_count, attempts=5):

        contest = Contest.objects.create(
            Contest_Name=f'Benchmark {participant_count}',
            start_time=self.now - timedelta(hours=1),
            end_time=self.now + timedelta(hours=1)
        )

        problem = Problem.objects.create(
            contest=contest,
            title='Benchmark Problem',
            description='Synthetic scalability workload'
        )

        submissions = []

        for i in range(participant_count):

            reg_no = f'B{participant_count}{i:04d}'

            user = get_user_model().objects.create_user(
                username=f'Student_{reg_no}'
            )

            Registration.objects.create(
                contest=contest,
                Reg_No=reg_no
            )

            for attempt in range(attempts):

                accepted = attempt == attempts - 1

                submissions.append(
                    Submission(
                        contest=contest,
                        problem=problem,
                        user=user,
                        language='python',
                        source_code='print(1)',
                        score=30 if accepted else attempt * 5,
                        max_score=30,
                        status=(
                            'ACCEPTED'
                            if accepted
                            else 'WRONG_ANSWER'
                        ),
                        submitted_at=(
                            self.now
                            - timedelta(minutes=10)
                            + timedelta(seconds=attempt)
                        )
                    )
                )

        Submission.objects.bulk_create(
            submissions,
            batch_size=500
        )

        return contest

    def measure(self, operation, repeats=3):

        durations = []
        query_counts = []

        for _ in range(repeats):

            with CaptureQueriesContext(connection) as queries:

                start = perf_counter()

                result = operation()

                elapsed = (
                    perf_counter() - start
                ) * 1000

            durations.append(elapsed)
            query_counts.append(len(queries))

        return (
            median(durations),
            int(median(query_counts)),
            result
        )

    def test_scalability_baseline(self):

        print("\n" + "=" * 85)
        print("BUILD-X SCALABILITY BASELINE")
        print("Database:", connection.vendor)
        print("=" * 85)

        for participants in (10, 50, 100, 200):

            with self.subTest(participants=participants):

                contest = self.create_workload(participants)

                submission_count = Submission.objects.filter(
                    contest=contest
                ).count()

                # Measure read-only score calculation

                score_time, score_queries, scores = self.measure(
                    lambda: contest_scores(contest)
                )

                self.assertEqual(
                    len(scores),
                    participants
                )

                # Measure initial leaderboard creation

                create_time, create_queries, count = self.measure(
                    lambda: recalculate_contest_leaderboard(
                        contest
                    ),
                    repeats=1
                )

                self.assertEqual(count, participants)

                # Measure repeated leaderboard recalculation

                recalc_time, recalc_queries, count = self.measure(
                    lambda: recalculate_contest_leaderboard(
                        contest
                    )
                )

                self.assertEqual(count, participants)

                # Measure leaderboard API

                url = (
                    f'/api/contests/{contest.pk}/leaderboard/'
                )

                api_time, api_queries, response = self.measure(
                    lambda: self.client.get(
                        url,
                        {
                            'page': 1,
                            'page_size': 25
                        }
                    )
                )

                self.assertEqual(
                    response.status_code,
                    200
                )

                self.assertEqual(
                    response.json()['statistics'][
                        'total_participants'
                    ],
                    participants
                )

                # Verify persisted leaderboard correctness

                entries = LeaderboardEntry.objects.filter(
                    contest=contest
                )

                self.assertEqual(
                    entries.count(),
                    participants
                )

                self.assertFalse(
                    entries.exclude(total_score=30).exists()
                )

                self.assertFalse(
                    entries.exclude(problems_solved=1).exists()
                )

                self.assertEqual(
                    list(
                        entries.order_by('rank')
                        .values_list('rank', flat=True)
                    ),
                    list(range(1, participants + 1))
                )

                print(f"\nParticipants: {participants}")
                print(f"Submissions:  {submission_count}")
                print("-" * 60)

                print(
                    f"Score calculation:   "
                    f"{score_time:10.2f} ms | "
                    f"{score_queries:5d} queries"
                )

                print(
                    f"Initial leaderboard: "
                    f"{create_time:10.2f} ms | "
                    f"{create_queries:5d} queries"
                )

                print(
                    f"Recalculation:       "
                    f"{recalc_time:10.2f} ms | "
                    f"{recalc_queries:5d} queries"
                )

                print(
                    f"Leaderboard API:     "
                    f"{api_time:10.2f} ms | "
                    f"{api_queries:5d} queries"
                )

        print("\n" + "=" * 85)
        print("BASELINE BENCHMARK COMPLETED")
        print("=" * 85)
