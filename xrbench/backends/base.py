"""Abstract VR runtime backend interface."""
from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from xrbench.config import GameProfile


class VRBackend(ABC):
    """Common interface for headless/virtual VR runtimes (OpenXR-Simulator, SteamVR+DeskEarth)."""

    name: str = "base"

    def __init__(self, profile: GameProfile) -> None:
        self.profile = profile

    @abstractmethod
    def doctor(self) -> list[dict[str, Any]]:
        """Return diagnostic checks: [{name, ok, detail, fix?}]."""

    @abstractmethod
    def prepare_launch_env(self, base_env: dict[str, str] | None = None) -> dict[str, str]:
        """Return environment variables needed to route a target game into this virtual runtime."""

    @abstractmethod
    def ensure_runtime(self) -> bool:
        """Ensure the VR runtime/service is ready (no-op for in-process OpenXR runtimes)."""

    @abstractmethod
    def status(self) -> dict[str, Any]:
        """Query live runtime status."""

    @abstractmethod
    def set_head_pose(
        self,
        pos: tuple[float, float, float] | None = None,
        yaw: float = 0.0,
        pitch: float = 0.0,
        roll: float = 0.0,
    ) -> bool:
        """Set virtual HMD position (meters) and orientation (degrees)."""

    @abstractmethod
    def set_controller(
        self,
        hand: str,
        pos: tuple[float, float, float] | None = None,
        rot: tuple[float, float, float, float] | None = None,
        yaw: float = 0.0,
        pitch: float = 0.0,
        trigger: float = 0.0,
        buttons: int = 0,
        button_a: bool = False,
    ) -> bool:
        """Set virtual controller pose and inputs."""

    @abstractmethod
    def capture_screenshot(
        self,
        out_path: Path,
        *,
        layer: str = "projection",
        eye: str = "both",
        timeout: float = 8.0,
    ) -> Path | None:
        """Capture a screenshot directly from the virtual VR compositor."""

    def capture_burst(
        self,
        out_dir: Path,
        *,
        frames: int = 20,
        step_pose: bool = False,
        timeout: float = 20.0,
    ) -> dict[str, Any]:
        """Capture consecutive frames for temporal flicker and stereo analysis."""
        raise NotImplementedError(f"{self.name} backend does not support native burst capture")

    def close(self) -> None:
        """Clean up backend handles."""
