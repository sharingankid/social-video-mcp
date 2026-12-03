"""Sending direct messages on Instagram and TikTok (version 2, opt-in).

There is no official API for personal accounts: Instagram's only works for professional accounts and
only to answer someone who wrote first, TikTok's is for business accounts and closed in the EEA, the UK
and Switzerland. So a message is sent the way a person would send it: a browser opens the conversation
with the account's saved cookies, types the text and presses Enter.

Guardrails (see guard.py): one recipient per message, a confirmation for every message, a daily cap,
a minimum delay between two messages, and a refusal to send the same text to many people.
"""

from .errors import MessagingError
from .recipients import MAX_TEXT_CHARS, MESSAGING_PLATFORMS, Recipient, check_text, parse_recipient

__all__ = [
    "MAX_TEXT_CHARS",
    "MESSAGING_PLATFORMS",
    "MessagingError",
    "Recipient",
    "check_text",
    "parse_recipient",
]
