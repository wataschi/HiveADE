"""Research pipeline middleware: dedup, soft-fail, loop detection, compression."""
from app.pipeline.research.middleware.context import research_context, set_research_context
from app.pipeline.research.middleware.executor import execute_research_tool

__all__ = ["research_context", "set_research_context", "execute_research_tool"]
