import base64
import os
from flask import Flask, redirect,render_template,request,jsonify,json, url_for
import requests
from requests.auth import HTTPBasicAuth
import google.generativeai as genai
import re
import secrets
import hashlib
from langchain_core.messages import SystemMessage, HumanMessage
from LLMConnection.LangchainConnection import LLMConnection
from SystemInfo.systemInfo import MachineInfo
from openai import AzureOpenAI
app = Flask(__name__)
app.config['SECRET_KEY']=secrets.token_hex(16)
jsonFile=""
genAIResponse=""
jira_id=""
allGeneratedScenarios=[]
contentAppend=[]
userName=""
info=MachineInfo()

@app.route('/loadsettings', methods=['GET'])
def load_settings():
    global userName
    project_name = request.args.get('project_name')
    if not project_name:
        return jsonify({"message": "Project name is required"}), 400

    user_file = (f"UserDetails/{userName.replace('.', '')}.json")

    try:
        with open(user_file, 'r') as file:
            all_projects = json.load(file)
        project_settings = all_projects.get(project_name, {})
        return jsonify(project_settings)

    except FileNotFoundError:
        return jsonify({"message": "User settings file not found"}), 404
    except Exception as e:
        return jsonify({"message": str(e)}), 500

def validate_CheckBox(scenario, code, userStory, context, saved_instructions, llm):
    if(llm=="Azure"):
        if scenario and code:
            system_content = f"""
            <context>
                {context}
            </context>
            <role>
                You are a test automation expert.
            </role>
            
            """
            human_content = f"""<description>
                You are a software assistant skilled Based on the user story provided, generate:
                    Do not give any other explanations.
                    Note: Each section should be separated by a ************Section Break*****************
            </description>
                {saved_instructions}
            """ + "".join(map(str, userStory))

        else:
            system_content = f"""
            <context>
                {context}
            </context>
            <role>
                You are QA tester Expert, Do not generate code
            </role>
            {saved_instructions}
                 <description>
                Very important Instruction : Do not generate code.
                You are a software assistant skilled in writing test cases. Based on the user story provided, generate TestCase:
                Do not give any other explanations.
            </description>
            """ 

            human_content = f"""
            
            """ .join(map(str, userStory))
    elif(llm=="OpenAI"):
        if scenario and code:
            system_content = f"""
            <context>
                {context}
            </context>
            <role>
                You are a test automation expert.
            </role>
            
            """
            human_content = f"""<description>
                You are a software assistant skilled Based on the user story provided, generate:
                    Do not give any other explanations.
                    Note: Each section should be separated by a ************Section Break*****************
            </description>
                {saved_instructions}
            """ + "".join(map(str, userStory))

        else:
            system_content = f"""
            <context>
                {context}
            </context>
            <role>
                You are QA tester Expert, Do not generate code
            </role>
            {saved_instructions}
                 <description>
                Very important Instruction : Do not generate code.
                You are a software assistant skilled in writing test cases. Based on the user story provided, generate TestCase:
                Do not give any other explanations.
            </description>
            """ 

            human_content = f"""
            
            """ .join(map(str, userStory))
    else:

        if scenario and code:
            system_content = f"""
            <context>
                {context}
            </context>
            <role>
                You are a test automation expert.
            </role>
            
            """
            human_content = f"""<description>
                You are a software assistant skilled in Behavior-Driven Development (BDD). Based on the user story provided, generate:
                    1. Generate Feature = "**Feature File**: Write Gherkin scenarios under the Feature: section."
                    2. StepDef = " **Step Definition Code**: Write Java StepDef: code for the given scenarios."
                    3. Page Object = " **Page Object Code**: Write Java PageObject: code with methods related to the scenarios and stepDef with logics and skeleton code for all pages"
                    Do not give any other explanations.
                    Note: Each section should be separated by a ************Section Break***************** and Each header like **Feature File**:, **Step Definition Code**:, **Page Object Code**: 
            </description>
                {saved_instructions}
            """ + "".join(map(str, userStory))

        else:
            system_content = f"""
            <context>
                {context}
            </context>
            <role>
                You are QA tester Expert, Do not generate code
            </role>
           
            """ 

            human_content = f""" <description>
                Very important Instruction : Do not generate code.
                You are a software assistant skilled in writing test cases. Based on the user story provided, generate TestCase:
                Do not give any other explanations.
            </description>
             {saved_instructions}
            """ .join(map(str, userStory))

    return system_content,human_content



