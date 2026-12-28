"""Stable deck contract. Load the mart-dependent builder only on demand."""

from typing import TYPE_CHECKING

from .models import DeckPayload, NarrativePayload

if TYPE_CHECKING:
    from .builder import build_deck_payload

__all__ = ["DeckPayload", "NarrativePayload", "build_deck_payload"]


def __getattr__(name: str):
    if name == "build_deck_payload":
        from .builder import build_deck_payload

        return build_deck_payload
    raise AttributeError(name)
