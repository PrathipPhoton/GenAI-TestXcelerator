"""Defect impact analysis: Jira stories + framework test cases + LLM recommendations."""

import json
import re

from FrameworkProfile.indexer import FrameworkIndexer
from FrameworkProfile.profile_loader import load_framework_profile
from FrameworkProfile.rag_store import RAGStore


JIRA_KEY_IN_TEXT = re.compile(r"([A-Z][A-Z0-9]+-\d+)")
WORD_PATTERN = re.compile(r"[a-z0-9]{3,}")

MAX_IMPACT_JIRA_ISSUES = 500
MAX_IMPACT_STORIES_DETAILED = 50
MAX_IMPACT_TEST_MATCH = 100
MAX_IMPACT_CONTEXT_CHARS = 24000


def _words(text: str) -> set[str]:
    return set(WORD_PATTERN.findall((text or "").lower()))


def _description_to_text(description) -> tuple[str, list[str]]:
    """Convert Jira description (ADF dict or plain string) to text and acceptance criteria."""
    if description is None:
        return "", []
    if isinstance(description, str):
        return description.strip(), []
    if not isinstance(description, dict):
        return str(description).strip(), []

    parts = []
    criteria = []
    for block in description.get("content", []):
        block_type = block.get("type")
        if block_type == "paragraph":
            text = "".join(c.get("text", "") for c in block.get("content", []))
            if text.strip() and not text.lower().startswith("acceptance criteria"):
                parts.append(text.strip())
        elif block_type == "bulletList":
            for item in block.get("content", []):
                for para in item.get("content", []):
                    text = "".join(c.get("text", "") for c in para.get("content", []))
                    if text.strip():
                        criteria.append(text.strip())
    return " ".join(parts), criteria


def normalize_jira_issue(issue: dict) -> dict:
    """Normalize a Jira issue dict for impact analysis."""
    fields = issue.get("fields") or {}
    description, ac = _description_to_text(fields.get("description"))
    components = fields.get("components") or []
    module = components[0].get("name", "General") if components else "General"
    return {
        "id": issue.get("key", ""),
        "title": fields.get("summary", ""),
        "description": description,
        "module": module,
        "acceptance_criteria": ac,
        "status": (fields.get("status") or {}).get("name", ""),
    }


def score_story_relevance(story: dict, defect_text: str) -> float:
    """Keyword overlap score between defect and story (0–1)."""
    defect_words = _words(defect_text)
    if not defect_words:
        return 0.0
    story_blob = " ".join([
        story.get("id", ""),
        story.get("title", ""),
        story.get("description", ""),
        story.get("module", ""),
        " ".join(story.get("acceptance_criteria", [])),
    ])
    story_words = _words(story_blob)
    if not story_words:
        return 0.0
    overlap = len(defect_words & story_words)
    return overlap / max(len(defect_words), 1)


def _feature_story_keys(feature: dict) -> set[str]:
    """Extract Jira keys referenced in a feature file preview/tags."""
    blob = f"{feature.get('file', '')} {feature.get('preview', '')}"
    return set(JIRA_KEY_IN_TEXT.findall(blob))


def match_test_cases_for_stories(
    stories: list[dict],
    framework_index: dict | None,
    defect_text: str = "",
    rag_store: RAGStore | None = None,
    max_cases_per_story: int = 5,
    relevant_story_ids: set[str] | None = None,
) -> dict[str, list[dict]]:
    """Map each story id to related automation test cases from the framework index."""
    if not framework_index:
        return {s["id"]: [] for s in stories if s.get("id")}

    features = framework_index.get("features", [])
    story_by_id = {s["id"]: s for s in stories if s.get("id")}
    story_ids = set(relevant_story_ids) if relevant_story_ids else set(story_by_id)
    matches: dict[str, list[dict]] = {sid: [] for sid in story_ids}

    for feat in features:
        linked_keys = _feature_story_keys(feat)
        scenario_names = [sc.get("name", "") for sc in feat.get("scenarios", [])]
        step_lines = [
            f"{st.get('keyword', '')} {st.get('text', '')}".strip()
            for st in feat.get("steps", [])[:12]
        ]
        case_entry = {
            "file": feat.get("file", ""),
            "scenarios": scenario_names[:8],
            "steps_preview": step_lines[:8],
        }
        feat_words = _words(
            f"{feat.get('file', '')} {' '.join(scenario_names)} {' '.join(step_lines)}"
        )

        for sid in story_ids:
            if sid in linked_keys:
                if len(matches[sid]) < max_cases_per_story:
                    matches[sid].append(case_entry)
                continue

            story = story_by_id.get(sid)
            if not story:
                continue
            story_words = _words(f"{story.get('title', '')} {story.get('description', '')}")
            if story_words and len(story_words & feat_words) >= 2:
                if len(matches[sid]) < max_cases_per_story:
                    matches[sid].append(case_entry)

    if defect_text and rag_store and rag_store.chunk_count > 0:
        top_ids = list(story_ids)[:10]
        for hit in rag_store.search(defect_text, top_k=8):
            if hit.get("type") != "feature":
                continue
            feat_file = hit.get("file", "")
            feat = next((f for f in features if f.get("file") == feat_file), None)
            if not feat:
                continue
            linked = _feature_story_keys(feat) & story_ids
            target_ids = linked if linked else top_ids
            entry = {
                "file": feat_file,
                "scenarios": [sc.get("name", "") for sc in feat.get("scenarios", [])[:8]],
                "steps_preview": [
                    f"{st.get('keyword', '')} {st.get('text', '')}".strip()
                    for st in feat.get("steps", [])[:8]
                ],
                "rag_score": hit.get("score", 0),
            }
            for sid in target_ids:
                if len(matches[sid]) < max_cases_per_story:
                    if not any(m.get("file") == feat_file for m in matches[sid]):
                        matches[sid].append(entry)

    return matches


