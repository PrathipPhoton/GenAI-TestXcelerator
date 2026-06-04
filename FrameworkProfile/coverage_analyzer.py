"""Jira user story ↔ linked test cases ↔ automation scenario coverage mapping."""

from typing import Any, Callable

from FrameworkProfile.impact_analyzer import (
    JIRA_KEY_IN_TEXT,
    MAX_IMPACT_JIRA_ISSUES,
    _words,
    normalize_jira_issue,
)

MAX_COVERAGE_JIRA_ISSUES = MAX_IMPACT_JIRA_ISSUES
MAX_LINKED_ISSUES_FETCH = 500
LINKED_KEYS_JQL_BATCH = 50

STORY_ISSUE_TYPES = frozenset({
    "story", "user story", "user_story", "new feature", "improvement", "epic",
})
TEST_ISSUE_TYPES = frozenset({
    "test", "test case", "testcase", "xray test", "manual test", "automated test",
})
TEST_LINK_KEYWORDS = (
    "test", "cover", "validate", "verify", "tests", "tested",
)


def _issue_type_name(issue: dict) -> str:
    fields = issue.get("fields") or {}
    itype = fields.get("issuetype") or {}
    return (itype.get("name") or "").strip().lower()


def _normalize_linked_issue(issue: dict) -> dict:
    fields = issue.get("fields") or {}
    return {
        "id": issue.get("key", ""),
        "title": fields.get("summary", ""),
        "status": (fields.get("status") or {}).get("name", ""),
        "issue_type": _issue_type_name(issue),
    }


def _is_story_issue(issue: dict) -> bool:
    name = _issue_type_name(issue)
    if name in STORY_ISSUE_TYPES:
        return True
    return "story" in name and "history" not in name


def _is_test_like_issue(issue: dict) -> bool:
    name = _issue_type_name(issue)
    if name in TEST_ISSUE_TYPES:
        return True
    return "test" in name


def _linked_issue_from_link(link: dict, story_key: str) -> str | None:
    outward = link.get("outwardIssue") or {}
    inward = link.get("inwardIssue") or {}
    outward_key = outward.get("key", "")
    inward_key = inward.get("key", "")
    if outward_key == story_key:
        return inward_key or None
    if inward_key == story_key:
        return outward_key or None
    return None


def _link_type_is_test_related(link: dict) -> bool:
    outward_type = (link.get("type") or {}).get("outward", "") or ""
    inward_type = (link.get("type") or {}).get("inward", "") or ""
    blob = f"{outward_type} {inward_type}".lower()
    return any(kw in blob for kw in TEST_LINK_KEYWORDS)


def _stub_from_linked_issue_ref(issue_ref: dict) -> dict:
    """Minimal test row when full issue was not fetched (uses link payload)."""
    key = issue_ref.get("key", "")
    fields = issue_ref.get("fields") or {}
    return {
        "id": key,
        "title": fields.get("summary", key) or key,
        "status": (fields.get("status") or {}).get("name", ""),
        "issue_type": _issue_type_name(issue_ref) if fields.get("issuetype") else "linked",
    }


def collect_linked_issue_keys(stories_raw: list[dict]) -> list[str]:
    """All issue keys linked to stories via issuelinks or subtasks (excluding story keys)."""
    story_keys = {i.get("key") for i in stories_raw if i.get("key")}
    linked: set[str] = set()

    for issue in stories_raw:
        story_key = issue.get("key", "")
        if not story_key:
            continue
        fields = issue.get("fields") or {}

        for link in fields.get("issuelinks") or []:
            other_key = _linked_issue_from_link(link, story_key)
            if other_key and other_key not in story_keys:
                linked.add(other_key)

        for sub in fields.get("subtasks") or []:
            sub_key = sub.get("key", "")
            if sub_key and sub_key not in story_keys:
                linked.add(sub_key)

    return sorted(linked)


def build_linked_issues_jql_batches(
    keys: list[str],
    batch_size: int = LINKED_KEYS_JQL_BATCH,
) -> list[str]:
    """JQL batches: key in (KEY-1, KEY-2, …) for fetching linked issues."""
    if not keys:
        return []
    batches = []
    for i in range(0, len(keys), batch_size):
        chunk = keys[i: i + batch_size]
        batches.append(f"key in ({', '.join(chunk)})")
    return batches