def hide_password(password):
    # if not value or len(value) < 3:
    #     return value or ""
    # return value[0] + "*"*(len(value)-2) + value[-1]
    # return '*' * len(hashlib.sha256(password.encode()).hexdigest())
    return password


      
@app.route('/')
def index():
    global userName
    userName = info.current_user()
    user_file = f"UserDetails/{userName.replace('.', '')}.json"
    # New: read 'project' param, fallback to first project if missing/invalid
    selected_project = request.args.get('project')

    try:
        with open(user_file, 'r') as f:
            all_projects = json.load(f)
        projects = list(all_projects.keys())
    except FileNotFoundError:
        all_projects = {}
        projects = []

    if not selected_project or selected_project not in projects:
        selected_project = projects[0] if projects else None

    project_data = all_projects.get(selected_project, {}) if selected_project else {}

    api_key = hide_password(project_data.get("apikey", ""))
    llm_key = hide_password(project_data.get("llmkey", ""))

    return render_template(
        "index.html",
        projects=projects,
        selected_project=selected_project,
        project_data=project_data,
        api_key=api_key,
        llm_key=llm_key,
        server_user=userName
    )

#Settings
@app.route('/settings/')
def click_Settings():
    return render_template('Settings.html')

@app.route('/single_UserStory', methods=['POST'])
def fetch_stories():
    jira_id = request.json.get('jira_id')
    project_name = request.json.get('project_name')  # Get from request

    if not jira_id:
        return jsonify({"error": "Input Error", "message": "Please enter a valid JIRA ID."}), 400
    if not project_name:
        return jsonify({"error": "Input Error", "message": "No project specified."}), 400

    userName = info.current_user()  # Or get from session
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

        response = requests.get(url, headers=headers, auth=HTTPBasicAuth(email, api_key))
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


@app.route('/single_scenarios', methods=['POST'])
def generate_scenarios():
    global genAIResponse
    data = request.json
    content = data.get('content')
    scenario = data.get('scenario')
    code = data.get('code')
    context = data.get('context')
    prompt = data.get('prompt')
    project_name = data.get('project_name')  # From frontend
    model_provider = data.get('model_provider')  # 'Gemini' or 'Azure'

    if not context:
        return jsonify({"error": "Error", "message": "Please enter a valid context."}), 400

    if not content:
        return jsonify({"error": "Error", "message": "Please fetch a story first."}), 400

    systemContent,humanContent = validate_CheckBox(scenario, code, content, context, prompt,model_provider)

    userName = info.current_user()
    user_file = f"UserDetails/{userName.replace('.', '')}.json"

    llm = LLMConnection()

    try:
        with open(user_file, 'r') as f:
            all_projects = json.load(f)
        project_settings = all_projects.get(project_name)
        if not project_settings:
            return jsonify({"error": "Error", "message": "Project settings not found."}), 404

        if model_provider == 'Gemini':
            llm_key = project_settings.get("geminiApiKey", "").strip()
            gemini_model = project_settings.get("geminiModel", "gemini-2.0-flash")
            if not llm_key:
                return jsonify({"error": "Error", "message": "Gemini API key missing in project settings."}), 400
            genAIResponse = llm.geminiAI(llm_key, gemini_model, systemContent,humanContent)

        elif(model_provider=='OpenAI'):
            openai_endpoint = project_settings.get("openAIEndpoint", "").strip()
            openai_api_key = project_settings.get("openAIApiKey", "").strip()
            openai_model = project_settings.get("openAIModel", "gpt-35-turbo")
            if not openai_endpoint or not openai_api_key:
                return jsonify({"error": "Error", "message": "Azure OpenAI details missing in project settings."}), 400
            genAIResponse = llm.openAI_chat(openai_endpoint, openai_api_key, openai_model, systemContent,humanContent)

            
        elif model_provider == 'Azure':
            azure_endpoint = project_settings.get("azureEndpoint", "").strip()
            azure_api_key = project_settings.get("azureApiKey", "").strip()
            azure_model = project_settings.get("azureModel", "gpt-35-turbo")
            azure_version = project_settings.get("azureVersion", "2023-05-15")
            if not azure_endpoint or not azure_api_key:
                return jsonify({"error": "Error", "message": "Azure OpenAI details missing in project settings."}), 400
            genAIResponse = llm.azureOpenAI(azure_endpoint, azure_api_key, azure_version, azure_model, systemContent,humanContent)

        else:
            return jsonify({"error": "Error", "message": "Invalid model provider specified."}), 400

        # Clean the returned response text
        html_output = str(genAIResponse)
        scenarios = html_output.strip().replace("```java", "").replace("``````gherkin", "").replace("gherkin", "")
        scenarios = re.sub(r'Remember.*?$', '', scenarios, flags=re.DOTALL)
        genAIResponse=scenarios
        print(genAIResponse)
        return jsonify({"message": scenarios})
    except Exception as e:
        return jsonify({"error": "Error", "message": f"Failed to generate scenarios: {e}"})


