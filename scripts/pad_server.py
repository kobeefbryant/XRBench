#!/usr/bin/env python3
"""Keep a virtual Xbox 360 pad alive. Optional JSON command file support.

Commands are read from E:\\1Codes\\VRsimulator\\run\\pad_cmd.json every 50 ms:
  {"buttons": ["A"], "left_trigger": 255, "left_joystick": [x, y]}
Buttons are XUSB names without the XUSB_GAMEPAD_ prefix (A, B, X, Y, LB, RB,
START, BACK, LEFT_THUMB, RIGHT_THUMB, DPAD_UP, ...). Missing fields reset.
"""
import json
import time
import sys
from pathlib import Path

sys.path.insert(0, r"C:\Tools\XRBench\tools\vgamepad-src\vgamepad-0.1.0")
import vgamepad as vg

CMD = Path(r"C:\Tools\XRBench\run\pad_cmd.json")
CMD.parent.mkdir(parents=True, exist_ok=True)

pad = vg.VX360Gamepad()
print("virtual Xbox 360 pad created", flush=True)
last_cmd = None
try:
    while True:
        try:
            if CMD.exists():
                raw = CMD.read_text(encoding="utf-8")
                if raw.strip() and raw != last_cmd:
                    cmd = json.loads(raw)
                    last_cmd = raw
                    pad.reset()
                    for name in cmd.get("buttons", []):
                        btn = getattr(vg.XUSB_BUTTON, "XUSB_GAMEPAD_" + name.upper())
                        pad.press_button(button=btn)
                    lt = int(cmd.get("left_trigger", 0))
                    rt = int(cmd.get("right_trigger", 0))
                    if lt:
                        pad.left_trigger(value=max(0, min(255, lt)))
                    if rt:
                        pad.right_trigger(value=max(0, min(255, rt)))
                    lx, ly = cmd.get("left_joystick", [0, 0])
                    rx, ry = cmd.get("right_joystick", [0, 0])
                    pad.left_joystick(x_value=int(lx), y_value=int(ly))
                    pad.right_joystick(x_value=int(rx), y_value=int(ry))
                    pad.update()
                    print("pad cmd:", cmd, flush=True)
        except Exception as e:
            print("pad cmd error:", e, flush=True)
        time.sleep(0.05)
except KeyboardInterrupt:
    pass
finally:
    pad.reset()
    print("pad released", flush=True)
