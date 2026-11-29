"""Conservative source-only detectors for common security properties.

These observations are independent static hints. They carry source locations
and a confidence label, but they never become supported vulnerabilities by
themselves.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

RULES = {
    "hardcoded-credential": "hardcoded_credentials",
    "sensitive-response": "sensitive_response",
    "business-access-control": "business_access_control",
    "state-integrity": "state_integrity",
    "resource-limit": "resource_limits",
}


def _row(
    rule_id: str, path: Path, line: int, message: str, confidence: str = "low"
) -> dict:
    return {
        "rule_id": rule_id,
        "security_property": RULES[rule_id],
        "file": path.as_posix(),
        "line": line,
        "message": message,
        "confidence": confidence,
        "status": "observation",
        "meaning": "Static hint requiring source evidence and the normal review gate",
    }


def _python_rows(path: Path, tree: ast.AST) -> list[dict]:
    rows = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            names = [
                target.id.lower()
                for target in node.targets
                if isinstance(target, ast.Name)
            ]
            if (
                any(
                    term in name
                    for name in names
                    for term in ("password", "secret", "token", "api_key", "apikey")
                )
                and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)
                and len(node.value.value) >= 4
            ):
                rows.append(
                    _row(
                        "hardcoded-credential",
                        path,
                        node.lineno,
                        "Credential-like value is assigned a source-visible string",
                    )
                )
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            decorators = [ast.unparse(d) for d in node.decorator_list]
            route = any(
                "route(" in value or "get(" in value or "post(" in value
                for value in decorators
            )
            body = ast.unparse(node)
            if (
                route
                and any(
                    term in body
                    for term in (
                        "request.form",
                        "request.args",
                        "request.json",
                        "request.files",
                    )
                )
                and not any(
                    term in body
                    for term in (
                        "login_required",
                        "authorize",
                        "permission",
                        "current_user",
                    )
                )
            ):
                rows.append(
                    _row(
                        "business-access-control",
                        path,
                        node.lineno,
                        "Route reads request data without a visible local authorization guard",
                    )
                )
            if (
                route
                and any(
                    term in body
                    for term in ("db.", ".commit(", "os.remove", "shutil.rmtree")
                )
                and any(
                    'methods=["GET"]' in value
                    or "methods=['GET']" in value
                    or "@app.get" in value
                    for value in decorators
                )
            ):
                rows.append(
                    _row(
                        "state-integrity",
                        path,
                        node.lineno,
                        "State-changing operation is reachable from a GET route",
                    )
                )
            if (
                route
                and any(term in body for term in ("<html", "<h1", "<body", "str("))
                and any(term in body for term in ("request.", "cookies", "args"))
            ):
                rows.append(
                    _row(
                        "sensitive-response",
                        path,
                        node.lineno,
                        "Request-derived data is returned through a response construction",
                    )
                )
            if any(
                term in body
                for term in (
                    "request.files",
                    "read()",
                    "json.loads(",
                    "yaml.safe_load(",
                )
            ) and not any(
                term in body
                for term in ("MAX_CONTENT_LENGTH", "max_size", "content_length")
            ):
                rows.append(
                    _row(
                        "resource-limit",
                        path,
                        node.lineno,
                        "Input or file processing has no visible size limit",
                    )
                )
    return rows


def _text_rows(path: Path, text: str) -> list[dict]:
    rows = []
    for index, line in enumerate(text.splitlines(), 1):
        if re.search(
            r"\b(password|secret|token|api[_-]?key)\b\s*[:=]\s*['\"][^'\"]{4,}['\"]",
            line,
            re.IGNORECASE,
        ):
            rows.append(
                _row(
                    "hardcoded-credential",
                    path,
                    index,
                    "Credential-like literal appears in source text",
                )
            )
        if re.search(
            r"(res\.(send|json)|response\s*=|return)\b.*\b(password|secret|token)\b",
            line,
            re.IGNORECASE,
        ):
            rows.append(
                _row(
                    "sensitive-response",
                    path,
                    index,
                    "Response construction includes a sensitive value",
                )
            )
        if re.search(
            r"(app|router)\.(get|post|put|patch|delete)\s*\([^)]*", line, re.IGNORECASE
        ) and re.search(r"(password|token|account|admin|user)", line, re.IGNORECASE):
            rows.append(
                _row(
                    "business-access-control",
                    path,
                    index,
                    "Sensitive route declaration requires an authorization review",
                )
            )
        if re.search(
            r"\b(GET|app\.get)\b.*\b(delete|update|reset|remove)\b", line, re.IGNORECASE
        ):
            rows.append(
                _row(
                    "state-integrity",
                    path,
                    index,
                    "State-changing route appears to use GET",
                )
            )
        if re.search(
            r"(readFile|read\(|JSON\.parse|bodyParser)\b", line
        ) and not re.search(r"(limit|maxSize|max_length)", text, re.IGNORECASE):
            rows.append(
                _row(
                    "resource-limit",
                    path,
                    index,
                    "Input or file processing has no visible size limit",
                )
            )
    return rows


def scan_source(root: Path, language: str) -> list[dict]:
    """Return deterministic observations for inspectable source files."""

    suffixes = {".py"} if language == "python" else {".js", ".jsx", ".ts", ".tsx"}
    rows = []
    for path in sorted(
        p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in suffixes
    ):
        try:
            text = path.read_text()
        except (OSError, UnicodeError):
            continue
        relative = path.relative_to(root)
        if language == "python":
            try:
                rows.extend(_python_rows(relative, ast.parse(text)))
            except SyntaxError:
                rows.extend(_text_rows(relative, text))
        else:
            rows.extend(_text_rows(relative, text))
    return rows
