"""Assembles the LangGraph agent from nodes and edges.

This is the entry point for running the graph. Call compile_graph()
to get a compiled graph, then invoke it with an initial state.

Usage:
    from app.graph.builder import compile_graph

    graph = compile_graph()
    result = await graph.ainvoke({
        "account_id": "cus_xxx",
        "since": None,
    })
"""

from langgraph.graph import END, StateGraph

from app.graph.edges import (
    after_guardrail,
    after_human_approval,
    after_ingest,
    after_reasoning,
)
from app.graph.nodes import (
    action_recommender_node,
    execute_node,
    guardrail_node,
    human_approval_node,
    ingest_node,
    profile_builder_node,
    reasoning_node,
    signal_extraction_node,
)
from app.graph.state import SignalState


def compile_graph() -> StateGraph:
    """Build and compile the Signal agent graph.

    Node flow:
        ingest → profile_builder → signal_extraction → reasoning
            → action_recommender → guardrail → human_approval → execute

    Conditional edges:
        - after ingest: no events → END
        - after reasoning: no action → END
        - after guardrail: blocked → END
        - after human_approval: rejected → END

    Returns:
        A compiled LangGraph StateGraph ready for ainvoke().
    """
    builder = StateGraph(SignalState)

    # ── Register all 8 nodes ────────────────────────────
    builder.add_node("ingest", ingest_node)
    builder.add_node("profile_builder", profile_builder_node)
    builder.add_node("signal_extraction", signal_extraction_node)
    builder.add_node("reasoning", reasoning_node)
    builder.add_node("action_recommender", action_recommender_node)
    builder.add_node("guardrail", guardrail_node)
    builder.add_node("human_approval", human_approval_node)
    builder.add_node("execute", execute_node)

    # ── Edges ───────────────────────────────────────────

    # Entry point
    builder.set_entry_point("ingest")

    # ingest → profile_builder (or END if no events)
    builder.add_conditional_edges("ingest", after_ingest, {
        "profile_builder": "profile_builder",
        "__end__": END,
    })

    # Linear chain: profile → signals → reasoning
    builder.add_edge("profile_builder", "signal_extraction")
    builder.add_edge("signal_extraction", "reasoning")

    # reasoning → action_recommender (or END if no action)
    builder.add_conditional_edges("reasoning", after_reasoning, {
        "action_recommender": "action_recommender",
        "__end__": END,
    })

    # action_recommender → guardrail
    builder.add_edge("action_recommender", "guardrail")

    # guardrail → human_approval (or END if blocked)
    builder.add_conditional_edges("guardrail", after_guardrail, {
        "human_approval": "human_approval",
        "__end__": END,
    })

    # human_approval → execute (or END if rejected)
    builder.add_conditional_edges("human_approval", after_human_approval, {
        "execute": "execute",
        "__end__": END,
    })

    # execute → END
    builder.add_edge("execute", END)

    return builder.compile()