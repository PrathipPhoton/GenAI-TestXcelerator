"""Build compact LLM context from indexed framework artifacts relevant to a user story."""

import re

from FrameworkProfile.indexer import FrameworkIndexer
from FrameworkProfile.templates import get_template
from FrameworkProfile.ast_parser import match_steps_to_story
from FrameworkProfile.rag_store import RAGStore
from FrameworkProfile.reuse_analyzer import build_reuse_plan, format_reuse_plan_for_llm
from FrameworkProfile.knowledge_graph import (
    KnowledgeGraphStore,
    format_knowledge_graph_for_llm,
)


class FrameworkContextBuilder:
    """Assembles profile, RAG retrieval, AST step registry, and generation rules."""

    MAX_RAG_RESULTS = 8
    MAX_AST_STEPS = 10
    MAX_FEATURES = 2
    MAX_STEP_DEFS = 3
    MAX_PAGE_OBJECTS = 2
    MAX_STEPS_PER_DEF = 6
    FEATURE_PREVIEW = 400
    STEPDEF_PREVIEW = 500
    PAGE_PREVIEW = 400

    def __init__(self, project_name: str, framework_profile: dict, project_settings: dict | None = None):
        """Initialize builder for a project and its framework profile."""
        self.project_name = project_name
        self.profile = framework_profile
        self.project_settings = project_settings or {}
        self.indexer = FrameworkIndexer(project_name, framework_profile)
        self.template = get_template(framework_profile.get("frameworkType", "custom"))

    def build_context(self, user_story_text: str) -> str:
        """Return full framework context string for the given user story text."""
        if not self.profile.get("enabled"):
            return ""

        index = self.indexer.load_index()
        rag = self.indexer.get_rag_store() if index else None
        return self.build_context_with_assets(user_story_text, index, rag)

    def build_context_with_assets(
        self, user_story_text: str, index: dict | None, rag: RAGStore | None,
        catalog: dict | None = None, story_key: str = "",
        knowledge_graph: KnowledgeGraphStore | None = None,
        target_overrides: dict | None = None,
    ) -> str:
        """Build context using pre-loaded index/RAG (safe for parallel story generation)."""
        if not self.profile.get("enabled"):
            return ""

        sections = [self._build_profile_section()]

        if self.profile.get("customContext"):
            sections.append(f"Client-specific instructions:\n{self.profile['customContext']}")

        if index and self.profile.get("reuseExistingSteps", True):
            reuse_plan = build_reuse_plan(
                user_story_text,
                story_key or _extract_story_key_from_text(user_story_text),
                self.profile,
                index,
                rag,
                catalog,
                repo_path=self.profile.get("repoPath", ""),
                target_overrides=target_overrides,
            )
            reuse_section = format_reuse_plan_for_llm(reuse_plan)
            if reuse_section:
                sections.append(reuse_section)

            graph_section = self._build_knowledge_graph_section(
                user_story_text, index, knowledge_graph
            )
            if graph_section:
                sections.append(graph_section)

            rag_section = self._build_rag_section_cached(user_story_text, rag)
            if rag_section:
                sections.append(rag_section)

            ast_section = self._build_ast_section(user_story_text, index)
            if ast_section:
                sections.append(ast_section)

            keyword_section = self._build_keyword_fallback(index, user_story_text)
            if keyword_section:
                sections.append(keyword_section)

        sections.append(self._build_generation_rules())
        return "\n\n".join(s for s in sections if s)

    def _build_rag_section_cached(self, user_story_text: str, rag: RAGStore | None) -> str:
        """RAG retrieval using a pre-loaded vector store."""
        if not rag or rag.chunk_count == 0:
            return ""

        hits = rag.search(user_story_text, top_k=self.MAX_RAG_RESULTS, project_settings=self.project_settings)
        if not hits:
            return ""

        parts = [
            "=== RAG RETRIEVAL (semantic match — reuse these artifacts) ===",
            f"Found {len(hits)} relevant framework artifact(s):\n",
        ]

        for hit in hits:
            score = hit.get("score", 0)
            artifact_type = hit.get("type", "")
            parts.append(f"[{artifact_type}] score={score} | File: {hit.get('file', '')}")
            if hit.get("className"):
                parts.append(f"  Class: {hit['className']}")

            if artifact_type == "astStep":
                parts.append(f"  REUSE: {hit.get('preview', '')}")
            elif artifact_type == "stepDef" and hit.get("steps"):
                for step in hit["steps"][: self.MAX_STEPS_PER_DEF]:
                    parts.append(f"  {step.get('signature', step.get('pattern', ''))}")
            elif artifact_type == "pageObject" and hit.get("methods"):
                parts.append(f"  Methods: {', '.join(hit['methods'][:15])}")
            elif hit.get("preview"):
                parts.append(f"  Preview:\n{hit['preview'][:400]}\n")

        return "\n".join(parts)

    def _build_rag_section(self, user_story_text: str) -> str:
        """Retrieve semantically similar framework artifacts via TF-IDF RAG."""
        rag = self.indexer.get_rag_store()
        return self._build_rag_section_cached(user_story_text, rag)

    def get_retrieval_summary(self, user_story_text: str) -> dict:
        """Return counts and top hits for UI reuse report."""
        index = self.indexer.load_index()
        if not index:
            return {"ragHits": 0, "astMatches": 0, "totalStepsInRegistry": 0}

        rag = self.indexer.get_rag_store(self.project_settings)
        rag_hits = rag.search(
            user_story_text,
            top_k=self.MAX_RAG_RESULTS,
            project_settings=self.project_settings,
        )
        step_registry = index.get("astRegistry", {}).get("steps", [])
        ast_matches = match_steps_to_story(user_story_text, step_registry, self.MAX_AST_STEPS)

        kg = self.indexer.get_knowledge_graph()
        graph = kg.graph if kg else {}
        return {
            "ragHits": len(rag_hits),
            "astMatches": len(ast_matches),
            "totalStepsInRegistry": len(step_registry),
            "ragTopFiles": [h.get("file") for h in rag_hits[:5]],
            "astTopSteps": [s.get("signature") for s in ast_matches[:5]],
            "knowledgeGraphNodes": graph.get("nodeCount", 0),
            "knowledgeGraphEdges": graph.get("edgeCount", 0),
        }

    def _build_profile_section(self) -> str:
        """Format framework type, paths, and reuse settings."""
        return (
            f"=== CLIENT AUTOMATION FRAMEWORK ===\n"
            f"Type: {self.profile.get('frameworkType')} | "
            f"Language: {self.profile.get('language')} | "
            f"Package: {self.profile.get('basePackage') or 'auto'}\n"
            f"Paths: features={self.profile.get('featurePath')}, "
            f"steps={self.profile.get('stepDefPath')}, "
            f"pages={self.profile.get('pageObjectPath')}\n"
            f"Reuse Existing Steps: {self.profile.get('reuseExistingSteps', True)}\n"
            f"Intelligence: Graphify knowledge graph + RAG semantic search + Java AST step registry"
        )

    def _build_knowledge_graph_section(
        self,
        user_story_text: str,
        index: dict | None,
        knowledge_graph: KnowledgeGraphStore | None,
    ) -> str:
        """Inject Graphify relationship chains into the LLM prompt."""
        if not index:
            return ""
        graph = {}
        if knowledge_graph and knowledge_graph.graph:
            graph = knowledge_graph.graph
        else:
            try:
                graph = self.indexer.get_knowledge_graph().graph
            except Exception:
                return ""
        return format_knowledge_graph_for_llm(graph, user_story_text)

    def _build_ast_section(self, user_story_text: str, index: dict) -> str:
        """Match user story text against AST-parsed Cucumber step definitions."""
        step_registry = index.get("astRegistry", {}).get("steps", [])
        if not step_registry:
            return ""

        matches = match_steps_to_story(user_story_text, step_registry, self.MAX_AST_STEPS)
        if not matches:
            return ""

        parts = [
            "=== AST STEP REGISTRY (parsed Java — DO NOT duplicate these steps) ===",
            f"Registry contains {len(step_registry)} steps; {len(matches)} match this story:\n",
        ]

        for step in matches:
            parts.append(
                f"  @{step.get('annotation', '')}(\"{step.get('pattern', '')}\") "
                f"→ {step.get('className', '')}.{step.get('methodName', '')}()"
                f"  [{step.get('file', '')}]"
            )

        page_objects = index.get("astRegistry", {}).get("pageObjects", [])
        if page_objects:
            story_lower = user_story_text.lower()
            related_pages = [
                po for po in page_objects
                if any(
                    w in story_lower
                    for w in re.findall(r"[a-z]{4,}", po.get("className", "").lower())
                )
            ][:3]
            if related_pages:
                parts.append("\n--- Related Page Objects (extend, do not recreate) ---")
                for po in related_pages:
                    method_names = ", ".join(m.get("name", "") for m in po.get("methods", [])[:12])
                    parts.append(
                        f"  {po.get('className', '')} [{po.get('file', '')}] — methods: {method_names}"
                    )

        return "\n".join(parts)

    def _build_keyword_fallback(self, index: dict, user_story_text: str) -> str:
        """Keyword overlap retrieval as fallback when RAG scores are low."""
        relevant = self._retrieve_relevant_keyword(index, user_story_text)
        return self._format_retrieval(relevant, header=(
            "=== KEYWORD-MATCHED ARTIFACTS (supplementary context) ==="
        ))

    def _build_generation_rules(self) -> str:
        """Format rules for reusing or creating framework artifacts."""
        reuse = self.profile.get("reuseExistingSteps", True)
        rules = [
            "=== FRAMEWORK GENERATION RULES ===",
            "1. Match the existing coding style, package structure, and naming conventions from the framework.",
            "2. Use the same import patterns and base classes as existing files in this client framework.",
        ]
        if reuse:
            rules.extend([
                "3. The FRAMEWORK KNOWLEDGE GRAPH (Graphify) shows how features, steps, and page objects connect — follow it.",
                "4. The MANDATORY REUSE CHECK section is authoritative — follow target file paths exactly.",
                "5. REUSE steps in AST/registry in Gherkin; do NOT generate duplicate Java step methods.",
                "6. Only CREATE new step definitions for Gherkin steps with no registry match.",
                "7. EXTEND existing page object classes — add methods only; never create {storyKey}_page_objects classes.",
                "   Page Object section = new methods for the TARGET class from REUSE CHECK (no new public class wrapper).",
                "8. APPEND new scenarios to the target feature file — no duplicate scenario titles.",
            ])
        else:
            rules.append("3. Generate self-contained new test artifacts for this user story.")

        rules.extend([
            "9. Separate output sections with ************Section Break*****************",
            "10. Label sections as **Feature File**:, **Step Definition Code**:, **Page Object Code**: when generating code.",
        ])
        return "\n".join(rules)

    def _retrieve_relevant_keyword(self, index: dict, user_story_text: str) -> dict:
        """Score and rank indexed artifacts by keyword overlap with the story."""
        keywords = self._extract_keywords(user_story_text)
        if not keywords:
            return {"features": [], "stepDefinitions": [], "pageObjects": []}

        scored_features = [
            (self._score_item(keywords, f.get("preview", "") + " ".join(s["name"] for s in f.get("scenarios", []))), f)
            for f in index.get("features", [])
        ]
        scored_steps = [
            (self._score_item(keywords, sd.get("preview", "") + " ".join(s["pattern"] for s in sd.get("steps", []))), sd)
            for sd in index.get("stepDefinitions", [])
        ]
        scored_pages = [
            (self._score_item(keywords, po.get("preview", "") + " " + po.get("className", "")), po)
            for po in index.get("pageObjects", [])
        ]

        scored_features.sort(key=lambda x: x[0], reverse=True)
        scored_steps.sort(key=lambda x: x[0], reverse=True)
        scored_pages.sort(key=lambda x: x[0], reverse=True)

        return {
            "features": [f for _, f in scored_features[: self.MAX_FEATURES] if _ > 0],
            "stepDefinitions": [s for _, s in scored_steps[: self.MAX_STEP_DEFS] if _ > 0],
            "pageObjects": [p for _, p in scored_pages[: self.MAX_PAGE_OBJECTS] if _ > 0],
        }

    def _format_retrieval(self, relevant: dict, header: str = "") -> str:
        """Format retrieved artifacts into a prompt section."""
        title = header or "=== RELEVANT EXISTING FRAMEWORK ARTIFACTS (from indexed repo) ==="
        parts = [title]

        if relevant.get("features"):
            parts.append("\n--- Existing Feature Files ---")
            for feat in relevant["features"]:
                parts.append(f"File: {feat['file']}")
                for sc in feat.get("scenarios", [])[:5]:
                    parts.append(f"  {sc['type']}: {sc['name']}")
                parts.append(f"Preview:\n{feat.get('preview', '')[:self.FEATURE_PREVIEW]}\n")

        if relevant.get("stepDefinitions"):
            parts.append("\n--- Existing Step Definitions (REUSE where applicable) ---")
            for sd in relevant["stepDefinitions"]:
                parts.append(f"File: {sd['file']} | Class: {sd.get('className', '')}")
                for step in sd.get("steps", [])[: self.MAX_STEPS_PER_DEF]:
                    parts.append(f"  {step['signature']}")
                parts.append("")

        if relevant.get("pageObjects"):
            parts.append("\n--- Existing Page Objects (EXTEND where applicable) ---")
            for po in relevant["pageObjects"]:
                methods = ", ".join(po.get("methods", [])[:15])
                parts.append(
                    f"File: {po['file']} | Class: {po.get('className', '')} | Methods: {methods}"
                )
                parts.append(f"Preview:\n{po.get('preview', '')[:self.PAGE_PREVIEW]}\n")

        if len(parts) == 1:
            return ""
        return "\n".join(parts)

    @staticmethod
    def _extract_keywords(text: str) -> set:
        """Extract meaningful keywords from user story text."""
        words = re.findall(r'[a-zA-Z]{3,}', text.lower())
        stopwords = {
            "the", "and", "for", "with", "that", "this", "from", "will", "should",
            "have", "been", "are", "was", "when", "then", "given", "user", "story",
            "description", "summary", "acceptance", "criteria",
        }
        return {w for w in words if w not in stopwords}

    @staticmethod
    def _score_item(keywords: set, text: str) -> int:
        """Count keyword matches in an indexed artifact preview."""
        text_lower = text.lower()
        return sum(1 for kw in keywords if kw in text_lower)


def _extract_story_key_from_text(text: str) -> str:
    match = re.search(r"([A-Z][A-Z0-9]+-\d+)", text or "")
    return match.group(1).upper() if match else "STORY"
