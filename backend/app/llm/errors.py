"""The one failure type an agent step raises."""


class AgentError(Exception):
    """An agent step cannot finish. `reason` is plain language, shown to the user as is."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason
