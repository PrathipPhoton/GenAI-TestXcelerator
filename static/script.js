/**
 * GenAI QE Accelerator — client-side UI for Jira story fetch, BDD/test generation,
 * framework sync and change review, project settings, and modal workflows.
 */

var pendingFrameworkChanges = null;
var generationTargetOverrides = { feature: "", stepDef: "", pageObject: "" };
var reviewTargetOverrides = { feature: "", stepDef: "", pageObject: "" };
var targetCandidatesCache = {};
var reusePreviewDebounce = null;
var reviewPreviewDebounce = null;
var generationInProgress = false;
/** Max concurrent /generate_one_story requests during multi-story generation. */
var GENERATION_CONCURRENCY = 3;

// --- Framework review UI ---

/** Enables or disables the Review Changes button. */
function enableReviewChangesButton(enabled) {
    const btn = document.getElementById("btnReviewChanges");
    if (btn) btn.disabled = !enabled;
}

/** Returns the trimmed value of the active project dropdown. */
function getActiveProjectName() {
    const select = document.getElementById('projectSelect');
    return select && select.value ? select.value.trim() : '';
}

// --- Story fetching ---

/** Loads a single Jira story or all stories based on the Get User Story button label. */
function loadUserStory() {
    const btn = document.getElementById("btnUserStory");
    const btnInnerText = btn ? btn.innerText.trim() : "";
    if (btnInnerText === "Get User Story") {
        const jiraId = document.getElementById("txtStoryID").value.trim();
        const projectName = getActiveProjectName();
        if (!projectName) {
            alert("Please select a project in Settings.");
            return;
        }
        if (!jiraId) {
            alert("Please enter a valid JIRA ID.");
            return;
        }
        const data = {
            jira_id: jiraId,
            project_name: projectName
        };
        document.getElementById("editableDiv").innerHTML = '';
        showStoryCheckAll(false);
        startSpinner();

        fetch('/single_UserStory', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json'
            },
            body: JSON.stringify(data)
        })
        .then(response => response.json())
        .then(data => {
            if (data.error) {
                endSpinner();
                alert(data.message);

            } else {
                document.getElementById("editableDiv").innerText = data.message;
                endSpinner();
            }
        })
        .catch(error => {
            endSpinner();
            alert('Failed to fetch JIRA story.');
        });
    } else {
        document.getElementById("editableDiv").innerHTML = '';
        showStoryCheckAll(false);
        startSpinner();
        loadMultUserStory();
    }
}

/** Shows or hides the export dropdown button and Review Changes control. */
function hide_displayExportButton(name){
    const button=document.getElementById("dropdownMenuButton1")
    if(name=="hide"){
   button.disabled=true;
   enableReviewChangesButton(false);
    }else{
      button.disabled=false;
    }
}

/** Shows or hides the select-all checkbox in the User Stories panel header. */
function showStoryCheckAll(show) {
    const wrapper = document.getElementById("storyCheckAllWrapper");
    const checkAll = document.getElementById("checkAllStories");
    if (!wrapper) return;
    wrapper.hidden = !show;
    if (checkAll) {
        checkAll.checked = false;
        checkAll.indeterminate = false;
    }
}

/** Syncs the select-all checkbox with individual story checkbox states. */
function updateCheckAllState() {
    const checkAll = document.getElementById("checkAllStories");
    const boxes = document.querySelectorAll("#editableDiv .story-list-item input[type='checkbox']");
    if (!checkAll || boxes.length === 0) return;

    const checkedCount = Array.from(boxes).filter((cb) => cb.checked).length;
    checkAll.checked = checkedCount === boxes.length;
    checkAll.indeterminate = checkedCount > 0 && checkedCount < boxes.length;
}

/** Checks or unchecks every story in the multi-story list. */
function toggleAllStories(checked) {
    document.querySelectorAll("#editableDiv .story-list-item input[type='checkbox']").forEach((cb) => {
        cb.checked = checked;
    });
    const checkAll = document.getElementById("checkAllStories");
    if (checkAll) checkAll.indeterminate = false;
}

/** Fetches multiple Jira user stories and renders them as a checkbox list. */
function loadMultUserStory() {
    const projectName = getActiveProjectName();
    if (!projectName) {
        endSpinner();
        showAlert("Please select a project in Settings (gear icon).");
        return;
    }

    fetch('/multi_UserStory', {
        method: 'POST',
        headers: {
            'Content-Type': 'application/json'
        },
        body: JSON.stringify({ project_name: projectName })
    })
    .then(async (response) => {
        let data = {};
        try { data = await response.json(); } catch (e) { /* ignore */ }

        if (!response.ok || data.error) {
            endSpinner();
            showAlert(data.message || data.error || `Failed to fetch stories (${response.status})`);
            return;
        }

        const container = document.getElementById("editableDiv");
        container.innerHTML = "";
        const stories = data.user_stories || [];

        if (stories.length === 0) {
            const msg = document.createElement("div");
            msg.className = "story-empty-msg";
            msg.textContent = data.message || "No user stories found for your JQL query.";
            container.appendChild(msg);
            showStoryCheckAll(false);
            endSpinner();
            return;
        }

        stories.forEach((story) => {
            const div = document.createElement("div");
            div.classList.add("story-list-item");

            const checkbox = document.createElement("input");
            checkbox.type = "checkbox";
            checkbox.addEventListener("change", () => {
                updateCheckAllState();
                loadReusePreview(false);
            });

            const label = document.createElement("span");
            label.className = "story-label";
            label.innerText = `${story[0]}: ${story[1]}`;

            div.appendChild(checkbox);
            div.appendChild(label);
            container.appendChild(div);
        });

        showStoryCheckAll(true);
        loadReusePreview(false);
        endSpinner();
    })
    .catch(error => {
        console.error('Error fetching user stories:', error);
        endSpinner();
        showAlert('Failed to fetch user stories. Check Jira settings and network.');
    });
}

/** Filters the multi-story list by story ID text in the search box. */
function searchStory() {
    let searchID = document.getElementById("txtStoryID").value.toLowerCase();
    let items = document.querySelectorAll("#editableDiv .story-list-item");

    items.forEach(div => {
        let label = div.querySelector(".story-label");
        if (label && label.innerText.toLowerCase().includes(searchID)) {
            div.style.display = 'flex';
        } else {
            div.style.display = 'none';
        }
    });
}

// --- Framework settings & status ---

const FRAMEWORK_LANGUAGE_EXTENSIONS = {
    java: { feature: ".feature", stepDef: ".java", pageObject: ".java" },
    typescript: { feature: ".spec.ts", stepDef: ".ts", pageObject: ".ts" },
    javascript: { feature: ".feature", stepDef: ".js", pageObject: ".js" },
    python: { feature: ".feature", stepDef: ".py", pageObject: ".py" },
    robot: { feature: ".robot", stepDef: ".robot", pageObject: ".robot" },
};

/** Updates file extension defaults when language changes in the add-framework modal. */
function onNewFrameworkLanguageChange() {
    const language = document.getElementById("new_framework_language")?.value || "java";
    const ext = FRAMEWORK_LANGUAGE_EXTENSIONS[language] || FRAMEWORK_LANGUAGE_EXTENSIONS.java;
    const featureEl = document.getElementById("new_framework_feature_ext");
    const stepEl = document.getElementById("new_framework_step_ext");
    const pageEl = document.getElementById("new_framework_page_ext");
    if (featureEl) featureEl.value = ext.feature;
    if (stepEl) stepEl.value = ext.stepDef;
    if (pageEl) pageEl.value = ext.pageObject;
}

/** Repopulates the framework type dropdown from the server. */
async function refreshFrameworkTypeOptions(selectedKey) {
    const select = document.getElementById("framework_type");
    if (!select) return;

    try {
        const resp = await fetch("/framework/templates");
        const data = await resp.json();
        const templates = data.templates || [];
        const current = selectedKey || select.value;
        select.innerHTML = templates.map((tmpl) =>
            `<option value="${escapeHtml(tmpl.key)}">${escapeHtml(tmpl.label)}${tmpl.custom ? " (custom)" : ""}</option>`
        ).join("");
        if (current && templates.some((t) => t.key === current)) {
            select.value = current;
        }
    } catch (err) {
        console.error("Failed to load framework types:", err);
    }
}

/** Handles framework type selection changes. */
function onFrameworkTypeChange() {
    previewDiscoveredPaths();
}

/** Opens the add-framework-type modal. */
function openAddFrameworkTypeModal() {
    const modal = document.getElementById("addFrameworkTypeModal");
    const labelEl = document.getElementById("new_framework_label");
    if (labelEl) labelEl.value = "";
    onNewFrameworkLanguageChange();
    if (modal) modal.style.display = "block";
}

/** Closes the add-framework-type modal. */
function closeAddFrameworkTypeModal() {
    const modal = document.getElementById("addFrameworkTypeModal");
    if (modal) modal.style.display = "none";
}

