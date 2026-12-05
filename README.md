# mpv-subpeek

One-hotkey subtitle peek and replay for foreign-language listening practice in **mpv** and **Haruna**.

Keep a primary subtitle track selected and start with `sub-visibility=no`. Press **r** to replay the previous line or **Shift+r** to restart the current line. During the first line, **r** restarts that line. Before the first line, it leaves playback alone. In a gap, either key replays the most recently ended line. Repeated **r** presses step back one line each, including presses made while mpv is seeking.

Playback keeps its current speed and pause state. The script reveals the target line and hides subtitles on its final video frame so adjacent cues can run together. If subtitles were already visible, they stay visible. Seeking away, changing tracks or files, and reaching EOF end a peek. Toggling subtitle visibility takes control back immediately.

## Standalone mpv

Copy `subpeek.lua` into `~/.config/mpv/scripts/`. Add `sub-visibility=no` to `~/.config/mpv/mpv.conf` if you want to start hidden. Select the language track as usual.

To change the defaults, create `~/.config/mpv/script-opts/subpeek.conf`:

```ini
prev_key=Alt+LEFT
curr_key=Alt+RIGHT
```

Bindings in `~/.config/mpv/input.conf` take precedence over script defaults for the same keys. For example:

```text
Alt+LEFT  script-binding subpeek/replay-prev
Alt+RIGHT script-binding subpeek/replay-curr
```

## Haruna

1. Put the script in a location Haruna can read. For Flatpak, one option is `~/.var/app/org.kde.haruna/config/mpv/subpeek.lua`.
2. In **Settings → Custom Commands**, add a startup command. Use the full absolute path to your copy in place of the example path.
   ```text
   load-script "/absolute/path/to/subpeek.lua"
   ```
3. Add two shortcut-triggered custom commands and assign the keys in Haruna. Resolve any shortcut conflicts in Haruna's settings.
   ```text
   script-message-to subpeek replay-prev
   script-message-to subpeek replay-curr
   ```
4. Restart Haruna, select a subtitle track and toggle its visibility off. If your configuration automatically loads the script, omit the startup command to avoid loading it twice.

## Subtitle support

The script uses mpv's selected text subtitle decoder and native renderer. It works with external SRT and ASS, SRT and ASS tracks in Matroska, and MP4 timed text. MP4 commonly stores imported SRT as `mov_text`. With overlapping ASS events, mpv chooses the seek point and reports the combined active subtitle interval. Formatting and simultaneously active signs remain visible during that interval. Navigation depends on cues available to mpv's subtitle decoder.

## Verification

Run `python3 tests/integration.py` from the repository. The suite uses the Python standard library, `/usr/bin/ffmpeg`, and `/usr/bin/mpv` to generate temporary fixtures and drive mpv over JSON IPC with null video and audio outputs. The Lua script itself only needs mpv. For syntax checks, run `luac -p subpeek.lua` and `luajit -bl subpeek.lua >/dev/null`.
