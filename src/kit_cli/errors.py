"""One error type for every refusal; its code is the process exit code (design.md, exit codes)."""

REFUSED = 1
USAGE = 2


class KitError(Exception):
    """A refusal or a usage error: the message goes to stderr, the code is the exit code."""

    def __init__(self, message: str, code: int = REFUSED) -> None:
        super().__init__(message)
        self.code = code
