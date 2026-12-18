# Jarvis 1.0.0, Stage 1: Windows-only skeleton

Source: DeskDive acabc64 (lymvista, MIT OR Apache-2.0). Pristine copy of the original `src/` kept outside this tree at `/home/gm/ops/jarvis-rs/orig-src` for diffing. No build was run on the Vantage VPS (only `cargo check`/`cargo test` of the shared code, `-j1`, `nice`).

## Size

| | before | after |
|---|---|---|
| `src/` Rust lines | 25,053 (79 files) | 10,771 (46 files) |

Includes the in-file unit tests. `tests/` went from 14 files to 4 (control_suite, control_support, platform_suite, jarvis_suite).

## What was cut

- Linux and macOS: `desktop/{x11,wayland,kwin,macos}`, `overlay/{x11,macos}`, `audio/linux.rs`, `session.rs` (display-server detection), `headless.rs`, all `cfg(linux/macos)` branches, features `wayland`, deps `x11rb libc wayland-* zbus core-graphics`.
- MCP server (`mcp.rs`) and the `mcp`/`register` subcommands.
- `bench.rs`, `bench/` and the `bench` subcommand.
- Brains: gemini_live, responses (OpenAI), deepseek, ollama, openai_compat, echo (Live echo gate). `models/aggregate.rs` (gateway).
- Speech: OpenAI transcription adapter. Left: `disabled` and `passthrough`.
- Motor: dexter (local VLA worker), grounding (cloud locate). Left: `direct` (explicit points/bounds only).
- Verify: visual/systemone/cloud verifiers. Left: `os` (focus, title, clipboard, pixel-change ROI).
- Transport: all WebSocket code (`tokio-tungstenite`), `endpoint_reachable`.
- Deps dropped: `x11rb libc wayland-* zbus core-graphics tokio-tungstenite rmp-serde serde_bytes csv`.
- Repo: `engine/` (python workers), `site/`, `skills/`, `scripts/`, `assets/`, `glama.json`, `llms.txt`, zh-CN README, issue templates, upstream CI.
- `doctor.rs` rewritten from 507 to ~195 lines (Windows desktop, audio, key, routing only).

## Kept

win32 input driver (SendInput + low-level hooks), GDI capture, the Confirm-action gate (`control/gate.rs`, `control/owner/review.rs`), instant Stop (Esc twice, Stop button, physical input takeover), the win32 overlay, cpal audio, `control/instant.rs`.

Claude wiring: `models/brain/chat.rs` (one transcript per session, tool loop) + `anthropic.rs` (Messages API SSE, `x-api-key`, default model `claude-sonnet-5-5`, key `ANTHROPIC_API_KEY` from env or `~/.config/jarvis/env`). Profile adapter name is `anthropic`.

## Platform gating

Win32 modules stay behind `cfg(target_os = "windows")`. `platform_desktop`, `platform_overlay`, `platform_audio` return `Unavailable` on other OSes, so the shared code (control, models, overlay layout/render, fake desktop/audio) still compiles and tests on Linux. That is the cheap check path on the VPS.

## Module map (remaining)

- `main.rs` CLI: `run [--prompt --text-only --headless]`, `doctor [--json]`. `interactive.rs` console loop. `doctor.rs`.
- `control/`: `mod.rs` (handle, `start_control`), `owner.rs` + `owner/dialogue.rs` (session owner: state machine, speech/brain turn loop), `owner/review.rs` (Confirm review), `gate.rs` (what needs review), `instant.rs` (no-model commands), `work.rs`/`motion.rs` (job exec, pointer motion), `native.rs` (open_url/launch_app/focus_window via explorer/powershell), `canvas.rs`.
- `desktop/`: `mod.rs` traits and types, `driver.rs` (observation ring, stale checks), `geometry.rs`, `fake.rs`, `win32.rs`, `win32/{gdi,input}.rs`.
- `overlay/`: `mod.rs` types (`PillState`, `Scene`), `native.rs` (UI thread owner, `Surfaces` trait), `win32.rs`, `layout.rs`, `render.rs`, `fake.rs`.
- `audio/`: `mod.rs` trait, `native.rs` (cpal), `rate.rs`, `mock.rs`.
- `models/`: `mod.rs` traits, `routing.rs` (config, key lookup), `brain/{chat,anthropic,tools,transport,media}.rs`, `motor/`, `verify/`, `speech/`.

## Where things live