def rank_all_stories(
    stories: list[dict],
    defect_text: str,
    test_map: dict[str, list[dict]] | None = None,
) -> list[dict]:
    """Score and sort every story by defect relevance and test coverage."""
    test_map = test_map or {}
    ranked = []
    for story in stories:
        sid = story.get("id", "")
        relevance = score_story_relevance(story, defect_text)
        has_tests = bool(test_map.get(sid))
        combined = relevance * 0.7 + (0.3 if has_tests else 0.0)
        ranked.append({
            **story,
            "relevance_score": round(relevance, 3),
            "has_tests": has_tests,
            "_sort": combined,
        })
    ranked.sort(key=lambda s: (s["_sort"], s["relevance_score"]), reverse=True)
    for entry in ranked:
        entry.pop("_sort", None)
    return ranked


def select_stories_for_analysis(
    stories: list[dict],
    defect_text: str,
    test_map: dict[str, list[dict]] | None = None,
    max_stories: int = MAX_IMPACT_STORIES_DETAILED,
) -> list[dict]:
    """Pick the top N most relevant stories for detailed LLM context."""
    ranked = rank_all_stories(stories, defect_text, test_map)
    return ranked[:max_stories]


def build_impact_llm_context(
    defect_text: str,
    detailed_stories: list[dict],
    test_map: dict[str, list[dict]],
    jql_query: str,
    all_stories_ranked: list[dict] | None = None,
    max_chars: int = MAX_IMPACT_CONTEXT_CHARS,
) -> str:
    """Build compact context: full story catalog + detailed top matches with tests."""
    catalog = all_stories_ranked or detailed_stories
    stories_total = len(catalog)

    lines = [
        f"JQL: {jql_query}",
        f"Total stories fetched from Jira: {stories_total}",
        f"Detailed analysis below for top {len(detailed_stories)} by defect relevance.",
        "",
        "=== DEFECT ===",
        defect_text.strip()[:2000],
        "",
        "=== FULL STORY CATALOG (all fetched stories — rank by relevance_score) ===",
        "Format: STORY_ID | module | summary | relevance | has_tests",
    ]

    catalog_budget = int(max_chars * 0.45)
    for i, story in enumerate(catalog):
        sid = story.get("id", "")
        title = (story.get("title") or "")[:90]
        rel = story.get("relevance_score", score_story_relevance(story, defect_text))
        tests = "yes" if story.get("has_tests") or test_map.get(sid) else "no"
        line = f"{sid} | {story.get('module', 'General')} | {title} | rel={rel} | tests={tests}"
        candidate = "\n".join(lines + [line])
        if len(candidate) > catalog_budget:
            remaining = stories_total - i
            if remaining > 0:
                lines.append(f"... and {remaining} more stories in Jira scope (same JQL)")
            break
        lines.append(line)

    lines.extend([
        "",
        "=== DETAILED STORIES WITH LINKED AUTOMATION TESTS (top matches) ===",
    ])

    for story in detailed_stories:
        sid = story.get("id", "")
        block = [
            f"\n--- {sid}: {story.get('title', '')} ---",
            f"Module: {story.get('module', 'General')} | Status: {story.get('status', '')} | relevance={story.get('relevance_score', '')}",
        ]
        if story.get("description"):
            block.append(f"Description: {story['description'][:300]}")
        if story.get("acceptance_criteria"):
            block.append(f"AC: {'; '.join(story['acceptance_criteria'][:3])}")

        cases = test_map.get(sid, [])
        if cases:
            block.append("Linked automation tests:")
            for case in cases[:3]:
                sc = ", ".join(case.get("scenarios", [])[:3]) or "(see feature file)"
                block.append(f"  • {case.get('file', '')} | {sc}")
        else:
            block.append("Linked automation tests: none indexed")

        candidate = "\n".join(lines + block)
        if len(candidate) > max_chars:
            omitted = len(detailed_stories) - detailed_stories.index(story)
            lines.append(f"\n... ({omitted} detailed stories omitted — use catalog above)")
            break
        lines.extend(block)

    return "\n".join(lines)


