"""Run directly with Python 3. Fixtures and IPC sockets live in a temporary directory."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import json
import socket
import subprocess
import tempfile
import time
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "subpeek.lua"
LINES = [(1, 3, "one"), (3, 5, "two"), (6, 8, "three"), (9, 11, "four"), (12, 16, "end")]


def assets(root):
    def stamp(value):
        return f"00:00:{value:02d},000"

    (root / "lines.srt").write_text("".join(
        f"{i}\n{stamp(a)} --> {stamp(b)}\n{text}\n\n"
        for i, (a, b, text) in enumerate(LINES, 1)))
    (root / "lines.ass").write_text("""[Script Info]
ScriptType: v4.00+
PlayResX: 320
PlayResY: 180
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,sans-serif,18,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,1,0,2,10,10,10,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
""" + "".join(f"Dialogue: 0,0:00:{a:02}.00,0:00:{b:02}.00,Default,,0,0,0,,{{\\i1}}{t}\n"
              for a, b, t in LINES) +
        "Dialogue: 1,0:00:06.50,0:00:07.50,Default,,0,0,0,,{\\an8}sign\n")

    def ff(*args):
        subprocess.run(["/usr/bin/ffmpeg", "-loglevel", "error", *args], cwd=root, check=True)

    ff("-f", "lavfi", "-i", "color=s=160x90:r=25:d=13", "-c:v", "mpeg4",
       "-g", "250", "video.mkv")
    (root / "fractional.srt").write_text(
        "1\n00:00:01,234 --> 00:00:03,180\none\n\n"
        "2\n00:00:03,180 --> 00:00:05,333\ntwo\n\n"
        "3\n00:00:07,777 --> 00:00:08,120\nshort\n")
    (root / "shifted.srt").write_text("1\n00:00:00,500 --> 00:00:02,500\none\n")
    for name, rate in (("film", "24000/1001"), ("slides", "1")):
        ff("-f", "lavfi", "-i", f"color=s=160x90:r={rate}:d=10", "-c:v", "mpeg4", name + ".mkv")
    ff("-f", "lavfi", "-i", "color=s=160x90:r=1000:d=10",
       "-vf", "select='if(lt(t,5),not(mod(n,42)),not(mod(n,38)))'",
       "-fps_mode", "vfr", "-c:v", "mpeg4", "vfr.mkv")
    ff("-f", "lavfi", "-i", "anullsrc=d=10", "-c:a", "libvorbis", "audio.ogg")
    for rate in (24, 30, 60):
        ff("-f", "lavfi", "-i", f"color=s=160x90:r={rate}:d=6", "-c:v", "mpeg4", f"{rate}.mkv")
    for ext in ("srt", "ass"):
        ff("-i", "video.mkv", "-i", f"lines.{ext}", "-map", "0:v", "-map", "1:s",
           "-c", "copy", f"{ext}.mkv")
    ff("-i", "srt.mkv", "-c:v", "copy", "-c:s", "mov_text", "text.mp4")


class Player:
    def __init__(self, root, *args):
        with ExitStack() as resources:
            # Keep the socket within the AF_UNIX limit even if TMPDIR is long.
            ipc_dir = resources.enter_context(tempfile.TemporaryDirectory(prefix="mpv-sub-learn-", dir="/tmp"))
            self.path = Path(ipc_dir) / "ipc"
            self.log = resources.enter_context(tempfile.TemporaryFile())
            resources.callback(self.check_log)
            self.proc = subprocess.Popen([
                "/usr/bin/mpv", "--no-config", "--vo=null", "--ao=null", "--pause",
                "--sub-auto=no", "--sub-visibility=no", "--keep-open=yes",
                f"--input-ipc-server={self.path}", *(str(root / a) if (root / a).is_file() else a for a in args)],
                cwd=root, stdout=self.log, stderr=subprocess.STDOUT)
            resources.callback(self.proc.wait, timeout=4)
            resources.callback(self.proc.terminate)
            self.sock = resources.enter_context(socket.socket(socket.AF_UNIX))
            self.sock.settimeout(4)
            for _ in range(200):
                try:
                    self.sock.connect(str(self.path))
                    break
                except (FileNotFoundError, ConnectionRefusedError):
                    time.sleep(.01)
            else:
                raise TimeoutError(f"mpv did not open {self.path}")
            self.stream = resources.enter_context(self.sock.makefile("rb"))
            self.wait(lambda: self.get("time-pos") is not None)
            self.resources = resources.pop_all()

    def cmd(self, *args):
        self.sock.sendall(json.dumps({"command": args, "request_id": 1}).encode() + b"\n")
        while True:
            msg = json.loads(self.stream.readline())
            if msg.get("request_id") == 1:
                if msg["error"] == "property unavailable" and args[0] == "get_property":
                    return None
                assert msg["error"] == "success", (args, msg)
                return msg.get("data")

    def get(self, key):
        return self.cmd("get_property", key)

    def wait(self, predicate):
        until = time.monotonic() + 4
        while time.monotonic() < until:
            if predicate():
                return
            time.sleep(.008)
        raise AssertionError(f"timeout at {self.get('time-pos')}, text={self.get('sub-text')!r}, visible={self.get('sub-visibility')}")

    def seek(self, pos):
        self.cmd("seek", pos, "absolute+exact")
        self.wait(lambda: abs((self.get("time-pos") or 0) - pos) < .05)
        time.sleep(.04)

    def close(self):
        self.resources.close()

    def check_log(self):
        self.log.seek(0)
        output = self.log.read().decode(errors="replace")
        assert "Lua error" not in output and "stack traceback" not in output, output


def exercise(root, *args, overlap=False):
    p = Player(root, f"--script={SCRIPT}", "--sid=1", *args)
    def msg(action):
        p.cmd("script-message-to", "subpeek", action)

    def visible():
        return p.get("sub-visibility")

    def landing(pos):
        p.wait(lambda: visible() and abs(p.get("time-pos") - pos) < .06)

    def rapid_previous(count):
        command = {"command": ["script-message-to", "subpeek", "replay-prev"]}
        p.sock.sendall((json.dumps(command) + "\n").encode() * count)

    def finish(speed, end):
        p.cmd("set_property", "speed", speed)
        p.cmd("set_property", "pause", False)
        while visible():
            pos = p.get("time-pos")
            assert pos < end + .001 or not visible(), ("next line visible", pos)
            assert pos < end + .5
            time.sleep(.002)
        assert abs(p.get("time-pos") - end) < .13
        p.cmd("set_property", "pause", True)

    try:
        p.seek(4)
        assert (p.get("sub-start"), p.get("sub-end"), p.get("sub-text"), visible()) == (3, 5, "two", False)
        for delay in (.4, -.4):
            p.cmd("set_property", "sub-delay", delay)
            p.seek(4)
            assert p.get("sub-start") == 3 and p.get("sub-end") == 5
            p.cmd("sub-seek", 0)
            p.wait(lambda: abs(p.get("time-pos") - 3 - delay) < .06)
            p.cmd("sub-seek", -1)
            p.wait(lambda: abs(p.get("time-pos") - 1 - delay) < .06)
            p.seek(4)
            p.cmd("keypress", "r")
            landing(1 + delay)
            finish(1.5, 3 + delay)
        p.cmd("set_property", "sub-delay", 0)
        p.seek(4)
        p.cmd("keypress", "R")
        landing(3)
        p.seek(9.6)
        p.wait(lambda: not visible())
        # One IPC write queues both inputs without waiting for a seek or a reply.
        rapid_previous(2)
        landing(3)
        msg("replay-curr")
        landing(3)
        time.sleep(.15)
        assert visible()
        finish(1.5, 5)
        p.seek(9.6)
        msg("replay-prev")
        landing(6)
        msg("replay-prev")
        landing(3)
        finish(1.5, 5)
        p.seek(5.6)
        msg("replay-curr")
        landing(3)
        p.cmd("set_property", "pause", False)
        p.wait(lambda: p.get("time-pos") > 3.4)
        p.cmd("set_property", "pause", True)
        msg("replay-curr")
        landing(3)
        p.cmd("set_property", "speed", .5)
        p.cmd("set_property", "pause", False)
        p.wait(lambda: p.get("time-pos") > 4.6)
        p.cmd("set_property", "pause", True)
        time.sleep(.8)
        assert visible()
        finish(.5, 5)
        p.seek(9.6)
        rapid_previous(3)
        landing(1)
        p.seek(.4)
        p.wait(lambda: not visible())
        msg("replay-prev")
        time.sleep(.2)
        assert not visible() and abs(p.get("time-pos") - .4) < .06
        if overlap:
            p.seek(7)
            assert "sign" in p.get("sub-text") and "three" in p.get("sub-text")
            msg("replay-curr")
            landing(6.5)
            finish(1.5, 8)
        p.seek(4)
        msg("replay-curr")
        landing(3)
        p.cmd("keypress", "v")
        p.wait(lambda: not visible())
        p.cmd("keypress", "v")
        p.wait(visible)
        p.cmd("set_property", "speed", 2)
        p.cmd("set_property", "pause", False)
        p.wait(lambda: p.get("time-pos") > 5.1)
        p.cmd("set_property", "pause", True)
        p.seek(5.6)
        assert visible()
        msg("replay-curr")
        landing(3)
        p.cmd("set_property", "pause", False)
        p.wait(lambda: p.get("time-pos") > 5.1)
        assert visible()
        p.cmd("set_property", "pause", True)
        p.cmd("set_property", "sub-visibility", False)
        p.seek(4)
        msg("replay-curr")
        landing(3)
        p.cmd("sub-add", str(root / "lines.ass"), "select")
        p.wait(lambda: not visible())
        msg("replay-curr")
        landing(3)
        p.cmd("set_property", "sid", "no")
        p.wait(lambda: not visible())
        msg("replay-prev")
        time.sleep(.1)
        assert not visible() and abs(p.get("time-pos") - 3) < .06
        p.cmd("set_property", "sid", 1)
        p.seek(4)
        msg("replay-prev")
        landing(1)
        p.cmd("loadfile", str(root / "video.mkv"))
        p.wait(lambda: not visible())
        p.wait(lambda: p.get("filename") == "video.mkv" and p.get("time-pos") is not None)
        p.cmd("sub-add", str(root / "lines.srt"), "select")
        p.seek(12.4)
        msg("replay-curr")
        landing(12)
        p.cmd("set_property", "pause", False)
        p.wait(lambda: p.get("eof-reached"))
        p.wait(lambda: not visible())
    finally:
        p.close()


def check_replay_boundaries(root):
    with tempfile.TemporaryDirectory(prefix="long-fixture-root-" + "x" * 85, dir=root) as long_root:
        p = Player(Path(long_root), f"--script={SCRIPT}", "--sid=1", str(root / "srt.mkv"))
        try:
            for action, pos, cue in [("curr", 1, "one"), ("prev", 1, "one"), ("curr", 3, "two")]:
                p.seek(pos)
                assert p.get("time-pos") == pos and p.get("sub-text") == cue
                p.wait(lambda: not p.get("sub-visibility"))
                p.cmd("script-message-to", "subpeek", "replay-" + action)
                p.wait(lambda: p.get("sub-visibility"))
                assert p.get("time-pos") == pos and p.get("sub-text") == cue
        finally:
            p.close()
        assert not p.path.parent.exists()
    print("PASS exact cue starts and IPC cleanup with a long fixture path", flush=True)

    shifted = f"--sub-file={root / 'shifted.srt'}"
    p = Player(root, f"--script={SCRIPT}", "--sid=1", shifted, "video.mkv")
    try:
        p.seek(1.5)
        p.cmd("script-message-to", "subpeek", "replay-curr")
        p.wait(lambda: p.get("sub-visibility") and abs(p.get("time-pos") - .5) < .06)
        p.cmd("set_property", "sub-delay", -1)
        p.cmd("script-message-to", "subpeek", "replay-curr")
        p.wait(lambda: not p.get("seeking") and p.get("time-pos") == 0
               and p.get("sub-visibility") and p.get("sub-text") == "one")
        p.cmd("set_property", "pause", False)
        p.wait(lambda: p.get("time-pos") >= 1.2)
        assert p.get("sub-visibility")
        p.wait(lambda: not p.get("sub-visibility"))
        assert 1.4 <= p.get("time-pos") <= 1.56
    finally:
        p.close()
    print("PASS negative replay target clamps to zero", flush=True)

    # Change the delay after the script chooses the seek target and record any reveal.
    probe = root / "expiry_probe.lua"
    probe.write_text(f"""local mp = require "mp"