def getKeySummary(issue: dict):
    # New API can return only IDs if fields were not requested correctly.
    key = issue.get("key") or issue.get("id")  # fallback to id if key missing
    summary = (issue.get("fields") or {}).get("summary", "")
    return (str(key), summary)


@app.route('/multi_UserStory', methods=['POST'])
def fetch_all_user_stories():
    try:
        global all_user_stories

        project_name = request.json.get('project_name')
        userName = info.current_user()
        user_file = f"UserDetails/{userName.replace('.', '')}.json"

        with open(user_file, 'r') as f:
            all_projects = json.load(f)
            settings = all_projects.get(project_name)
            if not settings:
                return jsonify({"error": "Error", "message": f"No settings for project {project_name}"}), 404

        jira_url = settings.get("jiraurl", "").strip().rstrip("/")
        api_key = settings.get("apikey", "").strip()
        email = settings.get("jiraemail", "").strip()
        jql_query = settings.get("jiraquery", "").strip()

        # Safety: the enhanced endpoint rejects an empty JQL (unbounded) with 400
        if not jql_query:
            return jsonify({"error": "Error", "message": "JQL query is empty in settings"}), 400

        url = f"{jira_url}/rest/api/3/search/jql"
        headers = {"Accept": "application/json"}

        # Ask only for what we need; 'key' and 'id' come regardless
        base_params = {
            "jql": jql_query,
            "fields": "summary",      # add more fields if needed
            "maxResults": 50         # server may cap; we'll page with nextPageToken
        }

        all_issues = []
        next_page_token = None

        while True:
            params = dict(base_params)
            if next_page_token:
                params["nextPageToken"] = next_page_token

            response = requests.get(
                url,
                headers=headers,
                auth=HTTPBasicAuth(email, api_key),
                params=params,
                timeout=60
            )

            if response.status_code != 200:
                raise Exception(f"Failed to retrieve issues: {response.status_code} - {response.text}")

            data = response.json()
            issues = data.get("issues", [])
            all_issues.extend(issues)

            # Enhanced pagination
            next_page_token = data.get("nextPageToken")
            is_last = data.get("isLast")

            if next_page_token:
                continue
            if is_last is True or not issues:
                break

        # Build the list you actually need
        all_user_stories = [(issue["key"], issue["fields"]["summary"]) for issue in all_issues]

        return jsonify({"user_stories": all_user_stories})

    except Exception as e:
        # Preserve original shape of your error handling
        raise Exception("Error", f"Failed to fetch JIRA stories: {e}")

