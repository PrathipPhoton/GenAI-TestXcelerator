"""Smart target file resolution and deduplicating merge for framework changes."""

import re

from FrameworkProfile.change_parser import merge_content, resolve_target_filename
from FrameworkProfile.java_artifacts import (
    derive_page_class_name,
    derive_step_def_class_name,
    is_story_key_artifact_class,
    extract_java_methods,
    methods_only_java,
    method_name_from_block,
)
from FrameworkProfile.templates import get_template
from FrameworkProfile.ast_parser import _normalize_step_pattern

MIN_RAG_MERGE_SCORE = 0.42
MIN_RAG_PAGE_OBJECT_SCORE = 0.32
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


def _find_best_page_object_file(
    story_text: str,
    story_key: str,
    framework_index: dict | None,
    catalog: dict | None,
) -> tuple[str, float]:
    """Pick best existing page object file from index by keyword overlap."""
    if not framework_index:
        return "", 0.0

    keywords = _story_keywords_from_text(story_text)
    best_path = ""
    best_score = 0.0

    for po in framework_index.get("pageObjects", []):
        rel_path = (po.get("file") or "").replace("\\", "/")
        if not rel_path:
            continue
        blob = " ".join([
            po.get("className", ""),
            po.get("preview", ""),
            " ".join(po.get("methods", []) or []),
        ]).lower()
        score = sum(1 for kw in keywords if kw in blob)
        if score > best_score:
            best_score = score
            best_path = rel_path

    if best_path and catalog is not None and best_path not in catalog:
        if not _path_exists_in_index(best_path, "pageObject", framework_index):
            return "", 0.0

    return best_path, float(best_score)


def _story_keywords_from_text(text: str) -> set[str]:
    stop = {
        "the", "and", "for", "with", "that", "this", "from", "will", "should",
        "have", "been", "are", "was", "when", "then", "given", "user", "story",
    }
    return {w for w in re.findall(r"[a-z]{4,}", (text or "").lower()) if w not in stop}


def _path_exists_in_index(rel_path: str, artifact_type: str, framework_index: dict) -> bool:
    rel_path = rel_path.replace("\\", "/")
    if artifact_type == "pageObject":
        return any(
            p.get("file", "").replace("\\", "/") == rel_path
            for p in framework_index.get("pageObjects", [])
        )
    return False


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


def _path_for_java_class(
    class_name: str,
    profile: dict,
    catalog: dict | None,
    artifact_type: str,
) -> str:
    """Resolve repo-relative path for a page object or step definition Java class."""
    filename = f"{class_name}.java"
    for rel_path in (catalog or {}):
        rp = rel_path.replace("\\", "/")
        if rp.endswith("/" + filename) or rp == filename:
            return rp

    template = get_template(profile.get("frameworkType", "custom"))
    if artifact_type == "stepDef":
        base_dir = (
            profile.get("stepDefPath")
            or template.get("stepDefPath", "step_definitions")
        )
    else:
        base_dir = (
            profile.get("pageObjectPath")
            or template.get("pageObjectPath", "page_objects")
        )
    base_dir = base_dir.replace("\\", "/").strip("/")
    return f"{base_dir}/{filename}"


def _resolve_domain_java_target(
    artifact_type: str,
    new_content: str,
    story_key: str,
    profile: dict,
    catalog: dict,
    framework_index: dict | None,
) -> tuple[str, str]:
    """
    Resolve step def or page object by domain class (BrandingSteps.java, BrandingPage.java).

    Updates when the class file exists; otherwise creates a new file. Skips story-key paths
    and RAG/index guessing that target NGDP-XXXX_step_defs.java.
    """
    if artifact_type == "stepDef":
        class_name = derive_step_def_class_name(story_key, new_content)
    else:
        class_name = derive_page_class_name(story_key, new_content)

    by_class = _find_file_by_class_name(
        class_name, artifact_type, catalog, framework_index
    )
    if by_class:
        return by_class, f"matched_class:{class_name}"

    path = _path_for_java_class(class_name, profile, catalog, artifact_type)
    if path in (catalog or {}):
        return path, f"existing_file:{class_name}"
    label = "step_def" if artifact_type == "stepDef" else "page_class"
    return path, f"new_{label}:{class_name}"


def _default_is_story_key_path(path: str, story_key: str, artifact_type: str) -> bool:
    if artifact_type != "pageObject" or not story_key:
        return False
    sk = story_key.lower().replace("-", "_")
    normalized = (path or "").lower().replace("-", "_")
    return sk in normalized and "page" in normalized


