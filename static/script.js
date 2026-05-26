var $j = jQuery.noConflict();
function loadUserStory() {
    let btnInnerText = btnUserStory.innerText;
    if(btnInnerText==="Get User Story"){
        const jiraId = document.getElementById("txtStoryID").value;
        const projectName = document.getElementById('projectSelect').value;
        if (!jiraId) {
            alert("Please enter a valid JIRA ID.");
            return;
        }
        const data = {
        jira_id: jiraId,
        project_name: projectName
    };
        //Spinner html file
        editableDiv.innerText = '';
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
                editableDiv.innerText = data.message;
                endSpinner();
            }
        })
        .catch(error => {
            // console.error('Error fetching User Story:', error);
            alert('Failed to fetch JIRA story.');
        });
}
else{
    editableDiv.innerText = '';
    startSpinner();
    loadMultUserStory()
    
 
}

}

// function function_spinningDisplay() {
//     $j.ajax({
//         url: '/spinner',
//         method: 'GET',
//         success: function(data) {
//             console.log(data); // Check the response data
//             $('#overlay').html(data);
//             $('#overlay').css('display', 'flex');
//         }
//     });
// }

// function function_HideDisplay() {
//     // document.getElementById('overlay').style.display = 'none';
// }
function hide_displayExportButton(name){
    const button=document.getElementById("dropdownMenuButton1")
    if(name=="hide"){
   // document.getElementById("dropdownMenuButton1").style.display = "none";
   button.disabled=true;
    }else{
      //  document.getElementById("dropdownMenuButton1").style.display = "block";
      button.disabled=false;
    }
}
 
function loadMultUserStory() {
    const projectName = document.getElementById('projectSelect').value;
    console.log(projectName)
    const data = {
        project_name: projectName
    };
    fetch('/multi_UserStory', {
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
                let textarea = document.getElementById("editableDiv");
                data.user_stories.forEach((story, index) => {
                    let div = document.createElement("div");
                    div.classList.add("checkbox");
                    
                    let checkbox = document.createElement("input");
                    checkbox.type = "checkbox";
                    
                    let label = document.createElement("span");
                    Editable = true;
                    label.innerText = `${story[0]}: ${story[1]}`;
                    
                    div.appendChild(checkbox);
                    div.appendChild(label);
                    textarea.appendChild(div);
                });

                endSpinner();
            }
        })
    .catch(error => {
        console.error('Error generating scenarios:', error);
        endSpinner();
        alert('Failed to generate scenarios.');
    });
    
}

function searchStory() {
    let searchID = document.getElementById("txtStoryID").value.toLowerCase();
    let textarea = document.getElementById("editableDiv");
    let stories = textarea.childNodes;

    stories.forEach(div => {
        let label = div.querySelector("span");
        if (label && label.innerText.toLowerCase().includes(searchID)) {
            div.style.display = 'block';
        } else {
            div.style.display = 'none';
        }
    });
}

document.getElementById("txtStoryID").addEventListener("input", searchStory);


function getSelectedStories() {

    const scenariosCheckbox = document.querySelector('input[name="scenario"]:checked');
    const codeCheckbox = document.querySelector('input[name="code"]:checked');
    const context = document.getElementById("txtcontext").value;
    const prmopt = document.getElementById("txtPrompt").value;
    const projectName = document.getElementById('projectSelect').value;
    const modelProvider = document.getElementById("llmSelect").value; // or however you select it
     // Determine the boolean values for the checkboxes
    const scenario = scenariosCheckbox ? true : false;
    const code = codeCheckbox ? true : false;
    let checkboxes = document.querySelectorAll("#editableDiv input");
    let storynames = document.querySelectorAll("#editableDiv span");
    let selectedStories = [];
   
    
    checkboxes.forEach((checkbox, index) => {
        if (checkbox.checked) {
            selectedStories.push(storynames[index].textContent);
        }
    });
    
    console.log(selectedStories);  // You can handle the selected stories as needed
    // alert(`Selected stories: ${JSON.stringify(selectedStories)}`);
    document.getElementById("rightTextBox").value="";
    startSpinner();
    fetch('/generateMulti_scenarios', {
        method: 'POST',
        headers: {
            'Content-Type': 'application/json'
        },
        body: JSON.stringify({ model_provider:modelProvider,project_name:projectName,selectedStories:selectedStories,scenario: scenario, code: code,context:context,prompt:prmopt})
    })
    .then(response => response.json())
        .then(data => {
            if (data.error) {
                endSpinner();
                alert(data.message);
            } else {
                document.getElementById("rightTextBox").value = data.message;
                hide_displayExportButton("display")
                endSpinner();
            }
        })
    
}
        



