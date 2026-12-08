class SkyConnectError(Exception):
    """Base class for errors that are safe to show to the user."""


class ValidationError(SkyConnectError):
    pass


class AuthorizationError(SkyConnectError):
    pass


class NotFoundError(SkyConnectError):
    pass


class StaleUpdateError(SkyConnectError):
    """The update was based on an older version of the record (A3 §5.1)."""
