"""Pluggable virtual VR runtime backends."""
from __future__ import annotations

from xrbench.backends.base import VRBackend
from xrbench.backends.openxr_sim import OpenXRSimBackend
from xrbench.backends.steamvr_deskearth import SteamVRDeskEarthBackend
from xrbench.config import GameProfile


def create_backend(profile: GameProfile) -> VRBackend:
    name = (profile.backend or "openxr_sim").lower()
    if name in ("openxr_sim", "openxr", "openxr-simulator"):
        return OpenXRSimBackend(profile)
    if name in ("steamvr_deskearth", "deskearth", "openvr", "steamvr"):
        return SteamVRDeskEarthBackend(profile)
    raise ValueError(f"Unsupported backend: {profile.backend}")


__all__ = ["VRBackend", "OpenXRSimBackend", "SteamVRDeskEarthBackend", "create_backend"]
