"""Research DAG: nodes, edges, entropy history."""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any


class NodeStatus(str, Enum):
    PLANNED = "planned"
    EXPLORING = "exploring"
    AUDITING = "auditing"
    APPROVED = "approved"
    REJECTED = "rejected"
    WRITTEN = "written"


@dataclass
class ResearchFact:
    """Single verified fact collected by Guide and scored by Auditor."""

    id: str
    text: str
    source: str = ""
    url: str = ""
    weight: float = 1.0
    unique: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ResearchFact:
        return cls(
            id=str(data.get("id", "")),
            text=str(data.get("text", "")),
            source=str(data.get("source", "")),
            url=str(data.get("url", "")),
            weight=float(data.get("weight", 1.0)),
            unique=bool(data.get("unique", True)),
        )


@dataclass
class ResearchNode:
    id: str
    title: str
    status: NodeStatus = NodeStatus.PLANNED
    parent_ids: list[str] = field(default_factory=list)
    # facts — верифіковані Auditor (лишаються порожніми після reject)
    facts: list[ResearchFact] = field(default_factory=list)
    # collected_facts — сирий зібраний Guide матеріал (не скидається при reject)
    collected_facts: list[ResearchFact] = field(default_factory=list)
    guide_summary: str = ""
    auditor_score: float = 0.0
    auditor_feedback: str = ""
    memory_note_id: str = ""
    kanban_task_id: int | None = None
    search_queries: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "status": self.status.value,
            "parent_ids": list(self.parent_ids),
            "facts": [f.to_dict() for f in self.facts],
            "collected_facts": [f.to_dict() for f in self.collected_facts],
            "guide_summary": self.guide_summary,
            "auditor_score": self.auditor_score,
            "auditor_feedback": self.auditor_feedback,
            "memory_note_id": self.memory_note_id,
            "kanban_task_id": self.kanban_task_id,
            "search_queries": list(self.search_queries),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ResearchNode:
        try:
            status = NodeStatus(data.get("status", "planned"))
        except ValueError:
            status = NodeStatus.PLANNED
        facts = [ResearchFact.from_dict(f) for f in (data.get("facts") or []) if isinstance(f, dict)]
        collected_raw = data.get("collected_facts")
        if collected_raw:
            collected = [
                ResearchFact.from_dict(f) for f in collected_raw if isinstance(f, dict)
            ]
        else:
            # Старі збережені run: Guide писав лише в facts
            collected = list(facts)
        return cls(
            id=str(data.get("id", "")),
            title=str(data.get("title", "")),
            status=status,
            parent_ids=[str(p) for p in (data.get("parent_ids") or [])],
            facts=facts,
            collected_facts=collected,
            guide_summary=str(data.get("guide_summary", "")),
            auditor_score=float(data.get("auditor_score", 0.0)),
            auditor_feedback=str(data.get("auditor_feedback", "")),
            memory_note_id=str(data.get("memory_note_id", "")),
            kanban_task_id=data.get("kanban_task_id"),
            search_queries=[str(q) for q in (data.get("search_queries") or [])],
        )


