"""Pipeline hooks — post-execution and extension points."""

from .post_execution import run_post_execution_hooks

__all__ = ["run_post_execution_hooks"]
