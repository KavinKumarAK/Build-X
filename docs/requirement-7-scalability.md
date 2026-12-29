# Requirement 7 - Scalability

## Overview

Build-X has been enhanced to support concurrent programming
contest submissions through an optimized leaderboard and
a persistent asynchronous evaluation queue.

## Implemented Features

- Batched leaderboard creation and updates.
- Reduced database queries during leaderboard recalculation.
- Configurable judge execution slots.
- Persistent submission queue.
- Atomic job claiming.
- Background evaluation workers.
- Per-user and global queue limits.
- Idempotent submission requests.
- Automatic retries with exponential backoff.
- Expired worker lease recovery.
- Protection against duplicate result persistence.
- Asynchronous submission API.
- Frontend submission status polling.
- Recovery of outstanding submissions after browser refresh.
- Synchronous execution compatibility.

## Leaderboard Performance

The following local SQLite benchmark was recorded using
200 participants and 1,000 submissions.

| Operation | Queries | Execution Time |
|---|---:|---:|
| Score calculation | 1 | 15.87 ms |
| Initial leaderboard creation | 10 | 30.46 ms |
| Unchanged leaderboard recalculation | 7 | 19.45 ms |
| Leaderboard API | 4 | 17.20 ms |
| Recalculation with 200 changed entries | 10 | 233.55 ms |

These timings are specific to the local test environment.

## Concurrent Submission Benchmark

Controlled synchronous submission testing with 25 participants:

| Judge Slots | Initial Successes | Busy Responses |
|---|---:|---:|
| 2 | 2 | 23 |
| 4 | 4 | 21 |
| 8 | 8 | 17 |
| 16 | 16 | 9 |

All participants were successfully processed after retries.

No duplicate saved submissions or database consistency
failures were reported in these benchmarks.

## Concurrent Queue Claiming

A controlled benchmark with 25 available jobs and 16
concurrent workers produced:

- Successful claims: 16
- Unique claimed jobs: 16
- Remaining queued jobs: 9
- Duplicate claims: 0
- Database consistency: Passed

## Asynchronous Submission Architecture

Student submission
    -> Django Submission API
    -> Persistent database queue
    -> Background evaluation worker
    -> Judge engine
    -> Atomic result persistence
    -> Leaderboard update
    -> Frontend status polling

## Configuration

Asynchronous submission processing is opt-in.

BUILD_X_ASYNC_SUBMISSIONS=1

The web server and worker processes must use the same
database and shared local lock directory.

Start the worker using:

    python manage.py submission_worker --name worker-1

For single-cycle processing:

    python manage.py submission_worker --once

For a custom polling interval:

    python manage.py submission_worker --poll-seconds 2

## Failure Recovery

Temporary evaluation failures trigger automatic retries.

Expired worker leases allow abandoned jobs to be recovered.

Outdated worker claims cannot overwrite results belonging
to a newer worker.

Submissions that exhaust their evaluation attempts receive
a SYSTEM_ERROR verdict and do not contribute to rankings.

## Limitations

The current queue implementation supports SQLite on a
single machine with a shared filesystem.

The recorded benchmarks use controlled workloads.

Production-scale and multi-server capacity have not
been established by these tests.

A worker interruption can cause evaluation to be repeated,
but stale claims cannot persist duplicate final results.