@dataclass
class ResearchDAG:
    """Directed acyclic graph of research sub-tasks."""

    nodes: dict[str, ResearchNode] = field(default_factory=dict)
    edges: list[tuple[str, str]] = field(default_factory=list)
    entropy_history: list[dict[str, Any]] = field(default_factory=list)
    cycle: int = 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "nodes": {k: v.to_dict() for k, v in self.nodes.items()},
            "edges": [[a, b] for a, b in self.edges],
            "entropy_history": list(self.entropy_history),
            "cycle": self.cycle,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> ResearchDAG:
        if not data:
            return cls()
        nodes_raw = data.get("nodes") or {}
        nodes = {
            str(k): ResearchNode.from_dict(v)
            for k, v in nodes_raw.items()
            if isinstance(v, dict)
        }
        edges: list[tuple[str, str]] = []
        for e in data.get("edges") or []:
            if isinstance(e, (list, tuple)) and len(e) >= 2:
                edges.append((str(e[0]), str(e[1])))
        return cls(
            nodes=nodes,
            edges=edges,
            entropy_history=list(data.get("entropy_history") or []),
            cycle=int(data.get("cycle", 1)),
        )

    def get_node(self, node_id: str) -> ResearchNode | None:
        return self.nodes.get(node_id)

    def add_node(self, node: ResearchNode) -> None:
        self.nodes[node.id] = node

    def add_edge(self, from_id: str, to_id: str) -> None:
        pair = (from_id, to_id)
        if pair not in self.edges:
            self.edges.append(pair)

    def dependencies_met(self, node_id: str) -> bool:
        """True if all parent nodes are approved or written."""
        node = self.nodes.get(node_id)
        if not node:
            return False
        for pid in node.parent_ids:
            parent = self.nodes.get(pid)
            if not parent:
                return False
            if parent.status not in (NodeStatus.APPROVED, NodeStatus.WRITTEN):
                return False
        return True

    def ready_nodes(self) -> list[ResearchNode]:
        """Nodes that can start exploration (planned, deps met)."""
        out: list[ResearchNode] = []
        for node in self.nodes.values():
            if node.status == NodeStatus.PLANNED and self.dependencies_met(node.id):
                out.append(node)
        return out

    def rejected_nodes(self) -> list[ResearchNode]:
        return [n for n in self.nodes.values() if n.status == NodeStatus.REJECTED]

    def approved_unwritten(self) -> list[ResearchNode]:
        return [n for n in self.nodes.values() if n.status == NodeStatus.APPROVED]

    def all_facts(self) -> list[ResearchFact]:
        """Верифіковані факти (approved/written вузли після Auditor)."""
        facts: list[ResearchFact] = []
        for node in self.nodes.values():
            facts.extend(node.facts)
        return facts

    def all_collected_facts(self) -> list[ResearchFact]:
        """Усі факти, зібрані Guide (включно з відхиленими вузлами)."""
        facts: list[ResearchFact] = []
        for node in self.nodes.values():
            facts.extend(node.collected_facts)
        return facts

    def all_terminal(self) -> bool:
        """All nodes written or no more work."""
        if not self.nodes:
            return False
        return all(n.status == NodeStatus.WRITTEN for n in self.nodes.values())

    def has_pending_work(self) -> bool:
        for node in self.nodes.values():
            if node.status in (
                NodeStatus.PLANNED,
                NodeStatus.EXPLORING,
                NodeStatus.AUDITING,
                NodeStatus.APPROVED,
                NodeStatus.REJECTED,
            ):
                return True
        return False

    def summary_for_ui(self) -> list[dict[str, Any]]:
        return [
            {
                "id": n.id,
                "title": n.title,
                "status": n.status.value,
                "facts": len(n.facts),
                "collected": len(n.collected_facts),
            }
            for n in self.nodes.values()
        ]

    def merge_plan(self, nodes: list[dict[str, Any]], edges: list[list[str]]) -> None:
        """Merge ChiefEditor plan into DAG (add new nodes, update edges)."""
        for raw in nodes:
            nid = str(raw.get("id", ""))
            if not nid:
                continue
            if nid in self.nodes:
                existing = self.nodes[nid]
                if raw.get("title"):
                    existing.title = str(raw["title"])
                if raw.get("search_queries"):
                    existing.search_queries = [str(q) for q in raw["search_queries"]]
                if raw.get("parent_ids"):
                    existing.parent_ids = [str(p) for p in raw["parent_ids"]]
            else:
                self.nodes[nid] = ResearchNode(
                    id=nid,
                    title=str(raw.get("title", nid)),
                    parent_ids=[str(p) for p in (raw.get("parent_ids") or [])],
                    search_queries=[str(q) for q in (raw.get("search_queries") or [])],
                )
        for e in edges:
            if len(e) >= 2:
                self.add_edge(str(e[0]), str(e[1]))

    def reset_rejected(self) -> list[str]:
        """Reset rejected nodes to planned for backtrack replanning."""
        ids: list[str] = []
        for node in self.nodes.values():
            if node.status == NodeStatus.REJECTED:
                node.status = NodeStatus.PLANNED
                node.facts = []
                node.collected_facts = []
                node.guide_summary = ""
                node.auditor_score = 0.0
                node.auditor_feedback = ""
                ids.append(node.id)
        return ids
