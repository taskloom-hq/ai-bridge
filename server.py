"""
AI Bridge Root Compatibility Entrypoint
src.ai_bridge.server로 위임합니다.
"""

import sys
from pathlib import Path

# src 디렉터리를 sys.path에 추가
SRC_DIR = Path(__file__).parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from ai_bridge.server import (
    AIBridge,
    REQUIRED_SCHEMA,
    list_pending_tasks,
    claim_task,
    save_result,
    mark_failed,
    get_handoff_brief,
    main,
    mcp,
)

__all__ = [
    "AIBridge",
    "REQUIRED_SCHEMA",
    "list_pending_tasks",
    "claim_task",
    "save_result",
    "mark_failed",
    "get_handoff_brief",
    "main",
    "mcp",
]

if __name__ == "__main__":
    main()