- Overlay pill: drawn in `overlay/render.rs` (tiny-skia + cosmic-text, pill and shapes into a Pixmap), placed by `overlay/layout.rs` (`PillLayout`, `hit_test`, top offset), blitted to layered windows by `overlay/win32.rs` (`Layer::draw`, `Windows`), driven from the overlay thread in `overlay/native.rs` (`Hud`, `NativeOverlay::with_top_offset`). Status strings: `ui_copy.rs`.
- Hotkeys: there is no RegisterHotKey. Physical keys come from `WH_KEYBOARD_LL`/`WH_MOUSE_LL` hooks in `desktop/win32/input.rs` (`install`, `watch`, `events`), surfaced as `InputEvent`; the double-Escape stop is in `control/owner.rs::input` (~line 353).
- Audio: `audio/native.rs` (`CpalAudio`, `capture_16k`, `play_24k`, `flush_playback`). Owner opens it in `owner/dialogue.rs::listen` (~line 623) and feeds `models.speech.open(...)`; text results arrive as `SpeechEvent::Final` in `speech_event` (~line 657).
- Brain tool dispatch: tool schemas and JSON-to-`Update` mapping in `models/brain/tools.rs` (`declarations`, `update`, `validated`); the loop and tool_result plumbing in `models/brain/chat.rs`; the owner executes `Update`s in `control/owner.rs::submit`/`execute` and `control/work.rs`.

## What Stage 2 needs to touch

1. Ctrl+Space: add `RegisterHotKey` on a message-only window/thread. New `desktop/win32/hotkey.rs` (needs `Win32_UI_Input_KeyboardAndMouse` already enabled), emit a new `OverlayEvent`/`InputKind` and handle in `control/owner.rs::input` or `overlay_event`.
2. Dark one-window pill: collapse the two layers in `overlay/win32.rs` (canvas Layer + pill Layer) to one pill window, restyle colors in `overlay/render.rs`, sizes in `overlay/layout.rs`, strings in `ui_copy.rs`; `overlay/native/tests.rs` and `tests/platform_suite.rs` pill tests will need updating.
3. Right-click menu: handle `WM_RBUTTONUP` in `overlay/win32.rs::poll`, new `UiInput::ContextMenu`, `TrackPopupMenu` (add `Win32_UI_Shell`/WindowsAndMessaging menu APIs), new `OverlayEvent` variants (Quit, Pause, Settings), consume in `control/owner.rs::overlay_event`.
4. whisper-rs local STT with "dismiss Jarvis": new `models/speech/whisper.rs` implementing `Speech` (PCM 16 kHz in, `SpeechEvent::Partial/Final` out), register adapter `whisper-local` in `speech/mod.rs` and `routing.rs` (`build_models`, `credential_env` none, default route in `RoutingConfig::interactive`), set `capabilities.speech_input`. Stop phrase: match in `owner/dialogue.rs::speech_event` before it reaches the brain (call `interrupt(Terminated)`). Adds `whisper-rs` (cmake/clang, heavy, CI only) and model download/bundle logic. VAD/endpointing needed since `Passthrough` has none.
5. Instant commands port (from Skydive 0.3.x python): extend `control/instant.rs::parse` (and `parse_browser`); keep `control/gate.rs` review rules aligned.
6. Brain auth decision: Stage 1 uses `ANTHROPIC_API_KEY` (API pool). Our rule is subscription-only for agents, so decide whether Jarvis shells out to the Claude CLI (as Skydive 0.3.x did) or takes a user key, then swap the transport in `models/brain/chat.rs`.
7. Cleanup left deliberately: `Update::LIVE_TOOL_CANCELLED` and the `brain_audio_*` capability branches in `owner/dialogue.rs` are inert; `ERR_MCP_BLOCKED`/MCP wording in `control` and `ui_copy.rs`; config dir is `~/.config/jarvis/env` (move to `%APPDATA%\Jarvis`); `--hud-top-offset` is a notch option with no use on Windows; `tokio` features and `cosmic-text` font loading unaudited.

## Verification

- Linux (VPS, shared code only, `cargo check -j1` and `cargo test -j1`): lib and bin check clean (dead-code warnings for win32-only overlay items); tests pass: lib 33, control_suite 93, platform_suite 3, jarvis_suite 3 .
- Windows (GitHub Actions windows-latest, private repo joelmaserow-ux/skydive-wintest, branch jarvis-stage1, run 49934262008): `cargo check --all-targets` pass, `cargo test --lib` 39 passed 0 failed, `cargo build` (debug) pass, `jarvis.exe --version` prints `jarvis 1.0.0`. NOT verified on Windows: the integration tests (`tests/*`), `jarvis doctor`, a live overlay or capture, any real Claude call, release build size.