def fetch_linked_issues(
    stories_raw: list[dict],
    search_issues: Callable[..., list],
    max_linked: int = MAX_LINKED_ISSUES_FETCH,
) -> tuple[list[dict], int]:
    """
    Fetch full Jira issues for keys linked from user stories.

    search_issues: callable(jql, max_results, fields) -> list of issue dicts
    Returns (linked_issues_raw, keys_discovered_count).
    """
    keys = collect_linked_issue_keys(stories_raw)[:max_linked]
    if not keys:
        return [], 0

    fields = ["summary", "status", "issuetype", "issuelinks"]
    by_key: dict[str, dict] = {}

    for jql in build_linked_issues_jql_batches(keys):
        try:
            issues = search_issues(jql, max_results=len(keys), fields=fields)
        except Exception:
            continue
        for issue in issues:
            key = issue.get("key", "")
            if key:
                by_key[key] = issue

    return list(by_key.values()), len(keys)


def build_linked_issue_index(
    linked_issues_raw: list[dict],
    story_keys: set[str],
) -> dict[str, dict]:
    """Index fetched linked issues by key."""
    index = {}
    for issue in linked_issues_raw:
        key = issue.get("key", "")
        if key and key not in story_keys:
            index[key] = _normalize_linked_issue(issue)
    return index


def extract_jira_tests_for_story(
    story_issue: dict,
    linked_by_id: dict[str, dict],
) -> list[dict]:
    """Test cases linked to this story (issuelinks + subtasks)."""
    story_key = story_issue.get("key", "")
    fields = story_issue.get("fields") or {}
    found: dict[str, dict] = {}

    for link in fields.get("issuelinks") or []:
        other_key = _linked_issue_from_link(link, story_key)
        if not other_key:
            continue
        if other_key in linked_by_id:
            found[other_key] = linked_by_id[other_key]
            continue
        outward = link.get("outwardIssue") or {}
        inward = link.get("inwardIssue") or {}
        ref = outward if outward.get("key") == other_key else inward
        if ref.get("key"):
            found[other_key] = _stub_from_linked_issue_ref(ref)

    for sub in fields.get("subtasks") or []:
        sub_key = sub.get("key", "")
        if not sub_key:
            continue
        if sub_key in linked_by_id:
            found[sub_key] = linked_by_id[sub_key]
        elif sub.get("fields") or sub.get("key"):
            found[sub_key] = _stub_from_linked_issue_ref(sub)

    return list(found.values())


def _jira_test_ids_in_text(text: str, test_ids: list[str]) -> bool:
    """True if any linked Jira test key appears in text (path, scenario, steps, preview)."""
    if not text or not test_ids:
        return False
    upper = text.upper()
    for tid in test_ids:
        if not tid:
            continue
        key = tid.upper()
        if key in upper:
            return True
        if key.replace("-", "_") in upper:
            return True
    return False


def _feature_file_text(feat: dict) -> str:
    """Searchable text for a feature file (path, preview, Gherkin steps)."""
    steps = feat.get("steps") or []
    step_lines = " ".join(
        f"{st.get('keyword', '')} {st.get('text', '')}".strip() for st in steps[:60]
    )
    return " ".join([
        feat.get("file", ""),
        feat.get("preview", ""),
        step_lines,
    ])


def _scenario_matches_jira_test(
    scenario_name: str,
    feat: dict,
    test: dict,
    file_text: str,
) -> tuple[bool, int]:
    """
    Match one scenario to one linked Jira test by scanning all feature content.

    Does not require the feature file name to contain the story id — matching is
    driven by Jira test key/title vs scenario name, file preview, and steps.
    Returns (matched, score) where higher score = stronger match.
    """
    if not scenario_name:
        return False, 0

    test_id = (test.get("id") or "").strip()
    test_title = test.get("title", "") or ""
    name_lower = scenario_name.lower()
    test_words = _words(test_title)
    scenario_words = _words(scenario_name)

    tid_lower = test_id.lower()
    tid_us = tid_lower.replace("-", "_")
    if tid_lower and (tid_lower in name_lower or tid_us in name_lower):
        return True, 100

    overlap = len(test_words & scenario_words) if test_words and scenario_words else 0
    min_overlap = 2 if len(test_words) > 3 else 1
    if overlap >= min_overlap:
        return True, 50 + overlap

    test_key_in_file = test_id and _jira_test_ids_in_text(file_text, [test_id])
    if test_key_in_file:
        if overlap >= 1:
            return True, 40 + overlap
        scenarios = feat.get("scenarios") or []
        if len(scenarios) == 1:
            return True, 35

    return False, 0


