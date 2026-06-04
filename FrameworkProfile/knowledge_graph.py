"""
Graphify: build a framework knowledge graph (feature → step → page object) for LLM context.
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from FrameworkProfile.ast_parser import _normalize_step_pattern

GHERKIN_STEP = re.compile(
    r"^\s*(Given|When|Then|And|But)\s+(.+)$",
    re.MULTILINE | re.IGNORECASE,
)
SCENARIO_BLOCK = re.compile(
    r"^\s*(Scenario(?: Outline)?|Background):.+?(?=^\s*(?:Scenario(?: Outline)?|Background):|\Z)",
    re.MULTILINE | re.DOTALL | re.IGNORECASE,
)
SCENARIO_TITLE = re.compile(
    r"^\s*(Scenario(?: Outline)?|Background):\s*(.+)$",
    re.MULTILINE | re.IGNORECASE,
)
PO_CALL = re.compile(r"pom\.get(\w+)\(\)\.(\w+)\s*\(", re.IGNORECASE)
STEP_BODY_PATTERN = re.compile(
    r"@(?:Given|When|Then|And|But)\s*\(\s*\"([^\"]+)\"\s*\)\s*"
    r"(?:public|private|protected)\s+[\w<>\[\],\s,?]+\s+(\w+)\s*\([^)]*\)\s*\{([^}]*(?:\{[^}]*\}[^}]*)*)\}",
    re.DOTALL | re.IGNORECASE,
)


def _node_id(node_type: str, key: str) -> str:
    safe = re.sub(r"[^\w\-.:]+", "_", key)[:180]
    return f"{node_type}:{safe}"


def _getter_to_class(getter: str) -> str:
    name = getter.strip()
    if name.lower().startswith("get") and len(name) > 3:
        return name[3:]
    return name


class KnowledgeGraphStore:
    """Persist and query the framework knowledge graph."""

    FILENAME = "knowledge_graph.json"

    def __init__(self, index_dir: Path):
        self.index_dir = Path(index_dir)
        self.path = self.index_dir / self.FILENAME
        self.graph: dict[str, Any] = {}

    def load(self) -> bool:
        if not self.path.exists():
            return False
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                self.graph = json.load(f)
            return bool(self.graph.get("nodes"))
        except (OSError, json.JSONDecodeError):
            return False

    def save(self) -> None:
        self.index_dir.mkdir(parents=True, exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(self.graph, f, indent=2, ensure_ascii=False)

    @property
    def node_count(self) -> int:
        return len(self.graph.get("nodes", []))

    @property
    def edge_count(self) -> int:
        return len(self.graph.get("edges", []))


def graphify_index(
    index: dict,
    repo_path: str = "",
) -> dict[str, Any]:
    """
    Build knowledge graph from framework index + optional repo files.

    Nodes: feature_file, scenario, step_pattern, step_method, step_class,
           page_class, page_method.
    Edges: contains, uses_step, implemented_by, belongs_to, calls.
    """
    nodes: dict[str, dict] = {}
    edges: list[dict] = []
    pattern_to_step: dict[str, str] = {}

    def add_node(node_type: str, key: str, label: str, **meta) -> str:
        nid = _node_id(node_type, key)
        if nid not in nodes:
            nodes[nid] = {"id": nid, "type": node_type, "label": label, **meta}
        return nid

    def add_edge(frm: str, to: str, edge_type: str) -> None:
        if frm and to and frm != to:
            edges.append({"from": frm, "to": to, "type": edge_type})

    step_registry = index.get("astRegistry", {}).get("steps", [])
    for step in step_registry:
        pattern = step.get("pattern", "")
        if not pattern:
            continue
        norm = step.get("normalizedPattern") or _normalize_step_pattern(pattern)
        class_name = step.get("className", "")
        method_name = step.get("methodName", "")
        file_path = step.get("file", "").replace("\\", "/")

        pat_id = add_node(
            "step_pattern", norm, pattern,
            pattern=pattern, normalized=norm, annotation=step.get("annotation", ""),
        )
        pattern_to_step[norm] = pat_id
        pattern_to_step[pattern.lower()] = pat_id

        cls_id = add_node("step_class", class_name, class_name, file=file_path)
        meth_id = add_node(
            "step_method",
            f"{class_name}.{method_name}",
            f"{class_name}.{method_name}()",
            className=class_name,
            methodName=method_name,
            file=file_path,
            pattern=pattern,
        )
        add_edge(pat_id, meth_id, "implemented_by")
        add_edge(meth_id, cls_id, "belongs_to")

    po_class_methods: dict[str, set[str]] = {}
    for po in index.get("pageObjects", []):
        class_name = po.get("className", "")
        file_path = po.get("file", "").replace("\\", "/")
        if not class_name:
            continue
        cls_id = add_node("page_class", class_name, class_name, file=file_path)
        for method in po.get("methods", [])[:80]:
            po_class_methods.setdefault(class_name, set()).add(method)
            meth_id = add_node(
                "page_method",
                f"{class_name}.{method}",
                f"{class_name}.{method}()",
                className=class_name,
                methodName=method,
                file=file_path,
            )
            add_edge(meth_id, cls_id, "belongs_to")

    for sd in index.get("stepDefinitions", []):
        content = _read_file(repo_path, sd.get("file", "")) or sd.get("preview", "")
        class_name = sd.get("className", "")
        for match in STEP_BODY_PATTERN.finditer(content):
            pattern, method_name, body = match.group(1), match.group(2), match.group(3)
            norm = _normalize_step_pattern(pattern)
            pat_id = pattern_to_step.get(norm) or add_node(
                "step_pattern", norm, pattern, pattern=pattern, normalized=norm,
            )
            meth_id = add_node(
                "step_method",
                f"{class_name}.{method_name}",
                f"{class_name}.{method_name}()",
                className=class_name,
                methodName=method_name,
                file=sd.get("file", ""),
                pattern=pattern,
            )
            add_edge(pat_id, meth_id, "implemented_by")
            for getter, po_method in PO_CALL.findall(body):
                po_class = _getter_to_class(getter)
                if po_class not in po_class_methods:
                    add_node("page_class", po_class, po_class, file="")
                po_meth_id = add_node(
                    "page_method",
                    f"{po_class}.{po_method}",
                    f"{po_class}.{po_method}()",
                    className=po_class,
                    methodName=po_method,
                )
                add_edge(meth_id, po_meth_id, "calls")

    for feat in index.get("features", []):
        file_path = feat.get("file", "").replace("\\", "/")
        content = _read_file(repo_path, file_path) or feat.get("preview", "")
        feat_id = add_node("feature_file", file_path, file_path, file=file_path)

        for block_match in SCENARIO_BLOCK.finditer(content):
            block = block_match.group(0)
            title_match = SCENARIO_TITLE.search(block)
            sc_type = title_match.group(1).strip() if title_match else "Scenario"
            sc_name = title_match.group(2).strip() if title_match else "Unnamed"
            sc_body = block
            sc_id = add_node(
                "scenario",
                f"{file_path}::{sc_name}",
                sc_name,
                file=file_path,
                scenarioType=sc_type,
            )
            add_edge(feat_id, sc_id, "contains")

            for step_match in GHERKIN_STEP.finditer(sc_body):
                keyword = step_match.group(1)
                text = step_match.group(2).strip()
                norm = _normalize_step_pattern(text)
                pat_id = pattern_to_step.get(norm)
                if not pat_id:
                    pat_id = add_node(
                        "step_pattern", norm, text,
                        pattern=text, normalized=norm, annotation=keyword,
                        orphan=True,
                    )
                step_node = add_node(
                    "gherkin_step",
                    f"{file_path}::{sc_name}::{norm}",
                    f"{keyword} {text}",
                    keyword=keyword,
                    text=text,
                )
                add_edge(sc_id, step_node, "uses_step")
                add_edge(step_node, pat_id, "maps_to")

    graph = {
        "version": 1,
        "builtAt": datetime.now(timezone.utc).isoformat(),
        "nodeCount": len(nodes),
        "edgeCount": len(edges),
        "nodes": list(nodes.values()),
        "edges": edges,
        "patternIndex": {k: v for k, v in pattern_to_step.items() if len(k) < 120},
    }
    return graph


def _read_file(repo_path: str, rel_path: str) -> str:
    if not repo_path or not rel_path:
        return ""
    abs_path = os.path.join(repo_path, rel_path.replace("\\", "/"))
    if not os.path.isfile(abs_path):
        return ""
    try:
        with open(abs_path, "r", encoding="utf-8", errors="ignore") as f:
            return f.read()
    except OSError:
        return ""


def query_graph_for_story(graph: dict, story_text: str, max_nodes: int = 40) -> dict:
    """Return a story-relevant subgraph using step registry matching + keyword overlap."""
    if not graph or not graph.get("nodes"):
        return {"nodes": [], "edges": [], "paths": []}

    nodes_by_id = {n["id"]: n for n in graph["nodes"]}
    seed_ids: set[str] = set()

    step_like = [
        n for n in graph["nodes"]
        if n.get("type") in ("step_pattern", "step_method", "page_class", "page_method", "scenario")
    ]
    story_lower = (story_text or "").lower()
    story_tokens = set(re.findall(r"[a-z]{4,}", story_lower))

    for node in step_like:
        blob = " ".join([
            node.get("label", ""),
            node.get("pattern", ""),
            node.get("className", ""),
            node.get("methodName", ""),
            node.get("file", ""),
        ]).lower()
        if any(t in blob for t in story_tokens):
            seed_ids.add(node["id"])

    adj_out: dict[str, list[str]] = {}
    adj_in: dict[str, list[str]] = {}
    for edge in graph.get("edges", []):
        adj_out.setdefault(edge["from"], []).append(edge["to"])
        adj_in.setdefault(edge["to"], []).append(edge["from"])

    visited: set[str] = set()
    queue = list(seed_ids)
    while queue and len(visited) < max_nodes:
        nid = queue.pop(0)
        if nid in visited or nid not in nodes_by_id:
            continue
        visited.add(nid)
        for neighbor in adj_out.get(nid, []) + adj_in.get(nid, []):
            if neighbor not in visited:
                queue.append(neighbor)

    sub_nodes = [nodes_by_id[nid] for nid in visited if nid in nodes_by_id]
    sub_edges = [
        e for e in graph.get("edges", [])
        if e["from"] in visited and e["to"] in visited
    ]
    paths = _extract_paths(sub_nodes, sub_edges)
    if not paths:
        paths = _extract_step_po_paths(sub_nodes, sub_edges)
    return {"nodes": sub_nodes, "edges": sub_edges, "paths": paths}


def _extract_paths(nodes: list[dict], edges: list[dict]) -> list[str]:
    """Human-readable chains: feature → scenario → step → page method."""
    by_id = {n["id"]: n for n in nodes}
    lines = []
    features = [n for n in nodes if n.get("type") == "feature_file"]
    for feat in features[:5]:
        feat_edges = [e for e in edges if e["from"] == feat["id"] and e["type"] == "contains"]
        for fe in feat_edges[:6]:
            sc = by_id.get(fe["to"])
            if not sc:
                continue
            chain = [f"Feature file: {feat.get('label', '')}", f"  Scenario: {sc.get('label', '')}"]
            for e in edges:
                if e["from"] != sc["id"]:
                    continue
                target = by_id.get(e["to"])
                if not target:
                    continue
                if target.get("type") == "gherkin_step":
                    chain.append(f"    → {target.get('label', '')}")
                    for e2 in edges:
                        if e2["from"] != target["id"]:
                            continue
                        pat = by_id.get(e2["to"])
                        if pat and pat.get("type") == "step_pattern":
                            for e3 in edges:
                                if e3["from"] != pat["id"] or e3["type"] != "implemented_by":
                                    continue
                                sm = by_id.get(e3["to"])
                                if sm:
                                    chain.append(
                                        f"      → @{pat.get('annotation', 'Step')}"
                                        f" implemented by {sm.get('label', '')}"
                                    )
                                    for e4 in edges:
                                        if e4["from"] != sm["id"] or e4["type"] != "calls":
                                            continue
                                        pm = by_id.get(e4["to"])
                                        if pm:
                                            chain.append(f"        → calls {pm.get('label', '')}")
            if len(chain) > 2:
                lines.append("\n".join(chain))
    return lines[:12]


def _extract_step_po_paths(nodes: list[dict], edges: list[dict]) -> list[str]:
    """Fallback chains from step definition → page object calls."""
    by_id = {n["id"]: n for n in nodes}
    lines = []
    for edge in edges:
        if edge.get("type") != "calls":
            continue
        step = by_id.get(edge.get("from"))
        page = by_id.get(edge.get("to"))
        if not step or not page:
            continue
        lines.append(
            f"Step: {step.get('label', '')} [{step.get('file', '')}]\n"
            f"  → Page object: {page.get('label', '')}"
        )
    for edge in edges:
        if edge.get("type") != "implemented_by":
            continue
        pat = by_id.get(edge.get("from"))
        step = by_id.get(edge.get("to"))
        if pat and step:
            lines.append(
                f"Cucumber: {pat.get('label', '')}\n"
                f"  → Step def: {step.get('label', '')} [{step.get('file', '')}]"
            )
    return lines[:12]


def format_knowledge_graph_for_llm(
    graph: dict,
    story_text: str,
    max_paths: int = 10,
) -> str:
    """Format Graphify subgraph for injection into LLM prompts."""
    if not graph or not graph.get("nodes"):
        return ""

    subgraph = query_graph_for_story(graph, story_text)
    if not subgraph.get("nodes"):
        return ""

    parts = [
        "=== FRAMEWORK KNOWLEDGE GRAPH (Graphify) ===",
        "Relationship map: Feature → Scenario → Gherkin step → Step definition → Page object method.",
        f"Graph: {graph.get('nodeCount', 0)} nodes, {graph.get('edgeCount', 0)} edges; "
        f"{len(subgraph['nodes'])} relevant to this story.\n",
    ]

    paths = subgraph.get("paths") or []
    if paths:
        parts.append("RELEVANT TEST CHAINS (reuse these links — do not duplicate):")
        for path in paths[:max_paths]:
            parts.append(path)
            parts.append("")
    else:
        by_type: dict[str, list] = {}
        for node in subgraph["nodes"]:
            by_type.setdefault(node.get("type", "other"), []).append(node)

        if by_type.get("step_pattern"):
            parts.append("Step patterns:")
            for n in by_type["step_pattern"][:8]:
                parts.append(f"  - {n.get('label', '')}")

        if by_type.get("step_method"):
            parts.append("Step methods:")
            for n in by_type["step_method"][:8]:
                parts.append(f"  - {n.get('label', '')} [{n.get('file', '')}]")

        if by_type.get("page_class"):
            parts.append("Page objects:")
            for n in by_type["page_class"][:5]:
                methods = [
                    x.get("label", "")
                    for x in subgraph["nodes"]
                    if x.get("type") == "page_method"
                    and x.get("className") == n.get("label")
                ][:10]
                parts.append(f"  - {n.get('label', '')}: {', '.join(methods) or '(see file)'}")

    parts.append(
        "Use this graph when writing Gherkin (existing step text), step defs (wire to page methods), "
        "and page objects (extend classes already in the chain)."
    )
    return "\n".join(parts)


def build_and_save_knowledge_graph(
    index_dir: Path,
    index: dict,
    repo_path: str = "",
) -> KnowledgeGraphStore:
    """Build graph from index and persist to knowledge_graph.json."""
    store = KnowledgeGraphStore(index_dir)
    store.graph = graphify_index(index, repo_path)
    store.save()
    return store
