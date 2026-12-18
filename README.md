# lmms-mcp

An MCP server that lets an MCP client (for example Claude Code) control a running
[LMMS](https://lmms.io) through the LMMS local control socket. You hear each change
live: the model can add instrument tracks, write MIDI clips, turn knobs, add effects,
route mixer channels, duck a bass under a kick, connect tracks to MIDI devices, change the
tempo, play and loop the song, undo, save, and open a song.

**Status: work in progress.** The control socket is not in LMMS yet. It is proposed in a
pull request to LMMS/lmms. Until it is merged, build LMMS from the `control-socket`
branch of [abdyer/lmms](https://github.com/abdyer/lmms).

## Install

1. Install [uv](https://docs.astral.sh/uv/).
2. Add the bridge to Claude Code:

   ```bash
   claude mcp add --transport stdio --scope user lmms -- uvx --from git+https://github.com/abdyer/lmms-mcp@v0.9.0 lmms-mcp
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
| `get_project_summary` | `add_instrument_track`, `rename_track`, `edit_track`, `remove_track` |
| `list_tracks` | `load_file` |
| `list_clips` | `add_midi_clip`, `edit_clip`, `remove_clip`, `set_notes` |
| `list_patterns` | `add_pattern_track`, `add_pattern_clip`, `set_steps` |
| `get_notes` | `set_param` |
| `list_plugins` | `set_tempo`, `transport`, `set_loop` |
| `list_params` | `undo`, `redo` |
| `find_files` | `save_project`, `open_project` |
| `get_automation` | `add_automation_track`, `add_automation_clip`, `set_automation`, `set_automation_targets` |
| `find_effects`, `list_effects` | `add_effect`, `remove_effect`, `move_effect` |
| `list_mixer_channels` | `add_mixer_channel`, `rename_mixer_channel`, `move_mixer_channel`, `remove_mixer_channel` |
| | `add_send`, `remove_send` |
| | `set_controller_targets` |
| `list_midi_devices` | `set_midi_devices` |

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
  adds a clip to it. The track switch "Hold after clip end" (`hold`, default true) makes a
  clip hold its last value after its end. With `hold` false, in a gap between clips the knobs
  go back to their controllers (for example a Macro to the APC). Set it with
  `add_automation_track` or `edit_track`; `list_tracks` shows it. `set_automation_targets` links knobs to the clip and unlinks them. All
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
  patch with `set_param` on the "Bank" and "Patch" knobs. The load can rename the track to
  the file name, so use the track handle after a load, not a path with the old name.
- Effects: `find_effects` searches the effects that `add_effect` can add, built-in effects
  first. A LADSPA effect has the name `ladspa:<file>/<label>`, for example
  `ladspa:tap_echo/tap_stereo_echo`. LV2 and VST effects cannot be added, but those that are
  in a song can be listed, bypassed, moved and removed. The effects of a track or a mixer
  channel have paths such as `tracks/"Bass"/effects/"Delay"`. Bypass one effect with
  `set_param` on its "Effect enabled" knob; turn a chain off with "Effects enabled".
- Mixer: a channel is `mixer/"Drums"` or `mixer/1`; the master is always `mixer/0`.
  `list_params` on a channel gives "Volume", "Mute", "Solo", "Effects enabled" and one knob
  for each send, named `Send to <channel name>`, with a path such as
  `mixer/"Drums"/sends/"Reverb"`. Put a track on a channel with `set_param` on its
  "Mixer channel" knob and the channel's path. `add_send` and `remove_send` take
  `from_channel` and `to_channel`. `add_send` with `replace: true` makes the new send the
  only output of the channel. `remove_mixer_channel` sends the channel's tracks to the
  master; the model asks you first.
- Knob data: `list_params` can give `unit`, `time_ms`, `options` (`set_param` also takes
  the name), `description`, `unused` (the knob does nothing on that instrument) and
  `controller`. The filter switch is "Filter enabled", and the arpeggio and wavetable
  switches are "Arpeggio enabled" and "Osc 1 wavetable enabled" to "Osc 3 wavetable enabled".
- Tempo sync: a knob that can sync (for example an LFO speed or a delay time) has `sync` in
  `list_params`: the length in beats, or null when sync is off. `set_param` with `sync`
  (in place of `value`) sets a note length, for example 4 (1 bar), 1 (1/4) or 0.75 (3/16);
  null stops sync. A value also stops sync. The knob stays on the beat when the tempo
  changes; `sync_off_beat` and the `off_beat_syncs` of `set_tempo` show synced knobs that
  are not on the beat. This needs an LMMS with tempo sync on the control socket.
- Ducking: add a Peak Controller effect to the kick track or its mixer channel, then
  link it to the bass "Volume" (or a channel "Volume") with `set_controller_targets`. Use
  a negative "Modulation amount". `set_param` on a linked knob is an error. A link has no
  undo step; the model asks you before it takes over a knob that another controller (for
  example your MIDI controller) controls.
- Link ranges: each controller link has a range, `min` and `max`: the knob values at
  controller 0 and 1, in the knob's units (option names on a choice list). `min` above
  `max` turns the link upside down. Give the range in an `add` entry
  `{"knob", "min", "max"}` of `set_controller_targets`, or with `min` and `max` of
  `set_midi_controller`. A second call on a linked knob changes only the range; `null`
  puts an end back to the knob's limit, and `replace` resets the range. `list_params`
  shows `link_range`, and each target entry shows `min` and `max`. This needs an LMMS
  with link ranges on the control socket.
- Macro: `add_controller` with `kind: "macro"` adds a Macro to the Controller Rack. It has
  one knob, "Value" (0 to 1). Link knobs to it with `set_controller_targets`, each over its
  own link range. `set_midi_controller` on its "Value" sets the Macro's own MIDI input (for
  example an APC knob), with no range. The MIDI input, `set_param` and an automation clip
  can all move "Value", and the last write wins. A link on "Value" stops all three. Rack
  entries show `kind`, and a Macro shows `midi`. This needs an LMMS with the Macro
  controller on the control socket. A Macro keeps a saved MIDI device that is not
  connected, and connects it when it comes back. `midi` then shows the device in
  `missing` (only when there is one). `set_midi_controller` on "Value" drops these
  devices, and its `replaced` shows them.
- Open a song: `open_project` opens a `.mmp` or `.mmpz` file (an absolute path), like
  File > Open, with no dialog. When the song has unsaved changes, LMMS refuses: save first
  with `save_project`, or give `discard: true` to lose the changes. The open stops playback
  and cannot be undone. All old handles become invalid, so the model lists again.
  `load_errors` lists the problems of the load, for example missing plugins or samples.
  This needs an LMMS with `open_project` on the control socket.
- MIDI devices: `list_midi_devices` gives the MIDI inputs and outputs that LMMS knows, by
  their full names, for example `APC Key 25:APC Key 25`. `set_midi_devices` chooses the
  devices of an instrument track or a Pattern Editor row, and `list_tracks` shows them in
  `midi`. Each list replaces the full set of its direction, so the model reads the track
  first to keep the other devices. `[]` removes all devices and leaves the switch on.
  When the MIDI driver cannot work (for example CoreMIDI cannot connect), the lists are
  empty and `driver_error` gives the cause; the user must restart LMMS.
  - Remove devices with `set_midi_devices`, not with the "Receive MIDI-events" or "Send
    MIDI-events" switch. A switch that goes off forgets the devices, and undo does not bring
    them back. After that, a redo of an earlier device step also gives no device.
  - LMMS reads the device list only when it starts, and the list can also have devices that
    are not connected. Connect a device before you start LMMS. A device that is not in the
    list when a song loads is lost at the next save.
  - The device that LMMS gives automatically (Settings > MIDI) also plays the track whose
    piano has the focus. It shows as `automatic: true` and in `automatic_input`. To prevent
    a second sound, give the other tracks another "Input channel", or change that setting.
    No tool changes it.
  - On macOS, a device whose name is not ASCII is in the list, but its notes do not arrive.
  - A driver with no device list (JACK, ALSA Raw, sndio) gives `has_device_list: false`.
    Then a track gets all MIDI inputs: use `set_param` on "Receive MIDI-events" and
    "Input channel".
- A pad of a pad controller can play one track, for example a clap on pad 2:
  1. `list_midi_devices`, and use the full name of the input.
  2. `set_midi_devices` with the pad track and `inputs: [that name]`.
  3. `list_params` on the track one time, then `set_param` on "Input channel",
     "Base velocity", "First note", "Last note" and "Base note". Give all three notes the
     pad's note number.

  On the APC Key 25 (the first model), the pads send notes 0 to 39 on channel 1, and the
  keys send on channel 2. A pad always sends velocity 127. Set "Base velocity" to 127,
  because with the default 63 a pad is two times as loud as normal.
- One edit call is one undo step. `undo` acts on the LMMS undo history, which also has
  your own edits. `add_instrument_track`, `add_pattern_track`, `add_automation_track`,
  `set_automation_targets`, `set_controller_targets`, `remove_track`, `set_loop`, and the
  mixer channel and send tools cannot be undone.

## Develop

```bash
uv run pytest
```

The tests use a fake LMMS server. They do not need LMMS.

**Windows:** tested against a fake pipe server only.

## License

MIT