@app.route('/generateMulti_scenarios', methods=['POST'])
def generate_CheckedScenarios():
    all_user_stories = fetch_all_user_stories()
    if not all_user_stories:
         return jsonify({"error": "Error", "message": "Please generate fetch all user stories"})
    data = request.json
    scenario = data.get('scenario')
    code = data.get('code')
    context = data.get('context')
    prompt = data.get('prompt')
    selectedStories = data.get('selectedStories', [])
    project_name = request.json.get('project_name')  # Get from request
    model_provider = data.get('model_provider')  # 'Gemini' or 'Azure'
    userName = info.current_user()  # Or get from session
    user_file = f"UserDetails/{userName.replace('.', '')}.json"
    llm = LLMConnection()    
    with open(user_file, 'r') as f:
        all_projects = json.load(f)
        settings = all_projects.get(project_name)
        if not settings:
            return jsonify({"error": "Error", "message": f"No settings for project {project_name}"}), 404
                
    if not selectedStories:
         return jsonify({"error": "Error", "message": "Please select at least one user story"})
    elif not context:
         return jsonify({"error": "Error", "message": "Please enter a valid context."})
    global allGeneratedScenarios
    global contentAppend 
    for story in selectedStories:
            # print(story)
            splitedContent = story.split(":")
            try:
                storyid, content = splitedContent
            except Exception as e:
                  storyid, description, content = splitedContent 
            # print(storyid)
            # print(description + " "+content)

            ## -------Need to Validate
            if not storyid:
                return jsonify({"error": "Input Error", "message": "Please enter a valid JIRA ID."})
            try:
                jira_url = settings.get("jiraurl").strip()
                api_key = settings.get("apikey").strip()
                email = settings.get("jiraemail").strip()
                url = f"{jira_url}/rest/api/2/issue/{storyid.strip()}"
                responseMulti = requests.get(url, auth=HTTPBasicAuth(email, api_key))
                if responseMulti.status_code == 200:
                    issue = responseMulti.json()
                    summary = issue["fields"]["summary"]
                    description = issue["fields"]["description"]
                    contentAppend.append(description)
                else:
                    return jsonify({"error": "Error", "message":f"Failed to retrieve issue: {responseMulti.status_code} - {responseMulti.text}"})
            except Exception as e:
                    return jsonify({"error": "Error",  "message": f"Failed to fetch JIRA story: {e}"})
        
             
    sysContent,humanContent=validate_CheckBox(scenario,code,contentAppend,context,prompt,model_provider)
    try:
        if model_provider == 'Gemini':
            llm_key = settings.get("geminiApiKey", "").strip()
            gemini_model = settings.get("geminiModel", "gemini-2.0-flash")
            if not llm_key:
                return jsonify({"error": "Error", "message": "Gemini API key missing in project settings."}), 400
            genAIResponse = llm.geminiAI(llm_key, gemini_model, sysContent,humanContent)

        elif(model_provider=='OpenAI'):
            openai_endpoint = settings.get("openAIEndpoint", "").strip()
            openai_api_key = settings.get("openAIApiKey", "").strip()
            openai_model = settings.get("openAIModel", "gpt-35-turbo")
            if not openai_endpoint or not openai_api_key:
                return jsonify({"error": "Error", "message": " OpenAI details missing in project settings."}), 400
            genAIResponse = llm.openAI_chat(openai_endpoint, openai_api_key, openai_model, sysContent,humanContent)


        elif model_provider == 'Azure':
            azure_endpoint = settings.get("azureEndpoint", "").strip()
            azure_api_key = settings.get("azureApiKey", "").strip()
            azure_model = settings.get("azureModel", "gpt-35-turbo")
            azure_version = settings.get("azureVersion", "2023-05-15")
            if not azure_endpoint or not azure_api_key:
                return jsonify({"error": "Error", "message": "Azure OpenAI details missing in project settings."}), 400
            genAIResponse = llm.azureOpenAI(azure_endpoint, azure_api_key, azure_version, azure_model, sysContent,humanContent)

        else:
            return jsonify({"error": "Error", "message": "Invalid model provider specified."}), 400

        scenarios = str(genAIResponse).strip().replace("```java", "").replace("```", "").replace("```gherkin", "").replace("gherkin","")
        scenarios = re.sub(r'Description.*?$', '', scenarios, flags=re.DOTALL)
        scenarios = re.sub(r'Remember.*?$', '', scenarios, flags=re.DOTALL)
        allGeneratedScenarios.append("\n"+scenarios +"------------------End---------------------\n")
    except Exception as e:
                return jsonify({"error": "Error", "message": f"Failed to generate scenarios: {e}"})        
    return jsonify({"message": allGeneratedScenarios}) 