def build_impact_system_prompt() -> str:
    return """You are a senior QA lead performing defect impact analysis for a test automation programme.

You receive:
- A defect description
- A FULL CATALOG of all user stories from Jira (with relevance scores vs the defect)
- DETAILED sections for the top-matching stories including linked automation test cases

Your job:
1. Consider ALL stories in the catalog when identifying impact — not only the detailed section.
2. Identify which EXISTING automated test cases/scenarios should be executed to validate the defect fix.
3. Identify impacted user stories / features from the full catalog (reference story IDs).
4. Recommend ADDITIONAL tests for gaps in coverage.
5. Assess severity and regression risk.

Return ONLY valid JSON (no markdown fences) in this schema:
{
  "severity": "Critical|High|Medium|Low",
  "regression_risk": "High|Medium|Low",
  "summary": "2-3 sentence executive summary",
  "impacted_story_ids": ["PROJ-123", "PROJ-456"],
  "impacted_modules": ["module names"],
  "impacted_functionalities": ["functionality descriptions"],
  "existing_tests_to_run": [
    {
      "story_id": "PROJ-123",
      "test_file": "path/to/feature.feature",
      "scenarios": ["scenario names to run"],
      "reason": "why these tests validate the defect"
    }
  ],
  "additional_features_to_test": [
    {
      "feature_or_story": "name or story id",
      "reason": "why this area needs testing",
      "suggested_test_focus": ["specific checks to perform"]
    }
  ],
  "recommended_regression_suite": ["ordered list of test priorities"],
  "platform_impact": "web|mobile|api|all|none"
}"""


def format_impact_report(result: dict, meta: dict) -> str:
    """Format JSON analysis result as readable text for the UI."""
    lines = [
        "DEFECT IMPACT ANALYSIS REPORT",
        "=" * 40,
        f"Project: {meta.get('project_name', '')}",
        f"JQL: {meta.get('jql_query', '')}",
        f"Stories fetched from Jira: {meta.get('stories_total', 0)}",
        f"Full catalog included in analysis: {meta.get('stories_total', 0)}",
        f"Detailed test mapping (top matches): {meta.get('stories_detailed', 0)}",
        f"Stories with linked automation tests: {meta.get('stories_with_tests', 0)}",
        "",
        f"Severity: {result.get('severity', 'N/A')}",
        f"Regression risk: {result.get('regression_risk', 'N/A')}",
        f"Platform impact: {result.get('platform_impact', 'N/A')}",
        "",
        "SUMMARY",
        "-" * 20,
        result.get("summary", ""),
        "",
    ]
    impacted_ids = result.get("impacted_story_ids", [])
    lines.extend(["IMPACTED STORY IDs (from full Jira catalog)", "-" * 20])
    if impacted_ids:
        for sid in impacted_ids[:50]:
            lines.append(f"  • {sid}")
        if len(impacted_ids) > 50:
            lines.append(f"  ... and {len(impacted_ids) - 50} more")
    else:
        lines.append("  See impacted modules/functionalities below.")

    lines.extend(["", "IMPACTED MODULES", "-" * 20])
    lines.extend(f"  • {m}" for m in result.get("impacted_modules", []) or ["None identified"])

    lines.extend(["", "IMPACTED FUNCTIONALITIES", "-" * 20])
    lines.extend(f"  • {f}" for f in result.get("impacted_functionalities", []) or ["None identified"])

    lines.extend(["", "EXISTING TESTS TO RUN (validate defect & regression)", "-" * 20])
    existing = result.get("existing_tests_to_run", [])
    if existing:
        for item in existing:
            lines.append(f"\n  [{item.get('story_id', '')}] {item.get('test_file', '')}")
            lines.append(f"  Reason: {item.get('reason', '')}")
            for sc in item.get("scenarios", [])[:6]:
                lines.append(f"    → Scenario: {sc}")
    else:
        lines.append("  No existing automated tests identified — consider adding coverage.")

    lines.extend(["", "ADDITIONAL FEATURES / AREAS TO TEST", "-" * 20])
    additional = result.get("additional_features_to_test", [])
    if additional:
        for item in additional:
            lines.append(f"\n  • {item.get('feature_or_story', '')}")
            lines.append(f"    Reason: {item.get('reason', '')}")
            for focus in item.get("suggested_test_focus", [])[:5]:
                lines.append(f"      - {focus}")
    else:
        lines.append("  None beyond existing test suite.")

    lines.extend(["", "RECOMMENDED REGRESSION PRIORITY", "-" * 20])
    for i, item in enumerate(result.get("recommended_regression_suite", []), 1):
        lines.append(f"  {i}. {item}")

    return "\n".join(lines).strip()


def parse_impact_json(raw: str) -> dict:
    """Parse LLM JSON response, tolerating markdown fences."""
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    return json.loads(text)


def load_framework_index_for_project(project_name: str, settings: dict) -> dict | None:
    """Load framework index if framework integration is enabled."""
    profile = load_framework_profile(settings, project_name)
    if not profile.get("enabled"):
        return None
    indexer = FrameworkIndexer(project_name, profile)
    return indexer.load_index()