/** Saves a new custom framework type and selects it in the dropdown. */
async function saveNewFrameworkType() {
    const label = document.getElementById("new_framework_label")?.value?.trim();
    if (!label) {
        showAlert("Please enter a framework display name.");
        return;
    }

    const payload = {
        label,
        language: document.getElementById("new_framework_language")?.value || "java",
        featureExt: document.getElementById("new_framework_feature_ext")?.value?.trim() || ".feature",
        stepDefExt: document.getElementById("new_framework_step_ext")?.value?.trim() || ".java",
        pageObjectExt: document.getElementById("new_framework_page_ext")?.value?.trim() || ".java",
    };

    try {
        const resp = await fetch("/framework/templates", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
        });
        const data = await resp.json();
        if (!resp.ok || data.error) {
            showAlert(data.error || "Failed to add framework type.");
            return;
        }

        const newKey = data.template?.key;
        await refreshFrameworkTypeOptions(newKey);
        closeAddFrameworkTypeModal();
        previewDiscoveredPaths();
        showAlert(data.message || "Framework type added.");
    } catch (err) {
        console.error("Failed to save framework type:", err);
        showAlert("Failed to add framework type.");
    }
}

/** Collects framework-related checkbox and input values from the settings form. */
function getFrameworkSettingsPayload() {
    return {
        frameworkEnabled: document.getElementById("framework_enabled")?.checked || false,
        frameworkType: document.getElementById("framework_type")?.value || "cucumber-java-selenium",
        frameworkRepoPath: document.getElementById("framework_repo_path")?.value || "",
        frameworkReuseSteps: document.getElementById("framework_reuse_steps")?.checked ?? true,
        frameworkCustomContext: document.getElementById("framework_custom_context")?.value || "",
    };
}

/** Builds HTML chips for auto-discovered framework paths. */
function renderDiscoveredPathsHtml(discovered) {
    if (!discovered) return "";
    const items = [];
    if (discovered.featurePath) items.push({ label: "Features", value: discovered.featurePath });
    if (discovered.stepDefPath) items.push({ label: "Steps", value: discovered.stepDefPath });
    if (discovered.pageObjectPath) items.push({ label: "Pages", value: discovered.pageObjectPath });
    if (discovered.basePackage) items.push({ label: "Package", value: discovered.basePackage });
    if (!items.length) return "";
    return `<div class="detected-paths">${items.map((item) =>
        `<span class="path-chip"><strong>${item.label}</strong><span>${escapeHtml(item.value)}</span></span>`
    ).join("")}</div>`;
}

/** Calls the server to discover framework paths and updates the settings info panel. */
async function previewDiscoveredPaths() {
    const repoPath = document.getElementById("framework_repo_path")?.value?.trim();
    const frameworkType = document.getElementById("framework_type")?.value;
    const infoEl = document.getElementById("frameworkDiscoveredInfo");
    if (!infoEl || !repoPath) {
        if (infoEl) infoEl.innerHTML = "";
        return;
    }

    try {
        const resp = await fetch("/framework/discover-paths", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ repoPath, frameworkType }),
        });
        const data = await resp.json();
        if (resp.ok && data.discovered) {
            infoEl.innerHTML = renderDiscoveredPathsHtml(data.discovered);
        } else {
            infoEl.textContent = data.error || "";
        }
    } catch (err) {
        console.error("Path discovery failed:", err);
    }
}

/** Loads and displays framework index status for the selected project. */
async function loadFrameworkStatus() {
    const projectName = document.getElementById("projectSelect")?.value;
    const badge = document.getElementById("frameworkStatusBadge");
    const info = document.getElementById("frameworkIndexInfo");
    if (!projectName || !badge) return;

    try {
        const resp = await fetch(`/framework/status?project_name=${encodeURIComponent(projectName)}`);
        const data = await resp.json();
        if (data.error) {
            badge.textContent = "Framework: N/A";
            badge.className = "framework-status-badge";
            if (info) info.textContent = "";
            return;
        }

        if (data.enabled) {
            if (data.indexed) {
                const rag = data.ragChunkCount || 0;
                const ast = data.astStepCount || 0;
                badge.textContent = `Framework: ${data.featureCount}F / ${data.totalSteps}S / RAG:${rag}`;
                badge.className = "framework-status-badge indexed";
                if (info) {
                    info.textContent = (
                        `Last synced: ${data.syncedAt || "unknown"} | `
                        + `${data.stepDefCount} step files, ${data.pageObjectCount} pages | `
                        + `AST: ${ast} steps, RAG: ${rag} chunks`
                    );
                }
            } else {
                badge.textContent = "Framework: Not synced";
                badge.className = "framework-status-badge enabled";
                if (info) info.textContent = "Framework is indexed automatically when you click Generate.";
            }
        } else {
            badge.textContent = "Framework: Off";
            badge.className = "framework-status-badge";
            if (info) info.textContent = "";
        }
    } catch (err) {
        console.error("Failed to load framework status:", err);
    }
}

/** Triggers a full framework index sync for the selected project. */
async function syncFramework() {
    const projectName = document.getElementById("projectSelect")?.value;
    if (!projectName) {
        showAlert("Please select a project first.");
        return;
    }

    startSpinner();
    try {
        const resp = await fetch("/framework/sync", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ project_name: projectName, full_sync: true }),
        });
        const data = await resp.json();
        if (!resp.ok || data.error) {
            showAlert(data.error || "Framework sync failed.");
            return;
        }
        showAlert(data.message || "Framework synced successfully.");
        await loadFrameworkStatus();
    } catch (err) {
        console.error(err);
        showAlert("Framework sync failed. Check repo path in settings.");
    } finally {
        endSpinner();
    }
}

// --- Test generation ---

/** Writes LLM output to the panel, switches to the generation tab, and scrolls it into view. */
function displayGenerationOutput(message) {
    const outputBox = document.getElementById("rightTextBox");
    if (!outputBox) return false;

    const text = (message == null) ? "" : String(message);
    outputBox.value = text;
    switchAppTab("generation");
    outputBox.scrollTop = 0;
    outputBox.focus();
    outputBox.scrollIntoView({ behavior: "smooth", block: "nearest" });
    return text.trim().length > 0;
}

/** Shows the generation progress bar (current = completed count, total = story count). */
function showGenerationProgress(current, total, storyLabel, options = {}) {
    const panel = document.getElementById("generationProgressPanel");
    const label = document.getElementById("generationProgressLabel");
    const percentEl = document.getElementById("generationProgressPercent");
    const bar = document.getElementById("generationProgressBar");
    const track = document.getElementById("generationProgressTrack");
    const storyEl = document.getElementById("generationProgressStory");
    const overlayText = document.getElementById("overlayProgressText");

    if (!panel || !label || !bar) return;

    const safeTotal = Math.max(1, total);
    const pct = Math.round((current / safeTotal) * 100);
    const activeIndex = Math.min(current + 1, safeTotal);
    const inFlight = options.inFlight || 0;
    const parallel = !!options.parallel;
    let statusText;
    if (current >= safeTotal) {
        statusText = `Completed ${safeTotal}/${safeTotal} stories`;
    } else if (parallel) {
        const running = options.inFlight || 0;
        statusText = `Generating stories — ${current}/${safeTotal} done`;
        if (running > 0) {
            statusText += `, ${running} running in parallel`;
        }
        statusText += "…";
    } else {
        statusText = `Generating story ${activeIndex}/${safeTotal}…`;
    }

    panel.hidden = false;
    label.innerHTML = `<i class="bi bi-stars"></i> ${statusText}`;
    if (percentEl) percentEl.textContent = `${pct}%`;
    bar.style.width = `${pct}%`;
    if (track) track.setAttribute("aria-valuenow", String(pct));
    if (storyEl) {
        storyEl.textContent = storyLabel
            ? (current >= safeTotal ? `Last: ${storyLabel}` : storyLabel)
            : "";
    }
    if (overlayText) {
        overlayText.textContent = storyLabel
            ? `${statusText} — ${storyLabel}`
            : statusText;
    }
}

/** Hides the generation progress bar and clears overlay progress text. */
function hideGenerationProgress() {
    const panel = document.getElementById("generationProgressPanel");
    const bar = document.getElementById("generationProgressBar");
    const overlayText = document.getElementById("overlayProgressText");
    if (panel) panel.hidden = true;
    if (bar) bar.style.width = "0%";
    if (overlayText) overlayText.textContent = "";
}

/** Story text from a single selected checkbox (for reuse preview). */
function getSelectedStoryTextForReuse() {
    const checkboxes = document.querySelectorAll("#editableDiv .story-list-item input[type='checkbox']");
    const labels = document.querySelectorAll("#editableDiv .story-label");
    const selected = [];
    checkboxes.forEach((cb, index) => {
        if (cb.checked && labels[index]) {
            selected.push(labels[index].textContent.trim());
        }
    });
    if (selected.length === 1) {
        return selected[0];
    }
    const storyId = document.getElementById("txtStoryID")?.value?.trim();
    if (storyId) {
        return storyId;
    }
    return "";
}