def split_generated_content(content):
        # Split the content into scenarios, step definitions, and page objects
        scenarios = []
        step_defs = []
        page_objects = []
        lines = content.split('Section Break')

        for line in lines:
            if "Feature:" in line:
                scenarios.append(line)
            elif "Step Definition Code" in line:
                step_defs.append(line)
            elif "Page Object Code" in line:
                page_objects.append(line)

        return '\n'.join(scenarios), '\n'.join(step_defs), '\n'.join(page_objects)


@app.route('/spinner')
def spinner():
    return render_template('Spinner.html')

@app.route('/saveto_local', methods=['GET','POST'])
def save_to_local(): 
    try:
        project_name = request.json.get('project_name')  # Get from request
        userName = info.current_user()  # Or get from session
        user_file = f"UserDetails/{userName.replace('.', '')}.json"
       
        with open(user_file, 'r') as f:
            all_projects = json.load(f)
            settings = all_projects.get(project_name)
            if not settings:
                return jsonify({"error": "Error", "message": f"No settings for project {project_name}"}), 404
        output_path = settings.get("outputpath").strip()        
            # Create directories if they don't exist
        feature_dir = os.path.join(output_path, "features")
        step_def_dir = os.path.join(output_path, "step_definitions")
        page_object_dir = os.path.join(output_path, "page_objects")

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
                # ngdps=scenarios.split("End")
                jira_id_all="NGDP_"+extract_number(content)
                scenarios,step_defs,page_objects=split_generated_content(content)

                with open(os.path.join(feature_dir, f"{jira_id_all}_scenarios.feature"), 'w') as file:
                    file.write(scenarios)
                with open(os.path.join(step_def_dir, f"{jira_id_all}_step_defs.java"), 'w') as file:
                    file.write(step_defs)
                with open(os.path.join(page_object_dir, f"{jira_id_all}_page_objects.java"), 'w') as file:
                    file.write(page_objects)


            return jsonify({"message": "Successfully saved to local directory"})

        # return jsonify({"message": "Scenarios saved to local directory"})
    except Exception as e:
        return jsonify({"message": "Error saving to local directory", "error": str(e)})



def extract_number(ngdp_string):
    match = re.match(r'NGDP-(\d+)', ngdp_string)
    if match:
        return match.group(1)
    return None
         
        
@app.route('/savetogithub', methods=['GET','POST'])   
def save_to_github():
        try:
            github_token = jsonFile["github_token"].strip()
            if not github_token:
                return "GitHub access token is not set."
            # Debugging: Print part of the token
            print(f"Using GitHub token: {github_token[:4]}...{github_token[-4:]}")
            repo_owner = "pradeep021984"
            repo_name = jsonFile["repository_name"].strip()
            headers = {
                "Authorization": f"token {github_token}",
                "Accept": "application/vnd.github.v3+json"
            }
            if genAIResponse:
                scenarios,step_defs,page_objects=split_generated_content(genAIResponse)
                files = {
                        f"features/{jira_id}_scenarios.feature": scenarios,
                        f"step_definitions/{jira_id}_step_defs.java": step_defs,
                        f"page_objects/{jira_id}_page_objects.java": page_objects
                }
                for file_path, content in files.items():
                    url = f"https://api.github.com/repos/{repo_owner}/{repo_name}/contents/{file_path}"
                    responseContnet = requests.get(url, headers=headers)
                    print(f"GET {url} - Status Code: {responseContnet.status_code}")  # Debugging: Print status code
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
                    print(f"PUT {url} - Status Code: {responseContnet.status_code}")  # Debugging: Print status code
                    if responseContnet.status_code not in [200, 201]:
                        return jsonify({"message":f"Failed to save {file_path} to GitHub: {responseContnet.status_code} - {responseContnet.text}"})
                return jsonify({"message": "Successfully saved to local directory"})
            else:
                for content in allGeneratedScenarios:
                     user_id="NGDP_"+extract_number(content)
                     scenarios,step_defs,page_objects=split_generated_content(content)
                     files = {
                        f"features/{user_id}_scenarios.feature": scenarios,
                        f"step_definitions/{user_id}_step_defs.java": step_defs,
                        f"page_objects/{user_id}_page_objects.java": page_objects
                        }

                for file_path, content in files.items():
                    url = f"https://api.github.com/repos/{repo_owner}/{repo_name}/contents/{file_path}"
                    response = requests.get(url, headers=headers)
                    print(f"GET {url} - Status Code: {response.status_code}")  # Debugging: Print status code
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
                    print(f"PUT {url} - Status Code: {response.status_code}")  # Debugging: Print status code
                    if response.status_code not in [200, 201]:
                        return jsonify({"message":f"Failed to save {file_path} to GitHub: {response.status_code} - {response.text}"})
        except Exception as e: 
            return jsonify({"message":f"Failed to save to GitHub: {str(e)}"})
