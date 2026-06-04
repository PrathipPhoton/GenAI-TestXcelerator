"""Parse Java source files into a step-definition and page-object registry via AST."""

import re
from typing import Any

import javalang
from javalang import parser as javalang_parser
from javalang import tokenizer as javalang_tokenizer

CUCUMBER_ANNOTATIONS = frozenset({"Given", "When", "Then", "And", "But"})
_CUCUMBER_STEP_RE = re.compile(
    r'@(?P<ann>Given|When|Then|And|But)\s*\(\s*"([^"]*)"\s*\)',
    re.MULTILINE,
)


def _annotation_value(annotation) -> str | None:
    """Extract string literal from a Cucumber annotation element."""
    if not annotation.element:
        return None
    element = annotation.element
    if isinstance(element, javalang.tree.Literal):
        return element.value.strip('"').strip("'") if element.value else None
    if isinstance(element, javalang.tree.ElementArrayValue):
        values = element.values or []
        if values and isinstance(values[0], javalang.tree.Literal):
            return values[0].value.strip('"').strip("'")
    return None


def _method_params(method) -> list[str]:
    """Return parameter type names for a method declaration."""
    params = []
    for param in method.parameters or []:
        type_name = getattr(param.type, "name", str(param.type))
        params.append(type_name)
    return params


def _parse_cucumber_steps_regex(content: str) -> list[dict]:
    """Best-effort step extraction when the Java parser cannot read a file."""
    steps = []
    for match in _CUCUMBER_STEP_RE.finditer(content):
        ann = match.group(1)
        pattern = match.group(2)
        if not pattern:
            continue
        steps.append({
            "annotation": ann,
            "pattern": pattern,
            "methodName": "",
            "parameters": [],
            "signature": f"@{ann}(\"{pattern}\")",
        })
    return steps


def parse_java_source(content: str, rel_path: str = "") -> dict[str, Any]:
    """
    Parse Java source into classes, Cucumber steps, and public methods.

    Returns a dict with package, imports, classes (each with methods and cucumberSteps).
    On syntax/lexer error returns partial regex-extracted steps when possible.
    """
    try:
        tree = javalang.parse.parse(content)
    except (
        javalang_parser.JavaSyntaxError,
        javalang_tokenizer.LexerError,
        ValueError,
        TypeError,
    ) as exc:
        fallback_steps = _parse_cucumber_steps_regex(content)
        result = {"file": rel_path, "error": str(exc), "classes": []}
        if fallback_steps:
            result["classes"] = [{
                "name": "",
                "methods": [],
                "cucumberSteps": fallback_steps,
            }]
            result["parseFallback"] = "regex"
        return result

    package = tree.package.name if tree.package else ""
    imports = [imp.path for imp in (tree.imports or [])]

    classes = []
    for type_decl in tree.types or []:
        if not isinstance(type_decl, javalang.tree.ClassDeclaration):
            continue

        class_info = {
            "name": type_decl.name,
            "methods": [],
            "cucumberSteps": [],
        }

        for method in type_decl.methods or []:
            method_name = method.name
            params = _method_params(method)
            return_type = getattr(method.return_type, "name", str(method.return_type)) if method.return_type else "void"

            method_entry = {
                "name": method_name,
                "returnType": return_type,
                "parameters": params,
            }
            class_info["methods"].append(method_entry)

            for ann in method.annotations or []:
                if ann.name not in CUCUMBER_ANNOTATIONS:
                    continue
                pattern = _annotation_value(ann)
                if not pattern:
                    continue
                class_info["cucumberSteps"].append({
                    "annotation": ann.name,
                    "pattern": pattern,
                    "methodName": method_name,
                    "parameters": params,
                    "signature": f"@{ann.name}(\"{pattern}\") → {method_name}({', '.join(params)})",
                })

        classes.append(class_info)

    return {
        "file": rel_path,
        "package": package,
        "imports": imports,
        "classes": classes,
    }


