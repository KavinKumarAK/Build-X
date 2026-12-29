
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from statistics import mean
from tempfile import TemporaryDirectory
from threading import Event, Lock
from time import perf_counter
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import connections
from django.test import (
    Client,
    TransactionTestCase,
    override_settings,
)

from registration.models import Registration

from .models import (
    Contest,
    LeaderboardEntry,
    Problem,
    Submission,
    TestCaseResult,
)

from .services import create_problem_test_case


class ConcurrentScalabilityTests(TransactionTestCase):

    def run_workload(self, participants, slots=2):

        with TemporaryDirectory() as root, override_settings(
            PROBLEMS_ROOT=root,
            CACHE_DIR=root,
            BUILD_X_SLOTS=slots,
            BUILD_X_PYTHON_ENGINE='local'
        ):

            contest = Contest.objects.create(
                Contest_Name=f'Concurrency {participants}'
            )

            problem = Problem.objects.create(
                contest=contest,
                title='Double',
                description='Double the input'
            )

            case = create_problem_test_case(
                problem, '3', '6', 5, False
            )

            User = get_user_model()
            clients = []

            for i in range(participants):

                identifier = f'C{participants}{i:04d}'

                user = User.objects.create_user(
                    username=f'Student_{identifier}'
                )

                Registration.objects.create(
                    contest=contest,
                    Reg_No=identifier
                )

                client = Client()
                client.force_login(user)

                clients.append(client)

            # Synchronisation controls for the mocked judge.

            release_judge = Event()
            slots_occupied = Event()
            counter_lock = Lock()

            active = 0
            peak_active = 0

            def mock_evaluate(problem, source, cases):

                nonlocal active, peak_active

                with counter_lock:

                    active += 1
                    peak_active = max(
                        peak_active, active
                    )

                    if active == slots:
                        slots_occupied.set()

                try:

                    if not release_judge.wait(timeout=60):
                        raise RuntimeError(
                            'Mock judge release timed out'
                        )

                    return [
                        dict(
                            test_case_id=case.pk,
                            verdict='ACCEPTED',
                            marks_awarded=5,
                            execution_time_ms=1,
                            memory_used_kb=8,
                            actual_output='',
                            error_output=''
                        )
                    ], ''

                finally:

                    with counter_lock:
                        active -= 1

            def submit(index):

                client = clients[index]
                start = perf_counter()

                try:

                    response = client.post(
                        f'/api/problems/{problem.pk}/submissions/',
                        {
                            'source_code': 'print(6)',
                            'language': 'python'
                        },
                        content_type='application/json',
                        HTTP_IDEMPOTENCY_KEY=(
                            f'concurrent-{participants}-{index}'
                        )
                    )

                    return {
                        'index': index,
                        'status': response.status_code,
                        'elapsed_ms': (
                            perf_counter() - start
                        ) * 1000,
                        'body': response.json()
                    }

                finally:

                    connections.close_all()

            with patch(
                'event.local_judge.evaluate',
                side_effect=mock_evaluate
            ):

                with ThreadPoolExecutor(
                    max_workers=participants
                ) as pool:

                    # Occupy every available judge slot.

                    admitted = [
                        pool.submit(submit, i)
                        for i in range(slots)
                    ]

                    try:

                        self.assertTrue(
                            slots_occupied.wait(timeout=30),
                            'Judge slots were not occupied'
                        )

                        # Submit additional requests while
                        # all judge slots remain occupied.

                        excess = [
                            pool.submit(submit, i)
                            for i in range(
                                slots, participants
                            )
                        ]

                        rejected_results = [
                            future.result(timeout=30)
                            for future in excess
                        ]

                    finally:

                        release_judge.set()

                    admitted_results = [
                        future.result(timeout=30)
                        for future in admitted
                    ]

                results = (
                    admitted_results + rejected_results
                )

                counts = Counter(
                    result['status']
                    for result in results
                )

                # Report initial saturation results.

                print("\n" + "=" * 65)
                print("CONCURRENT SUBMISSION BENCHMARK")
                print(f"Participants: {participants}")
                print(f"Judge slots: {slots}")
                print(f"Peak active evaluations: {peak_active}")
                print(f"Successful (201): {counts[201]}")
                print(f"Busy (429): {counts[429]}")
                print(f"Unavailable (503): {counts[503]}")
                print(f"All HTTP statuses: {dict(counts)}")

                print(
                    "Mean controlled response time: "
                    f"{mean(r['elapsed_ms'] for r in results):.2f} ms"
                )

                print(
                    "Maximum controlled response time: "
                    f"{max(r['elapsed_ms'] for r in results):.2f} ms"
                )

                self.assertEqual(counts[201], slots)

                self.assertEqual(
                    counts[429],
                    participants - slots
                )

                self.assertEqual(
                    sum(counts.values()),
                    counts[201] + counts[429]
                )

                self.assertEqual(peak_active, slots)

                self.assertEqual(
                    Submission.objects.filter(
                        contest=contest
                    ).count(),
                    slots
                )

                # Retry every rejected submission after
                # the execution slots become available.

                retry_results = []

                for result in rejected_results:

                    retry = submit(result['index'])

                    retry_results.append(retry)

                    self.assertEqual(
                        retry['status'], 201
                    )

                # Replay a successful request using the
                # same idempotency key.

                replay = submit(0)

                self.assertEqual(
                    replay['status'], 200
                )

                self.assertTrue(
                    replay['body'].get('replay')
                )

                print(
                    f"Successful retries: "
                    f"{len(retry_results)}"
                )

                print(
                    "Duplicate request replay: PASSED"
                )

            # Verify final database consistency.

            submissions = Submission.objects.filter(
                contest=contest
            )

            entries = LeaderboardEntry.objects.filter(
                contest=contest
            )

            self.assertEqual(
                submissions.count(),
                participants
            )

            self.assertEqual(
                submissions.values('user_id')
                .distinct().count(),
                participants
            )

            self.assertFalse(
                submissions.exclude(
                    status='ACCEPTED',
                    score=5
                ).exists()
            )

            self.assertEqual(
                TestCaseResult.objects.filter(
                    submission__contest=contest
                ).count(),
                participants
            )

            self.assertEqual(
                entries.count(),
                participants
            )

            self.assertFalse(
                entries.exclude(
                    total_score=5,
                    problems_solved=1,
                    submissions_count=1
                ).exists()
            )

            self.assertEqual(
                list(
                    entries.order_by('rank')
                    .values_list('rank', flat=True)
                ),
                list(range(1, participants + 1))
            )

            print(
                f"Final saved submissions: "
                f"{submissions.count()}"
            )

            print(
                f"Final leaderboard entries: "
                f"{entries.count()}"
            )

            print("Database consistency: PASSED")
            print("=" * 65)

    def test_two_participants(self):
        self.run_workload(2)

    def test_five_participants(self):
        self.run_workload(5)

    def test_ten_participants(self):
        self.run_workload(10)

    def test_twenty_five_participants(self):
        self.run_workload(25)
    def test_twenty_five_participants_four_slots(self):
        self.run_workload(25, slots=4)

    def test_twenty_five_participants_eight_slots(self):
        self.run_workload(25, slots=8)

    def test_twenty_five_participants_sixteen_slots(self):
        self.run_workload(25, slots=16)