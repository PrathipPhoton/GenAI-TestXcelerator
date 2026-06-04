"""Load and save user-defined framework types stored in UserDetails JSON."""

import json
import re
from copy import deepcopy

USER_META_KEY = "customFrameworkTypes"

LANGUAGE_DEFAULTS = {
    "java": {"feature": ".feature", "stepDef": ".java", "pageObject": ".java"},
    "typescript": {"feature": ".spec.ts", "stepDef": ".ts", "pageObject": ".ts"},
    "javascript": {"feature": ".feature", "stepDef": ".js", "pageObject": ".js"},
    "python": {"feature": ".feature", "stepDef": ".py", "pageObject": ".py"},
    "robot": {"feature": ".robot", "stepDef": ".robot", "pageObject": ".robot"},
}


def slugify_label(label: str) -> str:
    """Convert a display name into a stable template key."""
    slug = re.sub(r"[^\w\s-]", "", label.lower())
    slug = re.sub(r"[\s_]+", "-", slug).strip("-")
    return slug or "custom-type"


def split_user_data(raw: dict) -> tuple[dict, dict]:
    """Separate project entries from user-level customFrameworkTypes metadata."""
    custom = raw.get(USER_META_KEY, {})
    projects = {k: v for k, v in raw.items() if k != USER_META_KEY}
    return projects, custom


def merge_user_data(projects: dict, custom: dict | None = None) -> dict:
    """Merge projects and custom framework types back into a user file dict."""
    data = dict(projects)
    if custom:
        data[USER_META_KEY] = custom
    return data


def load_user_file(path: str) -> dict:
    """Load raw user JSON or return an empty dict if missing."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def get_custom_templates(user_file: str) -> dict:
    """Return custom framework templates for the given user file."""
    raw = load_user_file(user_file)
    return raw.get(USER_META_KEY, {})


def build_custom_template(data: dict) -> dict:
    """Build a framework template dict from API/form payload."""
    from FrameworkProfile.templates import FRAMEWORK_TEMPLATES

    label = (data.get("label") or "").strip()
    language = (data.get("language") or "java").lower()
    ext_defaults = LANGUAGE_DEFAULTS.get(language, LANGUAGE_DEFAULTS["java"])
    base = deepcopy(FRAMEWORK_TEMPLATES.get("custom", {}))

    return {
        "label": label,
        "language": language,
        "featurePath": (data.get("featurePath") or "").strip(),
        "stepDefPath": (data.get("stepDefPath") or "").strip(),
        "pageObjectPath": (data.get("pageObjectPath") or "").strip(),
        "supportPath": (data.get("supportPath") or "").strip(),
        "basePackage": (data.get("basePackage") or "").strip(),
        "extensions": {
            "feature": (data.get("featureExt") or ext_defaults["feature"]).strip(),
            "stepDef": (data.get("stepDefExt") or ext_defaults["stepDef"]).strip(),
            "pageObject": (data.get("pageObjectExt") or ext_defaults["pageObject"]).strip(),
        },
        "stepAnnotations": data.get("stepAnnotations") or ["Given", "When", "Then", "And", "But"],
        "outputStructure": base.get("outputStructure", {
            "featureDir": "features",
            "stepDefDir": "step_definitions",
            "pageObjectDir": "page_objects",
        }),
    }


def ensure_unique_key(base_key: str, existing: dict) -> str:
    """Append a numeric suffix when the template key already exists."""
    from FrameworkProfile.templates import FRAMEWORK_TEMPLATES

    if base_key not in existing and base_key not in FRAMEWORK_TEMPLATES:
        return base_key
    counter = 2
    while f"{base_key}-{counter}" in existing or f"{base_key}-{counter}" in FRAMEWORK_TEMPLATES:
        counter += 1
    return f"{base_key}-{counter}"


def save_custom_template(user_file: str, template_key: str, template: dict) -> None:
    """Persist a custom framework template into the user JSON file."""
    raw = load_user_file(user_file)
    projects, custom = split_user_data(raw)
    custom[template_key] = template
    with open(user_file, "w", encoding="utf-8") as f:
        json.dump(merge_user_data(projects, custom), f, indent=2)


def delete_custom_template(user_file: str, template_key: str) -> bool:
    """Remove a custom framework template; returns False if not found."""
    raw = load_user_file(user_file)
    projects, custom = split_user_data(raw)
    if template_key not in custom:
        return False
    del custom[template_key]
    with open(user_file, "w", encoding="utf-8") as f:
        json.dump(merge_user_data(projects, custom), f, indent=2)
    return True
