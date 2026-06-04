"""Pre-generation analysis: which framework files and steps to reuse vs create."""

import re

from FrameworkProfile.ast_parser import match_steps_to_story, _normalize_step_pattern
from FrameworkProfile.change_parser import read_framework_file_content
from FrameworkProfile.smart_merge import resolve_smart_target

CUCUMBER_IN_STORY = re.compile(
    r"\b(Given|When|Then|And|But)\b[^.\n]{0,120}",
    re.IGNORECASE,
)
STEP_PATTERN_IN_JAVA = re.compile(
    r"@(?:Given|When|Then|And|But)\s*\(\s*\"([^\"]+)\"\s*\)",
    re.IGNORECASE,
)


def resolve_story_targets(
    story_key: str,
    story_text: str,
    profile: dict,
    catalog: dict | None,
    framework_index: dict | None,
    rag_store=None,
    target_overrides: dict | None = None,
) -> dict[str, dict]:
    """Predict target files to update before LLM generates code."""
    targets = {}
    for artifact_type in ("feature", "stepDef", "pageObject"):
        path, reason = resolve_smart_target(
            artifact_type,
            story_text,
            story_key,
            profile,
            catalog or {},
            framework_index,
            rag_store,
            use_domain_java_targets=artifact_type in ("stepDef", "pageObject"),
        )
        exists = _path_exists_in_framework(path, artifact_type, catalog, framework_index)
        targets[artifact_type] = {
            "path": path,
            "reason": reason,
            "exists": exists,
        }

    if target_overrides:
        for artifact_type, override_path in target_overrides.items():
            override_path = (override_path or "").replace("\\", "/").strip()
            if not override_path or artifact_type not in targets:
                continue
            targets[artifact_type] = {
                "path": override_path,
                "reason": "user_override",
                "exists": _path_exists_in_framework(
                    override_path, artifact_type, catalog, framework_index
                ),
            }
    return targets


def build_reuse_plan(
    story_text: str,
    story_key: str,
    profile: dict,
    framework_index: dict | None,
    rag_store=None,
    catalog: dict | None = None,
    repo_path: str | None = None,
    target_overrides: dict | None = None,
) -> dict:
    """Analyze story against indexed framework and return reuse vs create guidance."""
    plan = {
        "storyKey": story_key,
        "reuseEnabled": profile.get("reuseExistingSteps", True),
        "targets": {},
        "existingSteps": [],
        "existingFeatures": [],
        "existingPageObjects": [],
        "ragHits": [],
        "fileSnippets": [],
    }

    if not profile.get("enabled") or not framework_index:
        return plan

    if not plan["reuseEnabled"]:
        return plan

    plan["targets"] = resolve_story_targets(
        story_key, story_text, profile, catalog, framework_index, rag_store, target_overrides
    )

    step_registry = framework_index.get("astRegistry", {}).get("steps", [])
    for step in match_steps_to_story(story_text, step_registry, top_k=15):
        plan["existingSteps"].append({
            "pattern": step.get("pattern", ""),
            "annotation": step.get("annotation", "Given"),
            "className": step.get("className", ""),
            "methodName": step.get("methodName", ""),
            "file": step.get("file", ""),
            "signature": step.get("signature", ""),
        })

    if rag_store and getattr(rag_store, "chunk_count", 0) > 0:
        hits = rag_store.search(story_text, top_k=10, min_score=0.05)
        for hit in hits:
            plan["ragHits"].append({
                "type": hit.get("type"),
                "file": hit.get("file"),
                "className": hit.get("className", ""),
                "score": hit.get("score", 0),
                "preview": (hit.get("preview") or "")[:300],
            })

    keywords = _story_keywords(story_text)
    for feat in framework_index.get("features", []):
        blob = f"{feat.get('file', '')} {feat.get('preview', '')}"
        if _score_overlap(keywords, blob) >= 2:
            plan["existingFeatures"].append({
                "file": feat.get("file", ""),
                "scenarios": [s.get("name", "") for s in feat.get("scenarios", [])[:8]],
                "preview": (feat.get("preview") or "")[:500],
            })

    for po in framework_index.get("pageObjects", []):
        blob = f"{po.get('className', '')} {po.get('preview', '')} {' '.join(po.get('methods', []))}"
        if _score_overlap(keywords, blob) >= 1:
            plan["existingPageObjects"].append({
                "file": po.get("file", ""),
                "className": po.get("className", ""),
                "methods": po.get("methods", [])[:20],
                "preview": (po.get("preview") or "")[:400],
            })

    seen_paths = set()
    for artifact_type, target in plan["targets"].items():
        rel_path = (target.get("path") or "").replace("\\", "/")
        if not rel_path or rel_path in seen_paths:
            continue
        seen_paths.add(rel_path)
        snippet = _catalog_snippet(
            catalog, rel_path, max_chars=1200, repo_path=repo_path or profile.get("repoPath", "")
        )
        if snippet:
            plan["fileSnippets"].append({
                "artifactType": artifact_type,
                "path": rel_path,
                "reason": target.get("reason", ""),
                "content": snippet,
            })

    return plan


