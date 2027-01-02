"""Public M00 job infrastructure port."""


def run_job_worker(open_dispatcher, open_worker, perform, **options):
    """Dispatch and execute leased jobs until the process is asked to stop."""
    from .dispatch import run

    return run(open_dispatcher, open_worker, perform, **options)


def bind_lease(db, proof):
    """Give the current transaction the authority of the leased job; a stale lease fails."""
    db.execute("SELECT app.bind_worker_lease(%s)", (proof,))


def handle_by_type(handlers):
    """Return one perform function that runs the handler of the leased job's own type."""
    def perform(db, proof, job):
        with db.transaction():
            bind_lease(db, proof)
            kind, = db.execute("SELECT type FROM core.job WHERE id = %s", (job,)).fetchone()
        return handlers[kind](db, proof, job)

    return perform
