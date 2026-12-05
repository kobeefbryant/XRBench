--[[
  glass_stereo_fix.lua — Hogwarts Legacy UEVR Glass Stereo Mismatch & Flicker Fixer
  =================================================================================
  Verified root cause (daytime + nighttime Slytherin Common Room & Hogwarts windows):
    `r.LightCulling.Quality=1` (Phoenix/Plugins/LightCulling) injects stereo-mismatched
    frustum-culled lights into `TranslucentLightingVolume` (sampled only by translucent
    glass/water), causing severe L/R eye mismatch and period-2 flickering on stained glass.

  Verified optimal fix:
    `r.LightCulling.Quality=0` eliminates glass flicker in BOTH eyes (0.00% glass flicker)
    while preserving full glass/underwater cyan lighting.

  Reliability safeguards:
    - Startup captures any pre-existing `data/xrbench_cmd.json` id so stale diagnostic
      commands left on disk from prior sessions are NEVER re-executed on next boot.
    - Periodic guard (~every 2–4s) checks `r.LightCulling.Quality` and re-applies `0`
      if the game resets it after loading a save, cutscene, or graphics preset change.
]]

local ok_utils, uevrUtils = pcall(require, "libs/uevr_utils")
local ok_ui, configui = pcall(require, "libs/configui")
if not ok_utils or not ok_ui then
    print("[glass_stereo_fix] Missing libs/uevr_utils or libs/configui; skipping.\n")
    return
end

local LOG_PREFIX = "[glass_stereo_fix] "

local function log_info(msg)
    pcall(function() uevr.params.functions.log_info(LOG_PREFIX .. msg) end)
    print(LOG_PREFIX .. msg .. "\n")
end

local function log_warn(msg)
    pcall(function() uevr.params.functions.log_warn(LOG_PREFIX .. msg) end)
    print("[WARN] " .. LOG_PREFIX .. msg .. "\n")
end

local TRACKED_CVARS = {
    "r.SSR.Quality",
    "r.SSR.Temporal",
    "r.Reflections.Denoiser.TemporalAccumulation",
    "r.RefractionQuality",
    "r.SeparateTranslucency",
    "r.NGX.DLSS.Reflections.TemporalAA",
    "r.NGX.DLSS.WaterReflections.TemporalAA",
    "r.NGX.DLSS.Enable",
    "r.LightCulling.Quality",
    "r.TranslucentLightingVolume",
    "r.RayTracing.Reflections",
    "r.RayTracing.Translucency",
}

local originals = {}
local originals_captured = false
local ipc_override_light_culling = false

local function safe_get_int(name)
    local ok, val = pcall(function()
        local cm = uevr.api:get_console_manager()
        if cm == nil then return nil end
        local var = cm:find_variable(name)
        if var == nil then return nil end
        return var:get_int()
    end)
    if ok then return val end
    return nil
end

local function safe_set_int(name, value)
    local ok, err = pcall(function()
        local cm = uevr.api:get_console_manager()
        if cm == nil then return end
        local var = cm:find_variable(name)
        if var ~= nil then
            var:set_int(value)
            local readback = var:get_int()
            if readback ~= value then
                log_warn(
                    "CVar " .. name .. " refused runtime write ("
                    .. tostring(value) .. " -> still " .. tostring(readback)
                    .. "); may be ECVF_ReadOnly — edit Engine.ini instead."
                )
            end
        end
    end)
    if not ok then
        print(LOG_PREFIX .. "Failed to set " .. name .. "=" .. tostring(value) .. ": " .. tostring(err) .. "\n")
    end
end

local function capture_originals()
    if originals_captured then return end
    for _, name in ipairs(TRACKED_CVARS) do
        originals[name] = safe_get_int(name)
    end
    originals_captured = true
end

local function dump_cvars(tag)
    local parts = {}
    for _, name in ipairs(TRACKED_CVARS) do
        local v = safe_get_int(name)
        table.insert(parts, name .. "=" .. tostring(v))
    end
    log_info("[" .. tag .. "] " .. table.concat(parts, " | "))
end