/** Load pre-generation reuse summary from framework index. */
async function loadReusePreview(force) {
    const panel = document.getElementById("reusePreviewPanel");
    const projectName = document.getElementById("projectSelect")?.value;
    const codeOn = document.getElementById("codebox")?.checked;
    const storyText = getSelectedStoryTextForReuse();

    if (!panel || !projectName || !codeOn) {
        if (panel) panel.hidden = true;
        return;
    }

    if (!storyText) {
        panel.hidden = false;
        document.getElementById("reusePreviewHint").textContent =
            "Select exactly one story (checkbox) to preview framework reuse targets.";
        document.getElementById("reusePreviewStats").innerHTML = "";
        document.getElementById("reusePreviewTargets").innerHTML = "";
        document.getElementById("reusePreviewSteps").innerHTML = "";
        return;
    }

    panel.hidden = false;
    if (force) {
        startSpinner("Loading reuse preview…");
    }

    try {
        const resp = await fetch("/framework/retrieval-summary", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                project_name: projectName,
                story_text: storyText,
                target_overrides: generationTargetOverrides,
            }),
        });
        const data = await resp.json();
        if (!resp.ok || data.error) {
            document.getElementById("reusePreviewHint").textContent =
                data.error || "Could not load reuse preview. Sync framework first.";
            return;
        }
        renderReusePreview(data);
    } catch (err) {
        console.error(err);
        document.getElementById("reusePreviewHint").textContent = "Failed to load reuse preview.";
    } finally {
        if (force) endSpinner();
    }
}

/** Render reuse preview panel from API response. */
function renderReusePreview(data) {
    const hintEl = document.getElementById("reusePreviewHint");
    const statsEl = document.getElementById("reusePreviewStats");
    const targetsEl = document.getElementById("reusePreviewTargets");
    const stepsEl = document.getElementById("reusePreviewSteps");

    if (!data.reuseEnabled) {
        hintEl.textContent = "Framework integration is off. Enable it in Settings to use reuse preview.";
        statsEl.innerHTML = "";
        targetsEl.innerHTML = "";
        stepsEl.innerHTML = "";
        return;
    }

    hintEl.textContent = "Target files and steps the generator will reuse (override paths before Generate if needed).";

    statsEl.innerHTML = [
        `<span class="reuse-stat-chip">RAG hits: ${data.ragHits ?? 0}</span>`,
        `<span class="reuse-stat-chip">AST step matches: ${data.astMatches ?? 0}</span>`,
        `<span class="reuse-stat-chip">Registry: ${data.totalStepsInRegistry ?? 0} steps</span>`,
        data.knowledgeGraphNodes
            ? `<span class="reuse-stat-chip">Graph: ${data.knowledgeGraphNodes} nodes</span>`
            : "",
    ].join("");

    const targets = data.reuseTargets || {};
    const artifactOrder = [
        ["feature", "Feature file"],
        ["stepDef", "Step definitions"],
        ["pageObject", "Page object"],
    ];

    targetsEl.innerHTML = "";
    artifactOrder.forEach(([key, label]) => {
        const t = targets[key] || {};
        const row = document.createElement("div");
        row.className = "reuse-target-row";
        const exists = t.exists
            ? '<span class="reuse-target-exists">UPDATE</span>'
            : '<span class="reuse-target-new">CREATE</span>';
        row.innerHTML = `
            <label>${label}</label>
            <select id="reuseTarget_${key}" data-artifact="${key}"></select>
            ${exists}
        `;
        targetsEl.appendChild(row);
        populateTargetSelect(
            row.querySelector("select"),
            key,
            generationTargetOverrides[key] || t.path || ""
        );
        row.querySelector("select").addEventListener("change", (e) => {
            generationTargetOverrides[key] = e.target.value;
            loadReusePreview(false);
        });
    });

    const steps = data.existingSteps || [];
    if (steps.length) {
        stepsEl.innerHTML = `<strong>Steps to reuse in Gherkin (${steps.length}):</strong><ul class="reuse-steps-list">${
            steps.slice(0, 12).map((s) =>
                `<li>@${escapeHtml(s.annotation || "Step")}("${escapeHtml(s.pattern || "")}")</li>`
            ).join("")
        }</ul>`;
    } else {
        stepsEl.innerHTML = "<em>No matching registry steps — new step definitions may be generated.</em>";
    }
}

/** Fetch and fill target file dropdown. */
async function populateTargetSelect(selectEl, artifactType, currentPath) {
    if (!selectEl) return;
    const projectName = document.getElementById("projectSelect")?.value;
    if (!projectName) return;

    if (!targetCandidatesCache[artifactType]) {
        try {
            const resp = await fetch(
                `/framework/target-candidates?project_name=${encodeURIComponent(projectName)}&artifact_type=${encodeURIComponent(artifactType)}`
            );
            const data = await resp.json();
            targetCandidatesCache[artifactType] = data.candidates || [];
        } catch (err) {
            targetCandidatesCache[artifactType] = [];
        }
    }

    const candidates = targetCandidatesCache[artifactType];
    selectEl.innerHTML = "";
    const autoOpt = document.createElement("option");
    autoOpt.value = "";
    autoOpt.textContent = "(Auto — smart match)";
    selectEl.appendChild(autoOpt);

    const seen = new Set();
    candidates.forEach((c) => {
        if (!c.path || seen.has(c.path)) return;
        seen.add(c.path);
        const opt = document.createElement("option");
        opt.value = c.path;
        opt.textContent = c.label || c.path;
        selectEl.appendChild(opt);
    });

    if (currentPath && !seen.has(currentPath)) {
        const opt = document.createElement("option");
        opt.value = currentPath;
        opt.textContent = currentPath + " (suggested)";
        selectEl.appendChild(opt);
    }
    selectEl.value = currentPath || "";
}

/** Returns common generation request fields from the UI. */
function getGenerationOptions() {
    const scenariosCheckbox = document.querySelector('input[name="scenario"]:checked');
    const codeCheckbox = document.querySelector('input[name="code"]:checked');
    return {
        context: document.getElementById("txtcontext")?.value || "",
        prompt: document.getElementById("txtPrompt")?.value || "",
        projectName: document.getElementById("projectSelect")?.value,
        modelProvider: document.getElementById("llmSelect")?.value,
        scenario: !!scenariosCheckbox,
        code: !!codeCheckbox,
    };
}

/** Validates generation options; returns error message or null. */
function validateGenerationOptions(opts) {
    if (!opts.projectName) return "Please select a project in Settings.";
    if (!opts.context.trim()) return "Please set Context (click Context button) before generating.";
    return null;
}

/** POST one story to /generate_one_story. */
async function fetchOneStoryGeneration(storyLabel, opts, reset, skipGlobalUpdate) {
    const response = await fetch("/generate_one_story", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
            model_provider: opts.modelProvider,
            project_name: opts.projectName,
            story_label: storyLabel,
            scenario: opts.scenario,
            code: opts.code,
            context: opts.context,
            prompt: opts.prompt,
            reset: !!reset,
            skip_global_update: !!skipGlobalUpdate,
            target_overrides: generationTargetOverrides,
        }),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok || data.error) {
        throw new Error(data.message || data.error || `Request failed (${response.status})`);
    }
    if (!data.message || String(data.message).trim() === "") {
        throw new Error(`Empty output for ${storyLabel}`);
    }
    return data;
}

/** Sync combined multi-story output to the server for export endpoints. */
async function finalizeGenerationOutput(blocks, projectName) {
    const response = await fetch("/generation/finalize", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
            project_name: projectName,
            blocks,
        }),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok || data.error) {
        throw new Error(data.message || data.error || "Failed to finalize generation output.");
    }
    return data;
}

/** Join successful story outputs in original selection order. */
function buildOrderedGenerationOutput(results) {
    const parts = [];
    for (const entry of results) {
        if (entry && entry.ok && entry.message) {
            parts.push(entry.message);
        }
    }
    return parts.join("\n");
}

/** Labels of stories currently being generated (for progress display). */
function getActiveGenerationLabels(storyLabels, results, inFlightLabels) {
    if (inFlightLabels.length) {
        return inFlightLabels.slice(0, 3).join(", ");
    }
    for (let i = 0; i < results.length; i++) {
        if (!results[i]) {
            return storyLabels[i] || "";
        }
    }
    return storyLabels[storyLabels.length - 1] || "";
}

/** Sleep for polling generation batch status. */
function sleep(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms));
}