def match_automation_for_story(
    story: dict,
    jira_tests: list[dict],
    framework_index: dict | None,
    max_features: int = 8,
) -> list[dict]:
    """
    Search every indexed .feature file for scenarios that match linked Jira tests.

    Only runs when the story has linked Jira test cases. Matching uses test case
    keys and summaries against scenario names and file content — not story id
    in the feature file name.
    """
    if not framework_index or not jira_tests:
        return []

    features = framework_index.get("features", [])
    results = []

    for feat in features:
        file_path = (feat.get("file") or "").replace("\\", "/")
        scenarios = feat.get("scenarios", []) or []
        if not scenarios:
            continue

        file_text = _feature_file_text(feat)
        matched: dict[str, int] = {}

        for sc in scenarios:
            name = (sc.get("name") or "").strip()
            if not name:
                continue
            best_score = 0
            for test in jira_tests:
                ok, score = _scenario_matches_jira_test(name, feat, test, file_text)
                if ok and score > best_score:
                    best_score = score
            if best_score > 0 and name not in matched:
                matched[name] = best_score

        if not matched:
            continue

        ordered_names = sorted(matched.keys(), key=lambda n: -matched[n])
        results.append({
            "file": file_path,
            "scenarios": ordered_names[:12],
            "match_reason": "jira_test_match",
        })

    results.sort(key=lambda r: (-len(r.get("scenarios") or []), r.get("file", "")))
    return results[:max_features]


def match_automation_for_coverage(
    stories: list[dict],
    story_issues_raw: list[dict],
    linked_by_id: dict[str, dict],
    framework_index: dict | None,
) -> dict[str, list[dict]]:
    """Per-story automation; empty when no linked Jira test cases on that story."""
    issue_by_key = {i.get("key"): i for i in story_issues_raw if i.get("key")}
    automation_map: dict[str, list[dict]] = {}

    for story in stories:
        sid = story.get("id", "")
        if not sid:
            continue
        raw = issue_by_key.get(sid, {})
        jira_tests = extract_jira_tests_for_story(raw, linked_by_id) if raw else []
        if not jira_tests:
            automation_map[sid] = []
        else:
            automation_map[sid] = match_automation_for_story(
                story, jira_tests, framework_index
            )
    return automation_map


def format_automation_display(automation_tests: list[dict]) -> str:
    """Compact label: feature file → scenario names."""
    if not automation_tests:
        return ""
    parts = []
    for entry in automation_tests:
        file_name = (entry.get("file") or "").split("/")[-1]
        scenarios = [s for s in (entry.get("scenarios") or []) if s]
        if scenarios:
            parts.append(f"{file_name}: {', '.join(scenarios[:6])}")
        elif file_name:
            parts.append(file_name)
    return " | ".join(parts)


def find_orphan_automation(
    framework_index: dict | None,
    automation_by_story: dict[str, list[dict]],
) -> list[dict]:
    """Feature files not mapped to any story in scope."""
    if not framework_index:
        return []

    mapped_files = set()
    for cases in automation_by_story.values():
        for case in cases:
            f = case.get("file", "")
            if f:
                mapped_files.add(f.replace("\\", "/"))

    orphans = []
    for feat in framework_index.get("features", []):
        rel = (feat.get("file") or "").replace("\\", "/")
        if not rel or rel in mapped_files:
            continue
        linked_keys = JIRA_KEY_IN_TEXT.findall(
            f"{feat.get('file', '')} {feat.get('preview', '')}"
        )
        scenarios = [sc.get("name", "") for sc in feat.get("scenarios", [])[:6]]
        orphans.append({
            "file": rel,
            "scenarios": scenarios,
            "jira_keys_in_file": linked_keys,
            "reason": "no_matching_story_in_jql_scope",
        })
    return orphans