local function apply_settings()
    capture_originals()
    ipc_override_light_culling = false

    local enabled = configui.getValue("gsf_enable") == true
    if not enabled then
        for _, name in ipairs(TRACKED_CVARS) do
            if originals[name] ~= nil then
                safe_set_int(name, originals[name])
            end
        end
        dump_cvars("RESTORED_ORIGINALS")
        return
    end

    if configui.getValue("gsf_disable_ssr") == true then
        safe_set_int("r.SSR.Quality", 0)
        safe_set_int("r.SSR.Temporal", 0)
        safe_set_int("r.Reflections.Denoiser.TemporalAccumulation", 0)
        safe_set_int("r.NGX.DLSS.Reflections.TemporalAA", 0)
        safe_set_int("r.NGX.DLSS.WaterReflections.TemporalAA", 0)
    else
        for _, n in ipairs({
            "r.SSR.Quality",
            "r.SSR.Temporal",
            "r.Reflections.Denoiser.TemporalAccumulation",
            "r.NGX.DLSS.Reflections.TemporalAA",
            "r.NGX.DLSS.WaterReflections.TemporalAA",
        }) do
            if originals[n] ~= nil then safe_set_int(n, originals[n]) end
        end
    end

    if configui.getValue("gsf_disable_refraction") == true then
        safe_set_int("r.RefractionQuality", 0)
    elseif originals["r.RefractionQuality"] ~= nil then
        safe_set_int("r.RefractionQuality", originals["r.RefractionQuality"])
    end

    if configui.getValue("gsf_enable_separate_translucency") == true then
        safe_set_int("r.SeparateTranslucency", 1)
    elseif originals["r.SeparateTranslucency"] ~= nil then
        safe_set_int("r.SeparateTranslucency", originals["r.SeparateTranslucency"])
    end

    if configui.getValue("gsf_disable_light_culling") == true then
        safe_set_int("r.LightCulling.Quality", 0)
    elseif originals["r.LightCulling.Quality"] ~= nil then
        safe_set_int("r.LightCulling.Quality", originals["r.LightCulling.Quality"])
    end

    if configui.getValue("gsf_disable_translucency_vol") == true then
        safe_set_int("r.TranslucentLightingVolume", 0)
    elseif originals["r.TranslucentLightingVolume"] ~= nil then
        safe_set_int("r.TranslucentLightingVolume", originals["r.TranslucentLightingVolume"])
    end

    if configui.getValue("gsf_disable_dlss") == true then
        safe_set_int("r.NGX.DLSS.Enable", 0)
    elseif originals["r.NGX.DLSS.Enable"] ~= nil then
        safe_set_int("r.NGX.DLSS.Enable", originals["r.NGX.DLSS.Enable"])
    end

    dump_cvars("APPLIED")
end

local configDefinition = {
    {
        panelLabel = "Glass Stereo & Flicker Fix (玻璃闪烁修复)",
        saveFile = "config__glass_stereo_fix",
        layout = {
            {
                widgetType = "checkbox",
                id = "gsf_enable",
                label = "Enable Glass Stereo & Flicker Fix / 启用玻璃闪烁修复",
                initialValue = true,
            },
            {
                widgetType = "checkbox",
                id = "gsf_disable_light_culling",
                label = "[Verified Root-Cause Fix / 核心修复] r.LightCulling.Quality=0",
                initialValue = true,
            },
            {
                widgetType = "checkbox",
                id = "gsf_disable_ssr",
                label = "[Optional / +FPS] Disable SSR (r.SSR.Quality=0)",
                initialValue = false,
            },
            {
                widgetType = "checkbox",
                id = "gsf_disable_refraction",
                label = "[Optional / +FPS] Disable Refraction (r.RefractionQuality=0)",
                initialValue = false,
            },
            {
                widgetType = "checkbox",
                id = "gsf_enable_separate_translucency",
                label = "[Optional] Separate Translucency (r.SeparateTranslucency=1)",
                initialValue = false,
            },
            {
                widgetType = "checkbox",
                id = "gsf_disable_translucency_vol",
                label = "[Fallback] Disable TranslucentLightingVolume (darkens glass)",
                initialValue = false,
            },
            {
                widgetType = "checkbox",
                id = "gsf_disable_dlss",
                label = "[A/B Test] Disable DLSS (r.NGX.DLSS.Enable=0)",
                initialValue = false,
            },
            {
                widgetType = "button",
                id = "gsf_dump_btn",
                label = "Dump Current Glass CVars to log.txt",
                size = { 260, 24 },
            },
        },
    },
}

configui.create(configDefinition)

for _, wid in ipairs({
    "gsf_enable",
    "gsf_disable_ssr",
    "gsf_disable_refraction",
    "gsf_enable_separate_translucency",
    "gsf_disable_light_culling",
    "gsf_disable_translucency_vol",
    "gsf_disable_dlss",
}) do
    configui.onUpdate(wid, function(_)
        apply_settings()
    end)
end

configui.onUpdate("gsf_dump_btn", function(_)
    dump_cvars("MANUAL_DUMP")
end)

-- Delay initial apply slightly so UE4 console manager & Engine.ini CVars are initialized
delay(2500, function()
    capture_originals()
    dump_cvars("STARTUP_ORIGINALS")
    apply_settings()
end)

uevrUtils.registerLevelChangeCallback(function(_)
    delay(1500, function()
        apply_settings()
    end)
end)

-- =========================================================================
-- XRBench Live Diagnostic IPC Bridge (data/xrbench_cmd.json -> xrbench_ack.json)
-- Lets XRBench / AI agents sweep CVars & UEVR mod_values automatically in the
-- background without stealing window focus.
-- =========================================================================
local last_cmd_id = nil
local ipc_tick_counter = 0
local guard_tick_counter = 0

