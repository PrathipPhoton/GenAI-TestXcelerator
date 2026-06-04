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
        normalized = name.upper().replace("-", "")
        sk_compact = story_key.replace("-", "").upper()
        sk_num = story_key.split("-")[-1] if "-" in story_key else ""
        if sk_compact and sk_compact in normalized:
            if any(tok in normalized for tok in ("PAGE", "STEP", "DEF", "SCENARIO")):
                return True
        if sk_num and sk_num in normalized:
            if any(tok in normalized for tok in ("PAGE", "STEP", "DEF", "SCENARIO")):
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
    unique_page_class_per_story: bool = False,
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

    use_domain = unique_page_class_per_story or artifact_type in ("stepDef", "pageObject")

    if artifact_type in ("stepDef", "pageObject") and not existing_content and use_domain:
        if artifact_type == "pageObject":
            target_name = derive_page_class_name(story_key, java_content)
        else:
            target_name = derive_step_def_class_name(story_key, java_content)
        if generated_class and generated_class != target_name:
            return _rename_java_class(java_content, generated_class, target_name)
        if not generated_class and target_name:
            return _ensure_java_class_wrapper(java_content, target_name)

    if is_story_key_artifact_class(generated_class, story_key):
        if artifact_type == "pageObject":
            sensible = derive_page_class_name(story_key, java_content)
        elif artifact_type == "stepDef":
            sensible = derive_step_def_class_name(story_key, java_content)
        else:
            return java_content
        return _rename_java_class(java_content, generated_class, sensible)

    return java_content


def _ensure_java_class_wrapper(java_content: str, class_name: str) -> str:
    """Wrap methods-only output in a public class when creating a new page object file."""
    if re.search(r"public\s+class\s+\w+", java_content or ""):
        return java_content
    body = (java_content or "").strip()
    if not body:
        return java_content
    return (
        f"public class {class_name} {{\n\n"
        f"{body}\n\n"
        f"}}\n"
    )


def _class_from_java(java_content: str) -> str | None:
    match = re.search(r"public\s+class\s+(\w+)", java_content or "")
    return match.group(1) if match else None


DOMAIN_KEYWORD_HINTS = [
    ("order history", "OrderHistory"),
    ("orderhistory", "OrderHistory"),
    ("cart", "Cart"),
    ("checkout", "Checkout"),
    ("menu", "Menu"),
    ("login", "Login"),
    ("sign in", "SignIn"),
    ("signin", "SignIn"),
    ("home", "Home"),
    ("brand", "Branding"),
    ("logo", "Branding"),
    ("footer", "Footer"),
    ("header", "Header"),
    ("reward", "Rewards"),
    ("splash", "Splash"),
]


def _domain_base_from_content(story_key: str, java_content: str) -> str:
    """Domain label without Page/Steps suffix (e.g. Branding, Cart)."""
    blob = (java_content or "").lower()
    if story_key:
        blob = f"{story_key} {blob}".lower()
    for keyword, base in DOMAIN_KEYWORD_HINTS:
        if keyword in blob:
            return base
    return "Generated"


def _derive_domain_class_name(
    story_key: str,
    java_content: str,
    suffix: str,
) -> str:
    """Build domain Java class name with suffix Page or Steps."""
    class_match = re.search(r"public\s+class\s+(\w+)", java_content or "")
    generated_class = class_match.group(1) if class_match else ""

    if generated_class and not is_story_key_artifact_class(generated_class, story_key):
        name = generated_class
    else:
        name = f"{_domain_base_from_content(story_key, java_content)}{suffix}"

    return normalize_java_class_name(name, story_key, suffix=suffix)


def derive_page_class_name(
    story_key: str,
    java_content: str,
    *,
    unique_per_story: bool = False,
) -> str:
    """Domain page class (BrandingPage) — never Jira id in the name."""
    del unique_per_story
    return _derive_domain_class_name(story_key, java_content, "Page")


def derive_step_def_class_name(story_key: str, java_content: str) -> str:
    """Domain step def class (BrandingSteps) — never NGDP-XXXX_step_defs."""
    return _derive_domain_class_name(story_key, java_content, "Steps")


def normalize_page_class_name(class_name: str, story_key: str = "") -> str:
    """Backward-compatible alias for page class normalization."""
    return normalize_java_class_name(class_name, story_key, suffix="Page")


def normalize_java_class_name(
    class_name: str,
    story_key: str = "",
    *,
    suffix: str = "Page",
) -> str:
    """Strip Jira ids from Page/Steps class names (Branding84466Page -> BrandingPage)."""
    if not class_name:
        return class_name

    name = class_name.strip()
    if story_key:
        sk_num = story_key.split("-")[-1] if "-" in story_key else ""
        sk_compact = story_key.replace("-", "").upper()
        if sk_num:
            name = re.sub(re.escape(sk_num), "", name, flags=re.IGNORECASE)
        if sk_compact:
            name = re.sub(re.escape(sk_compact), "", name, flags=re.IGNORECASE)

    name = re.sub(r"[_-]?step[_-]?defs?$", "", name, flags=re.IGNORECASE)
    name = re.sub(r"[_-]?page[_-]?objects?$", "", name, flags=re.IGNORECASE)

    if name.endswith(suffix) and len(name) > len(suffix):
        base = re.sub(r"\d+$", "", name[: -len(suffix)])
        if base:
            name = f"{base}{suffix}"

    if re.match(rf"^Story\d+{re.escape(suffix)}$", name, re.IGNORECASE):
        return f"Generated{suffix}"

    proj_only = re.match(r"^([A-Z][A-Z0-9]{1,8})$", name[: -len(suffix)] if name.endswith(suffix) else name)
    if proj_only and story_key and proj_only.group(1) == story_key.split("-")[0].upper():
        return f"Generated{suffix}"

    if name and not name.endswith(suffix):
        if name.endswith("Page") and suffix == "Steps":
            name = name[:-4] + suffix
        elif name.endswith("Steps") and suffix == "Page":
            name = name[:-5] + suffix
        elif not is_story_key_artifact_class(name, story_key):
            name = f"{name}{suffix}" if name else f"Generated{suffix}"

    return name or f"Generated{suffix}"


def _rename_java_class(java_content: str, old_name: str, new_name: str) -> str:
    if not old_name or old_name == new_name:
        return java_content
    return re.sub(
        rf"\b{re.escape(old_name)}\b",
        new_name,
        java_content,
        count=1,
    )
