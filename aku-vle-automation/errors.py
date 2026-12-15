"""Errors the assistant can recover from."""


class SessionExpired(RuntimeError):
    """The VLE is showing the login page again."""


class ActivityProblem(RuntimeError):
    """An activity could not be finished. The message is safe to store."""
