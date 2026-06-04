"""Parse LLM-generated content and compute diffs for framework file changes."""

import difflib
import hashlib
import os
import re

from FrameworkProfile.templates import get_template


SECTION_BREAK = re.compile(r'\*{4,}\s*Section Break\s*\*{4,}', re.IGNORECASE)
SECTION_HEADER_SPLIT = re.compile(
    r'(?=^\s*\*\*Feature File\*\*:?|^\s*\*\*Step Definition Code\*\*:?|^\s*\*\*Page Object Code\*\*:?)',
    re.MULTILINE | re.IGNORECASE,
)
FEATURE_HEADER = re.compile(r'\*\*Feature File\*\*:?', re.IGNORECASE)
STEPDEF_HEADER = re.compile(r'\*\*Step Definition Code\*\*:?', re.IGNORECASE)
PAGEOBJECT_HEADER = re.compile(r'\*\*Page Object Code\*\*:?', re.IGNORECASE)
STORY_KEY_PATTERN = re.compile(r'([A-Z]+-\d+)', re.IGNORECASE)
MULTI_STORY_BLOCK_START = re.compile(
    r'(?:^|\n)===\s*([A-Z][A-Z0-9]*-\d+)\s*:[^\n]*\s*===\s*\n',
    re.MULTILINE | re.IGNORECASE,
)
MULTI_STORY_BLOCK_END = re.compile(r'\n-+\s*End\s*-+\s*', re.IGNORECASE)
CLASS_PATTERN = re.compile(r'class\s+(\w+)')

JAVA_BLOCK_START = re.compile(
    r'(?:^|\n)(?:package |import |public class |public interface |@(?:Given|When|Then|And|But)\s*\()',
    re.IGNORECASE,
)
GHERKIN_FEATURE_START = re.compile(r'^\s*Feature:', re.MULTILINE | re.IGNORECASE)
GHERKIN_SCENARIO_LINE = re.compile(
    r'^\s*(?:Scenario Outline:|Scenario:|Background:|Rule:|Examples:|@(?!(?:Given|When|Then|And|But)\b)\w+|'
    r'Given |When |Then |And |But |\||#)',
    re.MULTILINE | re.IGNORECASE,
)
JAVA_STEP_ANNOTATION = re.compile(r'@(Given|When|Then|And|But)\s*\(', re.IGNORECASE)
JAVA_PAGE_OBJECT_HINT = re.compile(
    r'PageFactory|WebElement|WebDriver|\bBy\.|@FindBy|Locator|locator',
    re.IGNORECASE,
)


def read_framework_file_content(
    repo_path: str,
    catalog: dict | None,
    rel_path: str,
) -> str:
    """Read file body from catalog content or disk (catalog entries often omit content)."""
    rel_path = (rel_path or "").replace("\\", "/")
    if not rel_path:
        return ""

    entry = (catalog or {}).get(rel_path)
    if entry and entry.get("content"):
        return entry["content"]

    if repo_path:
        abs_path = os.path.join(repo_path, rel_path)
        if os.path.isfile(abs_path):
            try:
                with open(abs_path, "r", encoding="utf-8", errors="ignore") as f:
                    return f.read()
            except OSError:
                pass
    return ""


def framework_file_exists(
    repo_path: str,
    catalog: dict | None,
    rel_path: str,
) -> bool:
    """True if path is indexed or present on disk under the framework repo."""
    rel_path = (rel_path or "").replace("\\", "/")
    if not rel_path:
        return False
    if rel_path in (catalog or {}):
        return True
    if repo_path:
        return os.path.isfile(os.path.join(repo_path, rel_path))
    return False


def extract_story_key(text: str, fallback: str = "STORY") -> str:
    """Extract a Jira-style story key from generated content or hint text."""
    match = STORY_KEY_PATTERN.search(text or "")
    return match.group(1).upper() if match else fallback


def split_multi_story_generated_content(content: str) -> list[tuple[str, str]]:
    """
    Split parallel multi-story LLM output into (story_key, segment) pairs.

    Blocks are produced as === NGDP-123: summary === ... ------------------End---------------------
    """
    text = content or ""
    matches = list(MULTI_STORY_BLOCK_START.finditer(text))
    if len(matches) < 2:
        return [(extract_story_key(text), text)]

    segments: list[tuple[str, str]] = []
    for idx, match in enumerate(matches):
        story_key = match.group(1).upper()
        start = match.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        segment = MULTI_STORY_BLOCK_END.sub("\n", text[start:end]).strip()
        segments.append((story_key, segment))
    return segments