/** Start server-side parallel batch and poll until complete. */
async function runBatchParallelGeneration(storyLabels, outputBox, opts) {
    const startResp = await fetch("/generation/batch/start", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
            project_name: opts.projectName,
            model_provider: opts.modelProvider,
            story_labels: storyLabels,
            scenario: opts.scenario,
            code: opts.code,
            context: opts.context,
            prompt: opts.prompt,
        }),
    });
    const startData = await startResp.json().catch(() => ({}));
    if (!startResp.ok || startData.error) {
        throw new Error(startData.message || startData.error || `Batch start failed (${startResp.status})`);
    }

    const jobId = startData.job_id;
    const total = startData.total || storyLabels.length;
    const concurrency = startData.concurrency || GENERATION_CONCURRENCY;
    const failures = [];

    while (true) {
        const statusResp = await fetch(`/generation/batch/${encodeURIComponent(jobId)}`);
        const status = await statusResp.json().catch(() => ({}));
        if (!statusResp.ok || status.error) {
            throw new Error(status.message || status.error || "Failed to read generation progress.");
        }

        const completed = status.completed || 0;
        const inFlight = status.in_flight || [];
        const runningCount = status.running_count ?? inFlight.length;
        const results = status.results || [];

        outputBox.value = buildOrderedGenerationOutput(results);
        outputBox.scrollTop = outputBox.scrollHeight;

        const activeLabel = inFlight.length
            ? inFlight.slice(0, concurrency).join(", ")
            : (storyLabels[completed] || storyLabels[total - 1] || "");

        showGenerationProgress(completed, total, activeLabel, {
            parallel: true,
            inFlight: runningCount,
        });

        if (status.status === "done" || status.status === "error") {
            (status.errors || []).forEach((err) => {
                failures.push({ label: err.label || "Story", error: err.error || "Unknown error" });
            });
            results.forEach((entry, idx) => {
                if (entry && !entry.ok) {
                    failures.push({
                        label: entry.label || storyLabels[idx] || "Story",
                        error: entry.error || "Generation failed",
                    });
                }
            });

            const successfulBlocks = results
                .filter((entry) => entry && entry.ok && entry.message)
                .map((entry) => entry.message);

            if (!successfulBlocks.length) {
                throw new Error(failures[0]?.error || "All story generations failed.");
            }

            return { results, successfulBlocks, failures, total };
        }

        await sleep(500);
    }
}

/** Generates stories via server process pool (true parallel LLM calls). */
async function runParallelGeneration(storyLabels, outputBox) {
    const opts = getGenerationOptions();
    const err = validateGenerationOptions(opts);
    if (err) {
        showAlert(err);
        return;
    }
    if (!storyLabels.length) {
        showAlert("Please select at least one user story.");
        return;
    }
    if (generationInProgress) {
        showAlert("Generation already in progress. Please wait.");
        return;
    }

    const total = storyLabels.length;
    generationInProgress = true;
    switchAppTab("generation");
    outputBox.value = "";
    await loadReusePreview(true);
    showGenerationProgress(0, total, storyLabels[0], { parallel: true, inFlight: 0 });
    startSpinner();

    try {
        const { results, successfulBlocks, failures, total: batchTotal } =
            await runBatchParallelGeneration(storyLabels, outputBox, opts);

        const combined = buildOrderedGenerationOutput(results);
        displayGenerationOutput(combined);
        hide_displayExportButton("display");
        enableReviewChangesButton(true);
        showGenerationProgress(batchTotal, batchTotal, storyLabels[batchTotal - 1], {
            parallel: true,
            inFlight: 0,
        });

        if (failures.length) {
            const detail = failures
                .slice(0, 5)
                .map((f) => `${f.label}: ${f.error}`)
                .join("\n");
            const suffix = failures.length > 5 ? `\n…and ${failures.length - 5} more.` : "";
            showAlert(`${successfulBlocks.length}/${batchTotal} stories generated.\n\nFailed:\n${detail}${suffix}`);
        }
    } catch (error) {
        console.error("Error generating scenarios:", error);
        showAlert(error.message || "Failed to generate scenarios.");
    } finally {
        generationInProgress = false;
        hideGenerationProgress();
        endSpinner();
    }
}

/** POST single inline story content to /single_scenarios. */
async function fetchSingleStoryGeneration(content, opts) {
    const response = await fetch("/single_scenarios", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
            model_provider: opts.modelProvider,
            project_name: opts.projectName,
            content,
            scenario: opts.scenario,
            code: opts.code,
            context: opts.context,
            prompt: opts.prompt,
            target_overrides: generationTargetOverrides,
        }),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok || data.error) {
        throw new Error(data.message || data.error || `Request failed (${response.status})`);
    }
    if (!data.message || String(data.message).trim() === "") {
        throw new Error("Generation completed but returned empty output.");
    }
    return data;
}

/** Posts selected multi-story checkboxes to generate scenarios and code. */
async function getSelectedStories() {
    const checkboxes = document.querySelectorAll("#editableDiv .story-list-item input[type='checkbox']");
    const storynames = document.querySelectorAll("#editableDiv .story-label");
    const selectedStories = [];

    checkboxes.forEach((checkbox, index) => {
        if (checkbox.checked && storynames[index]) {
            selectedStories.push(storynames[index].textContent);
        }
    });

    const outputBox = document.getElementById("rightTextBox");
    await runParallelGeneration(selectedStories, outputBox);
}

/** Generates BDD scenarios for single or multi story mode. */
async function generateScenarios() {
    const selectedValue = document.querySelector('input[name="rdOptions"]:checked')?.value;
    if (selectedValue === 'SingleStory') {
        const content = document.getElementById("editableDiv")?.innerText?.trim();
        const outputBox = document.getElementById("rightTextBox");
        const opts = getGenerationOptions();
        const err = validateGenerationOptions(opts);

        if (err) {
            showAlert(err);
            return;
        }
        if (!content) {
            showAlert("Please fetch a story first.");
            return;
        }
        if (generationInProgress) {
            showAlert("Generation already in progress. Please wait.");
            return;
        }

        generationInProgress = true;
        switchAppTab("generation");
        outputBox.value = "";
        await loadReusePreview(true);
        showGenerationProgress(0, 1, "Single story");
        startSpinner();

        try {
            showGenerationProgress(0, 1, content.split("\n")[0] || "Single story");
            const data = await fetchSingleStoryGeneration(content, opts);
            outputBox.value = data.message;
            showGenerationProgress(1, 1, content.split("\n")[0] || "Single story");
            displayGenerationOutput(data.message);
            hide_displayExportButton("display");
            enableReviewChangesButton(true);
        } catch (error) {
            console.error('Error generating scenarios:', error);
            outputBox.value = "";
            showAlert(error.message || 'Failed to generate scenarios.');
        } finally {
            generationInProgress = false;
            hideGenerationProgress();
            endSpinner();
        }
    } else {
        await getSelectedStories();
    }
}

// --- Impact analysis ---

/** Updates the impact analysis progress bar. */
function showImpactProgress(step, detail) {
    const panel = document.getElementById("impactProgressPanel");
    const label = document.getElementById("impactProgressLabel");
    const bar = document.getElementById("impactProgressBar");
    const detailEl = document.getElementById("impactProgressDetail");
    const pctEl = document.getElementById("impactProgressPercent");
    const steps = [
        { pct: 15, text: "Fetching user stories from Jira…" },
        { pct: 45, text: "Matching automation test cases…" },
        { pct: 75, text: "Running AI impact analysis…" },
        { pct: 100, text: "Analysis complete" },
    ];
    const current = steps[Math.min(step, steps.length - 1)];
    const statusText = (detail && !String(detail).startsWith("JQL:"))
        ? detail
        : current.text;

    if (panel) panel.hidden = false;
    if (label) label.innerHTML = `<i class="bi bi-search"></i> ${statusText}`;
    if (bar) bar.style.width = `${current.pct}%`;
    if (pctEl) pctEl.textContent = `${current.pct}%`;
    if (detailEl) {
        detailEl.textContent = (detail && String(detail).startsWith("JQL:")) ? detail : "";
    }
    const overlayText = document.getElementById("overlayProgressText");
    if (overlayText) overlayText.textContent = statusText;
}

/** Hides the impact analysis progress bar. */
function hideImpactProgress() {
    const panel = document.getElementById("impactProgressPanel");
    const bar = document.getElementById("impactProgressBar");
    if (panel) panel.hidden = true;
    if (bar) bar.style.width = "0%";
}

/** Loads JQL and story count from the server for the active project. */
async function loadImpactPreview() {
    const projectName = getActiveProjectName();
    const jqlEl = document.getElementById("impact-jql-query");
    const countEl = document.getElementById("impact-story-count");

    if (!projectName) {
        if (countEl) countEl.textContent = "Select a project in Settings.";
        return;
    }

    if (countEl) countEl.textContent = "Loading stories from Jira…";

    try {
        const resp = await fetch(`/impact/preview?project_name=${encodeURIComponent(projectName)}`);
        const data = await resp.json();
        if (!resp.ok || data.error) {
            throw new Error(data.message || "Failed to load JQL preview");
        }
        if (jqlEl && !jqlEl.dataset.userEdited) {
            jqlEl.value = data.jql_query || "";
        }
        if (countEl) {
            const cap = data.jira_fetch_cap || 500;
            let msg = `${data.story_count ?? 0} user stories in scope (from Jira)`;
            if ((data.story_count ?? 0) >= cap) {
                msg += ` — Jira fetch limit is ${cap}; narrow JQL if stories are missing`;
            }
            countEl.textContent = msg;
        }
    } catch (err) {
        if (countEl) countEl.textContent = err.message || "Could not load Jira story count.";
    }
}

