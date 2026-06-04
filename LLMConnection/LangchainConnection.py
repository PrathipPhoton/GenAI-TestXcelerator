"""LangChain wrappers for Azure OpenAI, OpenAI, and Gemini with chunked invocation."""

import httpx
from langchain_openai import AzureChatOpenAI
from langchain_openai import ChatOpenAI
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_text_splitters import RecursiveCharacterTextSplitter

# Approximate token limits using characters (~4 chars/token) to avoid
# tiktoken downloading cl100k_base from Azure blob (SSL issues on corp networks).
DEFAULT_CHUNK_SIZE = 12000
DEFAULT_CHUNK_OVERLAP = 400
# Below this size, always use a single LLM call (no chunking).
SINGLE_CALL_MAX_CHARS = 50000

_REFUSAL_MARKERS = (
    "insufficient context",
    "cannot generate",
    "can't generate",
    "please provide more context",
    "lack sufficient context",
    "no directly actionable automation",
    "without additional context",
    "unable to generate",
)


class LLMConnection:
    """Unified LLM client with text chunking for large prompts."""
    def __init__(self):
        """Initialize an empty LLM connection (model set per call)."""
        self.llm = None

    @staticmethod
    def _http_client():
        """Use verify=False for environments with corporate SSL inspection."""
        return httpx.Client(verify=False)

    def split_text_into_chunks(
        self, large_text, chunk_size=DEFAULT_CHUNK_SIZE, chunk_overlap=DEFAULT_CHUNK_OVERLAP
    ):
        """Split large text into overlapping chunks for token limits."""
        splitter = RecursiveCharacterTextSplitter(
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
            length_function=len,
        )
        return splitter.split_text(large_text)

    def _invoke(self, system_message_content, human_content):
        """Send system and human messages to the configured LLM."""
        response = self.llm.invoke([
            SystemMessage(content=system_message_content),
            HumanMessage(content=human_content),
        ])
        return response.content

    @staticmethod
    def _is_refusal(text: str) -> bool:
        """Detect LLM refusals that should not appear in final output."""
        if not text or not str(text).strip():
            return True
        lower = str(text).lower()
        hits = sum(1 for marker in _REFUSAL_MARKERS if marker in lower)
        if hits >= 2:
            return True
        if hits == 1 and len(text) < 800:
            return True
        return False

    def get_chunked_response(
        self, content, system_message_content,
        chunk_size=DEFAULT_CHUNK_SIZE, max_chunks=8, resume_index=0,
        prev_tail_chars=400, force_json=False, task_type="generate",
    ):
        """Process content in chunks; for generation, always produce test artifacts."""
        if len(content) <= SINGLE_CALL_MAX_CHARS:
            return self._invoke(system_message_content, content), False, 0

        chunks = self.split_text_into_chunks(content, chunk_size)
        if len(chunks) <= 1:
            return self._invoke(system_message_content, content), False, 0

        if task_type == "generate":
            return self._generate_from_chunks(
                chunks, system_message_content, max_chunks, resume_index
            )

        return self._analyze_from_chunks(
            chunks, content, system_message_content, max_chunks,
            resume_index, prev_tail_chars, force_json,
        )

    def _generate_from_chunks(self, chunks, system_content, max_chunks, resume_index):
        """Map each story chunk to test artifacts, then merge if needed."""
        total = len(chunks)
        last_index = min(resume_index + max_chunks, total)
        partial_outputs = []

        for i in range(resume_index, last_index):
            chunk = chunks[i]
            human = (
                f"Generate complete test automation for user story section {i + 1}/{total} below.\n"
                "The system message contains framework context, generation rules, and instructions — follow them.\n"
                "You MUST output Feature File, Step Definition Code, and Page Object Code sections when requested.\n"
                "Do NOT refuse or say 'insufficient context'. Generate best-effort tests from this section.\n"
                "Separate sections with: ************Section Break*****************\n\n"
                f"{chunk}"
            )
            output = self._invoke(system_content, human)
            if not self._is_refusal(output):
                partial_outputs.append(str(output).strip())

        if not partial_outputs:
            human = (
                "Generate complete test automation for the full user story below.\n"
                "Do NOT refuse. Use framework context from the system message.\n\n"
                + "\n\n".join(chunks[resume_index:last_index])
            )
            fallback = self._invoke(system_content, human)
            if not self._is_refusal(fallback):
                partial_outputs.append(str(fallback).strip())

        if len(partial_outputs) == 1:
            has_more = last_index < total
            return partial_outputs[0], has_more, last_index

        merge_human = (
            "Combine the following generated test automation sections into ONE final output.\n"
            "Remove duplicates. Keep all unique scenarios, step definitions, and page object methods.\n"
            "Use ************Section Break***************** between Feature, Step Definition, and Page Object sections.\n"
            "Do NOT add commentary or refusal messages.\n\n"
            + "\n\n---\n\n".join(partial_outputs)
        )
        merged = self._invoke(system_content, merge_human)
        has_more = last_index < total
        return str(merged).strip(), has_more, last_index

    def _analyze_from_chunks(
        self, chunks, content, system_content, max_chunks,
        resume_index, prev_tail_chars, force_json,
    ):
        """Chunked analysis mode (legacy behaviour for non-generation tasks)."""
        result = []
        total = len(chunks)
        last_index = min(resume_index + max_chunks, total)

        for i in range(resume_index, last_index):
            chunk = chunks[i]
            start = content.find(chunk)
            prev_tail = content[max(0, start - prev_tail_chars): start] if start != -1 else ""

            instructions = (
                f"You are processing chunk {i + 1}/{total}.\n"
                "Use ONLY information from this chunk. Do NOT infer from missing context.\n"
                "If insufficient context, say so explicitly.\n"
            )
            if force_json:
                instructions += 'Return JSON: {"key_points": [string], "uncertainties": [string]}.\n'

            result.append(self._invoke(
                system_content,
                instructions + f"\n\n[Previous Tail]\n{prev_tail}\n\n[Chunk]\n{chunk}",
            ))

        has_more = last_index < total
        return "\n\n".join(result), has_more, last_index

    def invoke_once(self, system_content, human_content) -> str:
        """Single LLM call without chunking (for impact analysis and short prompts)."""
        return self._invoke(system_content, human_content)

    def azureOpenAI(
        self, azure_endpoint, api_key, api_version, deployment_name,
        system_content, human_content, max_chunks=8, resume_index=0,
        task_type="generate", single_call=False,
    ):
        """Invoke Azure OpenAI with chunked or single-call human content."""
        self.llm = AzureChatOpenAI(
            deployment_name=deployment_name,
            azure_endpoint=azure_endpoint,
            openai_api_key=api_key,
            openai_api_version=api_version,
            http_client=self._http_client(),
        )
        if single_call:
            return self.invoke_once(system_content, human_content)
        final_response, _, _ = self.get_chunked_response(
            human_content, system_content, max_chunks=max_chunks, resume_index=resume_index,
            task_type=task_type,
        )
        return final_response

    def openAI_chat(
        self, endpoint, api_key, model_name, system_content, human_content,
        max_chunks=8, resume_index=0, task_type="generate", single_call=False,
    ):
        """Invoke OpenAI-compatible chat API with chunked or single-call human content."""
        self.llm = ChatOpenAI(
            base_url=endpoint,
            api_key=api_key,
            model=model_name,
            http_client=self._http_client(),
        )
        if single_call:
            return self.invoke_once(system_content, human_content)
        final_response, _, _ = self.get_chunked_response(
            human_content,
            system_content,
            max_chunks=max_chunks,
            resume_index=resume_index,
            task_type=task_type,
        )
        return final_response

    def geminiAI(self, api_key, model, system_content, human_content, single_call=False):
        """Invoke Google Gemini with system and human messages."""
        self.llm = ChatGoogleGenerativeAI(api_key=api_key, model=model)
        if single_call:
            return self.invoke_once(system_content, human_content)
        if len(human_content) <= SINGLE_CALL_MAX_CHARS:
            return self._invoke(system_content, human_content)
        chunks = self.split_text_into_chunks(human_content)
        if len(chunks) <= 1:
            return self._invoke(system_content, human_content)
        result, _, _ = self._generate_from_chunks(chunks, system_content, max_chunks=8, resume_index=0)
        return result
