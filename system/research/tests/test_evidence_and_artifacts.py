from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from semflow_contracts.errors import ResearchError
from semflow_research.runtime.artifacts import LocalArtifacts


def test_fresh_discovery_tool_read_records_returned_source(tmp_path):
    from semflow_research.discovery.review_tools import gather_review_tool

    path = tmp_path / "module.py"
    path.write_text("value = 7\n")
    evidence = Mock()
    evidence.allowed.return_value = path
    evidence.read.return_value = {
        "id": "read-evidence",
        "kind": "code",
        "reference": {"file": "module.py", "start_line": 1, "end_line": 1},
        "content": path.read_text(),
    }
    records = Mock()
    records.get.return_value.result = {}
    service = SimpleNamespace(
        _kernel=object(),
        repository=records,
        evidence=evidence,
        execution_id="test-execution",
        inputs=SimpleNamespace(max_context_chars=10000),
    )
    arguments = {"file": "module.py", "start_line": 1, "end_line": 1}
    result = gather_review_tool(
        service,
        {"evidence": [], "tool_trace": [], "anchors": []},
        {"name": "read_source", "arguments": arguments},
    )

    evidence.read.assert_called_once_with(**arguments)
    assert result["evidence"] == [evidence.read.return_value]
    assert result["tool_trace"][0]["evidence_id"] == "read-evidence"
    assert result["latest_tool_observation"]["pagination"]["complete_requested_range"]


def test_real_code_evidence_has_verified_source_and_byte_identity(research_case):
    case = research_case
    evidence = case.reader.read("app.py", 1, 1)
    assert case.artifacts.read(evidence.content) == b"value = eval(input())"
    assert evidence.snapshot_id == case.snapshot.snapshot_id
    assert evidence.location.file_sha256 == case.reader.files["app.py"].sha256
    case.reader.validate(evidence)


def test_valid_schema_with_invented_evidence_bytes_is_rejected(research_case):
    case = research_case
    actual = case.reader.read("app.py", 1, 1)
    invented = case.artifacts.commit(
        b"Invented source text",
        kind="source_slice",
        schema_version="test/1",
        media_type="text/plain",
    )
    forged = actual.model_copy(update={"content": invented, "digest": invented.sha256})
    with pytest.raises(ResearchError, match="cited source bytes"):
        case.reader.validate(forged)
    with pytest.raises(ResearchError, match="this snapshot"):
        case.reader.validate(
            actual.model_copy(
                update={"snapshot_id": uuid4(), "location": None, "kind": "knowledge"}
            )
        )


def test_source_change_extra_file_and_traversal_never_produce_evidence(research_case):
    case = research_case
    with pytest.raises(ResearchError, match="outside the snapshot"):
        case.reader.read("../outside.py", 1, 1)
    (case.source / "unfrozen.py").write_text("print('extra')")
    with pytest.raises(ResearchError, match="not frozen"):
        case.reader.read("app.py", 1, 1)
    (case.source / "unfrozen.py").unlink()
    (case.source / "app.py").write_text("print('changed')")
    with pytest.raises(ResearchError, match="changed"):
        case.reader.read("app.py", 1, 1)


def test_cross_execution_artifacts_require_exact_explicit_upstream(research_case):
    case = research_case
    ref = case.artifacts.commit(b"original", kind="log", schema_version="test/1")
    other_id = uuid4()
    unauthorized = LocalArtifacts(case.artifacts.root, other_id)
    with pytest.raises(ResearchError, match="explicit upstream"):
        unauthorized.read(ref)
    authorized = LocalArtifacts(case.artifacts.root, other_id, upstream=(ref,))
    assert authorized.read(ref) == b"original"
    with pytest.raises(ResearchError, match="explicit upstream"):
        authorized.read(ref.model_copy(update={"artifact_id": uuid4()}))


def test_artifact_tampering_is_detected_and_never_overwritten(research_case):
    case = research_case
    ref = case.artifacts.commit(b"original", kind="patch", schema_version="test/1")
    path = case.artifacts.root / str(case.execution_id) / ref.path
    path.write_bytes(b"modified")
    with pytest.raises(ResearchError, match="Artifact bytes"):
        case.artifacts.read(ref)
    with pytest.raises(ResearchError, match="Artifact bytes"):
        case.artifacts.commit(b"original", kind="patch", schema_version="test/1")
    assert path.read_bytes() == b"modified"


def test_symlink_source_and_artifact_escape_are_rejected(research_case, tmp_path):
    case = research_case
    ref = case.artifacts.commit(b"original", kind="log", schema_version="test/1")
    path = case.artifacts.root / str(case.execution_id) / ref.path
    outside = tmp_path / "outside"
    outside.write_bytes(b"original")
    path.unlink()
    path.symlink_to(outside)
    with pytest.raises(ResearchError, match="escaped"):
        case.artifacts.read(ref)
    (case.source / "link.py").symlink_to(case.source / "app.py")
    with pytest.raises(ResearchError, match="symlink"):
        case.reader.read("app.py", 1, 1)
