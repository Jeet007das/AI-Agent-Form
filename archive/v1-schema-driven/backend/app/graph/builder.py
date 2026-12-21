"""The single assistant workflow (blueprint section 5):

load_context → classify_intent → extract_candidates → resolve_values → deterministic_validate
  → build_patch → persist_pending_patch → await_patch_ack → record_patch_applied (or stale/rejected/superseded)
  → completeness_check → clarify → await_input            (next user message loops to load_context)
                       → review_summary → await_input      (Confirm resumes into idempotent_submit → END)
"""

from __future__ import annotations

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from app.graph import nodes as n
from app.graph.state import AssistantState, GraphDeps


def route_after_load(state: AssistantState) -> str:
    return "resolve_values" if state.get("reevaluate") else "classify_intent"


AssistantGraph = CompiledStateGraph[AssistantState, GraphDeps, AssistantState, AssistantState]


def build_graph(checkpointer: BaseCheckpointSaver) -> AssistantGraph:
    g = StateGraph(AssistantState, context_schema=GraphDeps)

    g.add_node("load_context", n.load_context)
    g.add_node("classify_intent", n.classify_intent)
    g.add_node("extract_candidates", n.extract_candidates)
    g.add_node("finish_failed_turn", n.finish_failed_turn)
    g.add_node("resolve_values", n.resolve_values)
    g.add_node("deterministic_validate", n.deterministic_validate)
    g.add_node("build_patch", n.build_patch_node)
    g.add_node("persist_pending_patch", n.persist_pending_patch)
    g.add_node("await_patch_ack", n.await_patch_ack)
    g.add_node("record_patch_applied", n.record_patch_applied)
    g.add_node("mark_patch_stale", n.mark_patch_stale)
    g.add_node("mark_patch_rejected", n.mark_patch_rejected)
    g.add_node("supersede_patch", n.supersede_patch)
    g.add_node("completeness_check", n.completeness_check)
    g.add_node("clarify", n.clarify)
    g.add_node("review_summary", n.review_summary)
    g.add_node("await_input", n.await_input)
    g.add_node("idempotent_submit", n.idempotent_submit)

    g.add_edge(START, "load_context")
    g.add_conditional_edges("load_context", route_after_load, ["classify_intent", "resolve_values"])
    g.add_edge("classify_intent", "extract_candidates")
    g.add_conditional_edges("extract_candidates", n.route_after_extract, ["finish_failed_turn", "resolve_values"])
    g.add_edge("finish_failed_turn", "await_input")
    g.add_edge("resolve_values", "deterministic_validate")
    g.add_conditional_edges("deterministic_validate", n.route_after_validate, ["build_patch", "completeness_check"])
    g.add_conditional_edges("build_patch", n.route_after_build, ["persist_pending_patch", "completeness_check"])
    g.add_edge("persist_pending_patch", "await_patch_ack")
    g.add_conditional_edges(
        "await_patch_ack",
        n.route_after_ack,
        [
            "record_patch_applied",
            "mark_patch_stale",
            "mark_patch_rejected",
            "supersede_patch",
            "await_patch_ack",
        ],
    )
    g.add_conditional_edges(
        "record_patch_applied",
        n.route_after_record,
        ["mark_patch_stale", "mark_patch_rejected", "completeness_check"],
    )
    g.add_conditional_edges("mark_patch_stale", n.route_after_stale, ["load_context", "completeness_check"])
    g.add_edge("mark_patch_rejected", "completeness_check")
    g.add_edge("supersede_patch", "load_context")
    g.add_conditional_edges("completeness_check", n.route_after_completeness, ["clarify", "review_summary"])
    g.add_edge("clarify", "await_input")
    g.add_edge("review_summary", "await_input")
    g.add_conditional_edges("await_input", n.route_after_input, ["load_context", "idempotent_submit", "await_input"])
    g.add_conditional_edges(
        "idempotent_submit", n.route_after_submit, {"end": END, "completeness_check": "completeness_check"}
    )
    return g.compile(checkpointer=checkpointer)