def clean_generated_block(content: str) -> str:
    """Strip markdown fences and section headers from a code block."""
    if not content:
        return ""
    text = content.strip()
    text = re.sub(r'^```[\w]*\n?', '', text)
    text = re.sub(r'\n?```$', '', text)
    text = re.sub(r'^\*\*[^*]+\*\*:?\s*', '', text, flags=re.MULTILINE)
    return text.strip()


def _append_block(existing: str, new_part: str) -> str:
    """Append non-empty text blocks with a blank line separator."""
    new_part = (new_part or "").strip()
    if not new_part:
        return existing
    if not existing:
        return new_part
    return existing.rstrip() + "\n\n" + new_part


def _split_gherkin_and_java(content: str) -> tuple[str, str]:
    """Split mixed LLM output into Gherkin scenarios and Java code."""
    if not content:
        return "", ""
    match = JAVA_BLOCK_START.search(content)
    if not match:
        return content.strip(), ""
    split_at = match.start()
    if split_at == 0 and content.lstrip().startswith("Feature:"):
        match = JAVA_BLOCK_START.search(content, 1)
        if not match:
            return content.strip(), ""
        split_at = match.start()
    gherkin = content[:split_at].strip()
    java = content[split_at:].strip()
    return gherkin, java


def _extract_gherkin_only(content: str) -> str:
    """Keep only Gherkin feature/scenario lines; drop embedded Java."""
    if not content:
        return ""
    gherkin, _java = _split_gherkin_and_java(content)
    if not gherkin:
        return ""

    feat_match = GHERKIN_FEATURE_START.search(gherkin)
    if feat_match:
        gherkin = gherkin[feat_match.start():]

    kept_lines = []
    for line in gherkin.splitlines():
        stripped = line.strip()
        if not stripped:
            kept_lines.append("")
            continue
        if JAVA_BLOCK_START.match("\n" + line) or stripped.startswith("import "):
            break
        if stripped.startswith("public class ") or JAVA_STEP_ANNOTATION.search(stripped):
            break
        kept_lines.append(line.rstrip())

    text = "\n".join(kept_lines).strip()
    while text.endswith("```"):
        text = text[:-3].strip()
    return text


def _classify_java(java_content: str) -> tuple[str, str]:
    """Split Java into step-definition vs page-object classes."""
    if not java_content:
        return "", ""

    class_splits = re.split(r'(?=^\s*public class )', java_content, flags=re.MULTILINE)
    class_splits = [c.strip() for c in class_splits if c.strip()]
    if not class_splits:
        class_splits = [java_content.strip()]

    step_parts = []
    page_parts = []
    for chunk in class_splits:
        if JAVA_STEP_ANNOTATION.search(chunk):
            step_parts.append(chunk)
        elif JAVA_PAGE_OBJECT_HINT.search(chunk) or re.search(r'class\s+\w*Page\w*', chunk):
            page_parts.append(chunk)
        elif re.search(r'class\s+\w*Step\w*', chunk, re.IGNORECASE):
            step_parts.append(chunk)
        elif re.search(r'\bWebDriver\b|\bBy\b', chunk):
            page_parts.append(chunk)
        else:
            step_parts.append(chunk)

    return "\n\n".join(step_parts).strip(), "\n\n".join(page_parts).strip()


def _sanitize_parsed_artifacts(result: dict) -> dict:
    """Ensure feature files contain only Gherkin; relocate Java to step/page files."""
    feature_raw = result.get("feature", "").strip()
    if feature_raw:
        gherkin, embedded_java = _split_gherkin_and_java(feature_raw)
        result["feature"] = _extract_gherkin_only(gherkin or feature_raw)
        if embedded_java:
            steps, pages = _classify_java(embedded_java)
            result["stepDef"] = _append_block(result.get("stepDef", ""), steps)
            result["pageObject"] = _append_block(result.get("pageObject", ""), pages)

    step_raw = result.get("stepDef", "").strip()
    if step_raw and GHERKIN_FEATURE_START.search(step_raw):
        gherkin, java = _split_gherkin_and_java(step_raw)
        if gherkin and GHERKIN_FEATURE_START.search(gherkin):
            result["feature"] = _append_block(result.get("feature", ""), _extract_gherkin_only(gherkin))
            step_raw = java
        result["stepDef"] = step_raw.strip()

    page_raw = result.get("pageObject", "").strip()
    if page_raw and GHERKIN_FEATURE_START.search(page_raw):
        gherkin, java = _split_gherkin_and_java(page_raw)
        if gherkin:
            result["feature"] = _append_block(result.get("feature", ""), _extract_gherkin_only(gherkin))
            page_raw = java
        result["pageObject"] = page_raw.strip()

    return result


