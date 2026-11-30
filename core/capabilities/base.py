"""Unified capability interfaces that connectors implement (FileStore, MailBox, ChatChannel, ...)."""

from abc import ABC


class Capability(ABC):
    """Base class for all capability interfaces."""
