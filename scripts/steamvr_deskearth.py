#!/usr/bin/env python3
"""Toggle SteamVR to the DesktopEarthVR deskearth driver. Usage: on|off|show"""
import json, shutil, sys, datetime
from pathlib import Path

CFG = Path(r"C:\Program Files (x86)\Steam\config\steamvr.vrsettings")
BASELINE = Path(r"C:\Tools\XRBench\baseline")
SNAP = BASELINE / "steamvr.vrsettings.before_deskearth.json"

def load():
    return json.loads(CFG.read_text(encoding="utf-8-sig"))

def save(cfg):
    CFG.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "show"
    cfg = load()
    if cmd == "on":
        if not SNAP.exists():
            shutil.copy2(CFG, SNAP)
            print("snapshot:", SNAP)
        cfg.setdefault("steamvr", {}).update({
            "forcedDriver": "deskearth",
            "requireHmd": False,
            "activateMultipleDrivers": False,
            "showMirrorView": True,
        })
        cfg.setdefault("driver_null", {})["enable"] = False
        cfg.setdefault("power", {}).update({
            "pauseCompositorOnStandby": False,
            "turnOffScreensTimeout": 86400.0,
        })
        save(cfg)
        print("deskearth driver ENABLED (null disabled)")
    elif cmd == "off":
        if SNAP.exists():
            shutil.copy2(SNAP, CFG)
            print("restored", SNAP)
        else:
            print("no snapshot; nothing changed")
    elif cmd == "show":
        print(json.dumps({
            "steamvr.driver": cfg.get("steamvr", {}).get("forcedDriver"),
            "steamvr.requireHmd": cfg.get("steamvr", {}).get("requireHmd"),
            "driver_null": cfg.get("driver_null"),
            "power": cfg.get("power"),
        }, indent=2))
    else:
        raise SystemExit(__doc__)

if __name__ == "__main__":
    main()
