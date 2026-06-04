"""
GenAI TestXcelerator Flask application.

Provides REST endpoints for Jira story retrieval, LLM-based test generation,
framework indexing and change management, settings persistence, and defect analysis.
"""

import base64
import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, ProcessPoolExecutor, as_completed
from flask import Flask, redirect,render_template,request,jsonify,json, url_for
import requests
from requests.auth import HTTPBasicAuth
import urllib3
import google.generativeai as genai
import re
import secrets
import hashlib
from langchain_core.messages import SystemMessage, HumanMessage
from LLMConnection.LangchainConnection import LLMConnection
from SystemInfo.systemInfo import MachineInfo
from FrameworkProfile.profile_loader import (
    load_framework_profile,
    save_framework_profile,
    framework_to_settings_response,
)
from FrameworkProfile.indexer import FrameworkIndexer
from FrameworkProfile.context_builder import FrameworkContextBuilder
from FrameworkProfile.templates import list_templates, get_template
from FrameworkProfile.change_planner import ChangePlanner
from FrameworkProfile.change_parser import parse_generated_content
from FrameworkProfile.change_applier import ChangeApplier
from FrameworkProfile.github_pr import create_pr_for_changes
from FrameworkProfile.path_discovery import discover_framework_paths, enrich_profile_from_repo
from FrameworkProfile.history_store import HistoryStore
from FrameworkProfile.impact_analyzer import (
    normalize_jira_issue,
    match_test_cases_for_stories,
    select_stories_for_analysis,
    rank_all_stories,
    build_impact_llm_context,
    build_impact_system_prompt,
    format_impact_report,
    parse_impact_json,
    load_framework_index_for_project,
    MAX_IMPACT_JIRA_ISSUES,
    MAX_IMPACT_TEST_MATCH,
    MAX_IMPACT_STORIES_DETAILED,
)
from FrameworkProfile.coverage_analyzer import (
    run_coverage_analysis,
    fetch_linked_issues,
    MAX_COVERAGE_JIRA_ISSUES,
)
from FrameworkProfile.runtime_cache import get_framework_runtime, clear_framework_runtime
from FrameworkProfile.user_templates import (
    split_user_data,
    merge_user_data,
    get_custom_templates,
    build_custom_template,
    slugify_label,
    ensure_unique_key,
    save_custom_template,
)

app = Flask(__name__)
app.config['SECRET_KEY']=secrets.token_hex(16)
jsonFile=""
genAIResponse=""
jira_id=""
allGeneratedScenarios=[]
contentAppend=[]
userName=""
info=MachineInfo()

# Corporate SSL inspection breaks certificate verification for Jira Cloud.
# Set JIRA_VERIFY_SSL=true in the environment to enforce verification.
JIRA_VERIFY_SSL = os.environ.get("JIRA_VERIFY_SSL", "").lower() in ("1", "true", "yes")
if not JIRA_VERIFY_SSL:
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

GENERATION_BATCH_CONCURRENCY = int(os.environ.get("GENERATION_BATCH_CONCURRENCY", "3"))
_generation_jobs = {}
_generation_jobs_lock = threading.Lock()

@app.route('/loadsettings', methods=['GET'])
def load_settings():
    """Load merged project and framework settings for the settings API."""
    global userName
    project_name = request.args.get('project_name')
    if not project_name:
        return jsonify({"message": "Project name is required"}), 400

    user_file = (f"UserDetails/{userName.replace('.', '')}.json")

    try:
        with open(user_file, 'r') as file:
            raw_data = json.load(file)
        all_projects, _ = split_user_data(raw_data)
        project_settings = all_projects.get(project_name, {})
        response = {**project_settings, **framework_to_settings_response(load_framework_profile(project_settings, project_name))}
        return jsonify(response)

    except FileNotFoundError:
        return jsonify({"message": "User settings file not found"}), 404
    except Exception as e:
        return jsonify({"message": str(e)}), 500

def get_user_file_path():
    """Return the UserDetails JSON path for the current OS user."""
    userName = info.current_user()
    return f"UserDetails/{userName.replace('.', '')}.json"


def load_project_settings(project_name: str) -> dict:
    """Load raw project settings dict from the user config file."""
    user_file = get_user_file_path()
    with open(user_file, 'r') as f:
        all_projects = json.load(f)
    settings = all_projects.get(project_name)
    if not settings:
        raise ValueError(f"No settings for project {project_name}")
    return settings


def ensure_framework_indexed(project_name: str) -> dict:
    """Auto-discover paths and run a fast index sync when needed."""
    settings = load_project_settings(project_name)
    profile = load_framework_profile(settings, project_name)
    if not profile.get("enabled"):
        return profile
    if not profile.get("repoPath", "").strip() and not profile.get("indexOnly"):
        return profile

    indexer = FrameworkIndexer(project_name, profile)
    try:
        indexer.ensure_index(max_age_seconds=3600)
    except Exception:
        pass
    return profile


def build_framework_context(
    project_name: str,
    user_story_text: str,
    story_key: str = "",
    target_overrides: dict | None = None,
) -> str:
    """Build LLM context string from indexed framework artifacts (uses cached index/RAG)."""
    try:
        settings = load_project_settings(project_name)
        profile = load_framework_profile(settings, project_name)
        if not profile.get("enabled"):
            return ""
        runtime = get_framework_runtime(project_name, profile, settings)
        if not runtime.index:
            return (
                "WARNING: Framework is enabled but not indexed. "
                "Go to Settings → Sync Framework, then regenerate so existing "
                "features/step defs/page objects can be reused.\n"
            )
        if not story_key:
            match = re.search(r"([A-Z][A-Z0-9]+-\d+)", user_story_text or "")
            story_key = match.group(1).upper() if match else ""
        return runtime.build_context(
            user_story_text, story_key=story_key, target_overrides=target_overrides
        )
    except Exception:
        return ""


def _normalize_bool(value) -> bool:
    """Coerce request checkbox values to boolean."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes", "on")
    return bool(value)


def _automation_stack_hint(framework_profile: dict | None) -> str:
    """Human-readable automation stack label for prompts."""
    profile = framework_profile or {}
    fw_type = profile.get("frameworkType", "cucumber-java-selenium")
    language = profile.get("language", "java")
    base_pkg = profile.get("basePackage", "")
    hints = {
        "cucumber-java-selenium": "Java + Cucumber + Selenium WebDriver",
        "cucumber-java-playwright": "Java + Cucumber + Playwright",
        "playwright-typescript": "TypeScript + Playwright",
        "cypress": "JavaScript + Cypress",
        "robot-framework": "Robot Framework",
    }
    stack = hints.get(fw_type, f"{language} test automation")
    if base_pkg:
        return f"{stack} (base package: {base_pkg})"
    return stack


def _build_human_instructions(scenario: bool, code: bool, saved_instructions: str, framework_profile: dict | None) -> str:
    """Build LLM human-message instructions from output options."""
    parts = []
    profile = framework_profile or {}
    reuse = profile.get("reuseExistingSteps", True) and profile.get("enabled")

    if code:
        stack = _automation_stack_hint(framework_profile)
        if reuse:
            parts.append(f"""
Generate test automation for the user story using {stack}.

READ framework_context FIRST. It contains:
- FRAMEWORK KNOWLEDGE GRAPH (Graphify): feature → scenario → step → page object relationships
- MANDATORY REUSE CHECK with target file paths and snippets to extend
- Existing @Given/@When/@Then steps you must reference in Gherkin WITHOUT re-implementing in Java

You MUST output these three sections with EXACT headers:

1. **Feature File**:
   - Write Gherkin only (no Java)
   - Use step text that matches EXISTING CUCUMBER STEPS from framework_context when applicable
   - Append only NEW scenarios; do not duplicate scenarios already in the target feature file

2. **Step Definition Code**:
   - Output ONLY new Java methods for Gherkin steps that are NOT in the AST/registry list
   - Use the TARGET step definition file and class from framework_context
   - If every step already exists, output: // All steps reuse existing step definitions — no new methods required
   - Do NOT recreate methods whose @Given/@When/@Then patterns already exist

3. **Page Object Code**:
   - Add ONLY new methods to the TARGET page object class from framework_context
   - Do NOT create a duplicate class if the page object file already exists
   - Reuse existing locators/methods where applicable

RULES:
- Separate each section with: ************Section Break*****************
- Do NOT skip Step Definition or Page Object sections (use comment-only if nothing new needed)
- Do NOT add commentary outside the three sections
- NEVER refuse — generate best-effort output from the user story and framework_context
""")
        else:
            parts.append(f"""
Generate complete test automation artifacts for the user story using {stack}.

You MUST output these three sections with EXACT headers:

1. **Feature File**:
   - Write Gherkin Feature/Scenario/Scenario Outline with Examples tables
   - Cover acceptance criteria from the user story

2. **Step Definition Code**:
   - Write FULL executable step definition code (not pseudocode or placeholders)
   - Include all imports, class declaration, and @Given/@When/@Then/@And methods for EVERY Gherkin step
   - Match the framework stack: {stack}

3. **Page Object Code**:
   - Write FULL executable page object / page class code used by the step definitions
   - Include locators, action methods, and wait/sync logic where needed

RULES:
- Separate each section with: ************Section Break*****************
- Do NOT skip the Step Definition Code or Page Object Code sections
- Do NOT respond with only manual test cases when Code output is requested
- Do NOT add commentary outside the three sections
- NEVER refuse with "insufficient context" — always generate best-effort tests from the user story and framework context provided
""")
        if scenario and not saved_instructions.strip():
            pass  # feature file section already covers scenarios
    elif scenario:
        parts.append("""
