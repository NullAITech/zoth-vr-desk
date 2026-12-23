# Zoth Spatial Desk (`zoth-vr-desk`) — v3.0

Zero-cable **60fps 1080p Hardware H.264 WebXR Virtual Desktop** and multi-window remote workstation for Meta Quest 3 / 3S, Quest 2, Pico, Apple Vision Pro, and desktop/mobile browsers over local Wi-Fi or Tailscale.

No USB cables required, no external cloud relays, and 100% offline Three.js asset delivery.

## What It Does

- **60fps 1080p Hardware H.264 WebCodecs Streaming**: Streams your Linux desktop via KDE/Wayland XDG Desktop Portal ScreenCast (`persist_mode=2` saved restore token) and GStreamer `pipewiresrc` using hardware encoding (`vah264lpenc` / `vah264enc` VA-API, `nvh264enc` NVENC, with `x264enc` and `jpegenc` fallbacks) over binary `ZH26` WebSocket packets straight into Meta Quest Browser's `VideoDecoder` with `1.4×` XR framebuffer supersampling.
- **Zero-Prompt Adaptive Capture Fallback**: Automatically falls back through `pipewire-h264-60fps` → `pipewire-mjpeg` → decoupled background KDE `spectacle-live` (change-gated to eliminate bufferbloat) → `grim` (wlroots) → `ffmpeg x11grab` → live ZothOS Telemetry Canvas when running headless.
- **25-Joint WebXR Bare-Hand Tracking & Cyber-Hands**: Renders full 25-joint skeletal hands in WebXR (`hand-tracking` optional feature) with shoulder/head-stabilized aim rays, thumb+index pinch click/6DoF grab/two-hand resize, and thumb+middle right-click. Automatically swaps to sculpted 3D controller cyber-hands with fingertip poke orbs when Touch Controllers are held.
- **Touchable 4-Style 3D Mechanical Keyboard**: Direct physical finger-poke and laser-clickable 3D keyboard with spring Z-travel, anti-bounce release hysteresis (20mm exit + 175ms cooldown), WebAudio switch synthesis, live 90fps bezel typing preview, and 1-poke switching across four layouts:
  1. **MECH 65%** — Obsidian & brass/gold mechanical keycaps with deep "thock" audio
  2. **SPLIT ERGO** — Splayed and tented left/right halves for ergonomic air-typing
  3. **HOLO GLASS** — Translucent cyan/emerald floating slab with chime synthesis
  4. **DEV DECK** — Oversized terminal & coder shortcuts (`Esc`, `Tab`, `Ctrl+C/V/Z/S`, `Alt+Tab`, macros, arrows)
- **6DoF Grabbable Curved Screens & Multi-Window Wings**: Configurable primary curved display (`40"`–`140"`, `0°`–`85°` curvature, `1.1m`–`3.0m` distance) plus independent floating 3D wing screens (`Live Terminal`, `Ops Monitor`, zero-bandwidth `Split L/R` mirror wings, and individual host window satellites via `wmctrl`/`xrandr`).
- **Native Kernel `uinput` Remote Control**: Sub-millisecond absolute pointer movement, click/double-click/drag, scroll wheel, UTF-8 typing, and allowlisted key combos via Linux `/dev/uinput` (`python-evdev`), working natively across KDE Plasma 6 Wayland, GNOME, wlroots, and X11 with automatic `xdotool` fallback.
- **Mixed-Reality Passthrough & Obsidian Studio Void**: Native WebXR `immersive-ar` (Quest 3/3S color passthrough over your real desk) and `immersive-vr` (Studio Void with floor grid).

## How It Works

