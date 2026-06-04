"""Load, merge, and save per-project framework profiles from user settings."""

import copy
from FrameworkProfile.templates import get_template
from FrameworkProfile.path_discovery import enrich_profile_from_repo


DEFAULT_FRAMEWORK = {
    "enabled": False,
    "frameworkType": "cucumber-java-selenium",
    "repoPath": "",
    "featurePath": "",
    "stepDefPath": "",
    "pageObjectPath": "",
    "supportPath": "",
    "basePackage": "",
    "language": "java",
    "reuseExistingSteps": True,
    "namingConvention": "{storyKey}_{featureName}",
    "customContext": "",
    "extensions": {"feature": ".feature", "stepDef": ".java", "pageObject": ".java"},
    "lastSyncedAt": None,
    "indexStats": {},
}


def _merge_with_template(framework_data: dict) -> dict:
    """Merge saved framework settings with template defaults."""
    merged = copy.deepcopy(DEFAULT_FRAMEWORK)
    template_key = framework_data.get("frameworkType", merged["frameworkType"])
    template = get_template(template_key)

    for key in ("featurePath", "stepDefPath", "pageObjectPath", "supportPath",
                "basePackage", "language", "extensions"):
        if not framework_data.get(key) and template.get(key):
            merged[key] = template[key]
        elif framework_data.get(key):
            merged[key] = framework_data[key]

    for key, value in framework_data.items():
        if key not in merged or framework_data.get(key) not in (None, ""):
            merged[key] = framework_data.get(key, merged.get(key))

    merged["frameworkType"] = template_key
    return merged


def load_framework_profile(project_settings: dict) -> dict:
    """Load and enrich the framework profile for a project."""
    framework = project_settings.get("framework", {})
    profile = _merge_with_template(framework)
    if profile.get("enabled") and profile.get("repoPath"):
        profile = enrich_profile_from_repo(profile)
    return profile


def save_framework_profile(data: dict) -> dict:
    """Build a framework profile dict from settings form data."""
    framework = {
        "enabled": bool(data.get("frameworkEnabled", False)),
        "frameworkType": data.get("frameworkType", "cucumber-java-selenium"),
        "repoPath": (data.get("frameworkRepoPath") or "").strip(),
        "reuseExistingSteps": bool(data.get("frameworkReuseSteps", True)),
        "customContext": (data.get("frameworkCustomContext") or "").strip(),
    }
    profile = _merge_with_template(framework)
    if profile.get("repoPath"):
        profile = enrich_profile_from_repo(profile)
    profile.pop("discoveredPaths", None)
    return profile


def framework_to_settings_response(framework: dict) -> dict:
    """Map internal profile fields to settings API response keys."""
    discovered = framework.get("discoveredPaths") or {
        "featurePath": framework.get("featurePath", ""),
        "stepDefPath": framework.get("stepDefPath", ""),
        "pageObjectPath": framework.get("pageObjectPath", ""),
        "basePackage": framework.get("basePackage", ""),
    }
    return {
        "frameworkEnabled": framework.get("enabled", False),
        "frameworkType": framework.get("frameworkType", "cucumber-java-selenium"),
        "frameworkRepoPath": framework.get("repoPath", ""),
        "frameworkReuseSteps": framework.get("reuseExistingSteps", True),
        "frameworkCustomContext": framework.get("customContext", ""),
        "frameworkLastSyncedAt": framework.get("lastSyncedAt"),
        "frameworkIndexStats": framework.get("indexStats", {}),
        "frameworkDiscoveredPaths": discovered,
    }
