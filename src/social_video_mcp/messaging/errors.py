"""Messaging errors: readable sentences, returned to the user as is."""


class MessagingError(Exception):
    """A message could not be prepared or sent."""


class NotSentError(MessagingError):
    """Nothing was sent (safe to retry once the cause is fixed)."""


class MaybeSentError(MessagingError):
    """The send was attempted and its outcome is unknown: never retry automatically."""