```text
Linux Host (Wayland / X11)                            Meta Quest 3 / 3S (HTTPS / WebXR)
──────────────────────────                            ─────────────────────────────────
KDE ScreenCast Portal (D-Bus, persist_mode=2)         Meta Quest Browser (or Launcher APK)
  └─► GStreamer pipewiresrc (1920x1080 @ 60fps)         ├─► WebCodecs VideoDecoder (ZH26 -> Canvas)
        └─► VA-API / NVENC / x264 Annex-B H.264         ├─► Three.js 1.4x Supersampled Curved Screen
              └─► FastAPI /ws/stream (WSS) ────────────►├─► 25-Joint WebXR Hands + Cyber-Hands
                                                        ├─► 4-Style Touchable 3D Keyboard
Kernel /dev/uinput (evdev) / xdotool                    └─► Floating 3D Dock & Wing Panels
  ◄── FastAPI /ws/input (WSS + PIN Bearer Auth) ────────┘
```

### Repository Structure

| Path | Role |
| :--- | :--- |
| `server.py` | FastAPI + WebSocket bridge (`v3.0.0`), 6-digit PIN + Bearer auth, PIN rate limiting, private-network CORS & security headers, lifespan teardown |
| `pipewire_capture.py` | XDG Desktop Portal ScreenCast (`jeepney`) + GStreamer 60fps hardware H.264 (`vah264lpenc` / `vah264enc` / `nvh264enc` / `x264enc`) + `ZH26` packet framer |
| `capture.py` | Adaptive capture orchestrator (PipeWire H.264/MJPEG, background Spectacle worker, `grim`, `x11grab`, virtual Terminal/Ops/Telemetry canvases) |
| `input_engine.py` | Native `/dev/uinput` (`evdev`) pointer/keyboard bridge, `xdotool` fallback, strict allowlist key-combo sanitizer, finite coordinate validation |
| `window_manager.py` | TTL-cached `xrandr` display enumeration, `wmctrl` window listing & actions (`focus`, `maximize`, `minimize`, `close`, `snap-left`, `snap-right`), `wl-copy`/`xclip` clipboard sync |
| `tls_certs.py` | Self-signed OpenSSL X.509 SAN certificate generator covering `localhost`, `127.0.0.1`, LAN IPv4s, and Tailscale CGNAT IPs |
| `public/` | 100% offline frontend (`index.html`, `style.css`, `vr_desk.js`, `h264_decoder.js`, `xr_hands.js`, `xr_keyboard.js`, `vendor/three.*.js`) |
| `bin/zoth-vr-desk` | Executable CLI (`serve`, `pair`, `windows`, `check-deps`, `--version`, `--json`) |
| `quest-launcher/` | Optional lightweight Meta Quest 3 / 3S launcher Android app (`tech.nullai.zothvrdesk`) + portable build script |
| `tests/test_vr_desk.py` | End-to-end pytest suite covering auth, CORS/security, rate limiting, input sanitization, WebSockets, H.264 framing, TLS SAN certs, and CLI |

## Quick Start (Zero-Cable Wi-Fi or Tailscale)

### 1. Check Host Dependencies

```bash
./bin/zoth-vr-desk check-deps
```

Core Python requirements: `fastapi`, `uvicorn`, `websockets`, `pillow`, `opencv-python`, `numpy`, plus `openssl`.  
Optional v3 hardware acceleration on Linux/Wayland: `python-evdev` (with read/write access to `/dev/uinput`), `jeepney`, `gstreamer1.0` (`pipewiresrc`, `h264parse`, VA-API/NVENC plugins), `spectacle`, `wl-clipboard`.

### 2. Start the TLS WebXR Host Bridge

```bash
./bin/zoth-vr-desk serve --tls --port 8448 --fps 60
```

1. Note the **6-digit Pairing PIN** and HTTPS URL printed in your terminal:
   - **Local Wi-Fi**: `https://<YOUR-LAN-IP>:8448`
   - **Tailscale Mesh**: `https://<YOUR-TAILSCALE-IP>:8448`
