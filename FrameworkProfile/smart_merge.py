"""Smart target file resolution and deduplicating merge for framework changes."""

import re

from FrameworkProfile.change_parser import merge_content, resolve_target_filename
from FrameworkProfile.ast_parser import _normalize_step_pattern

MIN_RAG_MERGE_SCORE = 0.42
JAVA_CLASS_PATTERN = re.compile(r"public\s+(?:class|interface)\s+(\w+)")
CUCUMBER_STEP_PATTERN = re.compile(
    r"@(?:Given|When|Then|And|But)\s*\(\s*\"([^\"]+)\"\s*\)",
    re.IGNORECASE,
)
SCENARIO_BLOCK_PATTERN = re.compile(
    r"^\s*(Scenario(?: Outline)?|Background):\s*(.+)$",
    re.MULTILINE | re.IGNORECASE,
)
IMPORT_PATTERN = re.compile(r"^\s*import\s+[\w.]+;\s*$", re.MULTILINE)


def _artifact_rag_types(artifact_type: str) -> set[str]:
    if artifact_type == "feature":
        return {"feature"}
    if artifact_type == "stepDef":
        return {"stepDef", "astStep"}
    if artifact_type == "pageObject":
        return {"pageObject"}
    return set()


def _query_for_artifact(new_content: str, story_key: str, artifact_type: str) -> str:
    parts = [story_key, new_content[:2500]]
    class_match = JAVA_CLASS_PATTERN.search(new_content)
    if class_match:
        parts.append(class_match.group(1))
    if artifact_type == "feature":
        for m in SCENARIO_BLOCK_PATTERN.finditer(new_content):
            parts.append(m.group(2))
    return " ".join(parts)


def _class_in_content(new_content: str) -> str | None:
    match = JAVA_CLASS_PATTERN.search(new_content or "")
    return match.group(1) if match else None


def _find_file_by_class_name(
    class_name: str,
    artifact_type: str,
    catalog: dict,
    framework_index: dict | None,
) -> str | None:
    if not class_name:
        return None

    ext_hint = ".feature" if artifact_type == "feature" else ".java"
    class_lower = class_name.lower()

    for rel_path, meta in (catalog or {}).items():
        if not rel_path.endswith(ext_hint):
            continue
        content = (meta.get("content") or "") if isinstance(meta, dict) else ""
        if re.search(rf"\bclass\s+{re.escape(class_name)}\b", content):
            return rel_path.replace("\\", "/")

    if framework_index and artifact_type == "stepDef":
        for sd in framework_index.get("stepDefinitions", []):
            if sd.get("className", "").lower() == class_lower:
                return sd.get("file", "").replace("\\", "/")

    if framework_index and artifact_type == "pageObject":
        for po in framework_index.get("pageObjects", []):
            if po.get("className", "").lower() == class_lower:
                return po.get("file", "").replace("\\", "/")
        for po in framework_index.get("astRegistry", {}).get("pageObjects", []):
            if po.get("className", "").lower() == class_lower:
                return po.get("file", "").replace("\\", "/")

    return None


def resolve_smart_target(
    artifact_type: str,
    new_content: str,
    story_key: str,
    profile: dict,
    catalog: dict,
    framework_index: dict | None = None,
    rag_store=None,
) -> tuple[str, str]:
    """
    Pick the best existing file to update, or the default new-file path.

    Returns (relative_path, merge_reason).
    """
    default_path = resolve_target_filename(
        artifact_type, story_key, profile, catalog or {}
    )

    if not profile.get("reuseExistingSteps", True):
        return default_path, "new_file"

    reasons = []

    generated_class = _class_in_content(new_content)
    if generated_class:
        by_class = _find_file_by_class_name(
            generated_class, artifact_type, catalog, framework_index
        )
        if by_class:
            return by_class, f"matched_class:{generated_class}"

    story_path = resolve_target_filename(
        artifact_type, story_key, profile, catalog or {}
    )
    if story_path != default_path or (catalog and story_path in catalog):
        reasons.append("story_key_file")

    if rag_store and getattr(rag_store, "chunk_count", 0) > 0:
        query = _query_for_artifact(new_content, story_key, artifact_type)
        hits = rag_store.search(query, top_k=6, min_score=0.05)
        allowed = _artifact_rag_types(artifact_type)
        for hit in hits:
            if hit.get("type") not in allowed:
                continue
            score = hit.get("score", 0)
            if score < MIN_RAG_MERGE_SCORE:
                continue
            rel_file = (hit.get("file") or "").replace("\\", "/")
            if not rel_file:
                continue
            if catalog and rel_file not in catalog:
                continue
            return rel_file, f"rag:{hit.get('type')}:score={score}"

    if story_path in (catalog or {}):
        return story_path, "story_key_existing"

    return default_path, "new_file"


