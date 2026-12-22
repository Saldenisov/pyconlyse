"""Queue selection and sample concurrency. No result or database access."""

import os
from concurrent.futures import ThreadPoolExecutor
from threading import local


DEFAULT_TREATMENT_MAX_WORKERS = 6
_treatment_thread_context = local()


def _treatment_worker_count(task_count: int) -> int:
    """Bound treatment work by task count, configured limit, and available CPUs."""
    try:
        configured = int(
            os.environ.get(
                "PYCONLYSE_TREATMENT_MAX_WORKERS",
                str(DEFAULT_TREATMENT_MAX_WORKERS),
            )
        )
    except ValueError:
        configured = DEFAULT_TREATMENT_MAX_WORKERS
    available_cpus = max(1, int(getattr(os, 'process_cpu_count', os.cpu_count)() or 1))
    return max(
        1,
        min(
            max(1, int(task_count or 1)),
            max(1, configured),
            available_cpus,
        ),
    )


def next_batch(jobs):
    """Only adjacent manifest jobs have independent frozen Bruit identities."""
    batch = []
    for job in jobs:
        if job["status"] != "queued":
            continue
        if not (job["recipe"].get("provenance") or {}).get("vd2_project"):
            return batch or [job]
        batch.append(job)
    return batch


def run_batch(batch, run_job):
    if len(batch) == 1:
        run_job(batch[0], False)
        return
    with ThreadPoolExecutor(max_workers=_treatment_worker_count(len(batch)),
                            thread_name_prefix="treatment-sample") as pool:
        list(pool.map(lambda job: run_job(job, True), batch))