/** Fetch with optional timeout (ms). Throws on timeout or network error. */
async function fetchWithTimeout(url, options = {}, timeoutMs = 180000) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    try {
        return await fetch(url, { ...options, signal: controller.signal });
    } catch (err) {
        if (err.name === "AbortError") {
            throw new Error("Request timed out. Try a narrower JQL query or shorter defect text.");
        }
        throw err;
    } finally {
        clearTimeout(timer);
    }
}

/** Sends defect + JQL to the server and fills the impact analysis report. */
async function impactAnalysisModelGenerate() {
    const contentEl = document.getElementById("impact-text-content");
    const reportEl = document.getElementById("impact-text-defect");
    const jqlEl = document.getElementById("impact-jql-query");
    const btn = document.getElementById("btnImpactAnalyse");
    const opts = getGenerationOptions();

    if (!contentEl || !reportEl) {
        showAlert("Missing required form elements.");
        return;
    }

    const content = contentEl.value.trim();
    const jqlQuery = jqlEl?.value?.trim() || "";

    const err = validateGenerationOptions(opts);
    if (err) {
        showAlert(err);
        return;
    }
    if (!content) {
        showAlert("Please describe the defect.");
        return;
    }
    if (!jqlQuery) {
        showAlert("JQL query is empty. Set it in Settings or enter a query above.");
        return;
    }

    if (generationInProgress) {
        showAlert("Another operation is in progress. Please wait.");
        return;
    }

    generationInProgress = true;
    if (btn) btn.disabled = true;
    reportEl.value = "";
    showImpactProgress(0, jqlQuery);
    startSpinner("Fetching user stories and running impact analysis…");

    let progressTimer = null;
    let statusTimer = null;
    let statusStep = 0;
    const statusMessages = [
        "Fetching user stories from Jira…",
        "Matching automation test cases…",
        "Running AI impact analysis (typically 30–90 seconds)…",
    ];

    try {
        progressTimer = setInterval(() => {
            const bar = document.getElementById("impactProgressBar");
            if (!bar) return;
            const w = parseFloat(bar.style.width) || 15;
            if (w < 85) bar.style.width = `${Math.min(w + 1.5, 85)}%`;
        }, 600);

        statusTimer = setInterval(() => {
            statusStep = Math.min(statusStep + 1, statusMessages.length - 1);
            showImpactProgress(statusStep, statusMessages[statusStep]);
        }, 12000);

        showImpactProgress(0, `JQL: ${jqlQuery}`);

        const response = await fetchWithTimeout("/analyze_defect", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                model_provider: opts.modelProvider,
                project_name: opts.projectName,
                content,
                jql_query: jqlQuery,
            }),
        }, 180000);

        showImpactProgress(2, "Processing AI recommendations…");

        const payload = await response.json().catch(() => ({}));
        if (!response.ok || payload.error) {
            throw new Error(payload.message || `Request failed (${response.status})`);
        }

        showImpactProgress(3, payload.meta
            ? `Fetched ${payload.meta.stories_total} stories · detailed mapping for top ${payload.meta.stories_detailed} · ${payload.meta.stories_with_tests} with linked tests`
            : "Done");

        reportEl.value = typeof payload.message === "string"
            ? payload.message
            : JSON.stringify(payload.message, null, 2);
        switchAppTab("impact");
        reportEl.scrollIntoView({ behavior: "smooth", block: "nearest" });
    } catch (error) {
        console.error("Impact analysis failed:", error);
        showAlert(error.message || "Failed to run impact analysis.");
    } finally {
        if (progressTimer) clearInterval(progressTimer);
        if (statusTimer) clearInterval(statusTimer);
        generationInProgress = false;
        if (btn) btn.disabled = false;
        setTimeout(hideImpactProgress, 1200);
        endSpinner();
    }
}

// --- Generation UI state ---

/** Updates story button label and clears content when single/multi mode changes. */
function updateButtons() {
    let selectedValue = document.querySelector('input[name="rdOptions"]:checked')?.value;

    if(selectedValue==='SingleStory'){
        document.getElementById("btnUserStory").textContent = "Get User Story"
        document.getElementById("txtStoryID").disabled = false;
        refreshContent()
    }
    else{
         document.getElementById("btnUserStory").textContent = "Get All User Stories"
         document.getElementById("txtStoryID").disabled = false;
         refreshContent()

    }
}

/** Clears story list, output text, and export controls. */
function refreshContent() {
    document.getElementById("editableDiv").innerHTML = "";
    showStoryCheckAll(false);
    document.getElementById("rightTextBox").value = "";
    document.getElementById("codebox").checked = false;
    document.getElementById("txtStoryID").value = "";
    hide_displayExportButton("hide");
    hideGenerationProgress();
    pendingFrameworkChanges = null;
    generationTargetOverrides = { feature: "", stepDef: "", pageObject: "" };
    reviewTargetOverrides = { feature: "", stepDef: "", pageObject: "" };
    enableReviewChangesButton(false);
    const reusePanel = document.getElementById("reusePreviewPanel");
    if (reusePanel) reusePanel.hidden = true;
}

/** Clears generation panel fields via refreshContent. */
function clearGenerationValues() {
    refreshContent();
}

// --- App navigation & modals ---

/** Switches the active main app tab panel and nav button. */
function switchAppTab(tabId) {
    document.querySelectorAll('.app-tab-panel').forEach(p => p.classList.remove('active'));
    document.querySelectorAll('.app-nav-tab').forEach(t => t.classList.remove('active'));
    document.getElementById('tab-panel-' + tabId)?.classList.add('active');
    document.getElementById('tab-btn-' + tabId)?.classList.add('active');
    if (tabId === 'impact') {
        loadImpactPreview();
    }
}

/** Opens the Impact Analysis tab. */
function openImpactAnalysis() {
    switchAppTab('impact');
}

/** Opens the project settings modal. */
function openSettingModal() {
    document.getElementById("settingModal").style.display = "block";
    refreshFrameworkTypeOptions();
}

/** Closes the project settings modal. */
function closeSettingModal() {
   document.getElementById("settingModal").style.display = "none";
}

// --- Context & prompts ---

const DEFAULT_CONTEXT = "You are an expert Test Automation Engineer with strong BDD and framework design skills.";
const DEFAULT_PROMPT = `Create BDD scenario outlines with Examples for the user story. Keep scenarios clear, concise, and free of duplicates.

Use this structure:
Feature: [Feature Name]
  Short description of the feature.

Scenario Outline: [Scenario Name]
  Given [precondition]
  When [action]
  Then [expected result]

Examples:
  | parameter_1 | parameter_2 |
  | value_1     | value_2     |

Cover positive, negative, and boundary cases from the acceptance criteria.`;

const PROMPT_TEMPLATES = {
    bdd: DEFAULT_PROMPT,
    "bdd-code": `Generate complete BDD automation for the user story:
1. Gherkin Feature file with Scenario Outlines and Examples
2. Step definition code matching the existing framework style
3. Page object classes for UI interactions

Reuse existing steps where possible. Cover all acceptance criteria.`,
    manual: `Create manual functional test cases for the user story.

For each test case include:
- Test Case ID and title
- Preconditions
- Steps (numbered)
- Expected result

Cover positive, negative, and edge cases. Do not generate automation code.`,
};

/** Returns the localStorage key for context/prompt scoped to the active project. */
function contextStorageKey() {
    const project = getActiveProjectName() || "default";
    return `genai_context_prompt_${project}`;
}

/** Updates character count labels for context and prompt textareas. */
function updateContextCharCounts() {
    const ctx = document.getElementById("txtcontext");
    const prm = document.getElementById("txtPrompt");
    const ctxCount = document.getElementById("contextCharCount");
    const prmCount = document.getElementById("promptCharCount");
    if (ctxCount && ctx) ctxCount.textContent = `${ctx.value.length} chars`;
    if (prmCount && prm) prmCount.textContent = `${prm.value.length} chars`;
}

