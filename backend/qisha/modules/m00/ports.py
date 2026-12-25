"""Public M00 job infrastructure port."""


def run_job_worker(open_dispatcher, open_worker, perform, **options):
    """Dispatch and execute leased jobs until the process is asked to stop."""
    from .dispatch import run

    return run(open_dispatcher, open_worker, perform, **options)
