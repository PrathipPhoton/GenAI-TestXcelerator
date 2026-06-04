"""Predefined automation framework templates for dynamic client configuration."""

from FrameworkProfile.user_templates import get_custom_templates

FRAMEWORK_TEMPLATES = {
    "cucumber-java-selenium": {
        "label": "Cucumber + Java + Selenium",
        "language": "java",
        "featurePath": "src/test/resources/features",
        "stepDefPath": "src/test/java/stepdefinitions",
        "pageObjectPath": "src/test/java/pages",
        "supportPath": "src/test/java/hooks",
        "basePackage": "com.client.automation",
        "extensions": {"feature": ".feature", "stepDef": ".java", "pageObject": ".java"},
        "stepAnnotations": ["Given", "When", "Then", "And", "But"],
        "outputStructure": {
            "featureDir": "features",
            "stepDefDir": "step_definitions",
            "pageObjectDir": "page_objects",
        },
    },
    "cucumber-java-playwright": {
        "label": "Cucumber + Java + Playwright",
        "language": "java",
        "featurePath": "src/test/resources/features",
        "stepDefPath": "src/test/java/steps",
        "pageObjectPath": "src/test/java/pages",
        "supportPath": "src/test/java/support",
        "basePackage": "com.client.playwright",
        "extensions": {"feature": ".feature", "stepDef": ".java", "pageObject": ".java"},
        "stepAnnotations": ["Given", "When", "Then", "And", "But"],
        "outputStructure": {
            "featureDir": "features",
            "stepDefDir": "step_definitions",
            "pageObjectDir": "page_objects",
        },
    },
    "playwright-typescript": {
        "label": "Playwright + TypeScript",
        "language": "typescript",
        "featurePath": "tests/specs",
        "stepDefPath": "tests/steps",
        "pageObjectPath": "tests/pages",
        "supportPath": "tests/fixtures",
        "basePackage": "",
        "extensions": {"feature": ".spec.ts", "stepDef": ".ts", "pageObject": ".ts"},
        "stepAnnotations": [],
        "outputStructure": {
            "featureDir": "specs",
            "stepDefDir": "steps",
            "pageObjectDir": "pages",
        },
    },
    "cypress": {
        "label": "Cypress",
        "language": "javascript",
        "featurePath": "cypress/e2e",
        "stepDefPath": "cypress/support/step_definitions",
        "pageObjectPath": "cypress/support/pages",
        "supportPath": "cypress/support",
        "basePackage": "",
        "extensions": {"feature": ".feature", "stepDef": ".js", "pageObject": ".js"},
        "stepAnnotations": ["Given", "When", "Then"],
        "outputStructure": {
            "featureDir": "e2e",
            "stepDefDir": "step_definitions",
            "pageObjectDir": "pages",
        },
    },
    "robot-framework": {
        "label": "Robot Framework",
        "language": "robot",
        "featurePath": "tests/suites",
        "stepDefPath": "tests/resources/keywords",
        "pageObjectPath": "tests/resources/page_objects",
        "supportPath": "tests/resources",
        "basePackage": "",
        "extensions": {"feature": ".robot", "stepDef": ".robot", "pageObject": ".robot"},
        "stepAnnotations": [],
        "outputStructure": {
            "featureDir": "suites",
            "stepDefDir": "keywords",
            "pageObjectDir": "page_objects",
        },
    },
    "custom": {
        "label": "Custom (configure paths manually)",
        "language": "java",
        "featurePath": "",
        "stepDefPath": "",
        "pageObjectPath": "",
        "supportPath": "",
        "basePackage": "",
        "extensions": {"feature": ".feature", "stepDef": ".java", "pageObject": ".java"},
        "stepAnnotations": ["Given", "When", "Then", "And", "But"],
        "outputStructure": {
            "featureDir": "features",
            "stepDefDir": "step_definitions",
            "pageObjectDir": "page_objects",
        },
    },
}


def _resolve_user_file(user_file: str | None) -> str | None:
    if user_file:
        return user_file
    try:
        from SystemInfo.systemInfo import MachineInfo
        user_name = MachineInfo().current_user().replace(".", "")
        return f"UserDetails/{user_name}.json"
    except Exception:
        return None


def get_template(template_key: str, user_file: str | None = None) -> dict:
    """Return a copy of the framework template for the given key."""
    path = _resolve_user_file(user_file)
    if path:
        custom = get_custom_templates(path)
        if template_key in custom:
            merged = {**FRAMEWORK_TEMPLATES.get("custom", {}), **custom[template_key]}
            return merged.copy()
    return FRAMEWORK_TEMPLATES.get(template_key, FRAMEWORK_TEMPLATES["custom"]).copy()


def list_templates(user_file: str | None = None, include_custom: bool = True) -> list:
    """Return key/label pairs for all available framework templates."""
    items = [
        {"key": k, "label": v["label"], "custom": False}
        for k, v in FRAMEWORK_TEMPLATES.items()
        if k != "custom"
    ]
    if include_custom:
        path = _resolve_user_file(user_file)
        if path:
            for key, template in get_custom_templates(path).items():
                items.append({
                    "key": key,
                    "label": template.get("label", key),
                    "custom": True,
                })
    return items