Generate BDD Gherkin feature file content for the user story.
Include Feature, Background (if needed), Scenarios or Scenario Outlines with Examples tables.
Cover positive, negative, and boundary cases from the acceptance criteria.
Do NOT generate Java step definitions or page object code unless Code output is also requested.
""")

    if saved_instructions and saved_instructions.strip():
        if code:
            parts.append(
                "\nAdditional instructions from user (must NOT remove Step Definition Code "
                "or Page Object Code sections):\n"
                + saved_instructions.strip()
            )
        else:
            parts.append(f"\nAdditional instructions:\n{saved_instructions.strip()}")

    return "\n".join(parts)


def validate_CheckBox(scenario, code, userStory, context, saved_instructions, framework_context="", framework_profile=None):
    """Build system and human prompts based on scenario/code toggles."""
    scenario = _normalize_bool(scenario)
    code = _normalize_bool(code)

    framework_block = ""
    if framework_context:
        framework_block = f"""
            <framework_context>
                {framework_context}
            </framework_context>
            """

    if code:
        role = "You are a senior test automation engineer who writes production-ready framework code."
    else:
        role = "You are a QA test engineer. Do not generate automation code."

    instructions = _build_human_instructions(scenario, code, saved_instructions, framework_profile)
    story_body = "".join(map(str, userStory)) if isinstance(userStory, (list, tuple)) else str(userStory)

    system_content = f"""
            {framework_block}
            <context>
                {context}
            </context>
            <role>
                {role}
            </role>
            <generation_instructions>
                {instructions}
            </generation_instructions>
            """

    human_content = f"""<user_story>
{story_body}
</user_story>
"""

    return system_content, human_content


def _clean_llm_output(text: str) -> str:
    """Strip markdown code fences and refusal paragraphs from LLM responses."""
    cleaned = str(text).strip()
    for fence in ("```java", "```gherkin", "```javascript", "```typescript", "```"):
        cleaned = cleaned.replace(fence, "")

    refusal_phrases = (
        "insufficient context",
        "please provide more context",
        "no directly actionable automation",
        "without additional context",
    )
    paragraphs = cleaned.split("\n\n")
    kept = [
        p for p in paragraphs
        if not any(phrase in p.lower() for phrase in refusal_phrases)
        or "Feature:" in p
        or "Step Definition" in p
        or "Page Object" in p
        or "@Given" in p
        or "@When" in p
    ]
    if kept:
        cleaned = "\n\n".join(kept)
    elif not cleaned.strip():
        cleaned = str(text).strip()

    result = cleaned.strip()
    if not result and text and str(text).strip():
        return str(text).strip()
    return result


JIRA_KEY_PATTERN = re.compile(r"([A-Z][A-Z0-9]+-\d+)")


def _extract_jira_key(story_label: str) -> str:
    """Extract Jira issue key from a 'KEY: summary' label."""
    match = JIRA_KEY_PATTERN.search(story_label or "")
    if match:
        return match.group(1)
    return (story_label or "").split(":")[0].strip()


def _jira_description_to_text(description) -> str:
    """Convert Jira description (string or ADF dict) to plain text."""
    if description is None:
        return ""
    if isinstance(description, str):
        return description.strip()
    if isinstance(description, dict):
        return extract_description(description).strip()
    return str(description).strip()


def _invoke_llm(
    llm, model_provider, settings, system_content, human_content,
    single_call=False, task_type="generate",
) -> str:
    """Call the configured LLM provider and return raw response text."""
    if model_provider == "Gemini":
        llm_key = settings.get("geminiApiKey", "").strip()
        gemini_model = settings.get("geminiModel", "gemini-2.0-flash")
        if not llm_key:
            raise ValueError("Gemini API key missing in project settings.")
        return llm.geminiAI(
            llm_key, gemini_model, system_content, human_content, single_call=single_call,
        )

    if model_provider == "OpenAI":
        openai_endpoint = settings.get("openAIEndpoint", "").strip()
        openai_api_key = settings.get("openAIApiKey", "").strip()
        openai_model = settings.get("openAIModel", "gpt-35-turbo")
        if not openai_endpoint or not openai_api_key:
            raise ValueError("OpenAI details missing in project settings.")
        return llm.openAI_chat(
            openai_endpoint, openai_api_key, openai_model, system_content, human_content,
            single_call=single_call, task_type=task_type,
        )

    if model_provider == "Azure":
        azure_endpoint = settings.get("azureEndpoint", "").strip()
        azure_api_key = settings.get("azureApiKey", "").strip()
        azure_model = settings.get("azureModel", "gpt-35-turbo")
        azure_version = settings.get("azureVersion", "2023-05-15")
        if not azure_endpoint or not azure_api_key:
            raise ValueError("Azure OpenAI details missing in project settings.")
        return llm.azureOpenAI(
            azure_endpoint, azure_api_key, azure_version, azure_model,
            system_content, human_content,
            single_call=single_call, task_type=task_type,
        )

    raise ValueError("Invalid model provider specified.")


def hide_password(password):
    """Return API key for template display (masking disabled)."""
    return password


      
@app.route('/')
def index():
    """Render the main application page with project list and settings."""
    global userName
    userName = info.current_user()
    user_file = f"UserDetails/{userName.replace('.', '')}.json"
    selected_project = request.args.get('project')

    try:
        with open(user_file, 'r') as f:
            raw_data = json.load(f)
        all_projects, _ = split_user_data(raw_data)
        projects = list(all_projects.keys())
    except FileNotFoundError:
        all_projects = {}
        projects = []

    if not selected_project or selected_project not in projects:
        selected_project = projects[0] if projects else None

    project_data = all_projects.get(selected_project, {}) if selected_project else {}
    framework_templates = list_templates(user_file)

    api_key = hide_password(project_data.get("apikey", ""))
    llm_key = hide_password(project_data.get("llmkey", ""))

    return render_template(
        "index.html",
        projects=projects,
        selected_project=selected_project,
        project_data=project_data,
        framework_templates=framework_templates,
        api_key=api_key,
        llm_key=llm_key,
        server_user=userName
    )


# --- Settings ---
@app.route('/settings/')
def click_Settings():
    """Render the legacy standalone settings page."""
    return render_template('Settings.html')

def load_jira_settings(project_name: str) -> dict:
    """Extract and validate Jira connection settings for a project."""
    settings = load_project_settings(project_name)
    jira_url = settings.get("jiraurl", "").strip().rstrip("/")
    api_key = settings.get("apikey", "").strip()
    email = settings.get("jiraemail", "").strip()
    jql_query = settings.get("jiraquery", "").strip()
    if not jira_url or not api_key or not email:
        raise ValueError("Jira URL, email, or API key is missing in project settings.")
    return {
        "jira_url": jira_url,
        "api_key": api_key,
        "email": email,
        "jql_query": jql_query,
    }


def search_jira_issues(
    jira_url: str, email: str, api_key: str, jql_query: str,
    max_results: int = 50, fields: list | None = None,
) -> list:
    """Search Jira issues using enhanced JQL API (POST) with legacy fallback."""
    if fields is None:
        fields = ["summary", "status", "issuetype"]
    auth = HTTPBasicAuth(email, api_key)
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    all_issues = []
    next_page_token = None
    url = f"{jira_url.rstrip('/')}/rest/api/3/search/jql"

    while True:
        payload = {
            "jql": jql_query,
            "maxResults": max_results,
            "fields": fields,
        }
        if next_page_token:
            payload["nextPageToken"] = next_page_token

        response = requests.post(
            url, json=payload, headers=headers, auth=auth, timeout=60, verify=JIRA_VERIFY_SSL
        )
        if response.status_code == 200:
            data = response.json()
            all_issues.extend(data.get("issues", []))
            if data.get("isLast", True) or not data.get("nextPageToken"):
                break
            next_page_token = data["nextPageToken"]
            if len(all_issues) >= 500:
                break
            continue

        # Fallback for older Jira Cloud / Jira Server instances
        legacy_url = f"{jira_url.rstrip('/')}/rest/api/3/search"
        start_at = 0
        all_issues = []
        while True:
            legacy_resp = requests.get(
                legacy_url,
                headers={"Accept": "application/json"},
                auth=auth,
                params={
                    "jql": jql_query,
                    "startAt": start_at,
                    "maxResults": max_results,
                    "fields": ",".join(fields),
                },
                timeout=60,
                verify=JIRA_VERIFY_SSL,
            )
            if legacy_resp.status_code != 200:
                detail = response.text if response.status_code != 200 else legacy_resp.text
                raise ValueError(
                    f"Jira search failed ({response.status_code}): {detail[:300]}"
                )
            legacy_data = legacy_resp.json()
            batch = legacy_data.get("issues", [])
            all_issues.extend(batch)
            if start_at + len(batch) >= legacy_data.get("total", 0) or not batch:
                break
            start_at += len(batch)
        break

    return all_issues


@app.route('/single_UserStory', methods=['POST'])
def fetch_stories():
    """Fetch a single Jira issue by ID for the current project."""
    jira_id = request.json.get('jira_id')
    project_name = request.json.get('project_name')

    if not jira_id:
        return jsonify({"error": "Input Error", "message": "Please enter a valid JIRA ID."}), 400
    if not project_name:
        return jsonify({"error": "Input Error", "message": "No project specified."}), 400

    userName = info.current_user()
    user_file = f"UserDetails/{userName.replace('.', '')}.json"

    try:
        with open(user_file, 'r') as f:
            all_projects = json.load(f)
        settings = all_projects.get(project_name)
        if not settings:
            return jsonify({"error": "Error", "message": f"No settings for project {project_name}"}), 404

        jira_url = settings.get("jiraurl").strip()
        api_key = settings.get("apikey").strip()
        email = settings.get("jiraemail").strip()

        url = f"{jira_url}/rest/api/2/issue/{jira_id.strip()}"
        headers = {"Accept": "application/json"}

        response = requests.get(
            url, headers=headers, auth=HTTPBasicAuth(email, api_key), verify=JIRA_VERIFY_SSL
        )
        if response.status_code == 200:
            issue = response.json()
            summary = issue["fields"].get("summary", "No summary provided")
            description = issue["fields"].get("description", "No description provided")
            return jsonify({"message": f"Summary: {summary.strip()}\n\nDescription: {description.strip()}"})
        else:
            return jsonify({"error": "Error", "message": f"Failed to retrieve issue: {response.status_code} - {response.text}"}), response.status_code

    except FileNotFoundError:
        return jsonify({"error": "Error", "message": "User settings file not found"}), 404
    except Exception as e:
        return jsonify({"error": "Error", "message": f"Failed to fetch JIRA story: {str(e)}"}), 500


def _generate_story_from_text(
    project_name, model_provider, settings, profile, story_text,
    scenario, code, context, prompt, llm=None, target_overrides=None,
) -> str:
    """Run LLM generation for story text already loaded in the UI."""
    story_key = _extract_jira_key(story_text)
    framework_context = build_framework_context(
        project_name, story_text, story_key=story_key, target_overrides=target_overrides
    )
    sys_content, human_content = validate_CheckBox(
        scenario, code, story_text, context, prompt,
        framework_context, framework_profile=profile,
    )
    if llm is None:
        llm = LLMConnection()
    raw = _invoke_llm(llm, model_provider, settings, sys_content, human_content)
    return _clean_llm_output(raw)


def _generate_story_from_label(
    project_name, model_provider, settings, profile, story_label,
    scenario, code, context, prompt, llm=None, target_overrides=None,
) -> tuple[str, str, str]:
    """Fetch a Jira issue by label and generate test content.

    Returns:
        (formatted_block, story_key, summary)
    """
    story_key = _extract_jira_key(story_label)
    if not story_key:
        raise ValueError("Please enter a valid JIRA ID.")

    jira_url = settings.get("jiraurl", "").strip().rstrip("/")
    api_key = settings.get("apikey", "").strip()
    email = settings.get("jiraemail", "").strip()

    url = f"{jira_url}/rest/api/2/issue/{story_key}"
    response = requests.get(
        url, auth=HTTPBasicAuth(email, api_key), verify=JIRA_VERIFY_SSL, timeout=60
    )
    if response.status_code != 200:
        raise RuntimeError(
            f"Failed to retrieve issue {story_key}: {response.status_code} - {response.text}"
        )

    issue = response.json()
    summary = issue["fields"].get("summary", "")
    description = _jira_description_to_text(issue["fields"].get("description"))
    story_text = f"ID: {story_key}\nTitle: {summary}\n\nDescription:\n{description}"

    cleaned = _generate_story_from_text(
        project_name, model_provider, settings, profile, story_text,
        scenario, code, context, prompt, llm=llm, target_overrides=target_overrides,
    )
    block = f"\n=== {story_key}: {summary} ===\n{cleaned}\n------------------End---------------------\n"
    return block, story_key, summary

@app.route('/single_scenarios', methods=['POST'])
def generate_scenarios():
    """Generate test scenarios or code for one user story via LLM."""
    global genAIResponse
    data = request.json
    content = data.get('content')
    scenario = data.get('scenario')
    code = data.get('code')
    context = data.get('context')
    prompt = data.get('prompt')
    project_name = data.get('project_name')
    model_provider = data.get('model_provider')

    if not context:
        return jsonify({"error": "Error", "message": "Please enter a valid context."}), 400

    if not content:
        return jsonify({"error": "Error", "message": "Please fetch a story first."}), 400

    story_text = content if isinstance(content, str) else "".join(map(str, content))

    try:
        settings = load_project_settings(project_name)
        profile = load_framework_profile(settings, project_name)
    except Exception:
        settings = load_project_settings(project_name)
        profile = {}

    llm = LLMConnection()

    try:
        global genAIResponse
        target_overrides = data.get('target_overrides') or {}
        genAIResponse = _generate_story_from_text(
            project_name, model_provider, settings, profile, story_text,
            scenario, code, context, prompt, llm=llm, target_overrides=target_overrides,
        )
        if not genAIResponse.strip():
            return jsonify({
                "error": "Error",
                "message": "LLM returned empty output. Try again or shorten the user story.",
            }), 502
        return jsonify({"message": genAIResponse})
    except ValueError as e:
        return jsonify({"error": "Error", "message": str(e)}), 400
    except Exception as e:
        return jsonify({"error": "Error", "message": f"Failed to generate scenarios: {e}"}), 500


@app.route('/generate_one_story', methods=['POST'])
def generate_one_story():
    """Generate test content for one Jira story (supports n/n progress in the UI)."""
    data = request.json or {}
    story_label = (data.get('story_label') or '').strip()
    scenario = data.get('scenario')
    code = data.get('code')
    context = data.get('context')
    prompt = data.get('prompt')
    project_name = data.get('project_name')
    model_provider = data.get('model_provider')
    reset = _normalize_bool(data.get('reset', False))
    skip_global_update = _normalize_bool(data.get('skip_global_update', False))
    target_overrides = data.get('target_overrides') or {}

    if not story_label:
        return jsonify({"error": "Error", "message": "No story specified."}), 400
    if not context:
        return jsonify({"error": "Error", "message": "Please enter a valid context."}), 400

    try:
        settings = load_project_settings(project_name)
    except (ValueError, FileNotFoundError) as e:
        return jsonify({"error": "Error", "message": str(e)}), 404

    try:
        profile = load_framework_profile(settings, project_name)
    except Exception:
        profile = {}

    llm = LLMConnection()
    try:
        block, story_key, summary = _generate_story_from_label(
            project_name, model_provider, settings, profile, story_label,
            scenario, code, context, prompt, llm=llm, target_overrides=target_overrides,
        )
        if not block.strip():
            return jsonify({
                "error": "Error",
                "message": f"LLM returned empty output for {story_key}.",
            }), 502

        global genAIResponse, allGeneratedScenarios
        if not skip_global_update:
            if reset:
                genAIResponse = block
                allGeneratedScenarios = [block]
            else:
                genAIResponse = (genAIResponse + "\n" + block) if genAIResponse else block
                allGeneratedScenarios.append(block)

        return jsonify({
            "message": block,
            "story_key": story_key,
            "summary": summary,
        })
    except ValueError as e:
        return jsonify({"error": "Error", "message": str(e)}), 400
    except Exception as e:
        return jsonify({"error": "Error", "message": str(e)}), 500


@app.route('/generation/finalize', methods=['POST'])
def finalize_generation():
    """Set server-side generation buffers after parallel multi-story runs."""
    data = request.json or {}
    blocks = data.get('blocks', [])
    if not isinstance(blocks, list):
        return jsonify({"error": "Error", "message": "blocks must be a list."}), 400

    cleaned = [str(b).strip() for b in blocks if b and str(b).strip()]
    if not cleaned:
        return jsonify({"error": "Error", "message": "No generated content to finalize."}), 400

    global genAIResponse, allGeneratedScenarios
    allGeneratedScenarios = cleaned
    genAIResponse = "\n".join(cleaned)
    return jsonify({
        "message": genAIResponse,
        "count": len(cleaned),
    })


def _prune_generation_jobs():
    """Keep in-memory job map bounded."""
    with _generation_jobs_lock:
        if len(_generation_jobs) <= 20:
            return
        sorted_ids = sorted(
            _generation_jobs.keys(),
            key=lambda jid: _generation_jobs[jid].get("started_at", 0),
        )
        for jid in sorted_ids[:-20]:
            _generation_jobs.pop(jid, None)


def _batch_story_worker(task: dict) -> dict:
    """Picklable worker: generate one story in a separate process (no GIL sharing)."""
    index = task["index"]
    label = task["label"]
    try:
        block, _story_key, _summary = _generate_story_from_label(
            task["project_name"],
            task["model_provider"],
            task["settings"],
            task["profile"],
            label,
            task["scenario"],
            task["code"],
            task["context"],
            task["prompt"],
            llm=LLMConnection(),
        )
        return {"index": index, "ok": True, "message": block, "label": label}
    except Exception as e:
        return {"index": index, "ok": False, "error": str(e), "label": label}


def _generation_batch_worker(job_id: str, story_labels: list, gen_kwargs: dict):
    """Run story generations in a process pool for true parallel LLM calls."""
    job = _generation_jobs.get(job_id)
    if not job:
        return

    concurrency = min(GENERATION_BATCH_CONCURRENCY, len(story_labels))

    if gen_kwargs.get("profile", {}).get("enabled"):
        try:
            get_framework_runtime(
                gen_kwargs["project_name"],
                gen_kwargs["profile"],
                gen_kwargs["settings"],
            )
        except Exception:
            pass

    tasks = [
        {
            "index": i,
            "label": label,
            "project_name": gen_kwargs["project_name"],
            "model_provider": gen_kwargs["model_provider"],
            "settings": gen_kwargs["settings"],
            "profile": gen_kwargs["profile"],
            "scenario": gen_kwargs["scenario"],
            "code": gen_kwargs["code"],
            "context": gen_kwargs["context"],
            "prompt": gen_kwargs["prompt"],
        }
        for i, label in enumerate(story_labels)
    ]

    app.logger.info(
        "Batch %s: launching %s stories with %s worker process(es)",
        job_id[:8], len(story_labels), concurrency,
    )

    try:
        with ProcessPoolExecutor(max_workers=concurrency) as executor:
            future_to_label = {}
            for task in tasks:
                future = executor.submit(_batch_story_worker, task)
                future_to_label[future] = task["label"]
                with _generation_jobs_lock:
                    if task["label"] not in job["in_flight"]:
                        job["in_flight"].append(task["label"])

            for future in as_completed(future_to_label):
                label = future_to_label[future]
                result = future.result()
                with _generation_jobs_lock:
                    job["results"][result["index"]] = {
                        "ok": result.get("ok"),
                        "message": result.get("message"),
                        "error": result.get("error"),
                        "label": result.get("label", label),
                    }
                    if label in job["in_flight"]:
                        job["in_flight"].remove(label)
                    job["completed"] += 1
                    if not result.get("ok"):
                        job["errors"].append({
                            "label": label,
                            "error": result.get("error", "Generation failed"),
                        })
                app.logger.info(
                    "Batch %s: finished %s (%s/%s)",
                    job_id[:8], label, job["completed"], job["total"],
                )

        successful = [
            r["message"]
            for r in job["results"]
            if r and r.get("ok") and r.get("message")
        ]
        global genAIResponse, allGeneratedScenarios
        allGeneratedScenarios = successful
        genAIResponse = "\n".join(successful)

        with _generation_jobs_lock:
            job["status"] = "done" if successful else "error"
            if not successful and not job["errors"]:
                job["errors"].append({"label": "", "error": "All story generations failed."})
    except Exception as e:
        app.logger.exception("Batch %s failed: %s", job_id[:8], e)
        with _generation_jobs_lock:
            job["status"] = "error"
            job["errors"].append({"label": "", "error": str(e)})
    finally:
        _prune_generation_jobs()


@app.route('/generation/batch/start', methods=['POST'])
def start_generation_batch():
    """Start parallel multi-story generation; poll /generation/batch/<job_id> for progress."""
    data = request.json or {}
    story_labels = data.get("story_labels") or []
    if not isinstance(story_labels, list) or not story_labels:
        return jsonify({"error": "Error", "message": "No stories specified."}), 400

    context = data.get("context")
    if not context:
        return jsonify({"error": "Error", "message": "Please enter a valid context."}), 400

    project_name = data.get("project_name")
    try:
        settings = load_project_settings(project_name)
    except (ValueError, FileNotFoundError) as e:
        return jsonify({"error": "Error", "message": str(e)}), 404

    try:
        profile = load_framework_profile(settings, project_name)
    except Exception:
        profile = {}

    job_id = str(uuid.uuid4())
    job = {
        "id": job_id,
        "status": "running",
        "total": len(story_labels),
        "completed": 0,
        "concurrency": min(GENERATION_BATCH_CONCURRENCY, len(story_labels)),
        "in_flight": [],
        "results": [None] * len(story_labels),
        "errors": [],
        "started_at": time.time(),
    }
    gen_kwargs = {
        "project_name": project_name,
        "model_provider": data.get("model_provider"),
        "settings": settings,
        "profile": profile,
        "scenario": data.get("scenario"),
        "code": data.get("code"),
        "context": context,
        "prompt": data.get("prompt"),
    }

    with _generation_jobs_lock:
        _generation_jobs[job_id] = job

    threading.Thread(
        target=_generation_batch_worker,
        args=(job_id, story_labels, gen_kwargs),
        daemon=False,
    ).start()

    return jsonify({
        "job_id": job_id,
        "total": len(story_labels),
        "concurrency": job["concurrency"],
    })


@app.route('/generation/batch/<job_id>', methods=['GET'])
def generation_batch_status(job_id):
    """Return progress and partial results for a parallel generation job."""
    with _generation_jobs_lock:
        job = _generation_jobs.get(job_id)
        if not job:
            return jsonify({"error": "Error", "message": "Generation job not found."}), 404
        payload = {
            "job_id": job_id,
            "status": job["status"],
            "total": job["total"],
            "completed": job["completed"],
            "concurrency": job["concurrency"],
            "in_flight": list(job["in_flight"]),
            "running_count": len(job["in_flight"]),
            "results": job["results"],
            "errors": job["errors"],
        }
    return jsonify(payload)


def getKeySummary(issue: dict):
    """Extract issue key and summary from a Jira issue payload."""
    key = issue.get("key") or issue.get("id")  # fallback to id if key missing
    summary = (issue.get("fields") or {}).get("summary", "")
    return (str(key), summary)


@app.route('/multi_UserStory', methods=['POST'])
def fetch_all_user_stories():
    """Fetch all user stories matching the project JQL query."""
    try:
        global all_user_stories

        project_name = request.json.get('project_name')
        if not project_name:
            return jsonify({"error": "Error", "message": "No project specified."}), 400

        jira = load_jira_settings(project_name)
        if not jira["jql_query"]:
            return jsonify({"error": "Error", "message": "JQL query is empty in settings."}), 400

        issues = search_jira_issues(
            jira["jira_url"], jira["email"], jira["api_key"], jira["jql_query"]
        )

        all_user_stories = []
        for issue in issues:
            key = issue.get("key") or issue.get("id", "")
            fields = issue.get("fields") or {}
            summary = fields.get("summary") or "No summary"
            all_user_stories.append((str(key), summary))

        if not all_user_stories:
            return jsonify({
                "user_stories": [],
                "message": (
                    "No user stories found for your JQL query. "
                    "Open Settings and verify the Jira Query, or confirm your API token "
                    "has Browse Projects permission for the target project."
                ),
            })

        return jsonify({"user_stories": all_user_stories, "count": len(all_user_stories)})

    except ValueError as e:
        return jsonify({"error": "Error", "message": str(e)}), 400
    except FileNotFoundError:
        return jsonify({"error": "Error", "message": "User settings file not found."}), 404
    except Exception as e:
        return jsonify({"error": "Error", "message": f"Failed to fetch JIRA stories: {e}"}), 500

@app.route('/generateMulti_scenarios', methods=['POST'])
def generate_CheckedScenarios():
    """Generate scenarios for multiple selected Jira stories (one LLM call per story)."""
    data = request.json
    scenario = data.get('scenario')
    code = data.get('code')
    context = data.get('context')
    prompt = data.get('prompt')
    selected_stories = data.get('selectedStories', [])
    project_name = request.json.get('project_name')
    model_provider = data.get('model_provider')

    if not selected_stories:
        return jsonify({"error": "Error", "message": "Please select at least one user story"}), 400
    if not context:
        return jsonify({"error": "Error", "message": "Please enter a valid context."}), 400

    try:
        settings = load_project_settings(project_name)
    except (ValueError, FileNotFoundError) as e:
        return jsonify({"error": "Error", "message": str(e)}), 404

    try:
        profile = load_framework_profile(settings, project_name)
    except Exception:
        profile = {}

    global allGeneratedScenarios, genAIResponse
    allGeneratedScenarios = []
    llm = LLMConnection()
    outputs = []

    for story_label in selected_stories:
        try:
            block, story_key, _summary = _generate_story_from_label(
                project_name, model_provider, settings, profile, story_label,
                scenario, code, context, prompt, llm=llm,
            )
            outputs.append(block)
            allGeneratedScenarios.append(block)
        except ValueError as e:
            return jsonify({"error": "Error", "message": str(e)}), 400
        except Exception as e:
            key = _extract_jira_key(story_label) or story_label
            return jsonify({"error": "Error", "message": f"Failed to generate for {key}: {e}"}), 500

    genAIResponse = "\n".join(outputs)
    if not genAIResponse.strip():
        return jsonify({
            "error": "Error",
            "message": "LLM returned empty output for all selected stories.",
        }), 502
    return jsonify({"message": genAIResponse})

def split_generated_content(content):
    """Split LLM output into feature, step def, and page object sections."""
    parsed = parse_generated_content(content or "")
    return parsed["feature"], parsed["stepDef"], parsed["pageObject"]


def get_export_paths(project_name: str) -> tuple:
    """Return (base_path, feature_dir, step_def_dir, page_object_dir) for export."""
    settings = load_project_settings(project_name)
    profile = load_framework_profile(settings, project_name)
    template = get_template(profile.get("frameworkType", "custom"))
    output_structure = template.get("outputStructure", {})

    if profile.get("enabled") and profile.get("repoPath"):
        base = profile["repoPath"].strip()
        feature_dir = os.path.join(base, profile.get("featurePath") or output_structure.get("featureDir", "features"))
        step_def_dir = os.path.join(base, profile.get("stepDefPath") or output_structure.get("stepDefDir", "step_definitions"))
        page_object_dir = os.path.join(base, profile.get("pageObjectPath") or output_structure.get("pageObjectDir", "page_objects"))
    else:
        base = settings.get("outputpath", "").strip()
        feature_dir = os.path.join(base, output_structure.get("featureDir", "features"))
        step_def_dir = os.path.join(base, output_structure.get("stepDefDir", "step_definitions"))
        page_object_dir = os.path.join(base, output_structure.get("pageObjectDir", "page_objects"))

    return base, feature_dir, step_def_dir, page_object_dir


@app.route('/framework/templates', methods=['GET', 'POST'])
def framework_templates():
    """List or create automation framework templates."""
    user_file = get_user_file_path()

    if request.method == 'GET':
        return jsonify({"templates": list_templates(user_file)})

    data = request.json or {}
    label = (data.get("label") or "").strip()
    if not label:
        return jsonify({"error": "Framework name is required."}), 400

    template = build_custom_template(data)
    base_key = slugify_label(label)
    custom = get_custom_templates(user_file)
    template_key = ensure_unique_key(base_key, custom)

    try:
        save_custom_template(user_file, template_key, template)
        return jsonify({
            "message": f"Framework type '{label}' added.",
            "template": {"key": template_key, "label": label, "custom": True},
            "templates": list_templates(user_file),
        })
    except OSError as e:
        return jsonify({"error": f"Failed to save framework type: {e}"}), 500


@app.route('/framework/status', methods=['GET'])
def framework_status():
    """Return framework index status for a project."""
    project_name = request.args.get('project_name')
    if not project_name:
        return jsonify({"error": "Project name is required"}), 400
    try:
        settings = load_project_settings(project_name)
        profile = load_framework_profile(settings, project_name)
        indexer = FrameworkIndexer(project_name, profile)
        stats = indexer.get_stats()
        rag = indexer.get_rag_store(settings)
        from FrameworkProfile.runtime_deps import framework_mount_dependency_status
        return jsonify({
            "enabled": profile.get("enabled", False),
            "frameworkType": profile.get("frameworkType"),
            "repoPath": profile.get("repoPath"),
            "repoAvailable": profile.get("repoAvailable", False),
            "indexOnly": profile.get("indexOnly", False),
            "deployedIndexAvailable": profile.get("deployedIndexAvailable", False),
            "mountedViaSshfs": profile.get("mountedViaSshfs", False),
            "localRepoPath": profile.get("localRepoPath", ""),
            "localPathType": profile.get("localPathType", ""),
            "mountError": profile.get("mountError", ""),
            **stats,
            **rag.stats(),
            **framework_mount_dependency_status(),
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/framework/rag-search', methods=['POST'])
def framework_rag_search():
    """Semantic search over indexed framework artifacts (TF-IDF RAG)."""
    data = request.json or {}
    project_name = data.get("project_name")
    query = (data.get("query") or "").strip()
    top_k = min(int(data.get("top_k", 8)), 20)

    if not project_name:
        return jsonify({"error": "Project name is required"}), 400
    if not query:
        return jsonify({"error": "Search query is required"}), 400

    try:
        settings = load_project_settings(project_name)
        profile = load_framework_profile(settings, project_name)
        indexer = FrameworkIndexer(project_name, profile)
        rag = indexer.get_rag_store(settings)
        results = rag.search(query, top_k=top_k, project_settings=settings)
        return jsonify({
            "query": query,
            "count": len(results),
            "results": results,
            "totalChunks": rag.chunk_count,
            **rag.stats(),
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/framework/chat", methods=["POST"])
def framework_chat():
    """Answer user questions about the indexed automation framework (RAG + LLM)."""
    from FrameworkProfile.framework_chat import build_framework_chat_context, build_chat_prompt

    data = request.json or {}
    project_name = (data.get("project_name") or "").strip()
    message = (data.get("message") or "").strip()
    model_provider = (data.get("model_provider") or "Azure").strip()
    history = data.get("history") or []

    if not project_name:
        return jsonify({"error": "Project name is required"}), 400
    if not message:
        return jsonify({"error": "Message is required"}), 400

    try:
        settings = load_project_settings(project_name)
        profile = load_framework_profile(settings, project_name)
    except (ValueError, FileNotFoundError) as e:
        return jsonify({"error": str(e)}), 404

    if not profile.get("enabled"):
        return jsonify({
            "error": "Framework integration is disabled. Enable it in Settings → Automation Framework.",
        }), 400

    try:
        indexer = FrameworkIndexer(project_name, profile)
        context, _sources = build_framework_chat_context(
            message, project_name, profile, settings, indexer,
        )
        system_prompt, human_prompt = build_chat_prompt(message, context, history)

        llm = LLMConnection()
        answer = _invoke_llm(
            llm, model_provider, settings, system_prompt, human_prompt,
            single_call=True, task_type="analyze",
        )
        if not (answer or "").strip():
            return jsonify({"error": "LLM returned an empty response."}), 502

        stats = indexer.get_stats()
        return jsonify({
            "answer": answer.strip(),
            "indexed": stats.get("indexed", False),
            "featureCount": stats.get("featureCount", 0),
        })
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        return jsonify({"error": f"Framework chat failed: {e}"}), 500


@app.route('/framework/target-candidates', methods=['GET'])
def framework_target_candidates():
    """List indexed framework files for target path override dropdowns."""
    project_name = request.args.get("project_name")
    artifact_type = (request.args.get("artifact_type") or "").strip()

    if not project_name:
        return jsonify({"error": "Project name is required"}), 400
    if artifact_type not in ("feature", "stepDef", "pageObject"):
        return jsonify({"error": "artifact_type must be feature, stepDef, or pageObject"}), 400

    try:
        settings = load_project_settings(project_name)
        profile = load_framework_profile(settings, project_name)
        indexer = FrameworkIndexer(project_name, profile)
        candidates = indexer.list_target_candidates(artifact_type)
        return jsonify({"artifactType": artifact_type, "candidates": candidates})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/framework/sync', methods=['POST'])
def framework_sync():
    """Index the client framework repository on disk."""
    data = request.json or {}
    project_name = data.get('project_name')
    if not project_name:
        return jsonify({"error": "Project name is required"}), 400

    try:
        user_file = get_user_file_path()
        with open(user_file, 'r') as f:
            raw_data = json.load(f)
        all_projects, custom_meta = split_user_data(raw_data)

        settings = all_projects.get(project_name)
        if not settings:
            return jsonify({"error": f"No settings for project {project_name}"}), 404

        profile = load_framework_profile(settings, project_name)
        if not profile.get("enabled"):
            return jsonify({"error": "Framework integration is not enabled for this project."}), 400

        indexer = FrameworkIndexer(project_name, profile)
        full_sync = bool(data.get("full_sync", False))
        result = indexer.sync(quick=not full_sync, project_settings=settings)
        stats = result["stats"]
        clear_framework_runtime(project_name)

        if "framework" not in settings:
            settings["framework"] = {}
        if stats.get("syncedAt"):
            settings["framework"]["lastSyncedAt"] = stats["syncedAt"]
        settings["framework"]["indexStats"] = stats
        all_projects[project_name] = settings

        with open(user_file, 'w') as f:
            json.dump(merge_user_data(all_projects, custom_meta), f, indent=2)

        if stats.get("indexOnly"):
            hint = (
                "Using copied FrameworkIndex (Settings → 'Use index from local machine' is on). "
                "Uncheck that option and configure SSH host/user to live-sync from your Mac/Windows path."
            )
            return jsonify({
                "message": stats.get("message") or hint,
                "stats": stats,
                "indexOnly": True,
            })

        return jsonify({
            "message": (
                f"Framework indexed successfully: "
                f"{stats['featureCount']} features, "
                f"{stats['stepDefCount']} step defs, "
                f"{stats['pageObjectCount']} page objects, "
                f"{stats['totalSteps']} steps, "
                f"{stats.get('astStepCount', 0)} AST steps, "
                f"{stats.get('ragChunkCount', 0)} RAG chunks "
                f"({stats.get('ragSearchMode', 'tfidf')}"
                f"{', ' + stats.get('ragEmbeddingModel', '') if stats.get('ragEmbeddingModel') else ''})."
            ),
            "stats": stats,
        })
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        return jsonify({"error": f"Framework sync failed: {str(e)}"}), 500


@app.route('/framework/discover-paths', methods=['POST'])
def framework_discover_paths():
    """Auto-detect framework folder paths (local disk or SSHFS-mounted path)."""
    from FrameworkProfile.remote_mount import ensure_local_framework_access

    data = request.json or {}
    local_path = (data.get("repoPath") or "").strip()
    framework_type = data.get("frameworkType", "cucumber-java-selenium")
    project_name = (data.get("project_name") or "").strip()

    if not local_path:
        return jsonify({"error": "Repo path is required"}), 400

    if project_name:
        try:
            settings = load_project_settings(project_name)
            profile = load_framework_profile(settings, project_name)
        except (ValueError, FileNotFoundError) as e:
            return jsonify({"error": str(e)}), 404
    else:
        profile = ensure_local_framework_access({
            "localRepoPath": local_path,
            "repoPath": local_path,
            "remoteMount": {
                "enabled": bool(data.get("frameworkAutoMount", True)),
                "sshHost": (data.get("frameworkSshHost") or "").strip(),
                "sshUser": (data.get("frameworkSshUser") or "").strip(),
                "sshPort": int(data.get("frameworkSshPort") or 22),
                "sshKeyPath": (data.get("frameworkSshKeyPath") or "").strip(),
            },
        }, project_name)

    repo_path = profile.get("repoPath", "")
    if profile.get("mountError"):
        return jsonify({"error": f"SSH mount failed: {profile['mountError']}"}), 400
    if not repo_path or not os.path.isdir(repo_path):
        from FrameworkProfile.profile_loader import framework_repo_path_error
        return jsonify({"error": framework_repo_path_error(local_path, project_name)}), 400

    discovered = discover_framework_paths(repo_path, framework_type)
    payload = {"discovered": discovered, "resolvedRepoPath": repo_path}
    if profile.get("mountedViaSshfs"):
        payload["mountedViaSshfs"] = True
    return jsonify(payload)


def _persist_framework_remote_mount(
    project_name: str,
    ssh_host: str,
    ssh_user: str,
    key_path: str,
    local_repo_path: str = "",
) -> dict:
    """Save SSH mount settings into the current user's project JSON."""
    from FrameworkProfile.client_ssh_setup import (
        build_env_exports,
        merge_remote_mount_into_framework,
    )

    user_file = get_user_file_path()
    with open(user_file, "r", encoding="utf-8") as f:
        raw_data = json.load(f)
    all_projects, custom_meta = split_user_data(raw_data)
    if project_name not in all_projects:
        raise ValueError(f"No settings for project {project_name}")

    existing_fw = all_projects[project_name].get("framework") or {}
    if not local_repo_path:
        local_repo_path = (
            existing_fw.get("localRepoPath")
            or existing_fw.get("repoPath")
            or ""
        )
    all_projects[project_name]["framework"] = merge_remote_mount_into_framework(
        existing_fw,
        ssh_host,
        ssh_user,
        key_path,
        local_repo_path,
    )
    with open(user_file, "w", encoding="utf-8") as f:
        json.dump(merge_user_data(all_projects, custom_meta), f, indent=2)

    return {
        "sshHost": ssh_host,
        "sshUser": ssh_user,
        "sshKeyPath": key_path,
        "localRepoPath": local_repo_path,
        "envExports": build_env_exports(ssh_host, ssh_user, key_path, project_name),
    }


