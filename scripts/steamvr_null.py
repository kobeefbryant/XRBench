#!/usr/bin/env python3
"""Toggle SteamVR's null HMD driver. Usage: steamvr_null.py on|off|show"""
import json, shutil, sys, datetime
from pathlib import Path

CFG = Path(r"C:\Program Files (x86)\Steam\config\steamvr.vrsettings")
BACKUP = Path(r"C:\Tools\XRBench\baseline\steamvr.vrsettings.orig.json")

def load():
    return json.loads(CFG.read_text(encoding="utf-8-sig"))

def save(cfg):
    CFG.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

def stamp(tag):
    d = Path(r"C:\Tools\XRBench\baseline")
    d.mkdir(parents=True, exist_ok=True)
    out = d / f"steamvr.vrsettings.{tag}.{datetime.datetime.now():%Y%m%d-%H%M%S}.json"
    shutil.copy2(CFG, out)
    return out

def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "show"
    cfg = load()
    if cmd == "on":
        print("backup:", stamp("before_null_on"))
        cfg.setdefault("steamvr", {})
        cfg["steamvr"].update({
            "requireHmd": False,
            "forcedDriver": "null",
            "activateMultipleDrivers": False,
            "showMirrorView": True,
        })
        cfg.setdefault("driver_null", {}).update({"enable": True})
        # Null HMD has no proximity sensor. Keep the compositor running when
        # SteamVR decides the headset is idle, otherwise WaitGetPoses blocks.
        cfg.setdefault("power", {}).update({
            "pauseCompositorOnStandby": False,
            "turnOffScreensTimeout": 86400.0,
        })
        save(cfg)
        print("null driver ENABLED")
    elif cmd == "off":
        print("backup:", stamp("before_null_off"))
        shutil.copy2(BACKUP, CFG)
        print("restored from", BACKUP)
    elif cmd == "show":
        print(json.dumps({"steamvr": cfg.get("steamvr"), "driver_null": cfg.get("driver_null")}, indent=2))
    else:
        raise SystemExit(__doc__)

if __name__ == "__main__":
    main()
