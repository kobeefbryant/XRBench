import re
import pefile

p = r"C:\Tools\XRBench\tools\Revive-3.2.0\ReviveInjector.exe"
data = open(p, "rb").read()
for term in (b"LibRevive64.dll", b"LibRevive32.dll", b"Revive", b"openvr_api", b"inject"):
    print(term, data.count(term))
strs = re.findall(rb"[ -~]{5,}", data)
seen = set()
for s in strs:
    t = s.decode("latin1")
    if any(k in t for k in ("LibRevive", "Revive", "openvr", "nject", "dll", "DLL")) and t not in seen:
        seen.add(t)
        print(t[:200])

pe = pefile.PE(p)
print("imports:")
for i in getattr(pe, "DIRECTORY_ENTRY_IMPORT", []):
    print(" ", i.dll.decode(errors="replace"), [imp.name.decode() for imp in i.imports if imp.name][:12])
