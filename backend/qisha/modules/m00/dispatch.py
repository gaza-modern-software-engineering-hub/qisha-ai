"""Leased job process (W04-05 section 10, ADR-009).

The dispatcher login claims due jobs and reaps expired leases; it reads no
tenant data. The worker login executes one leased job at a time, and a second
worker connection extends that lease while the job runs. The process never
decides a final state itself: it reports why a job stopped, and the reaper
applies the retry bound.
"""
from hashlib import sha256
from logging import getLogger
from secrets import token_urlsafe
import signal
from threading import Event, Thread, current_thread, main_thread

_LOGGER = getLogger(__name__)
DISPATCHER_LOGIN = "qisha_dispatcher"
WORKER_LOGIN = "qisha_worker"


class LoginRejected(RuntimeError):
    """A connection does not use its own least-privileged login."""


def _checked(open_connection, login):
    db = open_connection()
    try:
        accepted = db.autocommit and db.execute("""
            SELECT session_user = %s AND current_user = session_user
                   AND NOT (role.rolsuper OR role.rolbypassrls OR role.rolinherit)
            FROM pg_roles AS role WHERE role.rolname = session_user
        """, (login,)).fetchone()[0]
    except BaseException:
        db.close()
        raise
    if not accepted:
        db.close()
        raise LoginRejected(login + " login required")
    return db


def _failure_code(error):
    """Only a known deterministic error is final; anything else is retried up to the bound."""
    from psycopg import DataError, IntegrityError, NotSupportedError, ProgrammingError

    if isinstance(error, PermissionError):
        return "authorization_lost"
    if isinstance(error, (TypeError, ValueError, LookupError, ArithmeticError, AttributeError,
                          DataError, IntegrityError, NotSupportedError, ProgrammingError)):
        return "non_retryable"
    return None


def _heartbeat(open_worker, proof, interval, done):
    try:
        with _checked(open_worker, WORKER_LOGIN) as db:
            while not done.wait(interval):
                if not db.execute("SELECT app.heartbeat_job(%s)", (proof,)).fetchone()[0]:
                    return
    except Exception as error:
        # The lease now runs out, and the fence refuses a late commit.
        _LOGGER.warning("qisha.job.heartbeat_stopped error=%s", type(error).__name__)


def _execute(open_worker, perform, job, proof, interval):
    done = Event()
    beat = Thread(target=_heartbeat, args=(open_worker, proof, interval, done), daemon=True)
    beat.start()
    failure = None
    try:
        with _checked(open_worker, WORKER_LOGIN) as db:
            perform(db, proof, job)
    except LoginRejected:
        raise
    except Exception as error:
        failure = error
    finally:
        done.set()
        beat.join()
    if failure is None:
        return
    code = _failure_code(failure)
    # Class name only: driver messages can carry row values.
    _LOGGER.log(30 if code is None else 40, "qisha.job.stopped job=%s error=%s code=%s",
                job, type(failure).__name__, code or "retry")
    if code is not None:
        try:
            with _checked(open_worker, WORKER_LOGIN) as db:
                db.execute("SELECT app.report_job_failure(%s,%s)", (proof, code))
        except LoginRejected:
            raise
        except Exception as error:
            _LOGGER.warning("qisha.job.report_failed job=%s error=%s", job, type(error).__name__)


def _reap(db):
    from psycopg import Error

    for (job,) in db.execute("SELECT job_id::text FROM app.expired_jobs()").fetchall():
        try:
            row = db.execute("SELECT outcome FROM app.reap_expired_job(%s)", (job,)).fetchone()
        except Error as error:
            if db.closed:
                raise
            # A cancellation may hold the batch; the next pass sees its outcome.
            _LOGGER.warning("qisha.job.reap_skipped job=%s error=%s", job, type(error).__name__)
            continue
        if row is not None:
            _LOGGER.log(30 if row[0] == "ready" else 40, "qisha.job.%s job=%s", row[0], job)


def _dispatch(db, open_worker, perform, stop, idle_seconds):
    while not stop.is_set():
        _reap(db)
        proof = token_urlsafe(32)
        row = db.execute("SELECT job_id::text,heartbeat_seconds FROM app.claim_next_job(%s)",
                         (sha256(proof.encode()).digest(),)).fetchone()
        if row is None:
            stop.wait(idle_seconds)
        else:
            _execute(open_worker, perform, row[0], proof, row[1])


def _run(open_dispatcher, open_worker, perform, stop, idle_seconds):
    from psycopg import OperationalError

    while not stop.is_set():
        try:
            # Check the worker login before a claim depends on it.
            _checked(open_worker, WORKER_LOGIN).close()
            with _checked(open_dispatcher, DISPATCHER_LOGIN) as db:
                _dispatch(db, open_worker, perform, stop, idle_seconds)
        except OperationalError as error:
            _LOGGER.warning("qisha.dispatcher.unavailable error=%s", type(error).__name__)
            stop.wait(idle_seconds)


def run(open_dispatcher, open_worker, perform, *, stop=None, idle_seconds=1.0):
    """Run until ``stop`` is set, or until SIGINT or SIGTERM when it is omitted.

    Stopping finishes the leased job, claims nothing more and closes every
    connection. ``perform(db, proof, job)`` must bind the lease proof itself.
    """
    if stop is not None:
        return _run(open_dispatcher, open_worker, perform, stop, idle_seconds)
    if current_thread() is not main_thread():
        raise RuntimeError("signal handling requires the main thread")
    stop = Event()
    previous = {number: signal.signal(number, lambda *_: stop.set())
                for number in (signal.SIGINT, signal.SIGTERM)}
    try:
        _run(open_dispatcher, open_worker, perform, stop, idle_seconds)
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)