def merge_content_smart(
    existing: str,
    new_content: str,
    artifact_type: str,
    framework_index: dict | None = None,
) -> str:
    """Merge generated content into an existing file with duplicate detection."""
    if not existing:
        return new_content
    if not new_content:
        return existing

    if artifact_type == "feature":
        return _merge_feature_smart(existing, new_content)

    return _merge_java_smart(existing, new_content, framework_index, artifact_type)


def _merge_feature_smart(existing: str, new_content: str) -> str:
    """Append scenarios not already present (by title and step lines)."""
    existing_lower = existing.lower()
    existing_titles = set(
        m.group(2).strip().lower()
        for m in SCENARIO_BLOCK_PATTERN.finditer(existing)
    )

    blocks_to_add = []
    for match in re.finditer(
        r"^\s*(Scenario(?: Outline)?|Background):.+?(?=^\s*(?:Scenario|Background):|\Z)",
        new_content,
        re.MULTILINE | re.DOTALL | re.IGNORECASE,
    ):
        block = match.group(0).strip()
        title_match = SCENARIO_BLOCK_PATTERN.search(block)
        title = title_match.group(2).strip().lower() if title_match else ""
        if title and title in existing_titles:
            continue
        step_sig = " ".join(
            ln.strip().lower()
            for ln in block.splitlines()
            if re.match(r"^\s*(Given|When|Then|And|But)\s+", ln, re.I)
        )
        if step_sig and step_sig in existing_lower:
            continue
        blocks_to_add.append(block)
        if title:
            existing_titles.add(title)

    if not blocks_to_add:
        return existing

    merged = existing.rstrip()
    if "Feature:" in new_content and "Feature:" not in existing:
        feat_match = re.search(r"^Feature:.+$", new_content, re.MULTILINE | re.IGNORECASE)
        if feat_match and feat_match.group(0) not in existing:
            merged = feat_match.group(0) + "\n" + merged

    return merged + "\n\n" + "\n\n".join(blocks_to_add) + "\n"


def _existing_step_patterns(existing: str, framework_index: dict | None) -> set[str]:
    patterns = set()
    for m in CUCUMBER_STEP_PATTERN.finditer(existing):
        patterns.add(_normalize_step_pattern(m.group(1)))

    if framework_index:
        for step in framework_index.get("astRegistry", {}).get("steps", []):
            pat = step.get("pattern") or step.get("normalizedPattern", "")
            if pat:
                patterns.add(_normalize_step_pattern(pat))

    return patterns


def _merge_java_smart(
    existing: str,
    new_content: str,
    framework_index: dict | None,
    artifact_type: str,
) -> str:
    """Merge Java: imports, then methods/step defs without duplicate patterns or names."""
    existing_patterns = _existing_step_patterns(existing, framework_index)
    existing_methods = set(
        m.group(1)
        for m in re.finditer(
            r"(?:public|private|protected)\s+[\w<>\[\],\s]+\s+(\w+)\s*\(",
            existing,
        )
    )

    new_imports = IMPORT_PATTERN.findall(new_content)
    merged = existing
    for imp in new_imports:
        if imp.strip() not in merged:
            package_match = re.search(r"^package\s+[\w.]+;\s*", merged, re.MULTILINE)
            if package_match:
                insert_at = package_match.end()
                merged = merged[:insert_at] + "\n" + imp.strip() + merged[insert_at:]
            else:
                merged = imp.strip() + "\n" + merged

    method_blocks = re.findall(
        r"((?:@\w+\([^)]*\)\s*)*(?:public|private|protected)\s+[\w<>\[\],\s]+\s+\w+\s*\([^)]*\)\s*(?:throws\s+[\w,\s]+)?\s*\{[^}]*\})",
        new_content,
        re.DOTALL,
    )
    if not method_blocks and artifact_type in ("stepDef", "pageObject"):
        class_match = JAVA_CLASS_PATTERN.search(new_content)
        if class_match and class_match.group(1) in existing:
            return merged

    for method in method_blocks:
        method = method.strip()
        step_match = CUCUMBER_STEP_PATTERN.search(method)
        if step_match:
            norm = _normalize_step_pattern(step_match.group(1))
            if norm in existing_patterns:
                continue
            existing_patterns.add(norm)

        sig_match = re.search(
            r"(?:public|private|protected)\s+[\w<>\[\],\s]+\s+(\w+)\s*\(",
            method,
        )
        method_name = sig_match.group(1) if sig_match else None
        if method_name and method_name in existing_methods:
            continue
        if method_name:
            existing_methods.add(method_name)

        if method in merged:
            continue

        if merged.rstrip().endswith("}"):
            merged = merged.rstrip()[:-1].rstrip() + "\n\n" + method + "\n}\n"
        else:
            merged = merged.rstrip() + "\n\n" + method + "\n"

    new_class = _class_in_content(new_content)
    existing_class = _class_in_content(existing)
    if (
        new_class
        and existing_class
        and new_class == existing_class
        and not method_blocks
    ):
        return merged

    if not method_blocks and new_content.strip() not in merged:
        return merge_content(existing, new_content, artifact_type)

    return merged
