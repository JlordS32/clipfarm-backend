class InvocationBudgetExhausted(RuntimeError):
    """The source has used its model invocation or rerender budget."""


class ModelAccountUnavailable(RuntimeError):
    """The model account is blocked until an owner resumes it."""


class InvocationSlotOccupied(RuntimeError):
    """Another model invocation holds the account's single slot; retrying later can succeed."""


class QueueCapacityReached(ValueError):
    """The total or per-stream active run backlog is full; submitting again later can succeed."""