@app.route("/framework/client-detect", methods=["GET"])
def framework_client_detect():
    """Detect SSH host/user on the machine running this request handler (run client script on Mac)."""
    from FrameworkProfile.client_ssh_setup import detect_client_machine
    return jsonify(detect_client_machine())


@app.route("/framework/ssh-setup/prepare", methods=["POST"])
def framework_ssh_setup_prepare():
    """Create server SSH key pair; return public key for the client to authorize."""
    from FrameworkProfile.client_ssh_setup import ensure_server_ssh_keypair

    data = request.json or {}
    project_name = (data.get("project_name") or "").strip()
    if not project_name:
        return jsonify({"error": "project_name is required"}), 400
    try:
        key_info = ensure_server_ssh_keypair(project_name)
        return jsonify({
            "project_name": project_name,
            "publicKey": key_info["publicKey"],
            "privateKeyPath": key_info["privateKeyPath"],
            "keyCreated": key_info.get("created", False),
            "instructions": (
                "Run scripts/setup_client_ssh.py on your Mac/Windows machine, "
                "or click 'Auto-setup SSH from this computer' in Settings."
            ),
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/framework/ssh-setup/complete", methods=["POST"])
def framework_ssh_setup_complete():
    """Save client-detected host/user and server key path after authorized_keys is updated."""
    data = request.json or {}
    project_name = (data.get("project_name") or "").strip()
    ssh_host = (data.get("sshHost") or "").strip()
    ssh_user = (data.get("sshUser") or "").strip()
    local_repo_path = (data.get("localRepoPath") or "").strip()

    if not project_name or not ssh_host or not ssh_user:
        return jsonify({"error": "project_name, sshHost, and sshUser are required"}), 400

    from FrameworkProfile.client_ssh_setup import ensure_server_ssh_keypair

    try:
        key_info = ensure_server_ssh_keypair(project_name)
        result = _persist_framework_remote_mount(
            project_name,
            ssh_host,
            ssh_user,
            key_info["privateKeyPath"],
            local_repo_path,
        )
        return jsonify({
            "message": "SSH mount settings saved. Run Framework Hub → Sync on the server.",
            **result,
        })
    except ValueError as e:
        return jsonify({"error": str(e)}), 404
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/framework/ssh-setup/auto-local", methods=["POST"])
def framework_ssh_setup_auto_local():
    """
    One-click setup when Flask runs on the same machine as the framework repo
    (local dev). Detects user/host, authorizes server key, saves settings.
    """
    from FrameworkProfile.client_ssh_setup import (
        detect_client_machine,
        ensure_server_ssh_keypair,
        install_public_key_on_client,
    )

    data = request.json or {}
    project_name = (data.get("project_name") or "").strip()
    local_repo_path = (data.get("localRepoPath") or "").strip()
    if not project_name:
        return jsonify({"error": "project_name is required"}), 400

    try:
        detected = detect_client_machine()
        ssh_user = detected.get("username", "")
        ssh_host = detected.get("suggestedSshHost", "")
        if not ssh_host or not ssh_user:
            return jsonify({
                "error": "Could not detect SSH host or user on this machine.",
                "detected": detected,
            }), 400

        key_info = ensure_server_ssh_keypair(project_name)
        inst = install_public_key_on_client(key_info["publicKey"])
        if not inst.get("installed"):
            return jsonify({"error": inst.get("error", "Failed to install public key")}), 500

        result = _persist_framework_remote_mount(
            project_name,
            ssh_host,
            ssh_user,
            key_info["privateKeyPath"],
            local_repo_path,
        )
        return jsonify({
            "message": "SSH settings auto-configured on this machine.",
            "detected": detected,
            "authorizedKeys": inst.get("path"),
            **result,
        })
    except ValueError as e:
        return jsonify({"error": str(e)}), 404
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/framework/ssh-setup/command", methods=["GET"])
def framework_ssh_setup_command():
    """Return a copy-paste command to run on the user's Mac/PC."""
    project_name = (request.args.get("project_name") or "").strip()
    if not project_name:
        return jsonify({"error": "project_name is required"}), 400
    base = request.url_root.rstrip("/")
    fw_path = (request.args.get("framework_path") or "").strip()
    cmd = (
        f"python3 scripts/setup_client_ssh.py --server {base} --project {project_name}"
    )
    if fw_path:
        cmd += f' --framework-path "{fw_path}"'
    return jsonify({
        "command": cmd,
        "project_name": project_name,
        "serverUrl": base,
        "note": (
            "Run this in Terminal on your Mac (or PC with Python) while logged in. "
            "It detects your IP/Tailscale hostname and username, installs the server SSH key, "
            "and updates Settings automatically."
        ),
    })


@app.route('/framework/apply-template', methods=['POST'])
def framework_apply_template():
    """Return default paths for a framework template type."""
    data = request.json or {}
    template_key = data.get('frameworkType', 'custom')
    template = get_template(template_key)
    return jsonify({
        "frameworkFeaturePath": template.get("featurePath", ""),
        "frameworkStepDefPath": template.get("stepDefPath", ""),
        "frameworkPageObjectPath": template.get("pageObjectPath", ""),
        "frameworkSupportPath": template.get("supportPath", ""),
        "frameworkBasePackage": template.get("basePackage", ""),
        "frameworkLanguage": template.get("language", "java"),
    })


def _get_framework_context_for_project(project_name: str):
    """Load settings, profile, and indexer for a project."""
    settings = load_project_settings(project_name)
    profile = load_framework_profile(settings, project_name)
    indexer = FrameworkIndexer(project_name, profile)
    return settings, profile, indexer


@app.route('/framework/preview-changes', methods=['POST'])
def framework_preview_changes():
    """Preview file diffs for generated content against the framework."""
    data = request.json or {}
    project_name = data.get('project_name')
    content = data.get('content', '')
    story_hint = data.get('story_hint', '')
    target_overrides = data.get('target_overrides') or {}

    if not project_name:
        return jsonify({"error": "Project name is required"}), 400
    if not content.strip():
        return jsonify({"error": "No generated content to analyze."}), 400

    try:
        settings, profile, indexer = _get_framework_context_for_project(project_name)
        if not profile.get("enabled"):
            return jsonify({"error": "Enable framework integration in settings first."}), 400
        repo_path = profile.get("repoPath", "").strip()
        if not repo_path:
            return jsonify({"error": "Framework folder path is not configured."}), 400

        catalog = indexer.get_file_catalog()
        framework_index = indexer.load_index()
        rag = indexer.get_rag_store(settings)
        planner = ChangePlanner(
            repo_path,
            profile,
            catalog,
            framework_index=framework_index,
            rag_store=rag,
            project_settings=settings,
        )
        plan = planner.plan_changes(content, story_hint, target_overrides=target_overrides)

        for change in plan.get("changes", []):
            change.pop("existingContent", None)
            change.pop("generatedContent", None)
            change.pop("absolutePath", None)

        return jsonify(plan)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        return jsonify({"error": f"Failed to preview changes: {str(e)}"}), 500


@app.route('/framework/apply-changes', methods=['POST'])
def framework_apply_changes():
    """Write accepted framework changes to the local repo."""
    data = request.json or {}
    project_name = data.get('project_name')
    changes = data.get('changes', [])
    story_key = data.get('storyKey', 'STORY')

    if not project_name:
        return jsonify({"error": "Project name is required"}), 400
    if not changes:
        return jsonify({"error": "No changes to apply."}), 400

    try:
        settings, profile, _ = _get_framework_context_for_project(project_name)
        repo_path = profile.get("repoPath", "").strip()
        if not repo_path:
            return jsonify({"error": "Framework folder path is not configured."}), 400

        applier = ChangeApplier(project_name, repo_path, profile)
        result = applier.apply(
            changes,
            story_key,
            action_label="apply_local",
            project_settings=settings,
        )
        if result.get("success") and result.get("applied"):
            clear_framework_runtime(project_name)
        return jsonify(result)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except Exception as e:
        return jsonify({"error": f"Failed to apply changes: {str(e)}"}), 500


@app.route('/framework/create-pr', methods=['POST'])
def framework_create_pr():
    """Create a GitHub pull request with framework changes."""
    data = request.json or {}
    project_name = data.get('project_name')
    changes = data.get('changes', [])
    story_key = data.get('storyKey', 'STORY')

    if not project_name:
        return jsonify({"error": "Project name is required"}), 400
    if not changes:
        return jsonify({"error": "No changes to commit."}), 400

    try:
        settings, profile, indexer = _get_framework_context_for_project(project_name)
        result = create_pr_for_changes(project_name, settings, changes, story_key)
        indexer.sync()
        return jsonify({
            "success": True,
            "message": f"Pull request created: {result.get('prUrl')}",
            **result,
        })
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    except requests.HTTPError as e:
        detail = ""
        try:
            detail = e.response.json().get("message", str(e))
        except Exception:
            detail = str(e)
        return jsonify({"error": f"GitHub API error: {detail}"}), 502
    except Exception as e:
        return jsonify({"error": f"Failed to create PR: {str(e)}"}), 500


@app.route('/framework/history', methods=['GET'])
def framework_history():
    """Return recent framework sync and apply history."""
    project_name = request.args.get('project_name')
    if not project_name:
        return jsonify({"error": "Project name is required"}), 400

    try:
        store = HistoryStore(project_name)
        return jsonify({
            "timeline": store.load_timeline(limit=50),
            "changes": store.load_change_history()[:20],
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/spinner')
def spinner():
    """Return HTML fragment for the loading spinner overlay."""
    return render_template('Spinner.html')

@app.route('/saveto_local', methods=['GET','POST'])
def save_to_local(): 
    """Export generated content to the configured local output path."""
    try:
        project_name = request.json.get('project_name')
        if not project_name:
            return jsonify({"error": "Project name is required"}), 400

        _, feature_dir, step_def_dir, page_object_dir = get_export_paths(project_name)

        os.makedirs(feature_dir, exist_ok=True)
        os.makedirs(step_def_dir, exist_ok=True)
        os.makedirs(page_object_dir, exist_ok=True)

        if genAIResponse:
            scenarios,step_defs,page_objects=split_generated_content(genAIResponse)
            with open(os.path.join(feature_dir, f"{jira_id}_scenarios.feature"), 'w') as file:
                file.write(scenarios)
            with open(os.path.join(step_def_dir, f"{jira_id}_step_defs.java"), 'w') as file:
                file.write(step_defs)
            with open(os.path.join(page_object_dir, f"{jira_id}_page_objects.java"), 'w') as file:
                file.write(page_objects)

            return jsonify({"message": "Successfully saved to local directory"})
        else: 
            for content in allGeneratedScenarios:
                jira_id_all="NGDP_"+extract_number(content)
                scenarios,step_defs,page_objects=split_generated_content(content)

                with open(os.path.join(feature_dir, f"{jira_id_all}_scenarios.feature"), 'w') as file:
                    file.write(scenarios)
                with open(os.path.join(step_def_dir, f"{jira_id_all}_step_defs.java"), 'w') as file:
                    file.write(step_defs)
                with open(os.path.join(page_object_dir, f"{jira_id_all}_page_objects.java"), 'w') as file:
                    file.write(page_objects)


            return jsonify({"message": "Successfully saved to local directory"})

    except Exception as e:
        return jsonify({"message": "Error saving to local directory", "error": str(e)})



def extract_number(ngdp_string):
    """Extract numeric suffix from generated content markers."""
    match = re.match(r'NGDP-(\d+)', ngdp_string)
    if match:
        return match.group(1)
    return None
         
        
@app.route('/savetogithub', methods=['GET','POST'])   
def save_to_github():
    """Commit and push generated content to GitHub."""
    try:
        project_name = (request.json or {}).get('project_name')
        if not project_name:
            return jsonify({"error": "Project name is required"}), 400

        settings = load_project_settings(project_name)
        profile = load_framework_profile(settings, project_name)
        github_token = settings.get("githubtoken", "").strip()
        repo_name = settings.get("repositoryname", "").strip()
        repo_owner = settings.get("githubowner", "").strip()

        if not github_token:
            return jsonify({"error": "GitHub access token is not set."}), 400
        if not repo_name:
            return jsonify({"error": "Repository name is not set."}), 400
        if not repo_owner:
            return jsonify({"error": "GitHub owner is not set in project settings."}), 400

        template = get_template(profile.get("frameworkType", "custom"))
        output_structure = template.get("outputStructure", {})
        feature_prefix = profile.get("featurePath") or output_structure.get("featureDir", "features")
        step_prefix = profile.get("stepDefPath") or output_structure.get("stepDefDir", "step_definitions")
        page_prefix = profile.get("pageObjectPath") or output_structure.get("pageObjectDir", "page_objects")

        headers = {
            "Authorization": f"token {github_token}",
            "Accept": "application/vnd.github.v3+json"
        }
        if genAIResponse:
            scenarios, step_defs, page_objects = split_generated_content(genAIResponse)
            files = {
                f"{feature_prefix}/{jira_id}_scenarios.feature": scenarios,
                f"{step_prefix}/{jira_id}_step_defs.java": step_defs,
                f"{page_prefix}/{jira_id}_page_objects.java": page_objects
            }
            for file_path, content in files.items():
                url = f"https://api.github.com/repos/{repo_owner}/{repo_name}/contents/{file_path}"
                responseContnet = requests.get(url, headers=headers)
                if responseContnet.status_code == 200:
                    sha = responseContnet.json()["sha"]
                    data = {
                        "message": f"Update {file_path}",
                        "content": base64.b64encode(content.encode()).decode(),
                        "sha": sha
                    }
                else:
                    data = {
                        "message": f"Create {file_path}",
                        "content": base64.b64encode(content.encode()).decode(),
                        "branch": "main",
                    }

                response = requests.put(url, headers=headers, json=data)
                if response.status_code not in [200, 201]:
                    return jsonify({"message": f"Failed to save {file_path} to GitHub: {response.status_code} - {response.text}"})
            return jsonify({"message": "Successfully saved to GitHub"})
        else:
            for content in allGeneratedScenarios:
                user_id = "NGDP_" + extract_number(content)
                scenarios, step_defs, page_objects = split_generated_content(content)
                files = {
                    f"{feature_prefix}/{user_id}_scenarios.feature": scenarios,
                    f"{step_prefix}/{user_id}_step_defs.java": step_defs,
                    f"{page_prefix}/{user_id}_page_objects.java": page_objects
                }

            for file_path, content in files.items():
                url = f"https://api.github.com/repos/{repo_owner}/{repo_name}/contents/{file_path}"
                response = requests.get(url, headers=headers)
                if response.status_code == 200:
                    sha = response.json()["sha"]
                    data = {
                        "message": f"Update {file_path}",
                        "content": base64.b64encode(content.encode()).decode(),
                        "sha": sha
                    }
                else:
                    data = {
                        "message": f"Create {file_path}",
                        "content": base64.b64encode(content.encode()).decode(),
                        "branch": "main"
                    }

                response = requests.put(url, headers=headers, json=data)
                if response.status_code not in [200, 201]:
                    return jsonify({"message": f"Failed to save {file_path} to GitHub: {response.status_code} - {response.text}"})
            return jsonify({"message": "Successfully saved to GitHub"})
    except Exception as e:
        return jsonify({"message": f"Failed to save to GitHub: {str(e)}"})
@app.route('/save_settings', methods=['GET','POST'])
def save_settings():
    """Persist project settings including Jira, LLM, and framework config."""
    global userName
    data = request.json
    project_name = data.get('project_name')
    userName = info.current_user()
    user_file = f"UserDetails/{userName.replace('.', '')}.json"
    if not project_name:
        return jsonify({"message": "Project name is required"}), 400

    user_file = f"UserDetails/{userName.replace('.', '')}.json"

    try:
        try:
            with open(user_file, 'r') as file:
                raw_data = json.load(file)
        except FileNotFoundError:
            raw_data = {}

        all_projects, custom_meta = split_user_data(raw_data)
        existing = all_projects.get(project_name, {})
        framework_config = save_framework_profile(data)
        if existing.get("framework", {}).get("lastSyncedAt"):
            framework_config["lastSyncedAt"] = existing["framework"]["lastSyncedAt"]
            framework_config["indexStats"] = existing["framework"].get("indexStats", {})

        existing_fw = existing.get("framework") or {}
        framework_config.setdefault("remoteMount", existing_fw.get("remoteMount", {}))
        if not framework_config["remoteMount"].get("sshHost") and existing_fw.get("remoteMount", {}).get("sshHost"):
            framework_config["remoteMount"] = {
                **existing_fw.get("remoteMount", {}),
                **framework_config.get("remoteMount", {}),
            }

        all_projects[project_name] = {
            "jiraurl": data.get("jiraurl"),
            "jiraemail": data.get("jiraemail"),
            "apikey": data.get("apikey"),
            "jiraquery": data.get("jiraquery"),
            "azureEndpoint":data.get("azureendpoint"),
            "azureApiKey":data.get("azureapikey"),
            "azureVersion":data.get("azureversion"),
            "azureModel":data.get("azuremodel"),
            "openAIEndpoint":data.get("openaiendpoint"),
            "openAIApiKey":data.get("openaiapikey"),
            "openAIModel":data.get("openaimodel"),
            "geminiModel": data.get("geminimodel"),
            "geminiApiKey": data.get("geminiapikey"),
            "githubtoken": data.get("githubtoken"),
            "githubowner": data.get("githubowner"),
            "repositoryname": data.get("repositoryname"),
            "outputpath": data.get("outputpath"),
            "framework": framework_config,
        }

        with open(user_file, 'w') as file:
            json.dump(merge_user_data(all_projects, custom_meta), file, indent=2)

        if framework_config.get("enabled"):
            try:
                prof = load_framework_profile({"framework": framework_config}, project_name)
                if prof.get("repoAvailable") or prof.get("indexOnly"):
                    indexer = FrameworkIndexer(project_name, prof)
                    indexer.sync(quick=True)
            except Exception:
                pass

        return jsonify({"message": "Settings saved successfully"})

    except Exception as e:
        return jsonify({"message": f"Error saving settings: {str(e)}"}), 500


@app.route('/context-prompt', methods=['GET'])
def get_context_prompt():
    """Return saved context and prompt for a project."""
    project_name = request.args.get('project_name', '').strip()
    if not project_name:
        return jsonify({"error": "Error", "message": "No project specified."}), 400
    try:
        settings = load_project_settings(project_name)
    except (ValueError, FileNotFoundError) as e:
        return jsonify({"error": "Error", "message": str(e)}), 404
    cp = settings.get("contextPrompt") or {}
    return jsonify({
        "context": cp.get("context", ""),
        "prompt": cp.get("prompt", ""),
    })


@app.route('/saveContext', methods=['GET','POST'])
def save_context():
    """Persist user context and prompt for a project."""
    try:
        data = request.json or {}
        project_name = data.get('project_name')
        context = data.get('context', '')
        prompt = data.get('prompt', '')

        if project_name and (context or prompt):
            user_file = get_user_file_path()
            try:
                with open(user_file, 'r') as f:
                    raw_data = json.load(f)
                all_projects, custom_meta = split_user_data(raw_data)
                if project_name in all_projects:
                    all_projects[project_name]['contextPrompt'] = {
                        'context': context,
                        'prompt': prompt,
                    }
                    with open(user_file, 'w') as f:
                        json.dump(merge_user_data(all_projects, custom_meta), f, indent=2)
            except (FileNotFoundError, OSError):
                pass

        return jsonify({"message": "Context and prompt saved successfully."})
    except Exception as e:
        return jsonify({"message": "Error saving context", "error": str(e)}), 500
   
@app.route("/coverage/preview", methods=["GET"])
def coverage_preview():
    """Return JQL and story count for coverage analysis UI."""
    project_name = request.args.get("project_name", "").strip()
    if not project_name:
        return jsonify({"error": "Error", "message": "No project specified."}), 400
    try:
        jira = load_jira_settings(project_name)
    except ValueError as e:
        return jsonify({"error": "Error", "message": str(e)}), 400

    try:
        issues = search_jira_issues(
            jira["jira_url"], jira["email"], jira["api_key"], jira["jql_query"],
            max_results=MAX_COVERAGE_JIRA_ISSUES,
            fields=["summary", "status", "issuetype"],
        )
        return jsonify({
            "jql_query": jira["jql_query"],
            "story_count": len(issues),
            "jira_fetch_cap": MAX_COVERAGE_JIRA_ISSUES,
            "test_source": "issuelinks_and_subtasks_on_each_story",
        })
    except Exception as e:
        return jsonify({"error": "Error", "message": f"Failed to fetch Jira preview: {e}"}), 500


@app.route("/coverage/analyze", methods=["POST"])
def coverage_analyze():
    """Map Jira user stories to test cases and automation scenarios; report gaps."""
    data = request.json or {}
    project_name = (data.get("project_name") or "").strip()
    jql_override = (data.get("jql_query") or "").strip()

    if not project_name:
        return jsonify({"error": "Error", "message": "No project specified."}), 400

    try:
        settings = load_project_settings(project_name)
        jira = load_jira_settings(project_name)
    except (ValueError, FileNotFoundError) as e:
        return jsonify({"error": "Error", "message": str(e)}), 404

    jql_query = jql_override or jira["jql_query"]
    if not jql_query:
        return jsonify({"error": "Error", "message": "JQL query is empty. Set it in Settings."}), 400

    story_fields = [
        "summary", "description", "status", "components", "issuetype",
        "issuelinks", "subtasks",
    ]
    try:
        stories_raw = search_jira_issues(
            jira["jira_url"], jira["email"], jira["api_key"], jql_query,
            max_results=MAX_COVERAGE_JIRA_ISSUES,
            fields=story_fields,
        )
    except Exception as e:
        return jsonify({"error": "Error", "message": f"Failed to fetch Jira stories: {e}"}), 500

    if not stories_raw:
        return jsonify({
            "error": "Error",
            "message": "No user stories found for the JQL query. Check Settings → Jira Query.",
        }), 404

    def _search_linked(jql_batch: str, max_results: int, fields: list) -> list:
        return search_jira_issues(
            jira["jira_url"], jira["email"], jira["api_key"], jql_batch,
            max_results=max_results,
            fields=fields,
        )

    linked_issues_raw, linked_keys_count = fetch_linked_issues(
        stories_raw, _search_linked
    )

    framework_index = load_framework_index_for_project(project_name, settings)

    result = run_coverage_analysis(
        stories_raw,
        linked_issues_raw,
        framework_index,
        jql_query,
        project_name,
        linked_keys_discovered=linked_keys_count,
    )
    if linked_keys_count == 0:
        result["link_warning"] = (
            "No issuelinks or subtasks found on user stories. "
            "Link Test cases to stories in Jira (Tests / is tested by / subtasks) and run again."
        )
    return jsonify(result)


@app.route("/impact/preview", methods=["GET"])
def impact_preview():
    """Return JQL and story count for impact analysis UI."""
    project_name = request.args.get("project_name", "").strip()
    if not project_name:
        return jsonify({"error": "Error", "message": "No project specified."}), 400
    try:
        jira = load_jira_settings(project_name)
    except ValueError as e:
        return jsonify({"error": "Error", "message": str(e)}), 400

    try:
        issues = search_jira_issues(
            jira["jira_url"], jira["email"], jira["api_key"], jira["jql_query"],
            fields=["summary", "status", "issuetype"],
        )
        return jsonify({
            "jql_query": jira["jql_query"],
            "story_count": len(issues),
            "jira_fetch_cap": MAX_IMPACT_JIRA_ISSUES,
        })
    except Exception as e:
        return jsonify({"error": "Error", "message": f"Failed to fetch Jira stories: {e}"}), 500


@app.route("/analyze_defect", methods=["POST"])
def analyze():
    """Run defect impact analysis using Jira JQL stories and framework test cases."""
    data = request.json or {}
    defect = (data.get("content") or "").strip()
    project_name = data.get("project_name")
    model_provider = data.get("model_provider", "Azure")
    jql_override = (data.get("jql_query") or "").strip()

    if not defect:
        return jsonify({"error": "Error", "message": "Please describe the defect."}), 400
    if not project_name:
        return jsonify({"error": "Error", "message": "No project specified."}), 400

    try:
        settings = load_project_settings(project_name)
        jira = load_jira_settings(project_name)
    except (ValueError, FileNotFoundError) as e:
        return jsonify({"error": "Error", "message": str(e)}), 404

    jql_query = jql_override or jira["jql_query"]
    if not jql_query:
        return jsonify({"error": "Error", "message": "JQL query is empty. Set it in Settings."}), 400

    try:
        issues = search_jira_issues(
            jira["jira_url"], jira["email"], jira["api_key"], jql_query,
            fields=["summary", "description", "status", "components", "issuetype"],
        )
    except Exception as e:
        return jsonify({"error": "Error", "message": f"Failed to fetch Jira stories: {e}"}), 500

    if not issues:
        return jsonify({
            "error": "Error",
            "message": "No user stories found for the JQL query. Check Settings → Jira Query.",
        }), 404

    all_stories = [normalize_jira_issue(issue) for issue in issues]

    # Match automation tests for top candidates, then rank full catalog for LLM
    pre_selected = select_stories_for_analysis(
        all_stories, defect, test_map=None, max_stories=MAX_IMPACT_TEST_MATCH,
    )
    selected_ids = {s["id"] for s in pre_selected}

    framework_index = load_framework_index_for_project(project_name, settings)
    rag_store = None
    if framework_index:
        profile = load_framework_profile(settings, project_name)
        rag_store = FrameworkIndexer(project_name, profile).get_rag_store(settings)

    test_map = match_test_cases_for_stories(
        pre_selected, framework_index, defect_text=defect, rag_store=rag_store,
        relevant_story_ids=selected_ids,
    )
    all_ranked = rank_all_stories(all_stories, defect, test_map)
    selected_stories = all_ranked[:MAX_IMPACT_STORIES_DETAILED]
    stories_with_tests = sum(1 for cases in test_map.values() if cases)

    context_block = build_impact_llm_context(
        defect, selected_stories, test_map, jql_query,
        all_stories_ranked=all_ranked,
    )
    system_prompt = build_impact_system_prompt()
    human_prompt = (
        "Analyse the defect against the user stories and linked automation tests below.\n"
        "Identify existing tests to run and additional features that need testing.\n"
        "Return ONLY valid JSON.\n\n"
        f"{context_block}"
    )

    llm = LLMConnection()
    try:
        raw = _invoke_llm(
            llm, model_provider, settings, system_prompt, human_prompt,
            single_call=True, task_type="analyze",
        )
    except ValueError as e:
        return jsonify({"error": "Error", "message": str(e)}), 400
    except Exception as e:
        return jsonify({"error": "Error", "message": f"LLM analysis failed: {e}"}), 500

    try:
        result = parse_impact_json(raw)
    except (json.JSONDecodeError, ValueError):
        return jsonify({
            "error": "Error",
            "message": "LLM returned invalid JSON. Try again or shorten the defect description.",
            "raw": raw[:2000],
        }), 502

    meta = {
        "project_name": project_name,
        "jql_query": jql_query,
        "stories_total": len(all_stories),
        "stories_detailed": len(selected_stories),
        "stories_analysed": len(all_stories),
        "stories_with_tests": stories_with_tests,
        "framework_indexed": framework_index is not None,
        "jira_fetch_cap": MAX_IMPACT_JIRA_ISSUES,
    }
    formatted = format_impact_report(result, meta)

    return jsonify({
        "message": formatted,
        "formatted": formatted,
        "analysis": result,
        "meta": meta,
    })


def extract_description(doc_dict):
    """Parse plain-text description from Jira ADF document dict."""
    parts = []
    for block in doc_dict.get("content", []):
        if block.get("type") == "paragraph":
            text = "".join([c.get("text", "") for c in block.get("content", [])])
            if text.strip() and not text.lower().startswith("acceptance criteria"):
                parts.append(text.strip())
    return " ".join(parts)


def _start_background_local_agent():
    """Mac/Windows dev: local agent lets the browser run SSH setup without Terminal."""
    if os.environ.get("GENAI_QE_DISABLE_LOCAL_AGENT") == "1":
        return
    try:
        import platform
        if platform.system() not in ("Darwin", "Windows"):
            return
        from FrameworkProfile.local_agent import ensure_local_agent_running
        ensure_local_agent_running()
    except Exception:
        pass


_start_background_local_agent()


if __name__ == '__main__':
   app.run(debug=True, port="5001", threaded=True)