/** Loads context and prompt from server, localStorage, or defaults into the modal fields. */
async function loadContextPromptFromStorage() {
    const ctxEl = document.getElementById("txtcontext");
    const prmEl = document.getElementById("txtPrompt");
    if (!ctxEl || !prmEl) return;

    const projectName = getActiveProjectName();
    let serverContext = window.SERVER_CONTEXT_PROMPT || null;

    if (projectName) {
        try {
            const resp = await fetch(`/context-prompt?project_name=${encodeURIComponent(projectName)}`);
            if (resp.ok) {
                const data = await resp.json();
                if (data.context || data.prompt) {
                    serverContext = data;
                }
            }
        } catch {
            /* use embedded or local defaults */
        }
    }

    if (serverContext?.context) {
        ctxEl.value = serverContext.context;
        prmEl.value = serverContext.prompt || DEFAULT_PROMPT;
    } else {
        try {
            const saved = JSON.parse(localStorage.getItem(contextStorageKey()) || "null");
            if (saved?.context) {
                ctxEl.value = saved.context;
                prmEl.value = saved.prompt || DEFAULT_PROMPT;
            } else {
                ctxEl.value = DEFAULT_CONTEXT;
                prmEl.value = DEFAULT_PROMPT;
            }
        } catch {
            ctxEl.value = DEFAULT_CONTEXT;
            prmEl.value = DEFAULT_PROMPT;
        }
    }
    updateContextCharCounts();
}

/** Opens the context and prompt configuration modal. */
async function openContextModal() {
    await loadContextPromptFromStorage();
    document.getElementById("contextModal").style.display = "block";
}

/** Closes the context and prompt configuration modal. */
function closeContextModal() {
    document.getElementById("contextModal").style.display = "none";
}

/** Clears context and prompt fields in the modal. */
function clearContextFields() {
    document.getElementById("txtcontext").value = "";
    document.getElementById("txtPrompt").value = "";
    updateContextCharCounts();
}

/** Resets context and prompt fields to built-in defaults. */
function resetContextDefaults() {
    document.getElementById("txtcontext").value = DEFAULT_CONTEXT;
    document.getElementById("txtPrompt").value = DEFAULT_PROMPT;
    updateContextCharCounts();
}

/** Applies a named prompt template to the prompt textarea. */
function applyPromptTemplate(key) {
    const template = PROMPT_TEMPLATES[key];
    if (template) {
        document.getElementById("txtPrompt").value = template;
        updateContextCharCounts();
    }
}

/** Validates and saves context/prompt to localStorage and the server. */
async function saveContextModal() {
    const context = document.getElementById("txtcontext").value.trim();
    const prompt = document.getElementById("txtPrompt").value.trim();

    if (!context) {
        showAlert("Context cannot be empty. Describe the AI role.");
        return;
    }
    if (!prompt) {
        showAlert("Prompt cannot be empty. Add generation instructions.");
        return;
    }

    try {
        localStorage.setItem(contextStorageKey(), JSON.stringify({ context, prompt }));
        const response = await fetch("/saveContext", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                project_name: getActiveProjectName(),
                context,
                prompt,
            }),
        });
        const result = await response.json();
        showAlert(result.message || "Context and prompt saved.");
        closeContextModal();
    } catch {
        showAlert("Saved locally. Server sync unavailable.");
        closeContextModal();
    }
}

// --- Spinner ---

/** Shows the loading overlay spinner. */
function startSpinner(message) {
    const overlay = document.getElementById("overlay");
    const overlayText = document.getElementById("overlayProgressText");
    if (overlay) overlay.style.display = 'flex';
    if (overlayText && message) overlayText.textContent = message;
}

/** Hides the loading overlay spinner after a short delay. */
function endSpinner() {
    setTimeout(function() {
        var overlay = document.getElementById("overlay");
        if (overlay) overlay.style.display = 'none';
    }, 100);
}

// --- Export ---

/** Saves generated output to the local filesystem for the active project. */
async function saveto_local() {
  const el = document.getElementById('projectSelect');
  const projectName = el && el.value ? el.value.trim() : '';

  if (!projectName) {
    showAlert('Please select a project.');
    return;
  }

  try {
    const resp = await fetch('/saveto_local', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ project_name: projectName })
    });

    let data = {};
    try { data = await resp.json(); } catch { /* ignore */ }

    if (!resp.ok) {
      const msg = data?.message || `Request failed (${resp.status})`;
      showAlert(msg);
      return;
    }

    showAlert(data.message || 'Successfully saved to local directory.');
  } catch (err) {
    console.error(err);
    showAlert('Network error. Please try again.');
  }
}

/** Saves generated output to GitHub for the active project. */
async function saveto_github() {
    const el = document.getElementById('projectSelect');
    const projectName = el && el.value ? el.value.trim() : '';
    if (!projectName) {
        showAlert('Please select a project.');
        return;
    }
    const response = await fetch('/savetogithub', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ project_name: projectName })
    });
    const result = await response.json();
    showAlert(result.message || result.error);
}

/** Displays a message in a browser alert dialog. */
function showAlert(message) {
    alert(message);
}

// --- Project settings ---

/** Clears all project settings input fields for a new project. */
function clearSettingsFields() {
    document.getElementById("jira_url").value = "";
    document.getElementById("jira_email").value = "";
    document.getElementById("api_key").value = "";
    document.getElementById("jira_query").value = "";
    document.getElementById("azureEndpoint").value = "";
    document.getElementById("azureVersion").value = "";
      document.getElementById("azureModel").value = "";
    document.getElementById("azureApiKey").value = "";
     document.getElementById("openAIModel").value = "";
      document.getElementById("azureModel").value = "";
    document.getElementById("openAIApiKey").value = "";
      document.getElementById("geminiApiKey").value = "";
    document.getElementById("geminiModel").value = "";
    document.getElementById("github_token").value = "";
    document.getElementById("github_owner").value = "";
    document.getElementById("repository_name").value = "";
    document.getElementById("output_path").value = "";
    document.getElementById("framework_enabled").checked = false;
    document.getElementById("framework_type").value = "cucumber-java-selenium";
    document.getElementById("framework_repo_path").value = "";
    document.getElementById("framework_reuse_steps").checked = true;
    document.getElementById("framework_custom_context").value = "";
    const discoveredInfo = document.getElementById("frameworkDiscoveredInfo");
    if (discoveredInfo) discoveredInfo.textContent = "";
}

/** Prompts for a new project name and adds it to the project dropdown. */
function addProjectToDropdown() {
    let newProject = prompt("Enter new project name:");
    if (newProject) {
        let select = document.getElementById("projectSelect");

        let exists = Array.from(select.options).some(option => option.value === newProject);
        if (exists) {
            alert("Project name already exists.");
            select.value = newProject;
            onProjectDropdownChange();
            return;
        }

        let option = document.createElement("option");
        option.value = newProject;
        option.text = newProject;
        select.add(option);

        select.value = newProject;
        clearSettingsFields();
    }
}

/** Reloads the page with the selected project query param and clears generation UI. */
function onProjectDropdownChange() {
    const projectName = document.getElementById('projectSelect').value;
    window.location.search = `?project=${encodeURIComponent(projectName)}`;
    refreshContent();
}

/** Persists Jira, LLM, GitHub, and framework settings for the selected project. */
async function saveSettingsModal() {
    const projectName = document.getElementById("projectSelect").value;
    const llmSelect = document.getElementById("llmSelect").value;
    const frameworkPayload = getFrameworkSettingsPayload();
    let data;

    if (llmSelect.toLowerCase().includes("azure")){
        data = {
            project_name: projectName,
            jiraurl: document.getElementById("jira_url").value,
            jiraemail: document.getElementById("jira_email").value,
            apikey: document.getElementById("api_key").value,
            jiraquery: document.getElementById("jira_query").value,
            azureendpoint: document.getElementById("azureEndpoint").value,
            azureversion: document.getElementById("azureVersion").value,
            azuremodel: document.getElementById("azureModel").value,
            azureapikey: document.getElementById("azureApiKey").value,
            githubtoken: document.getElementById("github_token").value,
            githubowner: document.getElementById("github_owner").value,
            repositoryname: document.getElementById("repository_name").value,
            outputpath: document.getElementById("output_path").value,
            ...frameworkPayload,
        };
    } else if(llmSelect.toLowerCase().includes("openai")){
        data = {
            project_name: projectName,
            jiraurl: document.getElementById("jira_url").value,
            jiraemail: document.getElementById("jira_email").value,
            apikey: document.getElementById("api_key").value,
            jiraquery: document.getElementById("jira_query").value,
            openaiendpoint: document.getElementById("openAIEndpoint").value,
            openaimodel: document.getElementById("openAIModel").value,
            openaiapikey: document.getElementById("openAIApiKey").value,
            githubtoken: document.getElementById("github_token").value,
            githubowner: document.getElementById("github_owner").value,
            repositoryname: document.getElementById("repository_name").value,
            outputpath: document.getElementById("output_path").value,
            ...frameworkPayload,
        };

     } else{
        data = {
            project_name: projectName,
            jiraurl: document.getElementById("jira_url").value,
            jiraemail: document.getElementById("jira_email").value,
            apikey: document.getElementById("api_key").value,
            jiraquery: document.getElementById("jira_query").value,
            geminimodel: document.getElementById("geminiModel").value,
            geminiapikey: document.getElementById("geminiApiKey").value,
            githubtoken: document.getElementById("github_token").value,
            githubowner: document.getElementById("github_owner").value,
            repositoryname: document.getElementById("repository_name").value,
            outputpath: document.getElementById("output_path").value,
            ...frameworkPayload,
    };

    }

    try {
        const response = await fetch("/save_settings", {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify(data)
        });
        const result = await response.json();
        alert(result.message);
        closeSettingModal();
        await loadFrameworkStatus();
    } catch (error) {
        console.error("Error saving settings:", error);
        alert("Error saving settings");
    }
}

