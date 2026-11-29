from app.services.context_materials import digest
from app.services.repair_comparison import reusable_result
from app.services.verification_cache import comparison_key, suite_key


def test_cache_keys_are_stable_and_include_immutable_inputs():
    suite = suite_key("snapshot-a", ["candidate-2", "candidate-1"], "sha256:image")
    assert suite == suite_key(
        "snapshot-a", ["candidate-1", "candidate-2"], "sha256:image"
    )
    assert suite != suite_key(
        "snapshot-b", ["candidate-1", "candidate-2"], "sha256:image"
    )
    assert suite != suite_key(
        "snapshot-a", ["candidate-1", "candidate-2"], "sha256:other"
    )
    assert suite != suite_key(
        "snapshot-a",
        ["candidate-1", "candidate-2"],
        "sha256:image",
        requirements="保持登录契约",
    )
    assert suite != suite_key(
        "snapshot-a", ["candidate-1", "candidate-2"], "sha256:image", prompt_version="2"
    )
    assert suite != suite_key(
        "snapshot-a",
        ["candidate-1", "candidate-2"],
        "sha256:image",
        model="other-model",
    )
    comparison = comparison_key({"patch_hash": "p", "suite_hash": "s"}, "sha256:image")
    assert comparison == comparison_key(
        {"suite_hash": "s", "patch_hash": "p"}, "sha256:image"
    )
    assert comparison != comparison_key(
        {"patch_hash": "q", "suite_hash": "s"}, "sha256:image"
    )


def test_only_integrity_checked_passed_comparisons_are_reusable():
    identity = {"patch_hash": "p", "suite_hash": "s"}
    result = {
        "status": "passed",
        "identity": identity,
        "image_id": "sha256:image",
        "cases": [],
    }
    result["receipt_hash"] = digest(result)
    assert reusable_result(result, identity, "sha256:image")
    assert not reusable_result(
        {**result, "status": "inconclusive"}, identity, "sha256:image"
    )
    assert not reusable_result(
        {**result, "image_id": "sha256:other"}, identity, "sha256:image"
    )
    assert not reusable_result(
        {**result, "receipt_hash": "tampered"}, identity, "sha256:image"
    )