@app.route('/save_settings', methods=['GET','POST'])
def save_settings():
    global userName
    data = request.json
    project_name = data.get('project_name')
    userName = info.current_user()  # Or get from session
    user_file = f"UserDetails/{userName.replace('.', '')}.json"
    if not project_name:
        return jsonify({"message": "Project name is required"}), 400

    user_file = f"UserDetails/{userName.replace('.', '')}.json"

    try:
        try:
            with open(user_file, 'r') as file:
                all_projects = json.load(file)
        except FileNotFoundError:
            all_projects = {}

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
            "repositoryname": data.get("repositoryname"),
            "outputpath": data.get("outputpath")
        }

        with open(user_file, 'w') as file:
            json.dump(all_projects, file, indent=2)

        return jsonify({"message": "Settings saved successfully"})

    except Exception as e:
        return jsonify({"message": f"Error saving settings: {str(e)}"}), 500


@app.route('/saveContext', methods=['GET','POST'])
def save_context(): 
    try:
        return jsonify({"message": " context successfully saved "})
    except Exception as e:
        return jsonify({"message": "Error saving to context", "error": str(e)})
   
  # TODO:  Analyze the all defect
@app.route("/analyze_defect",methods=['POST'])
def analyze():

    defect = request.json.get('content')
    project_name = request.json.get('project_name')
    userName = info.current_user()
    user_file = f"UserDetails/{userName.replace('.', '')}.json"
    with open(user_file, 'r') as f:
            all_projects = json.load(f)
            settings = all_projects.get(project_name)
            if not settings:
                return jsonify({"error": "Error", "message": f"No settings for project {project_name}"}), 404
    jira_url = settings.get("jiraurl", "").strip().rstrip("/")
    api_key = settings.get("apikey", "").strip()
    email = settings.get("jiraemail", "").strip()
    stories = read_all_user_stories(jira_url,api_key,email)
    if not stories:
        return {"error": "No user stories found"}
 
    
    normalized = normalize_all_stories(stories)
    preview = build_story_text(normalized)

    # print(normalized)
   
 
    prompt = f"""
    You are a QA expert in e-commerce applications.
 
    IMPORTANT:
    - Return ONLY valid JSON
    - Do NOT add explanation, text, or markdown
    - Do NOT wrap in ```json
 
    Format:
    {{
    "impacted_modules": [""],
    "impacted_functionalities": [""],
    "test_scenarios": [""],
    "severity": ""
    }}
 
    Defect:
    {defect}
 
    User Stories:
    {stories}
 
    Tasks:
    1. Identify impacted modules
    2. Identify impacted functionalities
    3. Suggest test scenarios
    4. Provide severity
    5. Mention platform impact
 
    Output strictly in JSON.
    """
 
    client = AzureOpenAI(
        api_key="",
        api_version="",  # check the latest supported API version
        azure_endpoint=""
    )

    response = client.chat.completions.create(
        model="gpt-35-turbo",
        messages=[
            {"role": "system", "content": "You are a QA expert."},
            {"role": "user", "content": prompt}
        ]
    )
    

    try:
        result = json.loads(response.choices[0].message.content)
    except Exception as e:
        return jsonify({"error": "Invalid JSON format"}), 400
    
    response = {
    "impacted_modules": result.get("impacted_modules", []),
    "impacted_functionalities": result.get("impacted_functionalities", []),
    "test_scenarios": result.get("test_scenarios", []),
    "severity": result.get("severity", ""),
    "platform_impact": result.get("platform_impact", "")
}

    # Extract required fields
    formatted_text = f"""
    Impact Analysis Result

    Impacted Functionalities
    {chr(10).join(response["impacted_functionalities"])}

    Test Scenarios
    {chr(10).join(response["test_scenarios"])}

    Modules
    {chr(10).join(response["impacted_modules"])}

    Severity
    {response["severity"]}

    Platform Impact
    {response["platform_impact"]}
    """

    return jsonify({
        "message": formatted_text.strip(),
        "formatted": formatted_text.strip()
    })

    # return jsonify({"message": response.choices[0].message.content}) 
    
    
    
    