def resolve_smart_target(
    artifact_type: str,
    new_content: str,
    story_key: str,
    profile: dict,
    catalog: dict,
    framework_index: dict | None = None,
    rag_store=None,
    story_text: str = "",
    separate_page_object_per_story: bool = False,
    use_domain_java_targets: bool = False,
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

    domain_java = use_domain_java_targets or (
        separate_page_object_per_story and artifact_type in ("pageObject", "stepDef")
    )
    if artifact_type in ("pageObject", "stepDef") and domain_java:
        return _resolve_domain_java_target(
            artifact_type,
            new_content,
            story_key,
            profile,
            catalog or {},
            framework_index,
        )

    query_story = (story_text or new_content or story_key).strip()
    generated_class = _class_in_content(new_content)
    if generated_class and not is_story_key_artifact_class(generated_class, story_key):
        by_class = _find_file_by_class_name(
            generated_class, artifact_type, catalog, framework_index
        )
        if by_class:
            return by_class, f"matched_class:{generated_class}"

    if artifact_type == "pageObject" and framework_index:
        po_path, po_score = _find_best_page_object_file(
            query_story, story_key, framework_index, catalog
        )
        min_kw = 2 if _default_is_story_key_path(default_path, story_key, artifact_type) else 1
        if po_path and po_score >= min_kw:
            return po_path, f"index_page_object:score={po_score}"

    min_rag = MIN_RAG_PAGE_OBJECT_SCORE if artifact_type == "pageObject" else MIN_RAG_MERGE_SCORE
    if rag_store and getattr(rag_store, "chunk_count", 0) > 0:
        query = _query_for_artifact(query_story, story_key, artifact_type)
        hits = rag_store.search(query, top_k=8, min_score=0.05)
        allowed = _artifact_rag_types(artifact_type)
        for hit in hits:
            if hit.get("type") not in allowed:
                continue
            score = hit.get("score", 0)
            if score < min_rag:
                continue
            rel_file = (hit.get("file") or "").replace("\\", "/")
            if not rel_file:
                continue
            if catalog and rel_file not in catalog:
                if not _path_exists_in_index(rel_file, artifact_type, framework_index or {}):
                    continue
            return rel_file, f"rag:{hit.get('type')}:score={score}"

    story_path = default_path
    if story_path in (catalog or {}):
        if not _default_is_story_key_path(story_path, story_key, artifact_type):
            return story_path, "story_key_existing"

    if _default_is_story_key_path(default_path, story_key, artifact_type):
        if artifact_type == "pageObject" and framework_index:
            po_path, po_score = _find_best_page_object_file(
                query_story, story_key, framework_index, catalog
            )
            if po_path and po_score >= 1:
                return po_path, f"index_page_object_fallback:score={po_score}"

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
        if block.strip().lower() in existing_lower:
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
    """Step patterns already in this file (merge dedupe is per-file, not whole framework)."""
    patterns = set()
    for m in CUCUMBER_STEP_PATTERN.finditer(existing):
        patterns.add(_normalize_step_pattern(m.group(1)))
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

    merge_source = _strip_merge_comments(new_content)
    method_blocks = extract_java_methods(merge_source)
    methods_added = 0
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

        method_name = method_name_from_block(method)
        if method_name and method_name in existing_methods:
            continue
        if method_name and re.search(
            rf"(?:public|private|protected)\s+[\w<>\[\],\s,?]+\s+{re.escape(method_name)}\s*\(",
            merged,
        ):
            continue
        if method_name:
            existing_methods.add(method_name)

        if method in merged:
            continue

        if merged.rstrip().endswith("}"):
            merged = merged.rstrip()[:-1].rstrip() + "\n\n" + method + "\n}\n"
        else:
            merged = merged.rstrip() + "\n\n" + method + "\n"
        methods_added += 1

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

    snippet = _strip_merge_comments(new_content).strip()
    if (
        methods_added == 0
        and snippet
        and snippet not in merged
        and not JAVA_CLASS_PATTERN.search(snippet)
        and not METHOD_SIG_START.search(snippet)
    ):
        if merged.rstrip().endswith("}"):
            merged = merged.rstrip()[:-1].rstrip() + "\n\n" + snippet + "\n}\n"
        elif snippet not in merged:
            merged = merged.rstrip() + "\n\n" + snippet + "\n"

    return merged


def _strip_merge_comments(java_content: str) -> str:
    """Remove planner/normalize comments so they are not merged as code."""
    lines = []
    for line in (java_content or "").splitlines():
        stripped = line.strip()
        if stripped.startswith("// Append to existing class:"):
            continue
        if stripped.startswith("// Methods for ") and "append to target" in stripped.lower():
            continue
        lines.append(line)
    return "\n".join(lines)


METHOD_SIG_START = re.compile(
    r"(?:public|private|protected)\s+[\w<>\[\],\s,?]+\s+\w+\s*\(",
    re.MULTILINE,
)
