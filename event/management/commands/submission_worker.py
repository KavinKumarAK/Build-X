"""Management command for background submission processing."""

import math
import os
import socket

from time import sleep

from django.core.management.base import (
    BaseCommand,
    CommandError,
)

from django.db import (
    OperationalError,
    close_old_connections,
)

from event import (
    grading,
    queue_worker,
    queue_service,
    queue_recovery,
)


class Command(BaseCommand):

    help = (
        'Process queued programming contest submissions.'
    )

    def add_arguments(self, parser):

        parser.add_argument(
            '--name',
            type=str,
            default=None,
            help='Unique worker name.',
        )

        parser.add_argument(
            '--once',
            action='store_true',
            help='Run a single worker cycle.',
        )

        parser.add_argument(
            '--poll-seconds',
            type=float,
            default=2.0,
            help='Delay between idle polling cycles.',
        )

    def handle(self, *args, **options):

        try:
            queue_recovery.check_available()

        except queue_service.QueueUnavailable as exc:
            raise CommandError(str(exc)) from exc

        worker_name = options['name']
        poll_seconds = options['poll_seconds']
        once = options['once']

        if worker_name is None:
            hostname = socket.gethostname()[:60]

            worker_name = (
                f'{hostname}-{os.getpid()}'
            )

        worker_name = worker_name.strip()

        if not worker_name or len(worker_name) > 80:
            raise CommandError(
                'Worker name must contain 1 to 80 characters.'
            )

        if (
            not math.isfinite(poll_seconds)
            or poll_seconds < 0.1
            or poll_seconds > 60
        ):
            raise CommandError(
                'Polling interval must be between '
                '0.1 and 60 seconds.'
            )

        self.stdout.write(
            self.style.SUCCESS(
                f'Submission worker started: {worker_name}'
            )
        )

        self.stdout.write(
            f'Polling interval: {poll_seconds} seconds'
        )

        try:

            while True:

                completed = None

                try:

                    close_old_connections()

                    completed = queue_worker.run_once(
                        worker_name
                    )

                except grading.Timeout:

                    if once:
                        raise CommandError(
                            'Worker database lock unavailable.'
                        )

                    self.stderr.write(
                        self.style.WARNING(
                            'Worker lock busy. Retrying.'
                        )
                    )

                except OperationalError as exc:

                    message = str(exc).lower()

                    if (
                        'locked' not in message
                        and 'busy' not in message
                    ):
                        raise

                    if once:
                        raise CommandError(
                            'Database temporarily busy.'
                        ) from exc

                    self.stderr.write(
                        self.style.WARNING(
                            'Database busy. Retrying.'
                        )
                    )

                finally:
                    close_old_connections()

                if completed is not None:

                    self.stdout.write(
                        self.style.SUCCESS(
                            f'Submission #{completed.pk}: '
                            f'{completed.status}'
                        )
                    )

                if once:

                    if completed is None:
                        self.stdout.write(
                            'No completed submission this cycle.'
                        )

                    break

                # Wait only when no submission was completed.

                if completed is None:
                    sleep(poll_seconds)

        except KeyboardInterrupt:

            self.stdout.write(
                self.style.WARNING(
                    'Worker interrupted. Unfinished claimed '
                    'jobs can recover after lease expiry.'
                )
            )

        self.stdout.write(
            self.style.SUCCESS(
                f'Submission worker stopped: {worker_name}'
            )
        )