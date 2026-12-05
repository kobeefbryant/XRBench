"""Lightweight bilingual (Simplified Chinese / English) localization for XRBench."""
from __future__ import annotations

import ctypes
import locale
import os

_LANG: str | None = None


def detect_language() -> str:
    env = (os.environ.get("XRBENCH_LANG") or "").strip().lower()
    if env.startswith("zh") or env == "cn":
        return "zh"
    if env.startswith("en"):
        return "en"
    if os.name == "nt":
        try:
            lid = ctypes.windll.kernel32.GetUserDefaultUILanguage()
            if (lid & 0x3FF) == 0x04:  # LANG_CHINESE
                return "zh"
        except Exception:
            pass
    loc = (locale.getlocale()[0] or "").lower()
    if loc.startswith("zh") or "chinese" in loc:
        return "zh"
    return "en"


def get_language() -> str:
    global _LANG
    if _LANG is None:
        _LANG = detect_language()
    return _LANG


def set_language(lang: str | None) -> str:
    global _LANG
    if not lang:
        return get_language()
    norm = lang.strip().lower()
    if norm.startswith("zh") or norm == "cn":
        _LANG = "zh"
    elif norm.startswith("en"):
        _LANG = "en"
    return get_language()


def is_zh() -> bool:
    return get_language() == "zh"


def tr(en: str, zh: str) -> str:
    return zh if is_zh() else en