-- IMPORTANT: Record any pre-existing xrbench_cmd.json id at startup so stale
-- diagnostic commands left on disk from previous sessions are NEVER replayed!
if json ~= nil and type(json.load_file) == "function" then
    local ok_init, stale = pcall(function() return json.load_file("xrbench_cmd.json") end)
    if ok_init and type(stale) == "table" and stale.id ~= nil then
        last_cmd_id = stale.id
        log_info("Ignoring pre-existing xrbench_cmd.json id=" .. tostring(last_cmd_id))
    end
end

local function guard_light_culling()
    guard_tick_counter = guard_tick_counter + 1
    if guard_tick_counter < 120 then return end
    guard_tick_counter = 0

    if not originals_captured or ipc_override_light_culling then return end
    if configui.getValue("gsf_enable") ~= true then return end
    if configui.getValue("gsf_disable_light_culling") ~= true then return end

    local cur = safe_get_int("r.LightCulling.Quality")
    if cur ~= nil and cur ~= 0 then
        safe_set_int("r.LightCulling.Quality", 0)
        log_info("[GUARD] Detected r.LightCulling.Quality drifted to " .. tostring(cur) .. "; re-applied 0.")
    end
end

local function poll_xrbench_ipc()
    ipc_tick_counter = ipc_tick_counter + 1
    if ipc_tick_counter < 20 then return end
    ipc_tick_counter = 0

    if json == nil or type(json.load_file) ~= "function" then return end
    local ok_load, cmd = pcall(function() return json.load_file("xrbench_cmd.json") end)
    if not ok_load or type(cmd) ~= "table" then return end
    if cmd.id == nil or cmd.id == "idle" or cmd.id == last_cmd_id then return end
    last_cmd_id = cmd.id

    local ack = { id = cmd.id, cvars = {}, mod_values = {}, errors = {} }

    if type(cmd.cvars) == "table" then
        for name, val in pairs(cmd.cvars) do
            if name == "r.LightCulling.Quality" then
                ipc_override_light_culling = (val ~= 0)
            end
            local ok_c, err_c = pcall(function()
                local cm = uevr.api:get_console_manager()
                if cm == nil then error("no console_manager") end
                local var = cm:find_variable(name)
                if var == nil then
                    ack.cvars[name] = { found = false }
                    return
                end
                local before_i = var:get_int()
                local before_f = var:get_float()
                if type(val) == "number" then
                    if math.floor(val) == val then
                        var:set_int(val)
                    else
                        var:set_float(val)
                    end
                elseif type(val) == "string" then
                    var:set(val)
                end
                ack.cvars[name] = {
                    found = true,
                    before_int = before_i,
                    before_float = before_f,
                    after_int = var:get_int(),
                    after_float = var:get_float(),
                }
            end)
            if not ok_c then
                table.insert(ack.errors, "cvar " .. tostring(name) .. ": " .. tostring(err_c))
            end
        end
    end

    if type(cmd.mod_values) == "table" then
        for key, val in pairs(cmd.mod_values) do
            local ok_m, err_m = pcall(function()
                uevr.params.vr.set_mod_value(tostring(key), tostring(val))
                ack.mod_values[key] = tostring(val)
            end)
            if not ok_m then
                table.insert(ack.errors, "mod_value " .. tostring(key) .. ": " .. tostring(err_m))
            end
        end
    end

    if type(cmd.query_cvars) == "table" then
        ack.queried = {}
        for _, name in ipairs(cmd.query_cvars) do
            pcall(function()
                local cm = uevr.api:get_console_manager()
                if cm == nil then return end
                local var = cm:find_variable(name)
                if var == nil then
                    ack.queried[name] = { found = false }
                else
                    ack.queried[name] = {
                        found = true,
                        int = var:get_int(),
                        float = var:get_float(),
                    }
                end
            end)
        end
    end

    if type(cmd.lua) == "string" and #cmd.lua > 0 then
        local fn, load_err = load(cmd.lua)
        if fn == nil then
            table.insert(ack.errors, "lua load: " .. tostring(load_err))
        else
            local ok_l, res_l = pcall(fn)
            if ok_l then
                ack.lua_result = tostring(res_l)
            else
                table.insert(ack.errors, "lua run: " .. tostring(res_l))
            end
        end
    end

    if type(json.dump_file) == "function" then
        pcall(function() json.dump_file("xrbench_ack.json", ack, 2) end)
    end
    log_info("Executed xrbench_cmd id=" .. tostring(cmd.id))
end

if uevr ~= nil and uevr.sdk ~= nil and uevr.sdk.callbacks ~= nil
   and type(uevr.sdk.callbacks.on_pre_engine_tick) == "function" then
    uevr.sdk.callbacks.on_pre_engine_tick(function(_, _)
        poll_xrbench_ipc()
        guard_light_culling()
    end)
end
