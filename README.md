# lmms-mcp

An MCP server that lets an MCP client (for example Claude Code) control a running
[LMMS](https://lmms.io) through the LMMS local control socket. You hear each change
live: the model can add instrument tracks, write MIDI clips, turn knobs, change the
tempo, play and loop the song, undo, and save.

**Status: work in progress.** The control socket is not in LMMS yet. It is proposed in a
pull request to LMMS/lmms. Until it is merged, build LMMS from the `control-socket`
branch of [abdyer/lmms](https://github.com/abdyer/lmms).

## Install

1. Install [uv](https://docs.astral.sh/uv/).
2. Add the bridge to Claude Code:

   ```bash
   claude mcp add --transport stdio --scope user lmms -- uvx --from git+https://github.com/abdyer/lmms-mcp@v0.2.0 lmms-mcp
   ```

   Other MCP clients: run the command after `--` as a stdio server.
3. Start LMMS with the control socket on:

   ```bash
   lmms --control-socket
   ```

   Or turn on the control socket in LMMS Settings, then restart LMMS.

You can start LMMS before or after the MCP client.

## How it connects

1. When the control socket is on, LMMS writes a connection file, `<name>.json`, in a
   per-user runtime folder:
   - macOS: `$TMPDIR/lmms/`
   - Linux: `$XDG_RUNTIME_DIR/lmms/` (or `$TMPDIR` or `/tmp`, then `lmms-<uid>/`)
   - Windows: `%LOCALAPPDATA%\LMMS\run\`
2. The bridge reads that file to get the socket address and the token. The default
   name is `control`. If LMMS uses `--control-socket=<name>`, set `LMMS_CONTROL=<name>`
   for the bridge.

The bridge connects on the first tool call, not at start-up. After LMMS restarts, the
next call connects again.

## Tools

There is one tool for each control socket method:

| Read | Edit |
|---|---|
| `get_project_summary` | `add_instrument_track`, `rename_track`, `remove_track` |
| `list_tracks` | `load_file` |
| `list_clips` | `add_midi_clip`, `edit_clip`, `remove_clip`, `set_notes` |
| `list_patterns` | `add_pattern_track`, `add_pattern_clip`, `set_steps` |
| `get_notes` | `set_param` |
| `list_plugins` | `set_tempo`, `transport`, `set_loop` |
| `list_params` | `undo`, `redo` |
| `find_files` | `save_project` |
| `get_automation` | `add_automation_track`, `add_automation_clip`, `set_automation`, `set_automation_targets` |

- Positions and lengths are in **beats**, where one beat is one quarter note. In 4/4 a
  bar is 4 beats. Steps of 1/48 beat are allowed. A value with 4 or more decimals, such as
  `5.8333`, goes to the nearest step.
- A pitch is a MIDI number or a note name: `C4` is 60, `F#3`, `Bb2`.
- Note volume is 0 to 200 (100 is normal), and pan is -100 (left) to 100 (right).
- Tracks, clips and knobs have a handle and a path, for example `tracks/"Bass"/knobs/"Volume"`.
  Each tool that takes an object accepts either. When names repeat at one level of a knob
  path, each one has `#<n>` after the name, from 0, for example
  `tracks/"Bass"/knobs/"Envelopes/LFOs"/"Cutoff frequency"#1`.
- `remove_track` removes a track of any kind. Removing a pattern track also deletes that
  pattern's clips in the Pattern Editor. `rename_track` allows a name that another track has;
  then use the handle or the index path.
- `edit_clip` moves, resizes, renames or mutes a clip of any kind in the Song Editor.
  `remove_clip` removes one. After undo of `remove_clip`, the clips of that track have new
  handles: list them again.
- The Pattern Editor: `list_patterns` gives the patterns (the pattern tracks) and the
  Pattern Editor rows. A row path is `pattern_editor/"Kick"`, and its clip n is pattern n,
  for example `pattern_editor/"Kick"/clips/0`. `add_instrument_track` with
  `container: "pattern_editor"` adds a row. `add_pattern_track` adds a pattern, and
  `add_pattern_clip` places it in the song. `set_steps` turns steps on and off and changes
  the step count. A Pattern Editor clip cannot move, change its length or be removed.
- Automation: `add_automation_track` adds an automation track, and `add_automation_clip`
  adds a clip to it. `set_automation_targets` links knobs to the clip and unlinks them. All
  knobs of one clip must have the same range and scale. A link to a clip with no points adds
  a point at 0 with the knob's value. `set_automation` changes the points, the progression
  (`discrete`, `linear` or `cubic`) and the tension. A point start is in beats from the clip
  start, and a value is in the knob's own units. The tangents `in_tan` and `out_tan` need
  the progression `cubic` and are in stored units per beat. A knob with a log scale stores
  linear values, so its tangents are not in the knob's units.
- `find_files` searches the LMMS sample, SoundFont, GIG and preset folders. `load_file`
  loads a file into the plugin of an instrument track (AudioFileProcessor, SlicerT, Sf2
  Player, GIG Player, PatMan, OpulenZ or ZynAddSubFX). It never changes the plugin. A path
  is absolute or has an LMMS prefix, for example `factorysample:drums/kick01.ogg`. Sf2
  Player and GIG Player stop all audio while the file loads. Set the SoundFont bank and
  patch with `set_param` on the "Bank" and "Patch" knobs.
- One edit call is one undo step. `undo` acts on the LMMS undo history, which also has
  your own edits. `add_instrument_track`, `add_pattern_track`, `add_automation_track`,
  `set_automation_targets`, `remove_track` and `set_loop` cannot be undone.

## Develop

```bash
uv run pytest
```

The tests use a fake LMMS server. They do not need LMMS.

**Windows:** tested against a fake pipe server only.

## License

MIT
