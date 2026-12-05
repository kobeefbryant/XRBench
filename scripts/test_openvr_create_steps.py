#!/usr/bin/env python3
"""Replay the OpenVR calls made by Revive's ovr_Create, one at a time."""
import os
import sys
import openvr

print(">>> VR_Init(Scene)", flush=True)
vr = openvr.init(openvr.VRApplication_Scene)
print("<<< init ok", flush=True)

def step(name, fn, *args):
    print(">>>", name, flush=True)
    try:
        r = fn(*args)
        print("<<<", name, "=", repr(r)[:300], flush=True)
        return r
    except Exception as e:
        print("<<<", name, "ERR", type(e).__name__, e, flush=True)
        raise

step("VRSystem.isInputAvailable", vr.isInputAvailable)
ovl = openvr.VROverlay()
step("VROverlay.isDashboardVisible", ovl.isDashboardVisible)
step("GetStringTrackedDeviceProperty(TrackingSystemName)",
     vr.getStringTrackedDeviceProperty, openvr.k_unTrackedDeviceIndex_Hmd,
     openvr.Prop_TrackingSystemName_String)
apps = openvr.VRApplications()
step("VRApplications.getApplicationKeyByProcessId",
     apps.getApplicationKeyByProcessId, os.getpid())
chap = openvr.VRChaperoneSetup()
step("VRChaperoneSetup.exportLiveToBuffer", chap.exportLiveToBuffer)
comp = openvr.VRCompositor()
step("VRCompositor.setTrackingSpace", comp.setTrackingSpace, openvr.TrackingUniverseSeated)
step("VRSystem.getOutputDevice", vr.getOutputDevice, openvr.TextureType_DirectX)
step("VRSystem.getRecommendedRenderTargetSize", vr.getRecommendedRenderTargetSize)
step("VRSystem.getStringTrackedDeviceProperty(ModelNumber)",
     vr.getStringTrackedDeviceProperty, openvr.k_unTrackedDeviceIndex_Hmd,
     openvr.Prop_ModelNumber_String)
step("VRSystem.getTrackedDeviceCount", lambda: 64)
print(">>> shutdown", flush=True)
openvr.shutdown()
print("<<< done", flush=True)