/** Shows the LLM provider-specific settings fields for the selected provider. */
function toggleLLMFields() {
  const llm = document.getElementById("llmSelect").value;

  document.getElementById("azureFields").style.display = llm === "Azure" ? "block" : "none";
  document.getElementById("geminiFields").style.display = llm === "Gemini" ? "block" : "none";
  document.getElementById("openAIFields").style.display = llm === "OpenAI" ? "block" : "none";

  refreshContent();
}

// --- Framework change review ---

/** Fetches a change plan from generated content and opens the review modal. */
async function previewFrameworkChanges() {
    const projectName = document.getElementById("projectSelect")?.value;
    const content = document.getElementById("rightTextBox")?.value?.trim();
    const storyHint = getSelectedStoryTextForReuse()
        || document.getElementById("editableDiv")?.innerText?.trim()
        || document.getElementById("txtStoryID")?.value?.trim() || "";

    if (!content) {
        showAlert("Generate test content first before reviewing changes.");
        return;
    }

    reviewTargetOverrides = {
        feature: generationTargetOverrides.feature || "",
        stepDef: generationTargetOverrides.stepDef || "",
        pageObject: generationTargetOverrides.pageObject || "",
    };

    startSpinner("Analyzing framework changes…");
    try {
        const resp = await fetch("/framework/preview-changes", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                project_name: projectName,
                content,
                story_hint: storyHint,
                target_overrides: reviewTargetOverrides,
            }),
        });
        const data = await resp.json();
        if (!resp.ok || data.error) {
            showAlert(data.error || "Failed to preview changes.");
            return;
        }

        pendingFrameworkChanges = data;
        renderChangesPreview(data);
        await loadFrameworkHistory();
        document.getElementById("changesReviewModal").style.display = "block";
    } catch (err) {
        console.error(err);
        showAlert("Failed to analyze framework changes.");
    } finally {
        endSpinner();
    }
}

/** Escapes HTML special characters for safe insertion into the DOM. */
function escapeHtml(text) {
    return String(text)
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;");
}

/** Converts unified diff text into an HTML table for display. */
function renderDiffHtml(diffText) {
    if (!diffText || !diffText.trim()) {
        return '<div class="diff-empty">No diff available</div>';
    }

    const lines = diffText.split("\n");
    let html = '<div class="diff-view"><table class="diff-table"><tbody>';
    let lineNum = 0;

    lines.forEach((line) => {
        let rowClass = "diff-context";
        let sign = " ";
        let content = line;

        if (line.startsWith("+++") || line.startsWith("---")) {
            rowClass = "diff-file-header";
            sign = line.charAt(0);
            content = line.slice(1);
        } else if (line.startsWith("@@")) {
            rowClass = "diff-hunk-header";
            sign = "@";
            content = line;
        } else if (line.startsWith("+")) {
            rowClass = "diff-add";
            sign = "+";
            content = line.slice(1);
            lineNum += 1;
        } else if (line.startsWith("-")) {
            rowClass = "diff-remove";
            sign = "-";
            content = line.slice(1);
        } else if (line.startsWith(" ")) {
            sign = " ";
            content = line.slice(1);
            lineNum += 1;
        } else if (line) {
            content = line;
            lineNum += 1;
        }

        const gutter = rowClass === "diff-add" || rowClass === "diff-context"
            ? String(lineNum)
            : "";

        html += `<tr class="${rowClass}">
            <td class="diff-gutter">${escapeHtml(gutter)}</td>
            <td class="diff-sign">${escapeHtml(sign)}</td>
            <td class="diff-line">${escapeHtml(content)}</td>
        </tr>`;
    });

    html += "</tbody></table></div>";
    return html;
}

/** Returns framework file changes that are not rejected in the review UI. */
function getAcceptedChanges() {
    if (!pendingFrameworkChanges?.changes?.length) return [];
    return pendingFrameworkChanges.changes.filter(
        (c) => c.reviewStatus !== "rejected" && c.action !== "unchanged" && !c.skipApply
    );
}

/** Updates accept/reject counts and enables apply/PR buttons in the review modal. */
function updateChangesSelectionUI() {
    const changes = pendingFrameworkChanges?.changes || [];
    const accepted = changes.filter((c) => c.reviewStatus !== "rejected");
    const rejected = changes.length - accepted.length;

    const selectionEl = document.getElementById("changesSelectionSummary");
    if (selectionEl) {
        selectionEl.textContent = changes.length
            ? `${accepted.length} accepted · ${rejected} rejected`
            : "";
    }

    const applyBtn = document.getElementById("btnApplySelectedChanges");
    const prBtn = document.getElementById("btnRaiseSelectedPR");
    if (applyBtn) {
        applyBtn.textContent = accepted.length
            ? `Apply Selected (${accepted.length})`
            : "Apply Selected";
        applyBtn.disabled = accepted.length === 0;
    }
    if (prBtn) {
        prBtn.textContent = accepted.length
            ? `Raise PR (${accepted.length})`
            : "Raise PR (Selected)";
        prBtn.disabled = accepted.length === 0;
    }
}

/** Sets accept or reject status on a single change by index. */
function setChangeStatus(idx, status) {
    if (!pendingFrameworkChanges?.changes?.[idx]) return;
    pendingFrameworkChanges.changes[idx].reviewStatus = status;
    renderChangesPreview(pendingFrameworkChanges);
}

/** Sets accept or reject status on all pending framework changes. */
function setAllChangeStatus(status) {
    if (!pendingFrameworkChanges?.changes?.length) return;
    pendingFrameworkChanges.changes.forEach((change) => {
        change.reviewStatus = status;
    });
    renderChangesPreview(pendingFrameworkChanges);
}

/** Renders the framework change preview list with diffs and action buttons. */
function renderChangesPreview(plan) {
    const summaryEl = document.getElementById("changesSummary");
    const listEl = document.getElementById("changesFileList");
    const s = plan.summary || {};

    const pa = plan.parsedArtifacts || {};
    const parsedNote = [pa.feature && "feature", pa.stepDef && "steps", pa.pageObject && "page object"]
        .filter(Boolean).join(", ");
    let summaryText = plan.totalFiles
        ? `Story ${plan.storyKey}: ${s.create || 0} new file(s), ${s.update || 0} update(s)`
        : "No file changes detected. Enable Code checkbox and sync framework first.";
    if (s.unchanged) {
        summaryText += `, ${s.unchanged} unchanged (review only)`;
    }
    if (parsedNote && !plan.totalFiles) {
        summaryText += ` — parsed: ${parsedNote}`;
    }
    summaryEl.textContent = summaryText;

    listEl.innerHTML = "";
    (plan.changes || []).forEach((change, idx) => {
        if (!change.reviewStatus) {
            change.reviewStatus = "accepted";
        }

        const status = change.reviewStatus;
        const item = document.createElement("div");
        item.className = `change-file-item status-${status}`;

        const header = document.createElement("div");
        header.className = "change-file-header";

        const headerMain = document.createElement("div");
        headerMain.className = "change-file-header-main";
        const artifactLabel = (change.artifactType || "")
            .replace("stepDef", "step def")
            .replace("pageObject", "page object");
        const pathSelectId = `reviewTarget_${idx}`;
        headerMain.innerHTML = `
            <span class="change-action-badge ${change.action}">${change.action}</span>
            ${artifactLabel ? `<span class="change-artifact-type">${escapeHtml(artifactLabel)}</span>` : ""}
            <select id="${pathSelectId}" class="change-target-override" data-artifact="${escapeHtml(change.artifactType || "")}" title="Override target file"></select>
            ${change.mergeReason ? `<span class="change-merge-reason" title="${escapeHtml(change.mergeReason)}">↳ ${escapeHtml(change.mergeReason)}</span>` : ""}
            <span class="change-file-stats">
                <span class="stat-add">+${change.linesAdded || 0}</span>
                <span> / </span>
                <span class="stat-remove">-${change.linesRemoved || 0}</span>
            </span>
        `;
        headerMain.onclick = () => {
            if (status === "rejected") return;
            item.querySelector(".change-file-diff")?.classList.toggle("open");
        };

        const actions = document.createElement("div");
        actions.className = "change-file-actions";

        const isUnchanged = change.action === "unchanged" || change.skipApply;
        const acceptBtn = document.createElement("button");
        acceptBtn.type = "button";
        acceptBtn.className = `change-btn accept${status === "accepted" ? " active" : ""}`;
        acceptBtn.textContent = "Accept";
        acceptBtn.disabled = isUnchanged;
        acceptBtn.title = isUnchanged ? "No file change to apply — review generated output only" : "";
        acceptBtn.onclick = (e) => {
            e.stopPropagation();
            if (!isUnchanged) setChangeStatus(idx, "accepted");
        };

        const rejectBtn = document.createElement("button");
        rejectBtn.type = "button";
        rejectBtn.className = `change-btn reject${status === "rejected" ? " active" : ""}`;
        rejectBtn.textContent = "Reject";
        rejectBtn.onclick = (e) => {
            e.stopPropagation();
            setChangeStatus(idx, "rejected");
        };

        const statusBadge = document.createElement("span");
        statusBadge.className = `change-status-badge ${status}`;
        statusBadge.textContent = status;

        actions.appendChild(acceptBtn);
        actions.appendChild(rejectBtn);
        actions.appendChild(statusBadge);

        header.appendChild(headerMain);
        header.appendChild(actions);

        const pathSelect = item.querySelector(`#${pathSelectId}`);
        if (pathSelect && change.artifactType) {
            populateTargetSelect(
                pathSelect,
                change.artifactType,
                reviewTargetOverrides[change.artifactType] || change.path || ""
            );
            pathSelect.addEventListener("change", (e) => {
                reviewTargetOverrides[change.artifactType] = e.target.value;
                scheduleReviewPreviewRefresh();
            });
        }

        const diffWrap = document.createElement("div");
        diffWrap.className = "change-file-diff" + (idx === 0 && status !== "rejected" ? " open" : "");
        diffWrap.innerHTML = renderDiffHtml(change.diff);

        item.appendChild(header);
        item.appendChild(diffWrap);
        listEl.appendChild(item);
    });

    updateChangesSelectionUI();
}

