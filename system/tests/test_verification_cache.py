
from app.services.verification_cache import comparison_key, suite_key


def test_cache_keys_are_stable_and_include_immutable_inputs():
    suite = suite_key("snapshot-a", ["candidate-2", "candidate-1"], "sha256:image")
    assert suite == suite_key("snapshot-a", ["candidate-1", "candidate-2"], "sha256:image")
    assert suite != suite_key("snapshot-b", ["candidate-1", "candidate-2"], "sha256:image")
    assert suite != suite_key("snapshot-a", ["candidate-1", "candidate-2"], "sha256:other")
    comparison = comparison_key({"patch_hash": "p", "suite_hash": "s"}, "sha256:image")
    assert comparison == comparison_key({"suite_hash": "s", "patch_hash": "p"}, "sha256:image")
    assert comparison != comparison_key({"patch_hash": "q", "suite_hash": "s"}, "sha256:image")