2. Put on your Quest 3 / 3S, open **Meta Quest Browser**, and visit the HTTPS URL.
3. Accept the self-signed SAN certificate warning once (**Advanced → Proceed**).
4. Open the **Wireless** drawer, enter the **6-digit PIN**, and tap **Unlock** (token persists in `localStorage` for 12 hours).
5. Tap **Passthrough MR** or **Enter VR**. Inside XR, poke or click **⚡ 60fps H.264** on the floating 3D dock once and approve your desktop's KDE ScreenCast dialog to persist hardware 60fps streaming.

## Optional Meta Quest 3 / 3S Launcher APK

You do **not** need an APK to use Zoth Spatial Desk—Meta Quest Browser works out of the box. If you want a one-tap icon inside your Quest App Library (`Unknown Sources`), build and sideload the lightweight launcher APK (`tech.nullai.zothvrdesk`), which opens your host URL directly in Meta Quest Browser (`com.oculus.browser`) for full WebXR Passthrough support.

Compiled `.apk`, `.idsig`, and `quest-launcher/build/` files are excluded from Git (distribute prebuilt binaries via GitHub Releases).

### Build & Install from Source

Requires Android SDK build-tools (`aapt2`, `d8`, `zipalign`, `apksigner`), Android API 34 platform (`android.jar`), and JDK 17+.

```bash
# Auto-detects your current host LAN & Tailscale IPs (or override via env vars)
./quest-launcher/build_quest_apk.sh

# Optional explicit preset URLs
WIFI_URL="https://192.168.1.50:8448" \
TAILSCALE_URL="https://100.64.0.10:8448" \
  ./quest-launcher/build_quest_apk.sh

# Sideload onto Quest 3 / 3S over ADB (USB or wireless ADB)
adb install -r ZothSpatialDesk.apk
```

For USB-tethered sessions using the launcher's `https://127.0.0.1:8448` preset, forward the port with:

```bash
adb reverse tcp:8448 tcp:8448
```

## VR Controls & Bindings

| Action | Bare Hands (25-Joint WebXR) | Quest Touch Controllers | Desktop / Tablet 3D Preview |
| :--- | :--- | :--- | :--- |
| **Move Cursor** | Aim hand ray at screen | Point controller laser at screen | Hover screen in **Ray Control** mode |
| **Left Click / Drag** | Thumb + Index pinch | Trigger (`selectstart` / `selectend`) | Left click / double-click |
| **Right Click** | Thumb + Middle pinch | `B` / `Y` button (button 5) | Right-click on curved screen |
| **6DoF Move Panel** | Pinch gold grab bar | Squeeze Grip (`squeeze`) on screen/bar | Drag gold grab bar |
| **Resize Panel** | Two-hand pinch grab | Two-hand grip or Grip + Thumbstick X | `−` / `+` buttons or Spatial drawer |
| **Scroll** | Drag scrollbar / 3D keys | Thumbstick Up/Down/Left/Right | Mouse wheel over screen |
| **3D Keyboard** | Poke keys directly with fingertips | Poke with cyber-hand tip or laser trigger | Toggle **⌨ 3D Keyboard** or Keyboard drawer |
| **Toggle 3D Keys / Recenter** | 3D Floating Dock buttons | `A`/`X` (button 4) / Stick click (button 3) | Bottom dock & Spatial drawer |

## CLI Reference

```bash
./bin/zoth-vr-desk --help
./bin/zoth-vr-desk --version --json
./bin/zoth-vr-desk --json
./bin/zoth-vr-desk check-deps --json
./bin/zoth-vr-desk pair --port 8448 --ensure-cert --json
./bin/zoth-vr-desk windows --json
./bin/zoth-vr-desk serve --tls --port 8448 --fps 60
./bin/zoth-vr-desk serve --host 127.0.0.1 --port 19085 --dry-run-input --force-canvas
```

## TLS, WebXR & Security Model

