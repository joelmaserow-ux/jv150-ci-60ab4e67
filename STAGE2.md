# Jarvis 1.0.0, Stage 2: voice, hotkey, dark pill (Windows only)

Builds on STAGE1.md. Code changes were checked on the Vantage VPS only with `nice cargo check/test -j1` (Linux, pure and
fake-surface code). Every Windows-only part was built and tested on GitHub Actions (windows-latest, private repo
`joelmaserow-ux/skydive-wintest`, branch `jarvis-stage1`, workflow `ci/jarvis-check.yml` copied to `.github/workflows/`).

## What was done

1. **Ctrl+Space hotkey.** `RegisterHotKey(pill window, MOD_CONTROL | MOD_NOREPEAT, VK_SPACE)` in `overlay/win32.rs`. WM_HOTKEY
   arrives in the overlay thread's own message loop, becomes `UiInput::Hotkey`, then `OverlayEvent::ToggleListen`. If another
   app owns the key, a warning is logged and the settings window says so (tap the pill instead).
2. **Local speech to text.** `voice/engine.rs`: cpal microphone (existing `audio` backend, 16 kHz) -> `voice/vad.rs`
   (energy endpointer, ported from the Python build) -> whisper.cpp through `whisper-rs 0.16` on a worker thread. Model file
   `ggml-base.en.bin` (or `ggml-tiny.en.bin` / `ggml-small.en.bin`) next to the exe, or in `models\`, or `JARVIS_MODEL`.
   Never committed; the CI zip job downloads it. No cloud calls. The microphone is open only while listening.
   Listening starts on Ctrl+Space or a tap on the pill and runs until "dismiss Jarvis" or "you are dismissed".
   Heard text shows on the pill in quotes for 4 s and is kept in the settings log. No typing box.
3. **Pure, unit-tested functions:** `voice/phrase.rs` (dismiss / stop / junk matching, whisper annotation stripping),
   `voice/vad.rs` (endpointing and chunking), `voice/resample.rs`, `voice/model.rs`, `voice/wav.rs`,
   `voice/controller.rs` (session state machine), `overlay/menu.rs` (`place_menu`, `item_at`, `keep_on_screen`,
   `pill_view`, settings geometry).
4. **One solid dark pill.** The annotation canvas window is gone from `win32.rs`; the pill is one window. Colours and labels
   follow src033 (ink #1D1E22, edge #3C3D44, chip #2B2C31, red listening #D94A5C, green working #3DB46D, labels Listening /
   Working / Stopped, "Hearing you..."). Compact 360x40 pill (`PillLayout::compact`) for Ready/Listening/Running;
   Paused, Reviewing and Stopped keep the full layout because they carry Resume/Confirm/Cancel buttons.
5. **Own dark right-click menu** (Listen / pause listening, Settings and log..., Quit) drawn by the same tiny-skia renderer.
   `place_menu` opens it clear of the pill, inside the monitor work area (`MonitorFromPoint` + `rcWork`): below, else above,
   else beside. Hover and click-outside-to-close are handled by polling the pointer. **Dark settings window** (hotkey status,
   listening, model file, stop phrases, last heard lines, Start/Pause and Close buttons).
6. **Dragging stays put.** Press-and-move past 4 px moves the window natively (SetCapture); on release the position is
   remembered (`user_pos`, clamped to the desktop) and survives every state change. A press without movement is a tap.
7. **Instant commands, run before Claude.** `commands/` is a port of `fastpath.py`: open Claude Duet (and Whisper mishearings
   such as "claude jouet"), close N tabs, reopen (with the remembered count), new/next/previous tab, back, refresh, copy,
   paste, undo, minimise, scroll, zoom, volume, type, open an app by name (Start Menu shortcuts, then Get-StartApps), "again".
   `commands/guard.rs` ports the payment-page / sign-in / card-number guard. `commands/tests.rs` uses the Python test phrases.
   The `voice_app.rs` loop runs the router first; a miss (or a launch with no matching app) goes to the Claude brain.

## Verified on CI (windows-latest)

Run 49937951994 (commit 1856a0c): `cargo check --all-targets`, `cargo test --no-fail-fast` (lib 112, control_suite 93,
platform_suite 10, jarvis_suite 3, all passed), `cargo build` with whisper.cpp compiled by cmake 4.5 + clang 20 (no extra
install needed, `LIBCLANG_PATH` set), `jarvis.exe --version`.
Run 49939894714 (commit 994a3fa), package job: release build, base.en model download, zip assembly, then Windows SAPI
(Microsoft David/Zira) spoke four phrases to 16 kHz WAVs and the shipped release `jarvis.exe transcribe` returned, locally,
"Dismiss Jarvis.", "You are dismissed.", "Close three tabs.", "Open Claude Duet." (dismiss phrases matched by `is_dismiss`).
So whisper-rs + whisper.cpp + model loading + the phrase matcher work end to end on Windows. The zip is uploaded as the
`Jarvis-windows` artifact. Caveat: TTS audio is clean; real microphone speech is the unverified part below.
The later commit makes each transcribe step fail the job on a non-zero exit (PowerShell only checked the last one).

## NOT verified (needs a live Windows display, microphone and a person)

- Ctrl+Space actually firing (RegisterHotKey result, key conflicts with an input-method switcher).
- The pill, menu and settings window drawn on screen: look, DPI scaling (sizes are physical pixels, so at 150% the pill is
  physically 360x40 and looks smaller than the Python build), z-order of the menu over the pill, hover, click-outside.
- Dragging with a real mouse, including drags across monitors of different DPI.
- Microphone capture with real hardware, noise floor and endpointing thresholds on real rooms (thresholds are the Python
  build's, not retuned), latency of base.en on the target CPU (tiny.en is the fallback).
- Instant commands acting on real apps (key chords, Start-menu launches, Claude Desktop shortcut name), and the guard
  against a real payment page. Launch uses `explorer.exe <shortcut>` and PowerShell `Get-StartApps`.
- Claude brain: needs `ANTHROPIC_API_KEY`; not exercised.
- Console window: the exe is still a console-subsystem program (so `--version` prints), so a console shows behind the pill.
- Pressing Ctrl+Space while a task is running counts as a physical key and pauses the task (upstream take-over rule).
- No microphone-silent detector yet ("mic sends nothing" note in the Python pill). Settings window cannot be dragged.
