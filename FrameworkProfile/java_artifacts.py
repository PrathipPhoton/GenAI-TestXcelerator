"""Normalize generated Java: extract methods, detect story-key artifact classes."""

import re

STORY_KEY_CLASS_PATTERN = re.compile(
    r"^([A-Z][A-Z0-9]+-\d+)[_ ]?(?:page[_ ]?objects?|step[_ ]?defs?|steps?|scenarios?)$",
    re.IGNORECASE,
)
STORY_KEY_CLASS_ALT = re.compile(
    r"^([A-Z][A-Z0-9]+)[_-]?\d+[_ ]?(?:pageobjects?|page_objects?|stepdefs?)$",
    re.IGNORECASE,
)
IMPORT_LINE = re.compile(r"^\s*import\s+[\w.]+;\s*$", re.MULTILINE)
METHOD_SIG_START = re.compile(
    r"(?:/\*\*[\s\S]*?\*/\s*)*(?:@\w+(?:\([^)]*\))?\s*)*"
    r"(?:(public|private|protected)\s+[\w<>\[\],\s,?]+\s+(\w+)\s*\()",
    re.MULTILINE,
)


def is_story_key_artifact_class(class_name: str, story_key: str = "") -> bool:
    """True if LLM invented a per-story class name instead of reusing framework PO/Steps."""
    if not class_name:
        return False
    name = class_name.strip()
    if STORY_KEY_CLASS_PATTERN.match(name):
        return True
    if STORY_KEY_CLASS_ALT.match(name):
        return True
    if story_key:
        sk = story_key.replace("-", "_").upper()
        normalized = name.upper().replace("-", "_")
        if sk in normalized and ("PAGE" in normalized or "STEP" in normalized):
            return True
    return False


def method_name_from_block(method_block: str) -> str | None:
    """Return Java method name from a method body or signature block."""
    match = re.search(
        r"(?:public|private|protected)\s+[\w<>\[\],\s,?]+\s+(\w+)\s*\(",
        method_block or "",
    )
    return match.group(1) if match else None


def dedupe_java_methods(methods: list[str]) -> list[str]:
    """Keep one block per method name (prefer later copy with Javadoc)."""
    by_name: dict[str, str] = {}
    unnamed: list[str] = []
    for block in methods:
        block = (block or "").strip()
        if not block:
            continue
        name = method_name_from_block(block)
        if name:
            by_name[name] = block
        elif block not in unnamed:
            unnamed.append(block)
    return unnamed + list(by_name.values())


def extract_java_methods(java_content: str) -> list[str]:
    """Extract method bodies (with javadoc/annotations) from Java source."""
    if not java_content or not java_content.strip():
        return []

    methods = []
    for match in METHOD_SIG_START.finditer(java_content):
        brace_start = java_content.find("{", match.start())
        if brace_start < 0:
            continue
        block_start = match.start()
        # Include leading javadoc if immediately before signature
        javadoc_match = re.search(
            r"/\*\*[\s\S]*?\*/\s*$",
            java_content[max(0, block_start - 800): block_start],
        )
        if javadoc_match:
            block_start = max(0, block_start - 800) + javadoc_match.start()

        depth = 0
        end = brace_start
        for i in range(brace_start, len(java_content)):
            ch = java_content[i]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    end = i + 1
                    break
        if depth == 0:
            methods.append(java_content[block_start:end].strip())

    return dedupe_java_methods(methods)


def extract_imports(java_content: str) -> list[str]:
    return [line.strip() for line in IMPORT_LINE.findall(java_content or "")]


def methods_only_java(java_content: str, story_key: str = "") -> str:
    """Strip outer class wrapper; keep imports and methods for merging into existing file."""
    class_match = re.search(r"public\s+(?:class|interface)\s+(\w+)", java_content or "")
    class_name = class_match.group(1) if class_match else ""

    methods = extract_java_methods(java_content)
    if not methods:
        return java_content

    imports = extract_imports(java_content)
    parts = []
    if imports:
        parts.extend(imports)
        parts.append("")

    if class_name and is_story_key_artifact_class(class_name, story_key):
        parts.append(f"// Methods for {story_key} (append to target page object class — no new class file)")
        parts.append("")

    parts.extend(methods)
    return "\n".join(parts).strip()


def normalize_java_artifact(
    java_content: str,
    artifact_type: str,
    story_key: str,
    target_path: str,
    existing_content: str,
    target_class_name: str | None = None,
) -> str:
    """
    When updating an existing file, convert story-key wrapper classes to methods-only.
    When creating new file, rename story-key class to a sensible Page/Steps name if possible.
    """
    if not java_content or not java_content.strip():
        return java_content

    class_match = re.search(r"public\s+class\s+(\w+)", java_content)
    generated_class = class_match.group(1) if class_match else ""
    existing_class = target_class_name or _class_from_java(existing_content)

    if existing_content and existing_class:
        normalized = methods_only_java(java_content, story_key)
        if normalized:
            return normalized
        return java_content

    if is_story_key_artifact_class(generated_class, story_key) and artifact_type == "pageObject":
        sensible = _sensible_page_class_name(story_key, java_content)
        return _rename_java_class(java_content, generated_class, sensible)

    return java_content


def _class_from_java(java_content: str) -> str | None:
    match = re.search(r"public\s+class\s+(\w+)", java_content or "")
    return match.group(1) if match else None


def _sensible_page_class_name(story_key: str, java_content: str) -> str:
    """Derive a domain Page class name instead of NGDP-XXXX_page_objects."""
    blob = (java_content or "").lower()
    hints = [
        ("cart", "CartPage"),
        ("checkout", "CheckoutPage"),
        ("menu", "MenuPage"),
        ("login", "LoginPage"),
        ("sign", "SignInPage"),
        ("home", "HomePage"),
        ("brand", "BrandingPage"),
        ("logo", "BrandingPage"),
        ("footer", "FooterPage"),
        ("header", "HeaderPage"),
        ("reward", "RewardsPage"),
        ("splash", "SplashPage"),
    ]
    for keyword, class_name in hints:
        if keyword in blob:
            return class_name
    key_part = story_key.split("-")[-1] if story_key else "Generated"
    return f"Story{key_part}Page"


def _rename_java_class(java_content: str, old_name: str, new_name: str) -> str:
    if not old_name or old_name == new_name:
        return java_content
    return re.sub(
        rf"\b{re.escape(old_name)}\b",
        new_name,
        java_content,
        count=1,
    )