def _split_generation_sections(content: str) -> list[str]:
    """Split LLM output by section break markers or **Feature File** / **Step** / **Page** headers."""
    parts = [p.strip() for p in SECTION_BREAK.split(content) if p.strip()]
    if len(parts) <= 1:
        header_parts = [p.strip() for p in SECTION_HEADER_SPLIT.split(content) if p.strip()]
        if len(header_parts) > 1:
            return header_parts
    return parts if parts else ([content.strip()] if content.strip() else [])


def parse_generated_content(content: str) -> dict:
    """Parse LLM output into feature, stepDef, and pageObject blocks."""
    if not content:
        return {"feature": "", "stepDef": "", "pageObject": ""}

    parts = _split_generation_sections(content)
    result = {"feature": "", "stepDef": "", "pageObject": ""}

    for part in parts:
        part = part.strip()
        if not part:
            continue
        if FEATURE_HEADER.search(part) or part.lstrip().startswith("Feature:"):
            block = clean_generated_block(FEATURE_HEADER.sub("", part, count=1))
            gherkin, java = _split_gherkin_and_java(block)
            result["feature"] = _append_block(result["feature"], _extract_gherkin_only(gherkin or block))
            if java:
                steps, pages = _classify_java(java)
                result["stepDef"] = _append_block(result["stepDef"], steps)
                result["pageObject"] = _append_block(result["pageObject"], pages)
        elif STEPDEF_HEADER.search(part) or (
            JAVA_STEP_ANNOTATION.search(part) and not JAVA_PAGE_OBJECT_HINT.search(part)
        ):
            result["stepDef"] = _append_block(
                result["stepDef"],
                clean_generated_block(STEPDEF_HEADER.sub("", part, count=1)),
            )
        elif PAGEOBJECT_HEADER.search(part):
            result["pageObject"] = _append_block(
                result["pageObject"],
                clean_generated_block(PAGEOBJECT_HEADER.sub("", part, count=1)),
            )
        elif JAVA_STEP_ANNOTATION.search(part):
            result["stepDef"] = _append_block(result["stepDef"], clean_generated_block(part))
        elif JAVA_PAGE_OBJECT_HINT.search(part) and re.search(r'public class ', part):
            result["pageObject"] = _append_block(result["pageObject"], clean_generated_block(part))

    if not any(result.values()):
        result = _fallback_parse(content)

    return _sanitize_parsed_artifacts(result)


def _fallback_parse(content: str) -> dict:
    """Heuristically split content when section markers are missing."""
    result = {"feature": "", "stepDef": "", "pageObject": ""}
    gherkin, java = _split_gherkin_and_java(content)
    if "Feature:" in content:
        feature_text = gherkin if "Feature:" in gherkin else content.split("Feature:", 1)[-1]
        if "Feature:" not in feature_text:
            feature_text = "Feature:" + feature_text
        result["feature"] = _extract_gherkin_only(clean_generated_block(feature_text))
    if java:
        steps, pages = _classify_java(java)
        result["stepDef"] = steps
        result["pageObject"] = pages
    elif JAVA_STEP_ANNOTATION.search(content):
        result["stepDef"] = clean_generated_block(content)
    return result