def build_coverage_rows(
    stories: list[dict],
    story_issues_raw: list[dict],
    linked_by_id: dict[str, dict],
    automation_map: dict[str, list[dict]],
) -> list[dict]:
    """One row per story with linked Jira tests and automation."""
    issue_by_key = {i.get("key"): i for i in story_issues_raw if i.get("key")}
    rows = []

    for story in stories:
        sid = story.get("id", "")
        raw = issue_by_key.get(sid, {})
        jira_tests = extract_jira_tests_for_story(raw, linked_by_id) if raw else []
        auto_cases = automation_map.get(sid, [])
        if not jira_tests:
            auto_cases = []

        scenario_count = sum(len(c.get("scenarios") or []) for c in auto_cases)
        rows.append({
            "story_id": sid,
            "title": story.get("title", ""),
            "module": story.get("module", ""),
            "status": story.get("status", ""),
            "jira_test_cases": jira_tests,
            "jira_test_count": len(jira_tests),
            "automation_tests": auto_cases,
            "automation_display": format_automation_display(auto_cases),
            "automation_count": scenario_count,
            "has_jira_tests": len(jira_tests) > 0,
            "has_automation": len(auto_cases) > 0 and scenario_count > 0,
            "missing_jira_test_cases": len(jira_tests) == 0,
            "missing_automation": len(jira_tests) > 0 and len(auto_cases) == 0,
            "fully_covered": len(jira_tests) > 0 and len(auto_cases) > 0,
        })
    return rows


def run_coverage_analysis(
    stories_raw: list[dict],
    linked_issues_raw: list[dict],
    framework_index: dict | None,
    jql_query: str,
    project_name: str,
    linked_keys_discovered: int = 0,
) -> dict[str, Any]:
    """Compute coverage mapping from Jira stories + their linked issues + framework index."""
    stories = [normalize_jira_issue(i) for i in stories_raw if _is_story_issue(i) or not _is_test_like_issue(i)]
    if not stories and stories_raw:
        stories = [normalize_jira_issue(i) for i in stories_raw]

    story_keys = {s["id"] for s in stories if s.get("id")}
    linked_by_id = build_linked_issue_index(linked_issues_raw, story_keys)
    story_ids = list(story_keys)

    automation_map = match_automation_for_coverage(
        stories, stories_raw, linked_by_id, framework_index
    )

    rows = build_coverage_rows(stories, stories_raw, linked_by_id, automation_map)

    missing_jira = [r for r in rows if r["missing_jira_test_cases"]]
    missing_auto = [r for r in rows if r["missing_automation"]]
    missing_both = [r for r in rows if r["missing_jira_test_cases"] and r["missing_automation"]]
    full = [r for r in rows if r["fully_covered"]]
    orphans = find_orphan_automation(framework_index, automation_map)

    total = len(rows)
    summary = {
        "stories_total": total,
        "linked_issue_keys_found": linked_keys_discovered,
        "linked_issues_fetched": len(linked_issues_raw),
        "with_jira_test_cases": sum(1 for r in rows if r["has_jira_tests"]),
        "with_automation": sum(1 for r in rows if r["has_automation"]),
        "fully_covered": len(full),
        "missing_jira_test_cases_count": len(missing_jira),
        "missing_automation_count": len(missing_auto),
        "missing_both_count": len(missing_both),
        "orphan_automation_count": len(orphans),
        "automation_feature_files": len((framework_index or {}).get("features", [])),
        "framework_indexed": bool(framework_index),
    }

    if total:
        summary["jira_test_coverage_pct"] = round(100 * summary["with_jira_test_cases"] / total, 1)
        summary["automation_coverage_pct"] = round(100 * summary["with_automation"] / total, 1)
    else:
        summary["jira_test_coverage_pct"] = 0
        summary["automation_coverage_pct"] = 0

    return {
        "project_name": project_name,
        "jql_query": jql_query,
        "summary": summary,
        "rows": rows,
        "missing_jira_test_cases": missing_jira,
        "missing_automation": missing_auto,
        "missing_both": missing_both,
        "fully_covered": full,
        "orphan_automation": orphans,
        "report": format_coverage_report(
            summary, rows, missing_jira, missing_auto, orphans, jql_query
        ),
    }


