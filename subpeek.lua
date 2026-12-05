local mp = require "mp"
local options = { prev_key = "r", curr_key = "R" }
require("mp.options").read_options(options)

local session
local function cancel()
    local old = session
    session = nil
    if old and old.revealed then
        mp.set_property_native("sub-visibility", false)
    end
end

local function frame_interval()
    local fps = mp.get_property_number("estimated-vf-fps")
    if not fps or fps <= 0 or fps > 240 then fps = mp.get_property_number("container-fps") end
    if not fps or fps <= 0 or fps > 240 then fps = 25 end
    return 1 / fps
end

local function reached_boundary(s, pos, delay)
    -- Release visibility on the final frame, before mpv draws an adjacent cue.
    local lead = math.min(frame_interval() + 0.001, 0.06, math.max(0, (s.sub_end - s.start_base) / 4))
    return pos >= s.sub_end + delay - lead
end

local advance
local function landed()
    local s = session
    if not s or not s.pending then return end
    local pos = mp.get_property_number("time-pos")
    local delay = mp.get_property_number("sub-delay", 0)
    -- Paused audio outputs can report a clock behind an exact seek by one buffer.
    local ending = s.target and s.sub_end or mp.get_property_number("sub-end")
    local start = mp.get_property_number("sub-start")
    if not pos or not ending or (not s.target and pos > s.before + 0.15)
            or (s.previous and start and start + delay > s.before + 0.001)
            or (s.previous and start and start == s.origin_start
                and mp.get_property("sub-text") == s.origin_text)
            or (s.target and math.abs(pos - s.target) > s.snap) then
        cancel()
        return
    end
    s.pending = false
    if not s.start_base or not s.target then s.start_base = pos - delay end
    s.sub_end = ending
    if #s.queue > 0 then
        advance()
        return
    end
    if reached_boundary(s, pos, delay) then
        cancel()
        return
    end
    if s.hidden and not s.revealed then
        s.revealed = true
        mp.set_property_native("sub-visibility", true)
    end
end

advance = function()
    local s = session
    local step = table.remove(s.queue, 1)
    s.pending = true
    s.own_seek = true
    s.before = mp.get_property_number("time-pos")
    if not s.before then cancel() return end
    local delay = mp.get_property_number("sub-delay", 0)
    local current = mp.get_property_number("sub-start")
    s.target = nil
    if step == 0 then
        if s.start_base then
            s.target = math.max(0, s.start_base + delay)
        elseif current and s.before <= current + delay + 0.001 then
            -- sub-seek 0 selects the cue strictly before the current position.
            s.sub_end = mp.get_property_number("sub-end")
            s.target = math.max(0, current + delay)
        end
    end
    s.previous = step == -1
    s.origin_start = current
    s.origin_text = s.previous and mp.get_property("sub-text")
    s.snap = math.max(0.15, frame_interval())
    if s.target and not mp.get_property_number("vid") then
        s.snap = math.max(s.snap, mp.get_property_number("audio-buffer") or 0)
    end
    s.serial = s.serial + 1
    local serial = s.serial
    if s.target then
        mp.commandv("seek", s.target, "absolute+exact")
    else
        mp.commandv("sub-seek", step)
    end
    -- At the beginning of a track sub-seek can succeed without issuing a seek.
    mp.add_timeout(0.05, function()
        if session == s and serial == s.serial and s.own_seek
                and not mp.get_property_native("seeking") then
            if step == -1 and current then
                table.insert(s.queue, 1, 0)
                advance()
            else
                cancel()
            end
        end
    end)
end

local function replay(step)
    if not mp.get_property_number("sid") then return end
    if not session then
        session = { hidden = not mp.get_property_native("sub-visibility"),
                    queue = {}, serial = 0 }
    end
    table.insert(session.queue, step)
    if not session.pending then advance() end
end

mp.register_event("seek", function()
    if not session then return end
    if session.own_seek then
        session.own_seek = false
    else
        cancel()
    end
end)
mp.register_event("playback-restart", function()
    if session and not session.own_seek then landed() end
end)

local function check_boundary()
    local s = session
    if not s or s.pending or not s.sub_end then return end
    local pos = mp.get_property_number("time-pos")
    if pos and reached_boundary(s, pos, mp.get_property_number("sub-delay", 0)) then cancel() end
end

mp.observe_property("sub-delay", "number", check_boundary)
mp.observe_property("time-pos", "number", check_boundary)
mp.observe_property("sub-visibility", "bool", function(_, visible)
    if session and visible ~= (session.revealed or not session.hidden) then
        session = nil
    end
end)
mp.observe_property("sid", "native", cancel)
mp.observe_property("eof-reached", "bool", function(_, eof) if eof then cancel() end end)
mp.register_event("end-file", cancel)
for name, binding in pairs({ ["replay-prev"] = { options.prev_key, -1 },
                             ["replay-curr"] = { options.curr_key, 0 } }) do
    local function action() replay(binding[2]) end
    mp.add_key_binding(binding[1], name, action)
    mp.register_script_message(name, action)
end
