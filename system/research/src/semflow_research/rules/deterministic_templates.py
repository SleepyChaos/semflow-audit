"""Small defensive rule templates used after a repeated compiler failure."""

from uuid import UUID

from semflow_contracts.modelio.stages import RuleResponseV6


def hardcoded_credentials_response(context):
    """Return a conservative Python literal detector for a confirmed CWE-798 target."""
    if (
        context.get("language") != "python"
        or context.get("purpose") != "vulnerability_detector"
    ):
        return None
    requirement = str(context.get("requirement", "")).lower()
    if not any(
        term in requirement for term in ("cwe-798", "hardcoded", "硬编码", "凭据")
    ):
        return None
    identifiers = context.get("output_contract", {}).get("knowledge_ids", [])
    if not identifiers:
        return None
    query = """/**
 * @id custom/hardcoded-credential-assignment
 * @name Hardcoded credential assignment
 * @description Find credential-looking names assigned literal strings.
 * @kind problem
 * @problem.severity warning
 * @precision medium
 * @tags security external/cwe/cwe-798
 */
import python

from Assign assignment, Name target, StringLiteral value
where target = assignment.getATarget() and
  value = assignment.getValue() and
  target.getId().regexpMatch("(?i).*(pass(word|wd)?|secret|token|api[_-]?key|credential).*")
select value, "Credential-like value is hardcoded in source."
"""
    positive = {
        "files": {"config.py": 'DATABASE_PASSWORD = "synthetic-config-value"\n'},
        "expected": [{"file": "config.py", "line": 1}],
    }
    negative = {
        "files": {
            "config.py": 'import os\nDATABASE_PASSWORD = os.environ.get("DATABASE_PASSWORD")\n'
        },
        "expected": [],
    }
    return RuleResponseV6.model_validate(
        {
            "purpose": "vulnerability_detector",
            "title": "Hardcoded credential assignment",
            "strategy": "new_query",
            "coverage_analysis": (
                "This bounded template covers literal strings assigned to credential-like "
                "Python names. It does not claim SQL, dataflow, or runtime coverage."
            ),
            "query": query,
            "modules": {},
            "knowledge_ids": [UUID(str(identifiers[0]))],
            "positive": positive,
            "negative": negative,
        }
    )