def format_coverage_report(
    summary: dict,
    rows: list[dict],
    missing_jira: list[dict],
    missing_auto: list[dict],
    orphans: list[dict],
    jql_query: str,
) -> str:
    """Human-readable coverage report for the UI textarea."""
    lines = [
        "TEST COVERAGE ANALYSIS REPORT",
        "=" * 42,
        f"User stories JQL: {jql_query}",
        "Jira test cases: resolved from issuelinks and subtasks on each user story",
        "",
        "SUMMARY",
        "-" * 20,
        f"User stories in scope: {summary.get('stories_total', 0)}",
        f"Linked issue keys on stories: {summary.get('linked_issue_keys_found', 0)}",
        f"Linked issues fetched from Jira: {summary.get('linked_issues_fetched', 0)}",
        f"Stories with linked Jira test case(s): {summary.get('with_jira_test_cases', 0)} "
        f"({summary.get('jira_test_coverage_pct', 0)}%)",
        f"Stories with automation scenario(s): {summary.get('with_automation', 0)} "
        f"({summary.get('automation_coverage_pct', 0)}%)",
        f"Fully covered (Jira tests + automation): {summary.get('fully_covered', 0)}",
        f"Missing linked Jira test cases: {summary.get('missing_jira_test_cases_count', 0)}",
        f"Missing automation: {summary.get('missing_automation_count', 0)}",
        f"Missing both: {summary.get('missing_both_count', 0)}",
        f"Orphan automation (no story in scope): {summary.get('orphan_automation_count', 0)}",
        f"Framework indexed: {'yes' if summary.get('framework_indexed') else 'no — sync Framework Hub'}",
        "",
    ]

    lines.extend(["STORY ↔ LINKED TEST ↔ AUTOMATION MAP", "-" * 20])
    for r in rows[:80]:
        jira = ", ".join(
            f"{t['id']}" + (f" ({t.get('title', '')[:40]})" if t.get("title") else "")
            for t in r.get("jira_test_cases", [])[:5]
        ) or "—"
        auto = r.get("automation_display") or format_automation_display(
            r.get("automation_tests", [])
        ) or "—"
        flags = []
        if r.get("missing_jira_test_cases"):
            flags.append("NO_LINKED_JIRA_TEST")
        if r.get("missing_automation"):
            flags.append("NO_AUTOMATION")
        flag_str = f" [{', '.join(flags)}]" if flags else ""
        lines.append(f"\n{r['story_id']}: {r.get('title', '')[:70]}{flag_str}")
        lines.append(f"  Linked Jira tests: {jira}")
        lines.append(f"  Automation: {auto}")

    if len(rows) > 80:
        lines.append(f"\n... and {len(rows) - 80} more stories (see table in UI)")

    lines.extend([
        "\n\nMISSING LINKED JIRA TEST CASES (stories with no issuelink/subtask test)",
        "-" * 20,
    ])
    if missing_jira:
        for r in missing_jira[:50]:
            lines.append(f"  • {r['story_id']}: {r.get('title', '')[:80]}")
        if len(missing_jira) > 50:
            lines.append(f"  ... and {len(missing_jira) - 50} more")
    else:
        lines.append("  None — every story has at least one linked test issue.")

    lines.extend(["\n\nMISSING AUTOMATION (no mapped .feature / scenarios in framework index)", "-" * 20])
    if missing_auto:
        for r in missing_auto[:50]:
            jira_n = r.get("jira_test_count", 0)
            extra = f" ({jira_n} linked Jira test(s), no automation)" if jira_n else ""
            lines.append(f"  • {r['story_id']}: {r.get('title', '')[:70]}{extra}")
        if len(missing_auto) > 50:
            lines.append(f"  ... and {len(missing_auto) - 50} more")
    else:
        lines.append("  None — every story has mapped automation.")

    lines.extend(["\n\nORPHAN AUTOMATION (scenarios not mapped to JQL stories)", "-" * 20])
    if orphans:
        for o in orphans[:30]:
            sc = ", ".join(o.get("scenarios", [])[:2]) or "(scenarios in file)"
            keys = ", ".join(o.get("jira_keys_in_file", [])[:3])
            hint = f" keys in file: {keys}" if keys else ""
            lines.append(f"  • {o.get('file', '')} | {sc}{hint}")
        if len(orphans) > 30:
            lines.append(f"  ... and {len(orphans) - 30} more")
    else:
        lines.append("  None identified.")

    return "\n".join(lines).strip()
