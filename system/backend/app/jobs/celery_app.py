from celery import Celery

from app.core.audit_config import audit_settings

celery_app = Celery(
    "audit",
    broker=audit_settings.REDIS_URL,
    include=["app.jobs.scan", "app.jobs.stages", "app.jobs.archive_cache"],
)
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    task_track_started=True,
    worker_prefetch_multiplier=1,
    task_time_limit=None,
    task_annotations={
        "audit.knowledge_index": {"time_limit": audit_settings.SCAN_TIMEOUT * 8 + 120},
    },
    beat_schedule={
        "pending-stage-followups": {"task": "audit.stage_followups", "schedule": 60.0},
    },
)