def extract_description(doc_dict):
    parts = []
    for block in doc_dict.get("content", []):
        if block.get("type") == "paragraph":
            text = "".join([c.get("text", "") for c in block.get("content", [])])
            if text.strip() and not text.lower().startswith("acceptance criteria"):
                parts.append(text.strip())
    return " ".join(parts)


def extract_acceptance_criteria(doc_dict):
    criteria = []
    for block in doc_dict.get("content", []):
        if block.get("type") == "bulletList":
            for item in block.get("content", []):
                for para in item.get("content", []):
                    text = "".join([c.get("text", "") for c in para.get("content", [])])
                    if text.strip():
                        criteria.append(text.strip())
    return criteria


def extract_module(doc_dict):
    # Simple placeholder: infer module from title or ID later
    return "General"



def normalize_story(story_tuple):
    doc_dict = story_tuple[2]  #  this is the dict
    return {
        "id": story_tuple[0],
        "title": story_tuple[1],
        "description": extract_description(doc_dict),
        "module": extract_module(doc_dict),
        "acceptance_criteria": extract_acceptance_criteria(doc_dict)
    }



def normalize_all_stories(stories):
    return [normalize_story(story) for story in stories]

def build_story_text(stories):
    text = ""
    for s in stories:
        text += (
            f"ID: {s['id']} "
            f"Title: {s['title']} "
            f"Desc: {s['description']} "
            f"Module: {s['module']} "
            f"AC: {'; '.join(s['acceptance_criteria'])}\n"
        )
    return text



    
def read_all_user_stories(jira_url,api_key,email):
       
        jql_query = "issuetype = Story AND STATUS in (OPEN)"
        # Safety: the enhanced endpoint rejects an empty JQL (unbounded) with 400
        if not jql_query:
            return jsonify({"error": "Error", "message": "JQL query is empty in settings"}), 400
 
        url = f"{jira_url}/rest/api/3/search/jql"
        headers = {"Accept": "application/json","Content-Type": "application/json"}
 
        # Ask only for what we need; 'key' and 'id' come regardless
        base_params = {
            "jql": jql_query,
            "fields": ["summary,description"],  # request both fields# add more fields if needed
            "maxResults": 50         # server may cap; we'll page with nextPageToken
        }
        all_issues = []
        next_page_token = None
        while True:
            params = dict(base_params)
            if next_page_token:
                params["nextPageToken"] = next_page_token
 
            response = requests.get(
                url,
                headers=headers,
                verify=False,
                auth=HTTPBasicAuth(email, api_key),
                params=params,
                timeout=60
            )
 
            if response.status_code != 200:
                raise Exception(f"Failed to retrieve issues: {response.status_code} - {response.text}")
 
            data = response.json()
            issues = data.get("issues", [])
            all_issues.extend(issues)
 
            # Enhanced pagination
            next_page_token = data.get("nextPageToken")
            is_last = data.get("isLast")
 
            if next_page_token:
                continue
            if is_last is True or not issues:
                break
            
        # Build the list you actually need
        # Build the list you actually need
        # all_user_stories = [
        #         (
        #             issue["key"],
        #             issue["fields"].get("summary"),
        #             issue["fields"].get("description")  # access description correctly
        #         )
        #         for issue in all_issues
        #     ]
        all_user_stories = [(issue["key"], issue["fields"]["summary"], issue["fields"]["description"]) for issue in all_issues]  
        
        
        return all_user_stories  


if __name__ == '__main__':
   
   app.run(debug=True, port="5001")