function generateScenarios() {
    let selectedValue = document.querySelector('input[name="rdOptions"]:checked')?.value;
    console.log(selectedValue)
        if(selectedValue==='SingleStory'){
            const content = editableDiv.innerText;
            const projectName = document.getElementById("projectSelect").value;
            const scenariosCheckbox = document.querySelector('input[name="scenario"]:checked');
            const codeCheckbox = document.querySelector('input[name="code"]:checked');
            const context = document.getElementById("txtcontext").value;
            const prmopt = document.getElementById("txtPrompt").value;
            const modelProvider = document.getElementById("llmSelect").value; // or however you select it
            // Determine the boolean values for the checkboxes
            const scenario = scenariosCheckbox ? true : false;
            const code = codeCheckbox ? true : false;
            //  if(!context){
            //     alert("Context should not be empty");
            //  }
            if (!content) {
                endSpinner();
                alert("Please fetch a story first.");
                return;
            }
            document.getElementById("rightTextBox").value = "";
            startSpinner();
            fetch('/single_scenarios', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json'
                },
                body: JSON.stringify({model_provider:modelProvider, project_name:projectName, content: content ,scenario: scenario, code: code,context:context,prompt:prmopt})
            })
            .then(response => response.json())
            .then(data => {
                if (data.error) {
                    endSpinner();
                    alert(data.message);
                } else {
                    document.getElementById("rightTextBox").value = data.message;
                    hide_displayExportButton("display")
                    endSpinner();
                }


            })
            .catch(error => {
                console.error('Error generating scenarios:', error);
                endSpinner();
                alert('Failed to generate scenarios.');
            });
        }else{
            getSelectedStories();
        }
}


// function impactAnalysisModelGenerate() {
//             const content = document.getElementById("impact-text-content").value;
//             const analysisReport=document.getElementById("impact-text-defect").value;
//             const projectName = document.getElementById("projectSelect").value;
//             const modelProvider = document.getElementById("llmSelect").value; // or however you select it
//             if (!content) {
//                 alert("Please describe your defect");
//                 return;
//             }
//             startSpinner();
//             fetch('/analyze_defect', {
//                 method: 'POST',
//                 headers: {
//                     'Content-Type': 'application/json'
//                 },
//                 body: JSON.stringify({model_provider:modelProvider, project_name:projectName, content: content})
//             })
//             .then(response => response.json())
//             .then(data => {
//                 if (data.error) {
//                     endSpinner();
//                     alert(data.message);
//                 } else {
//                     document.getElementById("impact-text-defect").value = data.message;
//                     hide_displayExportButton("display")
//                     endSpinner();
//                 }
//             })
//             .catch(error => {
//                 console.error('Error generating scenarios:', error);
//                 endSpinner();
//                 alert('Failed to generate scenarios.');
//             });
//  }


function impactAnalysisModelGenerate() {
  const contentEl = document.getElementById("impact-text-content");
  const reportEl  = document.getElementById("impact-text-defect");
  const projectEl = document.getElementById("projectSelect");
  const llmEl     = document.getElementById("llmSelect");

  if (!contentEl || !reportEl || !projectEl || !llmEl) {
    alert("Missing required form elements. Please check element IDs.");
    return;
  }

  const content = contentEl.value.trim();
  const projectName = projectEl.value;
  const modelProvider = llmEl.value;

  if (!content) {
    alert("Please describe your defect");
    return;
  }

  startSpinner();

  fetch('/analyze_defect', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      model_provider: modelProvider,
      project_name: projectName,
      content
    })
  })
  .then(async (response) => {
    // Robust JSON handling even if server returns non-JSON on errors
    const payload = await response.json().catch(() => ({}));
    if (!response.ok || payload.error) {
      const msg = payload.message || `Request failed (${response.status})`;
      throw new Error(msg);
    }
    return payload;
  })
  .then(({ message }) => {
    // Update the textarea's value safely
    reportEl.value = (typeof message === 'string')
      ? message
      : JSON.stringify(message, null, 2); // in case backend returns an object
    hide_displayExportButton("display");
  })
  .catch((error) => {
    console.error('Error generating scenarios:', error);
    alert(error.message || 'Failed to generate scenarios.');
  })
  .finally(() => {
    endSpinner();
  });
}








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

