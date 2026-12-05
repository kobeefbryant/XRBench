import re

p = r"C:\Games\LoneEcho2\bin\win10\LibRevive64.dll"
data = open(p, "rb").read()
strs = re.findall(rb"[ -~]{4,}", data)
keys = ("Gammon", "AppID", "Oculus", "Entitle", "entitle", "REVIVE", "Revive",
        "action_manifest", "Input", "Software", "Registry", "DLC", "Cloud",
        "UserID", "Spoof", "Config")
seen = set()
for s in strs:
    t = s.decode("latin1")
    if any(k in t for k in keys) and t not in seen:
        seen.add(t)
        print(t[:260])
