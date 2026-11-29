"""Ground CodeQL resolution and type errors in the execution's pinned library."""

import re

from semflow_research.adapters.codeql.custom import fixed_dependencies

UNRESOLVED_MEMBER = re.compile(
    r"\b(\w+)\(\) cannot be resolved for type (\w+(?:::\w+)*)\b"
)
INCOMPATIBLE_TYPES = re.compile(
    r"\b(\w+(?:::\w+)*) is (?:not compatible|incompatible) with (\w+(?:::\w+)*)\b"
)
UNRESOLVED_TYPE = re.compile(
    r"\b(?:could not resolve type|could not resolve module) ([A-Za-z_]\w*(?:::\w+)*)\b"
)
UNBOUND_VARIABLE = re.compile(r"'([A-Za-z_]\w*)' is not bound to a value")
CLASS_DECLARATION = re.compile(
    r"^([ \t]*)(?:(?:abstract|private|final|deprecated)\s+)*class\s+(\w+)\b"
)


def compiler_api_feedback(language, log, *, _kernel):
    missing = dict.fromkeys(
        (qualified, member) for member, qualified in UNRESOLVED_MEMBER.findall(log)
    )
    conflicts = list(dict.fromkeys(INCOMPATIBLE_TYPES.findall(log)))[:4]
    missing_types = list(dict.fromkeys(UNRESOLVED_TYPE.findall(log)))[:8]
    unbound = list(dict.fromkeys(UNBOUND_VARIABLE.findall(log)))[:8]
    types = list(
        dict.fromkeys(
            [qualified for qualified, _ in missing]
            + [qualified for pair in conflicts for qualified in pair]
            + missing_types
        )
    )[:4]
    feedback = {
        "status": "no_evidence",
        "unresolved_members": [
            {"type": qualified, "member": member}
            for qualified, member in missing
            if qualified in types
        ][:12],
        "incompatible_types": [
            {"actual": actual, "expected": expected} for actual, expected in conflicts
        ],
        "unresolved_types": missing_types,
        "unbound_variables": unbound,
    }
    if conflicts:
        feedback["repair_directive"] = (
            "Repair the reported type relation before retrying. A class used with "
            "instanceof must be compatible with the selected expression type. "
            "Do not extend AstExtended::StringPart for a Python expression string "
            "when StrConst is the selected type."
        )
    if not types:
        if unbound:
            feedback.update(
                status="completed",
                note="Compiler reported unbound variables. Bind each name in an exists/where guard before using it in a predicate.",
            )
        return feedback

    name = f"codeql/{language}-all"
    version = fixed_dependencies(language, _kernel=_kernel)[name]["version"]
    root = _kernel.settings.CODEQL_PACK_PATH / name / version
    excerpts = declaration_excerpts(root, types)
    if excerpts:
        feedback.update(
            status="completed",
            library=f"{name}@{version}",
            declarations=excerpts,
            note="Exact installed source excerpts. Prefer declared APIs and preserve the rule's scope.",
        )
    return feedback


def declaration_excerpts(root, types):
    excerpts = {}
    by_name = {}
    for qualified in types:
        by_name.setdefault(qualified.split("::")[-1], []).append(qualified)
    for path in sorted(root.rglob("*.qll")):
        relative = path.relative_to(root)
        if ".codeql" in relative.parts or path.is_symlink() or not path.is_file():
            continue
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeError):
            continue
        for index, line in enumerate(lines):
            match = CLASS_DECLARATION.match(line)
            if not match or match[2] not in by_name:
                continue
            for qualified in by_name[match[2]]:
                prefix = qualified.rsplit("::", 1)
                priority = len(prefix) == 2 and prefix[0].split("::")[-1] == path.stem
                if qualified in excerpts and (not priority or excerpts[qualified][0]):
                    continue
                end = index + 1
                if not line.rstrip().endswith("}"):
                    for end, following in enumerate(
                        lines[index + 1 : index + 24], index + 2
                    ):
                        if following.startswith(match[1] + "}"):
                            break
                excerpts[qualified] = (
                    priority,
                    {
                        "type": qualified,
                        "file": relative.as_posix(),
                        "module_file_matches_qualifier": priority,
                        "start_line": index + 1,
                        "end_line": end,
                        "source": "\n".join(lines[index:end]),
                    },
                )
    return [excerpts[qualified][1] for qualified in types if qualified in excerpts]
