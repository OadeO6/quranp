"""The worker library of Jobline.

A worker only writes `async def handle(job, progress) -> result`. The library does the rest: it
asks for work, gives signs of life, passes progress on, stops what it is asked to stop, and repeats
every call until it is answered.
"""

from jobline_worker.job import HandBackError, Handler, Job, JobFailedError, Progress
from jobline_worker.protocol import Protocol, RefusedError, UnavailableError
from jobline_worker.worker import Worker

__all__ = [
    "HandBackError",
    "Handler",
    "Job",
    "JobFailedError",
    "Progress",
    "Protocol",
    "RefusedError",
    "UnavailableError",
    "Worker",
]
