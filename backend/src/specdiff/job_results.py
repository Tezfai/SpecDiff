"""How a background job says that it did not succeed. Each message is written for people."""


class GiveUp(Exception):
    """Trying again cannot help."""


class TryLater(Exception):
    """It failed now, but can work later: after `seconds`, or longer after several attempts."""

    def __init__(self, message: str, seconds: float = 0) -> None:
        super().__init__(message)
        self.seconds = seconds


class NotYet(Exception):
    """Nothing was tried, because something else must end first. This is not an attempt."""

    def __init__(self, seconds: float) -> None:
        super().__init__(f"again in {seconds} seconds")
        self.seconds = seconds
