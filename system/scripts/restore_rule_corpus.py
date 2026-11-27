"""Restore curated production references and validated examples from installed packs."""

import argparse
import hashlib
import json
from pathlib import Path

import yaml
from app.adapters.codeql.custom import fixed_dependencies
from app.adapters.retrieval.knowledge import import_knowledge
from app.core.audit_config import audit_settings

LANGUAGES = ("python", "javascript")
VALIDATION_KINDS = {"compile_only", "compiler_only", "official_development_test"}


def index_sources(identity, suffix):
    name, version = identity.split("@", 1)
    directory = audit_settings.CODEQL_PACK_PATH / name / version
    pack = yaml.safe_load((directory / "qlpack.yml").read_text())
    if (pack["name"], pack["version"]) != (name, version):
        raise ValueError(f"Installed pack identity mismatch: {identity}")
    files = {}
    for path in sorted(directory.rglob(f"*{suffix}")):
        relative = path.relative_to(directory)
        if ".codeql" in relative.parts or not path.is_file():
            continue
        source = path.read_bytes()
        files.setdefault(hashlib.sha256(source).hexdigest(), (relative, source))
    return pack["buildMetadata"]["sha"], files


def restore_plan(manifest):
    for language in LANGUAGES:
        query_pack = getattr(audit_settings, f"{language.upper()}_QUERY_PACK")
        library = f"codeql/{language}-all"
        version = fixed_dependencies(language)[library]["version"]
        for role, identity, suffix in (
            ("reference", f"{library}@{version}", ".qll"),
            ("rule_example", query_pack, ".ql"),
        ):
            commit, sources = index_sources(identity, suffix)
            found = False
            for row in manifest[role]:
                if row["language"] != language:
                    continue
                metadata = row["metadata"]
                validation = metadata.get("validation")
                if role == "rule_example" and (
                    not isinstance(validation, dict)
                    or validation.get("status") != "passed"
                    or validation.get("kind") not in VALIDATION_KINDS
                ):
                    continue
                expected = metadata["source_sha256"]
                if (
                    metadata.get("trust") != "pinned_codeql_source"
                    or metadata.get("api_version") != version
                    or metadata.get("commit") != commit
                    or expected not in sources
                ):
                    raise ValueError(
                        f"Curated source does not match {identity}: {expected}"
                    )
                relative, source = sources[expected]
                provenance = {
                    key: metadata[key]
                    for key in (
                        "trust",
                        "license",
                        "source_sha256",
                        "api_version",
                        "commit",
                        "cwe",
                        "cwe_ids",
                        "dependencies",
                    )
                    if key in metadata
                }
                provenance["source_url"] = (
                    f"https://github.com/github/codeql/blob/{commit}/{language}/ql/"
                    f"{'lib' if role == 'reference' else 'src'}/{relative.as_posix()}"
                )
                if role == "rule_example":
                    provenance["validation"] = {
                        "status": validation["status"],
                        "kind": validation["kind"],
                    }
                title = (
                    f"{language} {row['topic']} API"
                    if role == "reference"
                    else row["title"]
                )
                text = f"# {title}\nSource: {identity}/{relative}\n\n{source.decode('utf-8')}"
                found = True
                yield (
                    role,
                    language,
                    title,
                    f"{role}:{identity}/{relative}",
                    text,
                    provenance,
                )
            if not found:
                raise ValueError(f"Curated corpus lacks {language} {role} documents")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "manifest", type=Path, help="Trusted production corpus manifest"
    )
    parser.add_argument(
        "--check", action="store_true", help="Verify all sources before import"
    )
    args = parser.parse_args()
    plan = list(restore_plan(json.loads(args.manifest.read_text())))
    imported = 0
    for role, language, title, source, text, provenance in plan:
        if not args.check:
            entry = import_knowledge(
                None,
                title,
                source,
                language,
                text,
                provenance,
                corpus=role,
                content_format="source" if role == "reference" else "markdown",
            )
            imported += not entry.get("deduplicated", False)
    print(f"Verified {len(plan)} pinned documents; imported {imported} new versions.")


if __name__ == "__main__":
    main()
