from app.jobs.celery_app import celery_app


@celery_app.task(name="audit.archive_fallback")
def execute_archive_fallback(identifier: str, scan: bool) -> None:
    from app.application.archive_fallback import attempt_fallback

    attempt_fallback(identifier, scan)
