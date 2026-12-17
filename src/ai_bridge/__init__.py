"""
AI Bridge Package
"""

from ai_bridge.server import (
    AIBridge,
    list_pending_tasks,
    claim_task,
    save_result,
    mark_failed,
    get_handoff_brief,
    main,
)

__all__ = [
    "AIBridge",
    "list_pending_tasks",
    "claim_task",
    "save_result",
    "mark_failed",
    "get_handoff_brief",
    "main",
]
__version__ = "0.3.0"