function refreshContent() {
    document.getElementById("editableDiv").innerHTML = "";
    document.getElementById("rightTextBox").value = "";
    document.getElementById("codebox").checked = false;
    document.getElementById("txtStoryID").value = "";
    hide_displayExportButton("hide")
}

function toggleDropdown() {
    document.getElementById("exportDropdown").classList.toggle("show");
}

function getItemName(event){
    event.preventDefault();
    let itemName = event.target.textContent;
    alert(itemName);
    document.getElementById("selectedItem").innerText="Selected Item : " + itemName;
}

window.onclick = function(event) {
if (!event.target.matches('.dropbtn')) {
   let dropdowns = document.getElementsByClassName("dropdown-content");
   for (let i = 0; i < dropdowns.length; i++) {
       let openDropdown = dropdowns[i];
       if (openDropdown.classList.contains('show')) {
           openDropdown.classList.remove('show');
       }
   }
}
}

let progress =0;
function updateProgress() {
if(progress < 100) {
progress +=10;
document.getElementById("progressbar").style.width=progress+"%";
}
}

function openSettingModal() {
    document.getElementById("settingModal").style.display = "block";
//    window.location.href = "/settings";
}
function closeSettingModal() {
   document.getElementById("settingModal").style.display = "none";
}

function saveAndClose() {
   let data = {
       jiraUrl: document.getElementById("txtJiraUrl").value,
       jiraEmail: document.getElementById("txtJiraEmail").value,
       jiraAPIkey: document.getElementById("txtAPIKey").value,
       jiraQuery: document.getElementById("txtJiraQuery").value,
       llmName: document.getElementById("txtLLM").value,
       llmKey: document.getElementById("txtLLMKey").value,
       githubToken: document.getElementById("txtGitHubToken").value,
       repositoryName: document.getElementById("txtRepositoryName").value,
       outputPath: document.getElementById("txtOutputPath").value
   };
   console.log("Saved Data:", data);
   closeSettingModal();
}


function openContextModal() {
   document.getElementById("contextModal").style.display = "block";
}

function openImpactAnalysis() {
   document.getElementById("ImpactAnalysisModal").style.display = "block";
}
function closeContextModal() {
   document.getElementById("contextModal").style.display = "none";
}

function closeImpactContextModal() {
   document.getElementById("ImpactAnalysisModal").style.display = "none";
}
function submitName() {
   let name = document.getElementById("userContext").value;
   if (name.trim() !== "") {
       document.getElementById("output").innerText = "Hello, " + name + "!";
       closeModal();
   } else {
       alert("Please enter a valid name.");
   }
}
// Close the modal when clicking outside of it
window.onclick = function(event) {
   let modal = document.getElementById("myModal");
   if (event.target === modal) {
       closeModal();
   }
}

function toggleDropdown() {
   document.querySelector(".custom-select").classList.toggle("active");
}
function selectOption(value) {
   document.querySelector(".select-btn").innerText = value;
   document.querySelector(".custom-select").classList.remove("active");
}



// function startProcess() {
//     // Simulate an async operation (API call, database processing, etc.)
//     setTimeout(() => {
//         //alert("Hi")
//         document.getElementById("overlay").style.display = "none";
 
//         // Show main content
//         document.getElementById("content").classList.remove("d-none");
//     }, 100); // Simulated 5-second process
// }
// window.onload=startProcess;


function startSpinner() {
    var overlay = document.getElementById("overlay");
    overlay.style.display = 'flex'; // Show the spinner
}

function endSpinner() {
    setTimeout(function() {
        overlay.style.display = 'none'; // Hide the spinner
        // Add your content loading logic here
    },100); // Adjust the timeout duration as needed
}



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

    // Attempt to parse JSON even for error responses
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


async function saveto_github() {
    const response = await fetch('/savetogithub', {
        method: 'POST'
    });
    const result = await response.json();
    showAlert(result.message);
}

function showAlert(message) {
    alert(message);
}
async function saveContextModal(){
    const response = await fetch('/saveContext', {
        method: 'POST'
    });
    const result = await response.json();
    showAlert(result.message);
    closeContextModal()
}