def resolve_target_filename(
    artifact_type: str,
    story_key: str,
    profile: dict,
    existing_catalog: dict,
) -> str:
    """Resolve the relative path for a generated artifact in the repo."""
    template = get_template(profile.get("frameworkType", "custom"))
    ext_map = profile.get("extensions") or template.get("extensions", {})
    naming = profile.get("namingConvention", "{storyKey}_{featureName}")

    path_map = {
        "feature": profile.get("featurePath") or template.get("featurePath", "features"),
        "stepDef": profile.get("stepDefPath") or template.get("stepDefPath", "step_definitions"),
        "pageObject": profile.get("pageObjectPath") or template.get("pageObjectPath", "page_objects"),
    }
    ext_map_keys = {
        "feature": ext_map.get("feature", ".feature"),
        "stepDef": ext_map.get("stepDef", ".java"),
        "pageObject": ext_map.get("pageObject", ".java"),
    }
    suffix_map = {
        "feature": "scenarios",
        "stepDef": "step_defs",
        "pageObject": "page_objects",
    }

    base_dir = path_map[artifact_type].replace("\\", "/").strip("/")
    ext = ext_map_keys[artifact_type]
    base_name = naming.replace("{storyKey}", story_key).replace("{featureName}", suffix_map[artifact_type])
    base_name = re.sub(r'[^\w\-]', '_', base_name)
    candidate = f"{base_dir}/{base_name}{ext}"

    story_lower = story_key.lower()
    type_hints = {
        "feature": (".feature", ("feature",)),
        "stepDef": (ext_map_keys[artifact_type], ("step", "stepdef")),
        "pageObject": (ext_map_keys[artifact_type], ("page",)),
    }
    ext_hint, keywords = type_hints[artifact_type]

    for rel_path in existing_catalog:
        rp_lower = rel_path.lower()
        if story_lower in rp_lower and rel_path.endswith(ext_hint):
            if any(kw in rp_lower for kw in keywords) or artifact_type == "feature":
                return rel_path.replace("\\", "/")

    return candidate


def merge_content(existing: str, new_content: str, artifact_type: str) -> str:
    """Merge new generated content into an existing file by artifact type."""
    if not existing:
        return new_content
    if not new_content:
        return existing

    if artifact_type == "feature":
        return _merge_feature(existing, new_content)

    return _merge_java(existing, new_content)


def _merge_feature(existing: str, new_content: str) -> str:
    """Append new scenarios to an existing feature file without duplicates."""
    existing_titles = {
        (m.group(1) or "").strip().lower()
        for m in re.finditer(
            r'^\s*Scenario(?: Outline)?:\s*(.+)$',
            existing,
            re.MULTILINE | re.IGNORECASE,
        )
    }
    lines_to_add = []
    for match in re.finditer(
        r'^\s*(?:Scenario(?: Outline)?|Background):.+?(?=^\s*(?:Scenario|Background):|\Z)',
        new_content,
        re.MULTILINE | re.DOTALL | re.IGNORECASE,
    ):
        block = match.group(0).strip()
        title = re.match(r'^\s*Scenario(?: Outline)?:\s*(.+)$', block, re.MULTILINE | re.IGNORECASE)
        title_text = title.group(1).strip().lower() if title else ""
        if title_text and title_text in existing_titles:
            continue
        if block.strip().lower() in existing.lower():
            continue
        lines_to_add.append("\n\n" + block)

    if not lines_to_add:
        return existing
    return existing.rstrip() + "".join(lines_to_add) + "\n"


def _merge_java(existing: str, new_content: str) -> str:
    """Append new methods to an existing Java step def or page object file."""
    from FrameworkProfile.java_artifacts import extract_java_methods, method_name_from_block

    new_methods = extract_java_methods(new_content)

    merged = existing.rstrip()
    for method in new_methods:
        method = method.strip()
        method_name = method_name_from_block(method)
        if method_name and re.search(
            rf"(?:public|private|protected)\s+[\w<>\[\],\s,?]+\s+{re.escape(method_name)}\s*\(",
            existing,
        ):
            continue
        if method not in existing:
            if merged.endswith("}"):
                merged = merged[:-1].rstrip() + "\n\n" + method + "\n}\n"
            else:
                merged += "\n\n" + method

    if not new_methods:
        snippet = (new_content or "").strip()
        if snippet and snippet not in merged and not snippet.startswith("package "):
            if merged.rstrip().endswith("}"):
                merged = merged.rstrip()[:-1].rstrip() + "\n\n" + snippet + "\n}\n"
            else:
                merged = merged.rstrip() + "\n\n" + snippet + "\n"

    return merged


def make_diff(old_content: str, new_content: str, filepath: str) -> str:
    """Produce a unified diff between old and new file content."""
    old_lines = (old_content or "").splitlines(keepends=True)
    new_lines = (new_content or "").splitlines(keepends=True)
    diff = difflib.unified_diff(
        old_lines, new_lines,
        fromfile=f"a/{filepath}",
        tofile=f"b/{filepath}",
        lineterm="",
    )
    return "".join(diff)


def content_hash(content: str) -> str:
    """Return a short SHA-256 hash prefix for file content."""
    return hashlib.sha256((content or "").encode("utf-8")).hexdigest()[:16]
