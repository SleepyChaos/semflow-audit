"""Owner-scoped reuse of defensive report narratives, with audit-local citations."""

import hashlib
import json
from uuid import UUID

from sqlmodel import Session, select

from app.adapters.artifacts import ArtifactStore
from app.core.db import engine
from app.persistence.audit_models import AuditRun
from app.persistence.stage_models import StageRun
from app.services.archive_cache import pinned_chain

CACHE_VERSION = "defensive-report/1"
PROJECT_LABEL = "本次审计项目"
CACHE_FILE = "report-narrative-cache.json"


def digest(value):
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()


def cache_material(source):
    """Use aliases only for entities declared by this report, never arbitrary UUIDs."""
    material = {**source, "audit": {**source["audit"], "project_name": PROJECT_LABEL}}
    material["candidates"] = sorted(
        source["candidates"],
        key=lambda row: (
            digest(row.get("location")),
            row.get("identity_key", ""),
            row["title"],
        ),
    )
    material["evidence"] = sorted(
        source["evidence"], key=lambda row: (row["digest"], digest(row["reference"]))
    )
    aliases = {material["audit"]["id"]: "audit-1"}
    for collection in (
        "stages",
        "candidates",
        "evidence",
        "decisions",
        "repairs",
        "rules",
    ):
        for number, row in enumerate(material[collection], 1):
            aliases[row["id"]] = f"{collection}-{number}"

    for collection in ("candidates", "evidence", "decisions"):
        material[collection] = [
            {key: value for key, value in row.items() if key != "created_at"}
            for row in material[collection]
        ]
    for row in material["candidates"]:
        for field in ("classification", "review"):
            if row.get(field):
                row[field] = {
                    key: value
                    for key, value in row[field].items()
                    if key != "updated_at"
                }
    return _map(material, aliases), {
        alias: identifier for identifier, alias in aliases.items()
    }


def _map(value, aliases):
    if isinstance(value, dict):
        return {
            aliases.get(key, key): _map(item, aliases)
            for key, item in value.items()
            if key != "exploitation"
        }
    if isinstance(value, list):
        return [_map(item, aliases) for item in value]
    return aliases.get(value, value) if isinstance(value, str) else value


def local_narrative(narrative, aliases, project_name):
    def local(value):
        if isinstance(value, dict):
            return {key: local(item) for key, item in value.items()}
        if isinstance(value, list):
            return [local(item) for item in value]
        if isinstance(value, str):
            return aliases.get(value, value.replace(PROJECT_LABEL, project_name))
        return value

    return local(narrative)


def cache_key(stage, material):
    return digest(
        {
            "version": CACHE_VERSION,
            "prompt_version": stage.prompt_version,
            "policy": stage.model_config_snapshot,
            "material": material,
        }
    )


def find_narrative(audit, stage, key, *, session=None):
    if not audit.snapshot_hash or audit.status != "completed":
        return None
    if session is None:
        with Session(engine) as db:
            return find_narrative(audit, stage, key, session=db)
    query = (
        select(StageRun)
        .join(AuditRun, AuditRun.id == StageRun.audit_id)
        .where(
            AuditRun.owner_id == audit.owner_id,
            AuditRun.snapshot_hash == audit.snapshot_hash,
            AuditRun.status == "completed",
            StageRun.kind == "report",
            StageRun.status == "completed",
            StageRun.prompt_version == stage.prompt_version,
        )
        .order_by(StageRun.created_at.desc())
    )
    chain = pinned_chain(session, audit.id)
    if chain is not None:
        ids = chain.get("stages", {}).get("report", [])
        if not ids:
            return None
        query = query.where(StageRun.id.in_([UUID(value) for value in ids]))
    for origin in session.exec(query):
        path = ArtifactStore().directory(str(origin.id)) / CACHE_FILE
        try:
            cached = json.loads(path.read_text(encoding="utf-8"))
            if (
                cached["key"] == key
                and cached["narrative_sha256"] == digest(cached["narrative"])
                and cached["result_sha256"] == digest(origin.result)
            ):
                return cached["narrative"], str(origin.id), origin.model
        except OSError, KeyError, ValueError, TypeError:
            continue
    return None