local commandv, set_property = mp.commandv, mp.set_property_native
local revealed = false
mp.commandv = function(command, ...)
    if command == "seek" then mp.set_property_number("sub-delay", -3) end
    return commandv(command, ...)
end
mp.set_property_native = function(name, value)
    if name == "sub-visibility" and value then revealed = true end
    return set_property(name, value)
end
dofile({json.dumps(str(SCRIPT))})
mp.register_event("playback-restart", function()
    if mp.get_property_number("sub-delay") == -3 then
        set_property("user-data/expiry-probe", revealed and "revealed" or "hidden")
    end
end)
""")
    p = Player(root, f"--script={probe}", "--sid=1", "--sub-delay=0.02", shifted, "video.mkv")
    try:
        p.seek(.52)
        assert p.get("time-pos") == .52 and p.get("sub-text") == "one"
        p.cmd("set_property", "user-data/expiry-probe", "pending")
        p.cmd("script-message-to", "expiry_probe", "replay-curr")
        p.wait(lambda: p.get("user-data/expiry-probe") != "pending")
        assert p.get("user-data/expiry-probe") == "hidden"
        assert p.get("time-pos") == .52 and not p.get("sub-visibility") and not p.get("sub-text")
    finally:
        p.close()
    print("PASS replay landing never reveals an expired shifted cue", flush=True)


def check_adjacent_frames(root, rate):
    media = ("ass.mkv",) if rate == 25 else (f"--sub-file={root / 'lines.ass'}", f"{rate}.mkv")
    p = Player(root, f"--script={SCRIPT}", "--sid=1", *media)
    def brightest_pixel():
        path = root / "frame.png"
        p.cmd("screenshot-to-file", str(path), "subtitles")
        return max(subprocess.check_output([
            "/usr/bin/ffmpeg", "-loglevel", "error", "-i", str(path),
            "-f", "rawvideo", "-pix_fmt", "gray", "-"]))
    try:
        p.seek(4)
        p.cmd("script-message-to", "subpeek", "replay-prev")
        p.wait(lambda: p.get("sub-visibility"))
        assert brightest_pixel() > 100
        p.cmd("set_property", "pause", False)
        p.wait(lambda: p.get("time-pos") >= 2.76)
        p.cmd("set_property", "pause", True)
        while p.get("time-pos") < 3:
            pos = p.get("time-pos")
            p.cmd("frame-step")
            p.wait(lambda: p.get("time-pos") > pos)
        assert p.get("time-pos") == 3 and p.get("sub-text") == "two"
        assert brightest_pixel() < 10
        print("PASS rendered ASS at the shared frame boundary", rate, "fps", flush=True)
    finally:
        p.close()


def check_fractional(root, media):
    p = Player(root, f"--script={SCRIPT}", "--sid=1", f"--sub-file={root / 'fractional.srt'}", media)

    def replay(action):
        p.cmd("script-message-to", "subpeek", "replay-" + action)

    def landing(start, tolerance=.06):
        p.wait(lambda: p.get("sub-visibility") and abs(p.get("time-pos") - start) < tolerance)

    def play_until(pos):
        p.cmd("set_property", "pause", False)
        p.wait(lambda: p.get("time-pos") >= pos)
        p.cmd("set_property", "pause", True)

    try:
        if media == "slides.mkv":
            for origin, frame, text in [(5, 4, "two"), (8, 8, "short")]:
                p.seek(origin)
                replay("curr")
                landing(frame)
                time.sleep(.12)
                assert p.get("sub-visibility") and p.get("sub-text") == text
                play_until(frame + 1)
                if frame == 4:
                    assert p.get("sub-visibility")
                    play_until(6)
                p.wait(lambda: not p.get("sub-visibility"))
        else:
            if media == "vfr.mkv":
                assert p.get("container-fps") == 1000
            if media == "audio.ogg":
                p.seek(6)
                replay("prev")
                landing(3.180, .12)
                assert p.get("sub-text") == "two"
                play_until(4)
                replay("curr")
                landing(3.180, .2)
                play_until(5)
                assert p.get("sub-text") == "two" and p.get("sub-visibility")
                play_until(5.45)
                p.wait(lambda: not p.get("sub-visibility"))
                return
            p.seek(2.2)
            replay("prev")
            landing(1.234)
            play_until(1.85)
            replay("prev")
            landing(1.234)
            play_until(1.85)
            replay("curr")
            landing(1.234)
            play_until(2.9)
            assert p.get("sub-visibility")
            while p.get("sub-text") == "one":
                before = p.get("time-pos")
                p.cmd("frame-step")
                p.wait(lambda: p.get("time-pos") > before)
            assert p.get("sub-text") == "two" and not p.get("sub-visibility")
            p.seek(6)
            replay("prev")
            landing(3.180)
            p.cmd("set_property", "sub-delay", 1)
            play_until(5.45)
            assert p.get("sub-text") == "two" and p.get("sub-visibility")
            replay("curr")
            landing(4.180)
            p.cmd("set_property", "sub-delay", -1.5)
            p.wait(lambda: not p.get("sub-visibility"))
            p.cmd("set_property", "sub-delay", 0)
            p.seek(.4)
            replay("prev")
            time.sleep(.02)
            p.seek(8)
            time.sleep(.12)
            assert p.get("sub-text") == "short" and not p.get("sub-visibility")
            p.seek(2.2)
            replay("prev")
            time.sleep(.02)
            p.seek(1.31)
            time.sleep(.12)
            assert not p.get("sub-visibility")
            p.seek(4)
            p.cmd("set_property", "pause", False)
            command = json.dumps({"command": ["keypress", "r"]}) + "\n"
            p.sock.sendall(command.encode() * 2)
            landing(1.234, .18)
            play_until(2)
            assert p.get("sub-visibility")
            replay("curr")
            landing(1.234, .085)
    finally:
        p.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        assets(root)
        check_replay_boundaries(root)
        for rate in (24, 25, 30, 60):
            check_adjacent_frames(root, rate)
        p = Player(root, "--sid=1", "srt.mkv")
        try:
            p.cmd("load-script", str(SCRIPT))
            p.seek(9.6)
            p.cmd("set_property", "pause", False)
            p.cmd("script-message-to", "subpeek", "replay-prev")
            p.wait(lambda: p.get("sub-visibility") and 6 <= p.get("time-pos") < 6.5)
            assert not p.get("pause")
            p.cmd("script-message-to", "subpeek", "replay-prev")
            p.wait(lambda: 3 <= p.get("time-pos") < 3.5)
            p.cmd("script-message-to", "subpeek", "replay-curr")
            p.wait(lambda: not p.get("sub-visibility"))
            assert 4.9 < p.get("time-pos") < 5.1
            print("PASS Haruna command sequence during playback", flush=True)
        finally:
            p.close()
        for binding in ("R", "Shift+r"):
            p = Player(root, f"--script={SCRIPT}", "--sid=1",
                       f"--script-opts=subpeek-curr_key={binding}", "srt.mkv")
            try:
                for key in ("R", "Shift+r"):
                    p.seek(4)
                    p.cmd("keypress", key)
                    p.wait(lambda: abs(p.get("time-pos") - 3) < .06 and p.get("sub-visibility"))
                print("PASS current-line key", binding, flush=True)
            finally:
                p.close()
        bindings = root / "input.conf"
        bindings.write_text("r script-binding subpeek/replay-curr\n")
        p = Player(root, f"--script={SCRIPT}", f"--input-conf={bindings}", "--sid=1", "srt.mkv")
        try:
            p.seek(4)
            p.cmd("keypress", "r")
            p.wait(lambda: abs(p.get("time-pos") - 3) < .06 and p.get("sub-visibility"))
            print("PASS input.conf overrides default r", flush=True)
        finally:
            p.close()
        with ThreadPoolExecutor(max_workers=3) as pool:
            runs = []
            for ext in ("srt", "ass"):
                for args in [(f"--sub-file={root / ('lines.' + ext)}", "video.mkv"), (ext + ".mkv",)]:
                    runs.append((args, pool.submit(exercise, root, *args, overlap=ext == "ass")))
            runs.append((("text.mp4",), pool.submit(exercise, root, "text.mp4")))
            for media in ("film.mkv", "slides.mkv", "audio.ogg", "vfr.mkv"):
                runs.append(((media,), pool.submit(check_fractional, root, media)))
            for args, run in runs:
                run.result()
                print("PASS", *args, flush=True)