//Testing Comment
// async function saveSettingsModal(){
//     try {
//         const jira_url = document.getElementById("jira_url").value;
//         const jira_email = document.getElementById("jira_email").value;
//         const api_key = document.getElementById("api_key").value;
//         const jira_query = document.getElementById("jira_query").value;
//         const llm_txt = document.getElementById("llm_txt").value;
//         const llm_key = document.getElementById("llm_key").value;
//         const github_token = document.getElementById("github_token").value;
//         const output_path = document.getElementById("output_path").value;
//         const repository_name = document.getElementById("repository_name").value;
//         const response = await fetch('/save_settings', {
//             method: 'POST',
//             headers: {
//                 'Content-Type': 'application/json'
//             },
//             body: JSON.stringify({ jira_url: jira_url,
//                 jira_email: jira_email,
//                 api_key: api_key,
//                 jira_query: jira_query,
//                 llm_txt: llm_txt,
//                 llm_key: llm_key,
//                 github_token: github_token,
//                 output_path: output_path,
//                 repository_name:repository_name})
//         });

//         const result = await response.json();
//         console.log('Settings saved:', result);
//         showAlert(result.message);
//         closeSettingModal()
//     } catch (error) {
//         console.error('Error saving settings:', error);
//         showAlert('Error saving settings:', error);
    
//     }
// }

//Implementation

// Clears all project settings input fields for a new project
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
    document.getElementById("repository_name").value = "";
    document.getElementById("output_path").value = "";
}

// Called when user clicks "+" button to add new project
function addProjectToDropdown() {
    let newProject = prompt("Enter new project name:");
    if (newProject) {
        let select = document.getElementById("projectSelect");

        // Check if project already exists
        let exists = Array.from(select.options).some(option => option.value === newProject);
        if (exists) {
            alert("Project name already exists.");
            select.value = newProject;
            onProjectDropdownChange();
            return;
        }

        // Add new option to dropdown
        let option = document.createElement("option");
        option.value = newProject;
        option.text = newProject;
        select.add(option);

        // Select the new project and clear settings to input new details
        select.value = newProject;
        clearSettingsFields();
    }
}

// function onProjectDropdownChange() {
//     const projectName = document.getElementById('projectSelect').value;
//     fetch(`/loadsettings?project_name=${encodeURIComponent(projectName)}`)
//         .then(res => res.json())
//         .then(data => {
//             document.getElementById('jira_url').value = data.jiraurl || '';
//             document.getElementById('jira_email').value = data.jiraemail || '';
//             document.getElementById('api_key').value = data.apikey || '';
//             document.getElementById('jira_query').value = data.jiraquery || '';
//             document.getElementById("llm_txt").value = data.llmtxt || "";
//             document.getElementById("llm_key").value = data.llmkey || "";
//             document.getElementById("github_token").value = data.githubtoken || "";
//             document.getElementById("repository_name").value = data.repositoryname || "";
//             document.getElementById("output_path").value = data.outputpath || "";
//         })
//         .catch(err => {
//             console.error("Failed to load project settings:", err);
//             alert("Failed to load project settings");
//         });
// }

function onProjectDropdownChange() {
    const projectName = document.getElementById('projectSelect').value;
    window.location.search = `?project=${encodeURIComponent(projectName)}`;
    refreshContent();
}

async function saveSettingsModal() {
    const projectName = document.getElementById("projectSelect").value;
    const llmSelect = document.getElementById("llmSelect").value;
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
            repositoryname: document.getElementById("repository_name").value,
            outputpath: document.getElementById("output_path").value
        }
    }else if(llmSelect.toLowerCase().includes("openai")){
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
            repositoryname: document.getElementById("repository_name").value,
            outputpath: document.getElementById("output_path").value
        }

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
            repositoryname: document.getElementById("repository_name").value,
            outputpath: document.getElementById("output_path").value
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
         closeSettingModal()
    } catch (error) {
        console.error("Error saving settings:", error);
        alert("Error saving settings");
    }
}
function toggleLLMFields() {
  const llm = document.getElementById("llmSelect").value;

  // Show only the selected LLM fields
  document.getElementById("azureFields").style.display = llm === "Azure" ? "block" : "none";
  document.getElementById("geminiFields").style.display = llm === "Gemini" ? "block" : "none";
  document.getElementById("openAIFields").style.display = llm === "OpenAI" ? "block" : "none";

  refreshContent(); // Optional if you need to refresh something
}

document.addEventListener('DOMContentLoaded', () => {
  // Initialize visibility on page load
  toggleLLMFields();

  // Bind change event
  document.getElementById("llmSelect")?.addEventListener("change", toggleLLMFields);

})



document.getElementById('editableDiv').addEventListener('paste', function (e) {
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