def build_step_registry(ast_entries: list[dict]) -> list[dict]:
    """Flatten parsed AST entries into a searchable step-definition registry."""
    registry = []
    for entry in ast_entries:
        if entry.get("error"):
            continue
        rel_file = entry.get("file", "")
        for cls in entry.get("classes", []):
            class_name = cls.get("name", "")
            for step in cls.get("cucumberSteps", []):
                registry.append({
                    "file": rel_file,
                    "package": entry.get("package", ""),
                    "className": class_name,
                    "methodName": step.get("methodName", ""),
                    "annotation": step.get("annotation", ""),
                    "pattern": step.get("pattern", ""),
                    "parameters": step.get("parameters", []),
                    "signature": step.get("signature", ""),
                    "normalizedPattern": _normalize_step_pattern(step.get("pattern", "")),
                })
    return registry


def build_page_object_registry(ast_entries: list[dict]) -> list[dict]:
    """Flatten parsed AST entries into page-object class/method registry."""
    registry = []
    for entry in ast_entries:
        if entry.get("error"):
            continue
        rel_file = entry.get("file", "")
        if "page" not in rel_file.lower():
            continue
        for cls in entry.get("classes", []):
            methods = [
                {
                    "name": m.get("name", ""),
                    "returnType": m.get("returnType", ""),
                    "parameters": m.get("parameters", []),
                }
                for m in cls.get("methods", [])
                if not m.get("name", "").startswith("_")
            ]
            if methods:
                registry.append({
                    "file": rel_file,
                    "package": entry.get("package", ""),
                    "className": cls.get("name", ""),
                    "methods": methods,
                })
    return registry


def _normalize_step_pattern(pattern: str) -> str:
    """Normalize Cucumber patterns for fuzzy matching ({string} → placeholder)."""
    normalized = pattern.lower()
    normalized = re.sub(r"\{[^}]+\}", "{}", normalized)
    normalized = re.sub(r"<[^>]+>", "{}", normalized)
    normalized = re.sub(r"\s+", " ", normalized).strip()
    return normalized


def match_steps_to_story(story_text: str, step_registry: list[dict], top_k: int = 12) -> list[dict]:
    """
    Score step definitions against user story text using token overlap
    on normalized patterns and raw pattern text.
    """
    story_tokens = _tokenize(story_text)
    if not story_tokens:
        return []

    scored = []
    for step in step_registry:
        pattern = step.get("pattern", "")
        norm = step.get("normalizedPattern", "")
        pattern_tokens = _tokenize(pattern) | _tokenize(norm.replace("{}", " "))
        if not pattern_tokens:
            continue

        overlap = len(story_tokens & pattern_tokens)
        if overlap == 0:
            substring_bonus = 1 if any(t in story_text.lower() for t in pattern_tokens if len(t) > 4) else 0
            overlap = substring_bonus

        if overlap > 0:
            scored.append((overlap, step))

    scored.sort(key=lambda x: x[0], reverse=True)
    return [step for _, step in scored[:top_k]]


def _tokenize(text: str) -> set[str]:
    stopwords = {
        "the", "and", "for", "with", "that", "this", "from", "will", "should",
        "have", "been", "are", "was", "when", "then", "given", "user", "able",
        "can", "may", "into", "onto", "their", "they", "them",
    }
    words = re.findall(r"[a-zA-Z]{3,}", text.lower())
    return {w for w in words if w not in stopwords}


def parse_java_files_from_index(
    repo_path: str,
    step_definitions: list[dict],
    page_objects: list[dict],
    ext: str = ".java",
) -> list[dict]:
    """Parse Java files referenced in the framework index."""
    import os

    seen = set()
    ast_entries = []

    for group in (step_definitions, page_objects):
        for item in group:
            rel_path = item.get("file", "").replace("\\", "/")
            if not rel_path.endswith(ext) or rel_path in seen:
                continue
            seen.add(rel_path)
            abs_path = os.path.join(repo_path, rel_path)
            if not os.path.isfile(abs_path):
                continue
            try:
                with open(abs_path, "r", encoding="utf-8", errors="ignore") as f:
                    content = f.read()
            except OSError:
                continue
            ast_entries.append(parse_java_source(content, rel_path))

    return ast_entries
