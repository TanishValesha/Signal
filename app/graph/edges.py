"""Conditional edge logic for the LangGraph agent.

Each function here decides which node to route to next based on
the current state. This is what makes the graph "conditional" —
it's not a fixed linear pipeline, it adapts based on data.
"""

from app.graph.state import SignalState


def after_ingest(state: SignalState) -> str:
    """After ingest: if no new events, skip to END.

    Why: Running the full graph with zero new events wastes
    compute and would produce stale recommendations. This
    short-circuit keeps the daily scheduler efficient.
    """
    events = state.get("events", [])
    if not events:
        return "__end__"
    return "profile_builder"


def after_reasoning(state: SignalState) -> str:
    """After reasoning: if no action recommended, skip to END.

    Why: If no hypothesis triggered (account is healthy),
    there's nothing to approve or execute. Save the human
    reviewer's time.
    """
    action = state.get("recommended_action")
    if action is None:
        return "__end__"
    return "action_recommender"


def after_guardrail(state: SignalState) -> str:
    """After guardrail: if blocked, skip to END.

    Why: If the same action was already recommended within
    the cooldown period, we don't bother the human reviewer
    with a duplicate.
    """
    if not state.get("guardrail_passed", True):
        return "__end__"
    return "human_approval"


def after_human_approval(state: SignalState) -> str:
    """After human approval: if rejected, skip to END.

    Why: Rejected recommendations don't get executed.
    """
    if not state.get("approval_granted", False):
        return "__end__"
    return "execute"