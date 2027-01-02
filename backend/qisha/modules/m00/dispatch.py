"""Leased job process (W04-05 section 10, ADR-009).

The dispatcher login claims due jobs and reaps expired leases; it reads no
tenant data. The worker login executes one leased job at a time, and a second
worker connection extends that lease while the job runs. A job that outlives
its lease is stopped, and the process takes the next one. The process never
decides a final state itself: it reports why a job stopped, and the reaper
applies the retry bound.
"""
from ctypes import c_ulong, py_object, pythonapi
from hashlib import sha256
from logging import getLogger
from secrets import token_urlsafe
import signal
from threading import Event, Thread, current_thread, main_thread
from time import monotonic

_LOGGER = getLogger(__name__)
DISPATCHER_LOGIN = "qisha_dispatcher"
WORKER_LOGIN = "qisha_worker"
# The dispatcher asks for a heartbeat every third of the lease.
_LEASE_BEATS = 3
# An expired job that cannot be closed for this long is reported as an error, once per period.
_ESCALATE_SECONDS = 60


class LoginRejected(RuntimeError):
    """A connection does not use its own least-privileged login."""


class JobStopped(BaseException):
    """Raised inside a job that outlived its lease; job code must not handle it."""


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


def _keep_lease(open_worker, thread, proof, interval):
    """Extend the lease until the job ends; False when the lease is over and the job still runs."""
    thread.join(interval)
    if not thread.is_alive():
        return True
    try:
        with _checked(open_worker, WORKER_LOGIN) as db:
            while db.execute("SELECT app.heartbeat_job(%s)", (proof,)).fetchone()[0]:
                thread.join(interval)
                if not thread.is_alive():
                    return True
        # The lease of a job that has just completed is over too.
        thread.join(interval)
    except Exception as error:
        # The lease now runs out, and the fence refuses a late commit.
        _LOGGER.warning("qisha.job.heartbeat_stopped error=%s", type(error).__name__)
        thread.join(interval * _LEASE_BEATS)
    return not thread.is_alive()


def _stop_job(open_worker, thread, session, interval):
    """End the database session of a job without a lease, then the thread itself.

    The interpreter can interrupt Python code, not a blocked foreign call. A
    thread in such a call is left behind without a session or a lease.
    """
    try:
        with _checked(open_worker, WORKER_LOGIN) as db:
            db.execute("SELECT pg_terminate_backend(%s)", (session[0],) if session else (None,))
    except Exception as error:
        _LOGGER.warning("qisha.job.session_not_ended error=%s", type(error).__name__)
    pythonapi.PyThreadState_SetAsyncExc(c_ulong(thread.ident), py_object(JobStopped))
    thread.join(interval)


def _execute(open_worker, perform, job, proof, interval):
    """Run one leased job in its own thread, so that a hung job cannot hold the process."""
    session, failures = [], []

    def work():
        try:
            with _checked(open_worker, WORKER_LOGIN) as db:
                session.append(db.info.backend_pid)
                perform(db, proof, job)
        except BaseException as error:
            failures.append(error)

    thread = Thread(target=work, daemon=True)
    thread.start()
    if not _keep_lease(open_worker, thread, proof, interval):
        _stop_job(open_worker, thread, session, interval)
        if thread.is_alive():
            _LOGGER.error("qisha.job.abandoned job=%s", job)
            return
    if not failures:
        return
    failure = failures[0]
    if isinstance(failure, LoginRejected):
        raise failure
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


def _reap(db, failing):
    """Close or requeue each expired job; ``failing`` holds when closing one first failed."""
    from psycopg import Error

    expired = db.execute("SELECT tenant_id::text,job_id::text FROM app.expired_jobs()").fetchall()
    for key in failing.keys() - set(expired):
        del failing[key]
    for tenant, job in expired:
        try:
            row = db.execute("SELECT outcome FROM app.reap_expired_job(%s,%s)", (tenant, job)).fetchone()
        except Error as error:
            if db.closed:
                raise
            # A cancellation may hold the batch; the next pass sees its outcome.
            since = failing.setdefault((tenant, job), monotonic())
            overdue = monotonic() - since >= _ESCALATE_SECONDS
            if overdue:
                failing[tenant, job] = monotonic()
            _LOGGER.log(40 if overdue else 30, "qisha.job.%s job=%s error=%s",
                        "close_failing" if overdue else "reap_skipped", job, type(error).__name__)
            continue
        failing.pop((tenant, job), None)
        if row is not None:
            _LOGGER.log(30 if row[0] == "ready" else 40, "qisha.job.%s job=%s", row[0], job)


def _dispatch(db, open_worker, perform, types, stop, idle_seconds, failing):
    while not stop.is_set():
        _reap(db, failing)
        proof = token_urlsafe(32)
        row = db.execute("SELECT job_id::text,heartbeat_seconds FROM app.claim_next_job(%s,%s::text[])",
                         (sha256(proof.encode()).digest(), types)).fetchone()
        if row is None:
            stop.wait(idle_seconds)
        else:
            _execute(open_worker, perform, row[0], proof, row[1])


def _run(open_dispatcher, open_worker, perform, types, stop, idle_seconds):
    from psycopg import OperationalError

    failing = {}
    while not stop.is_set():
        try:
            # Check the worker login before a claim depends on it.
            _checked(open_worker, WORKER_LOGIN).close()
            with _checked(open_dispatcher, DISPATCHER_LOGIN) as db:
                _dispatch(db, open_worker, perform, types, stop, idle_seconds, failing)
        except OperationalError as error:
            _LOGGER.warning("qisha.dispatcher.unavailable error=%s", type(error).__name__)
            stop.wait(idle_seconds)


def run(open_dispatcher, open_worker, perform, *, types=None, stop=None, idle_seconds=1.0):
    """Run until ``stop`` is set, or until SIGINT, SIGTERM or the Windows break signal when it is omitted.

    Stopping finishes the leased job, claims nothing more and closes every
    connection. ``perform(db, proof, job)`` runs in its own thread and must
    bind the lease proof itself. Only jobs of ``types`` are claimed, or of any
    type when it is omitted.
    """
    types = None if types is None else list(types)
    if stop is not None:
        return _run(open_dispatcher, open_worker, perform, types, stop, idle_seconds)
    if current_thread() is not main_thread():
        raise RuntimeError("signal handling requires the main thread")
    stop = Event()
    previous = {number: signal.signal(number, lambda *_: stop.set())
                for number in (signal.SIGINT, signal.SIGTERM, getattr(signal, "SIGBREAK", signal.SIGINT))}
    try:
        _run(open_dispatcher, open_worker, perform, types, stop, idle_seconds)
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)
