"""Private verification-result cache keyed by immutable project identities.

Cache keys live beside stage artifacts and are intentionally absent from API
projections. A cache hit still goes through the queued/running worker lifecycle.
"""

import json
from pathlib import Path

from sqlmodel import Session, select

from app.adapters.artifacts import ArtifactStore
from app.core.db import engine
from app.persistence.stage_models import StageRun
from app.services.context_materials import digest


def suite_key(
    snapshot: str,
    candidate_ids: list[str],
    image: str,
    *,
    requirements: str = "",
    prompt_version: str = "1",
    model: str = "",
) -> str:
    return digest(
        {
            "kind": "verification_suite",
            "snapshot": snapshot,
            "candidate_ids": sorted(map(str, candidate_ids)),
            "image": image,
            "requirements": requirements,
            "prompt_version": prompt_version,
            "model": model,
        }
    )


def comparison_key(identity: dict, image_id: str) -> str:
    return digest(
        {"kind": "verification_comparison", "identity": identity, "image": image_id}
    )


def _key_path(stage_id, kind: str) -> Path:
    return ArtifactStore().directory(str(stage_id)) / f"{kind}-cache-key.json"


def save_key(stage_id, kind: str, key: str) -> None:
    path = _key_path(stage_id, kind)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps({"key": key}, sort_keys=True), encoding="utf-8")
    temporary.replace(path)


def find_stage(audit_id, kind: str, key: str) -> StageRun | None:
    with Session(engine) as session:
        rows = session.exec(
            select(StageRun)
            .where(
                StageRun.audit_id == audit_id,
                StageRun.kind == kind,
                StageRun.status == "completed",
            )
            .order_by(StageRun.created_at.desc())
        ).all()
        for row in rows:
            path = _key_path(row.id, kind)
            try:
                saved = json.loads(path.read_text(encoding="utf-8"))
            except OSError, ValueError:
                continue
            if saved.get("key") == key:
                session.expunge(row)
                return row
    return None
