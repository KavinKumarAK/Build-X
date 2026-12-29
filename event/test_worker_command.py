"""Tests for the submission worker management command."""

from io import StringIO
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError

from django.db import OperationalError

from django.test import (
    SimpleTestCase,
    TestCase,
    override_settings,
)

from . import grading


COMMAND = (
    'event.management.commands.submission_worker'
)


@override_settings(
    BUILD_X_ASYNC_SUBMISSIONS=True
)
class WorkerCommandTests(SimpleTestCase):

    def setUp(self):

        self.stdout = StringIO()
        self.stderr = StringIO()

        self.run_worker = self.enterContext(
            patch(
                f'{COMMAND}.queue_worker.run_once'
            )
        )

        self.sleep = self.enterContext(
            patch(f'{COMMAND}.sleep')
        )

        self.enterContext(
            patch(
                f'{COMMAND}.close_old_connections'
            )
        )

    def run_command(self, **options):

        return call_command(
            'submission_worker',
            stdout=self.stdout,
            stderr=self.stderr,
            **options,
        )

    @override_settings(
        BUILD_X_ASYNC_SUBMISSIONS=False
    )
    def test_disabled_worker(self):

        with self.assertRaises(CommandError):
            self.run_command(once=True)

        self.run_worker.assert_not_called()

    def test_single_idle_cycle(self):

        self.run_worker.return_value = None

        self.run_command(
            name='test-worker',
            once=True,
        )

        self.run_worker.assert_called_once_with(
            'test-worker'
        )

        self.sleep.assert_not_called()

        self.assertIn(
            'No completed submission',
            self.stdout.getvalue(),
        )

    def test_single_successful_cycle(self):

        self.run_worker.return_value = (
            SimpleNamespace(
                pk=42,
                status='ACCEPTED',
            )
        )

        self.run_command(
            name='test-worker',
            once=True,
        )

        self.assertIn(
            'Submission #42: ACCEPTED',
            self.stdout.getvalue(),
        )

        self.sleep.assert_not_called()

    def test_automatic_worker_name(self):

        self.run_worker.return_value = None

        with patch(
            f'{COMMAND}.socket.gethostname',
            return_value='test-machine',
        ):

            self.run_command(once=True)

        name = self.run_worker.call_args.args[0]

        self.assertTrue(
            name.startswith('test-machine-')
        )

        self.assertLessEqual(len(name), 80)

    def test_invalid_worker_name(self):

        for name in ('', '   ', 'x' * 81):

            with self.subTest(name=name):

                with self.assertRaises(CommandError):

                    self.run_command(
                        name=name,
                        once=True,
                    )

        self.run_worker.assert_not_called()

    def test_invalid_poll_interval(self):

        invalid_values = (
            0,
            -1,
            100,
            float('nan'),
            float('inf'),
        )

        for value in invalid_values:

            with self.subTest(value=value):

                with self.assertRaises(CommandError):

                    self.run_command(
                        once=True,
                        poll_seconds=value,
                    )

        self.run_worker.assert_not_called()

    def test_continuous_idle_polling(self):

        self.run_worker.side_effect = [
            None,
            KeyboardInterrupt(),
        ]

        self.run_command(
            name='test-worker',
            poll_seconds=2,
        )

        self.assertEqual(
            self.run_worker.call_count,
            2,
        )

        self.sleep.assert_called_once_with(2)

        self.assertIn(
            'Worker interrupted',
            self.stdout.getvalue(),
        )

    def test_successful_jobs_do_not_wait(self):

        self.run_worker.side_effect = [
            SimpleNamespace(
                pk=1,
                status='ACCEPTED',
            ),
            None,
            KeyboardInterrupt(),
        ]

        self.run_command(
            name='test-worker',
            poll_seconds=2,
        )

        self.assertEqual(
            self.run_worker.call_count,
            3,
        )

        self.sleep.assert_called_once_with(2)

    def test_database_busy_retries(self):

        self.run_worker.side_effect = [
            OperationalError(
                'database is locked'
            ),
            KeyboardInterrupt(),
        ]

        self.run_command(
            name='test-worker',
            poll_seconds=2,
        )

        self.sleep.assert_called_once_with(2)

        self.assertIn(
            'Database busy. Retrying.',
            self.stderr.getvalue(),
        )

    def test_single_cycle_lock_timeout(self):

        self.run_worker.side_effect = (
            grading.Timeout('sqlite-writer')
        )

        with self.assertRaises(CommandError):

            self.run_command(
                name='test-worker',
                once=True,
            )

        self.sleep.assert_not_called()

    def test_unexpected_failure_is_not_hidden(self):

        self.run_worker.side_effect = (
            RuntimeError('Unexpected failure')
        )

        with self.assertRaises(RuntimeError):

            self.run_command(
                name='test-worker',
                once=True,
            )

    def test_non_contention_database_error(self):

        self.run_worker.side_effect = (
            OperationalError('no such table')
        )

        with self.assertRaises(OperationalError):

            self.run_command(
                name='test-worker',
                once=True,
            )


@override_settings(
    BUILD_X_ASYNC_SUBMISSIONS=True,
    BUILD_X_SLOTS=1,
)
class WorkerCommandIntegrationTests(TestCase):

    def test_real_empty_queue(self):

        root = self.enterContext(
            TemporaryDirectory()
        )

        self.enterContext(
            override_settings(
                CACHE_DIR=root,
                PROBLEMS_ROOT=root,
            )
        )

        stdout = StringIO()

        with patch(
            f'{COMMAND}.close_old_connections'
        ):

            call_command(
                'submission_worker',
                name='integration-worker',
                once=True,
                stdout=stdout,
            )

        self.assertIn(
            'No completed submission',
            stdout.getvalue(),
        )

        self.assertIn(
            'Submission worker stopped',
            stdout.getvalue(),
        )