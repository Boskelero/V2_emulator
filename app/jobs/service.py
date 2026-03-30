from app.jobs.models import Job


class JobService:
    """Creates and tracks jobs."""

    def __init__(self, logger):
        self.logger = logger
        self.jobs: dict[str, Job] = {}

    def create_job(self, name: str) -> Job:
        job = Job(name=name)
        self.jobs[job.id] = job
        self.logger.info("Created job %s", job.id)
        return job

    def get(self, job_id: str) -> Job | None:
        return self.jobs.get(job_id)

    def list_jobs(self) -> list[Job]:
        return list(self.jobs.values())