/** Debounced re-preview after target path override. */
function scheduleReviewPreviewRefresh() {
    if (reviewPreviewDebounce) clearTimeout(reviewPreviewDebounce);
    reviewPreviewDebounce = setTimeout(() => {
        refreshFrameworkPreviewInModal();
    }, 600);
}

/** Re-run preview without closing the review modal. */
async function refreshFrameworkPreviewInModal() {
    const projectName = document.getElementById("projectSelect")?.value;
    const content = document.getElementById("rightTextBox")?.value?.trim();
    const storyHint = getSelectedStoryTextForReuse()
        || document.getElementById("txtStoryID")?.value?.trim() || "";
    if (!content || !projectName) return;

    const summaryEl = document.getElementById("changesSummary");
    if (summaryEl) summaryEl.textContent = "Recalculating changes with new target paths…";

    try {
        const resp = await fetch("/framework/preview-changes", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                project_name: projectName,
                content,
                story_hint: storyHint,
                target_overrides: reviewTargetOverrides,
            }),
        });
        const data = await resp.json();
        if (!resp.ok || data.error) {
            showAlert(data.error || "Failed to refresh preview.");
            return;
        }
        pendingFrameworkChanges = data;
        renderChangesPreview(data);
    } catch (err) {
        console.error(err);
    }
}

/** Closes the framework changes review modal. */
function closeChangesReviewModal() {
    document.getElementById("changesReviewModal").style.display = "none";
}

/** Clears pending framework change preview state and UI after apply or dismiss. */
function clearFrameworkChangesPreview() {
    pendingFrameworkChanges = null;
    const summaryEl = document.getElementById("changesSummary");
    const listEl = document.getElementById("changesFileList");
    const selectionEl = document.getElementById("changesSelectionSummary");
    if (summaryEl) {
        summaryEl.textContent = "Changes applied. Generate again to preview new updates.";
    }
    if (listEl) listEl.innerHTML = "";
    if (selectionEl) selectionEl.textContent = "";
    updateChangesSelectionUI();
}

/** Writes accepted framework file changes to the local framework folder. */
async function applyFrameworkChanges() {
    const accepted = getAcceptedChanges();
    if (!accepted.length) {
        showAlert("No accepted changes to apply. Accept at least one file change.");
        return;
    }

    const projectName = document.getElementById("projectSelect")?.value;
    if (!confirm(`Apply ${accepted.length} accepted file change(s) to the framework folder?`)) {
        return;
    }

    startSpinner("Applying changes to framework…");
    try {
        const resp = await fetch("/framework/apply-changes", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                project_name: projectName,
                storyKey: pendingFrameworkChanges.storyKey,
                changes: accepted.map(c => ({
                    path: c.path,
                    action: c.action,
                    newContent: c.newContent,
                    diff: c.diff,
                })),
            }),
        });
        const data = await resp.json();
        if (!resp.ok || data.error) {
            showAlert(data.error || data.message || "Apply failed.");
            return;
        }
        clearFrameworkChangesPreview();
        closeChangesReviewModal();
        showAlert(data.message || "Changes applied to framework.");
        loadFrameworkStatus();
        loadFrameworkHistory();
    } catch (err) {
        showAlert("Failed to apply changes.");
    } finally {
        endSpinner();
    }
}

/** Creates a GitHub pull request with accepted framework file changes. */
async function raiseFrameworkPR() {
    const accepted = getAcceptedChanges();
    if (!accepted.length) {
        showAlert("No accepted changes to commit. Accept at least one file change.");
        return;
    }

    const projectName = document.getElementById("projectSelect")?.value;
    if (!confirm(`Create a GitHub Pull Request with ${accepted.length} accepted file(s)?`)) {
        return;
    }

    startSpinner();
    try {
        const resp = await fetch("/framework/create-pr", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                project_name: projectName,
                storyKey: pendingFrameworkChanges.storyKey,
                changes: accepted,
            }),
        });
        const data = await resp.json();
        if (!resp.ok || data.error) {
            showAlert(data.error || "Failed to create PR.");
            return;
        }
        clearFrameworkChangesPreview();
        closeChangesReviewModal();
        showAlert(data.message || "Pull request created.");
        if (data.prUrl) {
            window.open(data.prUrl, "_blank");
        }
        loadFrameworkHistory();
    } catch (err) {
        showAlert("Failed to create pull request.");
    } finally {
        endSpinner();
    }
}

/** Loads recent framework sync and change history into the history panel. */
async function loadFrameworkHistory() {
    const projectName = document.getElementById("projectSelect")?.value;
    const listEl = document.getElementById("frameworkHistoryList");
    if (!listEl || !projectName) return;

    try {
        const resp = await fetch(`/framework/history?project_name=${encodeURIComponent(projectName)}`);
        const data = await resp.json();
        const items = data.timeline || [];

        if (!items.length) {
            listEl.innerHTML = "<div class='history-item'>No history yet. Sync framework and apply changes to build history.</div>";
            return;
        }

        listEl.innerHTML = items.slice(0, 10).map(item => {
            const ts = item.timestamp ? new Date(item.timestamp).toLocaleString() : "";
            if (item.type === "sync") {
                return `<div class="history-item">[Sync] ${ts} — ${item.fileCount || 0} files indexed</div>`;
            }
            const prLink = item.prUrl ? `<a href="${item.prUrl}" target="_blank">PR</a>` : "";
            return `<div class="history-item">[${item.action || "change"}] ${ts} — ${item.storyKey || ""} ${item.fileCount || 0} file(s) ${prLink}</div>`;
        }).join("");
    } catch (err) {
        listEl.innerHTML = "";
    }
}

// --- Init ---

/** Binds DOMContentLoaded handlers for LLM fields, search, framework status, and paste. */
document.addEventListener('DOMContentLoaded', () => {
  toggleLLMFields();
  document.getElementById("llmSelect")?.addEventListener("change", toggleLLMFields);
  document.getElementById("txtStoryID")?.addEventListener("input", searchStory);
  loadFrameworkStatus();
  document.getElementById("codebox")?.addEventListener("change", () => loadReusePreview(false));
  previewDiscoveredPaths();
  loadContextPromptFromStorage();
  document.getElementById("txtcontext")?.addEventListener("input", updateContextCharCounts);
  document.getElementById("txtPrompt")?.addEventListener("input", updateContextCharCounts);

  const impactJql = document.getElementById("impact-jql-query");
  if (impactJql) {
    impactJql.addEventListener("input", () => { impactJql.dataset.userEdited = "1"; });
  }

  const editableDiv = document.getElementById('editableDiv');
  if (editableDiv) {
    editableDiv.addEventListener('paste', function (e) {
      e.preventDefault();
      const clipboardData = e.clipboardData || window.clipboardData;
      const htmlData = clipboardData.getData('text/html');
      const textData = clipboardData.getData('text/plain');
      if (htmlData) {
        document.execCommand('insertHTML', false, htmlData);
      } else {
        document.execCommand('insertText', false, textData);
      }
    });
  }
});
