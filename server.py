#!/opt/zothos-ai-env/bin/python3
"""Zoth Spatial Desk (zoth-vr-desk) — Wireless WebXR Virtual Desktop & Multi-Window Host Bridge."""

from __future__ import annotations

import argparse
import asyncio
from contextlib import asynccontextmanager
import hmac
import json
import os
import secrets
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any, AsyncIterator, Dict, List, Optional
from urllib.parse import urlparse

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from capture import ScreenCaptureEngine
from input_engine import InputEngine
from tls_certs import discover_host_ips, ensure_tls_certificate
from window_manager import WindowManager

BASE_DIR = Path(__file__).resolve().parent
PUBLIC_DIR = BASE_DIR / "public"
CERTS_DIR = BASE_DIR / ".certs"
VERSION = "3.0.0"
TOKEN_TTL_SECONDS = 12 * 3600
PAIR_MAX_FAILURES = 10
PAIR_WINDOW_SECONDS = 60.0

# Allow CORS only from loopback, RFC1918 LAN, or Tailscale CGNAT origins (never public websites)
LOCAL_CORS_ORIGIN_REGEX = (
    r"^https?://("
    r"localhost|127\.0\.0\.1|\[::1\]|"
    r"10\.\d{1,3}\.\d{1,3}\.\d{1,3}|"
    r"192\.168\.\d{1,3}\.\d{1,3}|"
    r"172\.(1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}|"
    r"100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}"
    r")(:\d+)?$"
)


class PairRequest(BaseModel):
    pin: str = Field(..., min_length=4, max_length=16)


class WindowActionRequest(BaseModel):
    window_id: str = Field(..., min_length=1, max_length=64)
    action: str = Field(..., min_length=1, max_length=24)


class ClipboardRequest(BaseModel):
    text: str = Field(..., max_length=16384)


class TerminalCommandRequest(BaseModel):
    command: str = Field(..., min_length=1, max_length=240)


class SessionAuth:
    """Ephemeral 6-digit PIN + Bearer session token manager with brute-force rate limiting."""

    def __init__(self, pin: Optional[str] = None) -> None:
        self.pin = pin or os.environ.get("ZOTH_VR_PIN") or f"{secrets.randbelow(900000) + 100000}"
        self._tokens: Dict[str, float] = {}
        self._failures: Dict[str, List[float]] = {}

    def is_rate_limited(self, client_ip: str) -> bool:
        now = time.monotonic()
        recent = [ts for ts in self._failures.get(client_ip, []) if (now - ts) < PAIR_WINDOW_SECONDS]
        if recent:
            self._failures[client_ip] = recent
        else:
            self._failures.pop(client_ip, None)
        return len(recent) >= PAIR_MAX_FAILURES

    def record_failure(self, client_ip: str) -> None:
        now = time.monotonic()
        recent = [ts for ts in self._failures.get(client_ip, []) if (now - ts) < PAIR_WINDOW_SECONDS]
        recent.append(now)
        self._failures[client_ip] = recent

    def clear_failures(self, client_ip: str) -> None:
        self._failures.pop(client_ip, None)

    def verify_pin(self, candidate: str) -> bool:
        return hmac.compare_digest(self.pin.strip(), candidate.strip())

    def issue_token(self) -> Dict[str, Any]:
        token = secrets.token_urlsafe(32)
        expires_at = time.time() + TOKEN_TTL_SECONDS
        self._tokens[token] = expires_at
        return {
            "token": token,
            "token_type": "Bearer",
            "expires_in": TOKEN_TTL_SECONDS,
        }

    def validate_token(self, token: Optional[str]) -> bool:
        if not token:
            return False
        now = time.time()
        exp = self._tokens.get(token)
        if exp is None:
            return False
        if exp < now:
            self._tokens.pop(token, None)
            return False
        return True

    def active_sessions(self) -> int:
        now = time.time()
        self._tokens = {k: v for k, v in self._tokens.items() if v >= now}
        return len(self._tokens)


