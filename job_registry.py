"""New jobs use Discord card IDs, old file-ID entries remain readable."""
from pathlib import Path
from copy import deepcopy
import storage
from printers import job_printer

JOBS_FILE = Path(__file__).parent / "jobs.json"
_registry: dict[str, dict] = {}


def load():
    global _registry
    _registry = storage.read(JOBS_FILE)


def save():
    storage.write(JOBS_FILE, _registry)


def all_jobs():
    return deepcopy(_registry)


def get(key):
    value = _registry.get(str(key))
    return deepcopy(value) if value is not None else None


def put(key, job):
    global _registry
    updated = deepcopy(_registry)
    updated[str(key)] = deepcopy(job)
    storage.write(JOBS_FILE, updated)
    _registry = updated


def key_for_queue_item(item):
    qid = str(item.get("id") or item.get("queue_id") or "")
    matches = [k for k, j in _registry.items() if qid and str(j.get("queue_id", "")) == qid]
    if len(matches) == 1:
        return matches[0]
    fid = str(item.get("library_file_id") or item.get("file_id") or "")
    matches = [k for k,j in _registry.items() if not j.get("queue_id")
        and str(j.get("file_id", k)) == fid and not j.get("notified_finish")
        and job_printer(j) == str(item.get("printer_id"))]
    return matches[0] if len(matches) == 1 else None


def get_for_queue_item(item):
    key = key_for_queue_item(item)
    return get(key) if key else None


def bind_legacy(key, items):
    """Bind only unique unfinished library-file matches; never guess from filenames."""
    job = get(key)
    if not job or job.get("queue_id") or job.get("notified_finish"):
        return job
    matches = [i for i in items if str(i.get("library_file_id")) == str(job.get("file_id", key))
        and str(i.get("printer_id")) == job_printer(job)
        and i.get("status") in ("pending", "printing")]
    if len(matches) == 1:
        job.update(queue_id=str(matches[0]["id"]), file_id=str(job.get("file_id", key)))
        put(key, job)
    return job
