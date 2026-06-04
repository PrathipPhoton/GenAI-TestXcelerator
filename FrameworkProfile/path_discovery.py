"""Auto-discover framework folder layout from a local repo."""

import os
import re
from collections import Counter

from FrameworkProfile.templates import get_template

SKIP_DIRS = {".git", "node_modules", "target", "build", ".idea", "__pycache__", "bin", "out"}
PACKAGE_PATTERN = re.compile(r"^\s*package\s+([\w.]+)\s*;", re.MULTILINE)
STEP_PATTERN = re.compile(r"@(?:Given|When|Then|And|But)\s*\(")


def _rel_dir(repo_path: str, dirpath: str) -> str:
    rel = os.path.relpath(dirpath, repo_path).replace("\\", "/")
    return "" if rel == "." else rel


def _read_snippet(filepath: str, limit: int = 4000) -> str:
    try:
        with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
            return f.read(limit)
    except OSError:
        return ""


def _path_exists(repo_path: str, rel_path: str) -> bool:
    return bool(rel_path) and os.path.isdir(os.path.join(repo_path, rel_path))


def _pick_directory(
    repo_path: str,
    file_dirs: Counter,
    template_path: str,
    keywords: tuple[str, ...],
) -> str:
    if _path_exists(repo_path, template_path):
        return template_path

    keyword_matches = [
        (directory, count)
        for directory, count in file_dirs.most_common()
        if any(keyword in directory.lower() for keyword in keywords)
    ]
    if keyword_matches:
        return keyword_matches[0][0]

    if file_dirs:
        return file_dirs.most_common(1)[0][0]

    return template_path


def discover_framework_paths(repo_path: str, framework_type: str = "cucumber-java-selenium") -> dict:
    """
    Scan repo and infer relative paths for features, step defs, page objects, support.
    Uses template defaults when those folders exist; otherwise scans the repo.
    """
    template = get_template(framework_type)
    result = {
        "featurePath": template.get("featurePath", ""),
        "stepDefPath": template.get("stepDefPath", ""),
        "pageObjectPath": template.get("pageObjectPath", ""),
        "supportPath": template.get("supportPath", ""),
        "basePackage": template.get("basePackage", ""),
    }

    if not repo_path or not os.path.isdir(repo_path):
        return result

    feature_dirs = Counter()
    step_dirs = Counter()
    page_dirs = Counter()
    support_dirs = Counter()
    packages = Counter()
    step_def_files = []

    for dirpath, dirnames, filenames in os.walk(repo_path):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        rel_dir = _rel_dir(repo_path, dirpath)

        for filename in filenames:
            ext = os.path.splitext(filename)[1].lower()
            filepath = os.path.join(dirpath, filename)

            if ext == ".feature":
                feature_dirs[rel_dir] += 1

            if ext not in (".java", ".ts", ".js", ".kt", ".groovy"):
                continue

            snippet = _read_snippet(filepath, 8000)
            lower_dir = rel_dir.lower()
            lower_name = filename.lower()

            if STEP_PATTERN.search(snippet):
                step_dirs[rel_dir] += 1
                step_def_files.append(filepath)
                pkg = PACKAGE_PATTERN.search(snippet)
                if pkg:
                    packages[pkg.group(1)] += 1

            if "page" in lower_dir or "pageobject" in lower_name or "page" in lower_name:
                page_dirs[rel_dir] += 1

            if "hook" in lower_dir or "support" in lower_dir:
                support_dirs[rel_dir] += 1

    result["featurePath"] = _pick_directory(
        repo_path, feature_dirs, result["featurePath"], ("feature", "resources")
    )
    result["stepDefPath"] = _pick_directory(
        repo_path, step_dirs, result["stepDefPath"], ("step", "stepdef", "definition")
    )
    result["pageObjectPath"] = _pick_directory(
        repo_path, page_dirs, result["pageObjectPath"], ("page", "pageobject")
    )
    result["supportPath"] = _pick_directory(
        repo_path, support_dirs, result["supportPath"], ("hook", "support")
    )

    if packages:
        result["basePackage"] = packages.most_common(1)[0][0]
    elif step_def_files:
        snippet = _read_snippet(step_def_files[0], 500)
        pkg = PACKAGE_PATTERN.search(snippet)
        if pkg:
            parts = pkg.group(1).split(".")
            result["basePackage"] = ".".join(parts[:3]) if len(parts) > 3 else pkg.group(1)

    return result


def enrich_profile_from_repo(profile: dict) -> dict:
    """Merge auto-discovered paths into profile when repo path is configured."""
    repo_path = (profile.get("repoPath") or "").strip()
    if not repo_path or not os.path.isdir(repo_path):
        return profile

    discovered = discover_framework_paths(repo_path, profile.get("frameworkType", "cucumber-java-selenium"))
    enriched = dict(profile)

    for key in ("featurePath", "stepDefPath", "pageObjectPath", "supportPath", "basePackage"):
        current = (enriched.get(key) or "").strip()
        discovered_val = (discovered.get(key) or "").strip()
        if not discovered_val:
            continue
        if key == "basePackage":
            if not current or current == get_template(profile.get("frameworkType", "")).get("basePackage", ""):
                enriched[key] = discovered_val
            continue
        if not current or not _path_exists(repo_path, current):
            enriched[key] = discovered_val

    enriched["discoveredPaths"] = discovered
    return enriched