def create_app(
    *,
    pin: Optional[str] = None,
    dry_run: Optional[bool] = None,
    tls_enabled: bool = False,
    port: int = 8448,
    default_fps: int = 30,
    default_quality: int = 72,
    display: Optional[str] = None,
    force_canvas: bool = False,
) -> FastAPI:
    if dry_run is None:
        dry_run = os.environ.get("ZOTH_VR_DRY_RUN", "").lower() in ("1", "true", "yes")

    wm = WindowManager(display=display, dry_run=dry_run)
    input_engine = InputEngine(wm, dry_run=dry_run)
    capture_engine = ScreenCaptureEngine(wm, input_engine, force_canvas=force_canvas, certs_dir=CERTS_DIR)
    auth = SessionAuth(pin=pin)
    started_at = time.time()

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            capture_engine.stop()
            input_engine.close()

    app = FastAPI(
        title="Zoth Spatial Desk",
        version=VERSION,
        description="Zero-cable WebXR Virtual Desktop & Multi-Window Remote Workstation",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=LOCAL_CORS_ORIGIN_REGEX,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )

    @app.middleware("http")
    async def add_security_headers(request: Request, call_next: Any) -> Response:
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        return response

    # Expose state for tests & diagnostics
    app.state.auth = auth
    app.state.wm = wm
    app.state.input_engine = input_engine
    app.state.capture_engine = capture_engine
    app.state.config = {
        "tls_enabled": tls_enabled,
        "port": port,
        "default_fps": default_fps,
        "default_quality": default_quality,
        "dry_run": dry_run,
    }

    def _is_trusted_loopback(request: Request) -> bool:
        client_host = request.client.host if request.client else ""
        if client_host not in ("127.0.0.1", "::1"):
            return False
        sec_fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()
        if sec_fetch_site == "cross-site":
            return False
        origin = (request.headers.get("origin") or "").strip()
        if origin:
            parsed = urlparse(origin)
            if (parsed.hostname or "").lower() not in ("127.0.0.1", "localhost", "::1"):
                return False
        return True

    def _extract_token(request: Request, token_q: Optional[str] = None) -> Optional[str]:
        header = request.headers.get("authorization") or ""
        if header.lower().startswith("bearer "):
            return header[7:].strip()
        if token_q:
            return token_q.strip()
        return None

    def require_auth(request: Request, token: Optional[str] = Query(default=None)) -> str:
        tok = _extract_token(request, token)
        if not auth.validate_token(tok):
            raise HTTPException(status_code=401, detail="Unauthorized: valid pairing session token required")
        return tok  # type: ignore[return-value]

    def _build_urls() -> Dict[str, Any]:
        ips = discover_host_ips()
        scheme = "https" if tls_enabled else "http"
        lan_urls = [f"{scheme}://{ip}:{port}" for ip in ips["lan_ips"]]
        ts_urls = [f"{scheme}://{ip}:{port}" for ip in ips["tailscale_ips"]]
        https_lan = [f"https://{ip}:{port}" for ip in ips["lan_ips"]]
        https_ts = [f"https://{ip}:{port}" for ip in ips["tailscale_ips"]]
        return {
            "scheme": scheme,
            "local": f"{scheme}://127.0.0.1:{port}",
            "lan": lan_urls,
            "tailscale": ts_urls,
            "quest_recommended": https_lan + https_ts,
            "ips": ips,
        }

    @app.get("/health")
    async def health() -> Dict[str, Any]:
        return {
            "status": "ok",
            "service": "zoth-vr-desk",
            "version": VERSION,
            "tls": tls_enabled,
            "dry_run": dry_run,
            "uptime_s": round(time.time() - started_at, 1),
            "active_sessions": auth.active_sessions(),
            "capture": capture_engine.get_capture_status(),
            "input_backend": input_engine.backend_name,
        }

    @app.get("/api/capture/status")
    async def api_capture_status() -> Dict[str, Any]:
        return capture_engine.get_capture_status()

    @app.post("/api/capture/pipewire/start")
    async def api_pipewire_start(
        request: Request,
        token: Optional[str] = Query(default=None),
    ) -> Dict[str, Any]:
        if not _is_trusted_loopback(request):
            require_auth(request, token)
        return capture_engine.pipewire.start_async(interactive=True)

    @app.post("/api/capture/pipewire/stop")
    async def api_pipewire_stop(
        request: Request,
        token: Optional[str] = Query(default=None),
    ) -> Dict[str, Any]:
        if not _is_trusted_loopback(request):
            require_auth(request, token)
        capture_engine.pipewire.stop()
        return {"ok": True, **capture_engine.get_capture_status()}

    @app.post("/api/terminal/run")
    async def api_terminal_run(
        body: TerminalCommandRequest,
        _token: str = Depends(require_auth),
    ) -> Dict[str, Any]:
        return await asyncio.to_thread(capture_engine.run_terminal_command, body.command)

    @app.get("/api/info")
    async def api_info(request: Request) -> Dict[str, Any]:
        displays, windows, urls = await asyncio.gather(
            asyncio.to_thread(wm.list_displays),
            asyncio.to_thread(wm.list_windows),
            asyncio.to_thread(_build_urls),
        )
        displays_dict = [asdict(d) for d in displays]
        client_host = request.client.host if request.client else ""
        is_loopback = client_host in ("127.0.0.1", "::1", "localhost")
        return {
            "service": "zoth-vr-desk",
            "name": "Zoth Spatial Desk",
            "version": VERSION,
            "tls_enabled": tls_enabled,
            "webxr_https_ready": tls_enabled or is_loopback,
            "dry_run": dry_run,
            "is_loopback_client": is_loopback,
            "default_fps": default_fps,
            "default_quality": default_quality,
            "urls": urls,
            "displays": displays_dict,
            "window_count": len(windows),
            "capture": capture_engine.get_capture_status(),
            "input_backend": input_engine.backend_name,
            "pairing": {
                "method": "6-digit PIN -> POST /api/pair -> Bearer token",
                "pin_length": len(auth.pin),
                "auto_local_available": _is_trusted_loopback(request) and os.environ.get("ZOTH_VR_DISABLE_LOCAL_PAIR") != "1",
                "instructions": [
                    "Start host bridge with TLS: zoth-vr-desk serve --tls --port 8448",
                    "On Meta Quest 3/3S Browser, open the HTTPS Wi-Fi or Tailscale URL and accept the local SAN cert once.",
                    "Enter the 6-digit PIN shown in your laptop terminal to unlock live streaming and remote control.",
                    "Tap Enter VR or Passthrough MR to float your curved desktop and open windows around your desk.",
                ],
            },
        }

    @app.post("/api/pair")
    async def api_pair(body: PairRequest, request: Request) -> Dict[str, Any]:
        client_ip = request.client.host if request.client else "unknown"
        if auth.is_rate_limited(client_ip):
            raise HTTPException(
                status_code=429,
                detail="Too many failed PIN attempts; wait 60 seconds and retry",
            )
        if not auth.verify_pin(body.pin):
            auth.record_failure(client_ip)
            raise HTTPException(status_code=401, detail="Invalid 6-digit pairing PIN")
        auth.clear_failures(client_ip)
        session = auth.issue_token()
        return {
            **session,
            "dry_run": dry_run,
            "tls_enabled": tls_enabled,
        }

    @app.post("/api/pair/local")
    async def api_pair_local(request: Request) -> Dict[str, Any]:
        if os.environ.get("ZOTH_VR_DISABLE_LOCAL_PAIR") == "1":
            raise HTTPException(status_code=403, detail="Loopback auto-pair disabled")
        if not _is_trusted_loopback(request):
            raise HTTPException(status_code=403, detail="Local auto-pair is restricted to same-origin loopback clients")
        session = auth.issue_token()
        return {
            **session,
            "dry_run": dry_run,
            "tls_enabled": tls_enabled,
            "paired_via": "loopback",
        }

    @app.get("/api/windows")
    async def api_windows() -> Dict[str, Any]:
        displays, windows, live_x11 = await asyncio.gather(
            asyncio.to_thread(wm.list_displays),
            asyncio.to_thread(wm.list_windows),
            asyncio.to_thread(wm.has_live_x11),
        )
        return {
            "displays": [asdict(d) for d in displays],
            "windows": [asdict(w) for w in windows],
            "count": len(windows),
            "live_x11": live_x11,
        }

    @app.post("/api/window/action")
    async def api_window_action(
        body: WindowActionRequest,
        _token: str = Depends(require_auth),
    ) -> Dict[str, Any]:
        try:
            return await asyncio.to_thread(wm.perform_window_action, body.window_id, body.action)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/clipboard")
    async def api_get_clipboard(_token: str = Depends(require_auth)) -> Dict[str, Any]:
        return await asyncio.to_thread(wm.get_clipboard)

    @app.post("/api/clipboard")
    async def api_set_clipboard(
        body: ClipboardRequest,
        _token: str = Depends(require_auth),
    ) -> Dict[str, Any]:
        return await asyncio.to_thread(wm.set_clipboard, body.text)

    @app.post("/api/input")
    async def api_input(
        payload: Dict[str, Any],
        _token: str = Depends(require_auth),
    ) -> Dict[str, Any]:
        try:
            return await asyncio.to_thread(input_engine.handle_event, payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    @app.get("/api/snapshot")
    async def api_snapshot(
        target: str = Query(default="desktop"),
        quality: int = Query(default=72, ge=35, le=95),
        scale: float = Query(default=0.75, ge=0.35, le=1.0),
        _token: str = Depends(require_auth),
    ) -> Response:
        frame, backend = await asyncio.to_thread(capture_engine.capture_jpeg, target, quality, scale)
        return Response(
            content=frame,
            media_type="image/jpeg",
            headers={"X-Capture-Backend": backend, "Cache-Control": "no-store"},
        )

    @app.websocket("/ws/stream")
    async def ws_stream(
        websocket: WebSocket,
        token: Optional[str] = Query(default=None),
        target: str = Query(default="desktop"),
        fps: int = Query(default=default_fps, ge=5, le=60),
        quality: int = Query(default=default_quality, ge=35, le=95),
        scale: float = Query(default=1.0, ge=0.35, le=1.0),
        codec: str = Query(default="jpeg"),
    ) -> None:
        if not auth.validate_token(token):
            await websocket.close(code=4401, reason="Unauthorized")
            return

        await websocket.accept()
        cfg: Dict[str, Any] = {
            "target": target,
            "fps": max(5, min(60, fps)),
            "quality": max(35, min(95, quality)),
            "scale": max(0.35, min(1.0, scale)),
            "codec": codec if codec in ("auto", "h264", "jpeg") else "jpeg",
        }
        stop_event = asyncio.Event()
        loop = asyncio.get_running_loop()

        async def _recv_controls() -> None:
            try:
                while not stop_event.is_set():
                    msg_text = await websocket.receive_text()
                    try:
                        data = json.loads(msg_text)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(data, dict):
                        continue
                    try:
                        if "fps" in data:
                            cfg["fps"] = max(5, min(60, int(data["fps"])))
                        if "quality" in data:
                            cfg["quality"] = max(35, min(95, int(data["quality"])))
                        if "scale" in data:
                            cfg["scale"] = max(0.35, min(1.0, float(data["scale"])))
                        if "target" in data and isinstance(data["target"], str):
                            cfg["target"] = data["target"][:64]
                        if "codec" in data and data["codec"] in ("auto", "h264", "jpeg"):
                            cfg["codec"] = data["codec"]
                    except (ValueError, TypeError):
                        continue
            except (WebSocketDisconnect, RuntimeError):
                stop_event.set()

        recv_task = asyncio.create_task(_recv_controls())
        h264_sub = None
        last_jpeg_token: Any = None
        last_jpeg_sent_ts = 0.0
        try:
            while not stop_event.is_set():
                want_h264 = (
                    cfg["codec"] in ("auto", "h264")
                    and cfg["target"] == "desktop"
                    and capture_engine.pipewire.is_h264_active()
                )
                if want_h264:
                    if h264_sub is None:
                        h264_sub = capture_engine.pipewire.subscribe_h264(loop)
                        await websocket.send_text(json.dumps(capture_engine.pipewire.get_h264_config()))
                    try:
                        unit = await asyncio.wait_for(h264_sub.queue.get(), timeout=0.45)
                        await websocket.send_bytes(unit.to_packet())
                    except asyncio.TimeoutError:
                        continue
                    continue

                if h264_sub is not None:
                    capture_engine.pipewire.unsubscribe_h264(h264_sub)
                    h264_sub = None
                    last_jpeg_token = None
                    await websocket.send_text(json.dumps({"type": "mode_switch", "codec": "jpeg"}))

                t0 = time.perf_counter()
                now = time.time()
                cur_token = capture_engine.get_frame_token(cfg["target"])
                # Zero-bufferbloat change gating: skip re-sending identical static Spectacle JPEGs
                if (
                    not capture_engine.force_canvas
                    and not dry_run
                    and cur_token == last_jpeg_token
                    and (now - last_jpeg_sent_ts) < 0.75
                ):
                    await asyncio.sleep(0.03)
                    continue

                frame, _backend = await asyncio.to_thread(
                    capture_engine.capture_jpeg,
                    cfg["target"],
                    cfg["quality"],
                    cfg["scale"],
                )
                await websocket.send_bytes(frame)
                last_jpeg_token = cur_token
                last_jpeg_sent_ts = time.time()
                elapsed = time.perf_counter() - t0
                interval = 1.0 / max(5, cfg["fps"])
                await asyncio.sleep(max(0.004, interval - elapsed))
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            if h264_sub is not None:
                capture_engine.pipewire.unsubscribe_h264(h264_sub)
            stop_event.set()
            recv_task.cancel()
            try:
                await recv_task
            except BaseException:
                pass

    @app.websocket("/ws/input")
    async def ws_input(
        websocket: WebSocket,
        token: Optional[str] = Query(default=None),
    ) -> None:
        if not auth.validate_token(token):
            await websocket.close(code=4401, reason="Unauthorized")
            return

        await websocket.accept()
        try:
            while True:
                raw = await websocket.receive_text()
                try:
                    payload = json.loads(raw)
                    if not isinstance(payload, dict):
                        raise ValueError("Payload must be a JSON object")
                    res = await asyncio.to_thread(input_engine.handle_event, payload)
                    await websocket.send_text(json.dumps(res))
                except (ValueError, TypeError) as exc:
                    await websocket.send_text(json.dumps({"ok": False, "error": str(exc)}))
        except WebSocketDisconnect:
            pass

    @app.get("/robots.txt", response_class=PlainTextResponse)
    async def robots_txt() -> str:
        return (
            "User-agent: *\n"
            "Allow: /\n\n"
            "User-agent: Googlebot\n"
            "Allow: /\n\n"
            "User-agent: GPTBot\n"
            "Allow: /\n\n"
            "User-agent: ClaudeBot\n"
            "Allow: /\n\n"
            "User-agent: PerplexityBot\n"
            "Allow: /\n\n"
            "User-agent: Applebot\n"
            "Allow: /\n\n"
            "Sitemap: https://zoth.tech/vr-desk/sitemap.xml\n"
        )

    @app.get("/sitemap.xml")
    async def sitemap_xml() -> Response:
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            "  <url>\n"
            "    <loc>https://zoth.tech/vr-desk/</loc>\n"
            "    <lastmod>2026-12-13</lastmod>\n"
            "    <changefreq>weekly</changefreq>\n"
            "    <priority>1.0</priority>\n"
            "  </url>\n"
            "</urlset>\n"
        )
        return Response(content=xml, media_type="application/xml")

    @app.get("/")
    async def root_index() -> FileResponse:
        return FileResponse(PUBLIC_DIR / "index.html")

    if PUBLIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(PUBLIC_DIR)), name="static")

    return app


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Zoth Spatial Desk — Wireless WebXR Virtual Desktop Bridge")
    parser.add_argument("--host", default="0.0.0.0", help="Bind address (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=8448, help="Port to listen on (default: 8448)")
    parser.add_argument("--tls", action="store_true", help="Enable HTTPS/WSS with auto-generated SAN certificate")
    parser.add_argument("--pin", default=None, help="Override 6-digit session pairing PIN")
    parser.add_argument("--fps", type=int, default=30, help="Default stream FPS (default: 30)")
    parser.add_argument("--quality", type=int, default=72, help="Default JPEG quality 35-95 (default: 72)")
    parser.add_argument("--display", default=None, help="X11 DISPLAY override (default: $DISPLAY or :0)")
    parser.add_argument("--dry-run-input", action="store_true", help="Log & simulate remote input without touching host cursor/keys")
    parser.add_argument("--force-canvas", action="store_true", help="Force live ZothOS Telemetry Canvas instead of X11 grab")
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> None:
    args = parse_args(argv)
    ssl_certfile: Optional[str] = None
    ssl_keyfile: Optional[str] = None

    if args.tls:
        cert_path, key_path, sans = ensure_tls_certificate(CERTS_DIR)
        ssl_certfile = str(cert_path)
        ssl_keyfile = str(key_path)
        print(f"[zoth-vr-desk] TLS SAN cert ready: {cert_path} ({len(sans['ips'])} IPs)")

    app = create_app(
        pin=args.pin,
        dry_run=args.dry_run_input,
        tls_enabled=args.tls,
        port=args.port,
        default_fps=args.fps,
        default_quality=args.quality,
        display=args.display,
        force_canvas=args.force_canvas,
    )

    ips = discover_host_ips()
    scheme = "https" if args.tls else "http"
    print("\n========================================================")
    print("  ZOTH SPATIAL DESK  //  ZERO-CABLE WEBXR WORKSTATION")
    print("========================================================")
    print(f"  Pairing PIN : {app.state.auth.pin}")
    print(f"  Local URL   : {scheme}://127.0.0.1:{args.port}")
    for ip in ips["lan_ips"]:
        print(f"  Wi-Fi LAN   : {scheme}://{ip}:{args.port}")
    for ip in ips["tailscale_ips"]:
        print(f"  Tailscale   : {scheme}://{ip}:{args.port}")
    print(f"  Input Mode  : {'DRY-RUN (safe simulation)' if args.dry_run_input else 'LIVE HOST CONTROL'}")
    print("========================================================\n")

    uvicorn.run(
        app,
        host=args.host,
        port=args.port,
        ssl_certfile=ssl_certfile,
        ssl_keyfile=ssl_keyfile,
        log_level="warning",
    )


if __name__ == "__main__":
    main()