def format_reuse_plan_for_llm(plan: dict) -> str:
    """Format reuse plan as mandatory LLM instructions."""
    if not plan.get("reuseEnabled") or not plan.get("targets"):
        return ""

    lines = [
        "=== MANDATORY: CHECK EXISTING FRAMEWORK BEFORE WRITING CODE ===",
        "You MUST reuse existing steps, classes, and feature files listed below.",
        "Do NOT duplicate classes, @Given/@When/@Then methods, or scenarios that already exist.",
        "",
        "TARGET FILES (update ONLY these paths — do not invent parallel new files):",
    ]

    for artifact_type, label in (
        ("feature", "Feature file"),
        ("stepDef", "Step definitions"),
        ("pageObject", "Page object"),
    ):
        t = plan["targets"].get(artifact_type, {})
        path = t.get("path", "")
        if path:
            action = "UPDATE existing" if t.get("exists") else "CREATE (no file yet)"
            lines.append(f"  - {label}: {path} ({action}, {t.get('reason', '')})")

    if plan.get("existingSteps"):
        lines.extend([
            "",
            "EXISTING CUCUMBER STEPS — USE IN GHERKIN; DO NOT GENERATE JAVA FOR THESE:",
        ])
        for step in plan["existingSteps"][:12]:
            lines.append(
                f"  - @{step['annotation']}(\"{step['pattern']}\") "
                f"→ {step['className']}.{step['methodName']}() [{step['file']}]"
            )

    if plan.get("existingPageObjects"):
        lines.extend(["", "EXISTING PAGE OBJECTS — EXTEND THESE CLASSES (new methods only):"])
        for po in plan["existingPageObjects"][:4]:
            methods = ", ".join(po.get("methods", [])[:12])
            lines.append(f"  - {po['className']} [{po['file']}] methods: {methods}")

    if plan.get("existingFeatures"):
        lines.extend(["", "EXISTING FEATURE FILES — APPEND SCENARIOS ONLY (no duplicate scenarios):"])
        for feat in plan["existingFeatures"][:3]:
            sc = "; ".join(feat.get("scenarios", [])[:5])
            lines.append(f"  - {feat['file']} scenarios: {sc or '(see preview)'}")

    if plan.get("fileSnippets"):
        lines.extend([
            "",
            "CURRENT CONTENT OF TARGET FILES (extend; preserve style and package):",
        ])
        for snip in plan["fileSnippets"][:3]:
            lines.append(f"--- {snip['path']} ({snip['artifactType']}) ---")
            lines.append(snip["content"][:1200])
            lines.append("--- end ---")

    lines.extend([
        "",
        "GENERATION RULES FROM REUSE CHECK:",
        "1. Feature File: write Gherkin using EXISTING step text from registry where applicable.",
        "2. Step Definition Code: output ONLY new @Given/@When/@Then methods for steps NOT in registry.",
        "   If all steps exist, output a short comment: // All steps reuse existing — no new methods.",
        "3. Page Object Code: add ONLY new public methods for the TARGET class — no wrapper class.",
        "   NEVER name a class {storyKey}_page_objects, NGDP_XXXXX_page_objects, or similar per-story classes.",
        "   Format: package/imports if needed, then methods with Javadoc only (no public class when updating).",
        "4. Use the same package, imports, and naming as the target file snippets above.",
    ])

    return "\n".join(lines)


def _story_keywords(text: str) -> set[str]:
    stop = {
        "the", "and", "for", "with", "that", "this", "from", "will", "should",
        "have", "been", "are", "was", "when", "then", "given", "user", "story",
        "description", "summary", "title", "acceptance", "criteria",
    }
    return {w for w in re.findall(r"[a-z]{3,}", (text or "").lower()) if w not in stop}


def _score_overlap(keywords: set[str], text: str) -> int:
    text_lower = (text or "").lower()
    return sum(1 for kw in keywords if kw in text_lower)


def _catalog_snippet(
    catalog: dict | None,
    rel_path: str,
    max_chars: int = 1200,
    repo_path: str = "",
) -> str:
    content = read_framework_file_content(repo_path, catalog, rel_path)
    return (content or "")[:max_chars]


def _path_exists_in_framework(
    rel_path: str,
    artifact_type: str,
    catalog: dict | None,
    framework_index: dict | None,
) -> bool:
    rel_path = rel_path.replace("\\", "/")
    if catalog and rel_path in catalog:
        return True
    if not framework_index:
        return False
    if artifact_type == "feature":
        return any(f.get("file", "").replace("\\", "/") == rel_path for f in framework_index.get("features", []))
    if artifact_type == "stepDef":
        return any(s.get("file", "").replace("\\", "/") == rel_path for s in framework_index.get("stepDefinitions", []))
    if artifact_type == "pageObject":
        return any(p.get("file", "").replace("\\", "/") == rel_path for p in framework_index.get("pageObjects", []))
    return False