- **HTTPS Required for WebXR**: Browsers only expose `navigator.xr` on secure origins (`https://` or `127.0.0.1`). `--tls` generates and caches a 2048-bit RSA SAN certificate in `.certs/` (gitignored, `0600` private key) containing `DNS:localhost`, your hostname, `127.0.0.1`, all discovered LAN IPv4s, and all Tailscale `100.64.0.0/10` IPv4s.
- **6-Digit Session PIN & Brute-Force Protection**: Every streaming WebSocket, snapshot, input event, window action, clipboard route, and terminal command requires a 12-hour Bearer token minted via `POST /api/pair`. Repeated invalid PIN attempts are rate-limited (`HTTP 429` after 10 failures per IP within 60 seconds).
- **Private-Network CORS & Cross-Site Loopback Guard**: CORS is restricted exclusively to loopback, RFC1918 LAN, and Tailscale origins—public internet origins cannot read API responses. Loopback auto-pairing (`POST /api/pair/local`) rejects cross-site browser requests (`Sec-Fetch-Site: cross-site` or non-loopback `Origin`) and can be disabled entirely via `ZOTH_VR_DISABLE_LOCAL_PAIR=1`.
- **Zero Cloud Telemetry**: Video frames, clipboard payloads, and input events travel strictly peer-to-peer over your LAN or private Tailscale mesh.

## Key API & WebSocket Endpoints

| Endpoint | Auth | Purpose |
| :--- | :--- | :--- |
| `GET /health` | Public | Service version (`3.0.0`), TLS/dry-run flags, uptime, active sessions, capture & input backend status |
| `GET /api/info` | Public | Displays, window count, LAN/Tailscale URLs, WebXR HTTPS readiness, pairing instructions |
| `GET /api/capture/status` | Public | Active capture backend (`pipewire-h264-60fps`, `spectacle-live`, `telemetry-canvas`), H.264 encoder & FPS |
| `POST /api/pair` | PIN | Exchange `{"pin": "123456"}` for a 12-hour Bearer token (rate-limited) |
| `POST /api/pair/local` | Loopback | Same-origin loopback auto-pair for local browser preview |
| `GET /api/windows` | Public | Enumerate host displays and open windows |
| `POST /api/window/action` | Bearer | Execute `focus`, `maximize`, `minimize`, `close`, `snap-left`, `snap-right` |
| `GET` / `POST /api/clipboard` | Bearer | Bidirectional wireless clipboard sync (`wl-paste`/`wl-copy`/`xclip`) |
| `POST /api/input` | Bearer | HTTP fallback for `move`, `click`, `mousedown`, `mouseup`, `scroll`, `type`, `key` |
| `POST /api/terminal/run` | Bearer | Run a host shell command rendered on the floating 3D Terminal wing screen |
| `POST /api/capture/pipewire/start` / `stop` | Bearer / Loopback | Start or stop the KDE ScreenCast Portal 60fps H.264 pipeline |
| `GET /api/snapshot` | Bearer | On-demand JPEG frame (`target=desktop|terminal|ops|zoom:left|zoom:right|win:<id>`) |
| `WS /ws/stream` | Bearer (`?token=`) | Adaptive binary `ZH26` H.264 WebCodecs stream or JPEG fallback + live JSON control messages |
| `WS /ws/input` | Bearer (`?token=`) | Low-latency JSON pointer/key events + `ping`/`pong` RTT telemetry |

## Testing

```bash
/opt/zothos-ai-env/bin/python3 -m pytest -v
```

*(Or `pytest -v` in any Python 3.10+ environment with FastAPI, Uvicorn, Pillow, OpenCV, and `httpx` installed.)*

---

Engineered by Neal Frazier Tech ([@1nc0gn30](https://github.com/NullAITech/zoth-vr-desk)) • [NullAI Platform](https://nullai.tech)  
100% open-access (zero paywalls). Support development: [☕ Buy Us a Coffee](https://buy.stripe.com/3cIfZg27PdKo2D64Ocfw40X) • Solana: `GG2eQbVh8ut1BK6j1A2tz7pSySdLpD38BgyEhGcxdXoK`
