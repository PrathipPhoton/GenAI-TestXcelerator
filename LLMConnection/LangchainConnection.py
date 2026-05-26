import httpx
from langchain_openai import AzureChatOpenAI
from langchain_openai import ChatOpenAI
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_text_splitters import RecursiveCharacterTextSplitter, TokenTextSplitter

class LLMConnection:
    def __init__(self):
        self.llm = None
    def split_text_into_chunks(self, large_text, chunk_size_tokens=2000, chunk_overlap_tokens=200):
        splitter = TokenTextSplitter(
            chunk_size=chunk_size_tokens,
            chunk_overlap=chunk_overlap_tokens,
            encoding_name="cl100k_base"
        )
        return splitter.split_text(large_text)

    def get_chunked_response(
        self, content, system_message_content, 
        chunk_size_tokens=2000, max_chunks=5, resume_index=0,
        prev_tail_chars=400, force_json=False
    ):
        chunks = self.split_text_into_chunks(content, chunk_size_tokens)
        result = []
        total = len(chunks)
        last_index = min(resume_index + max_chunks, total)

        for i in range(resume_index, last_index):
            chunk = chunks[i]
            start = content.find(chunk)
            prev_tail = content[max(0, start - prev_tail_chars): start] if start != -1 else ""

            instructions = (
                f"You are processing chunk {i+1}/{total}.\n"
                "Use ONLY information from this chunk. Do NOT infer from missing context.\n"
                "If insufficient context, say so explicitly.\n"
            )
            if force_json:
                instructions += "Return JSON: {\"key_points\": [string], \"uncertainties\": [string]}.\n"

            messages = [
                SystemMessage(content=system_message_content),
                HumanMessage(content=instructions + f"\n\n[Previous Tail]\n{prev_tail}\n\n[Chunk]\n{chunk}")
            ]
            response = self.llm.invoke(messages)
            result.append(response.content)

        has_more = last_index < total
        return '\n\n'.join(result), has_more, last_index



    def azureOpenAI(self, azure_endpoint, api_key, api_version, deployment_name, system_content, human_content, max_chunks=5, resume_index=0):
       
        self.llm = AzureChatOpenAI(
            deployment_name=deployment_name,
            azure_endpoint=azure_endpoint,  # Correct key name
            openai_api_key=api_key,
            openai_api_version=api_version
        )

        final_response, has_more, last_index = self.get_chunked_response(human_content, system_content, max_chunks=max_chunks, resume_index=resume_index)
        return final_response
    
    def openAI_chat(self, endpoint, api_key, model_name, system_content, human_content, max_chunks=5, resume_index=0):
        # Initialize OpenAI LLM
        self.llm = ChatOpenAI(
          
        base_url=endpoint,
        api_key=api_key,
        model=model_name,
        http_client=httpx.Client(verify=False)
         # e.g., "gpt-4", "gpt-4o-mini", "gpt-3.5-turbo"
        )

        # Get chunked response (assuming you have this method implemented)
        final_response, has_more, last_index = self.get_chunked_response(
            human_content,
            system_content,
            max_chunks=max_chunks,
            resume_index=resume_index
        )
        return final_response
    


    def geminiAI(self, api_key, model, system_content, human_content):
        self.llm = ChatGoogleGenerativeAI(api_key=api_key, model=model)
        response = self.llm.invoke([
            SystemMessage(content=system_content),
            HumanMessage(content=human_content)
        ])
        return response.content
    



    