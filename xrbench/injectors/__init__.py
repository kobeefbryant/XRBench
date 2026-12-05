"""Pluggable game launch & DLL injection adapters (native, UEVR, Revive)."""
from __future__ import annotations

from xrbench.config import GameProfile
from xrbench.injectors.revive import ReviveInjector
from xrbench.injectors.uevr import UEVRInjector


def create_injector(profile: GameProfile):
    kind = (profile.injector or "none").lower()
    if kind == "uevr":
        return UEVRInjector(profile)
    if kind == "revive":
        return ReviveInjector(profile)
    return None


__all__ = ["UEVRInjector", "ReviveInjector", "create_injector"]
