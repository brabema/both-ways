"""Both Ways: a live conversation between a person who signs ASL and a person who speaks English.

The browser talks to Sign-Speak directly over WebRTC. This server only keeps the secret key: it hands out
one-time client secrets, turns text into speech, and serves the page. It stores nothing.
"""
import argparse
import asyncio
import os
import secrets
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import lips
import phone

HERE = Path(__file__).resolve().parent
API = "https://api.sign-speak.com/v1"
VOICES = ("default-female", "default-male")


def read_key() -> str:
    if os.environ.get("SIGN_SPEAK_API_KEY"):
        return os.environ["SIGN_SPEAK_API_KEY"].strip()
    for env in (HERE / ".env", HERE.parent / ".env"):
        if env.exists():
            for line in env.read_text(encoding="utf-8-sig").splitlines():
                name, _, value = line.partition("=")
                if name.strip() == "SIGN_SPEAK_API_KEY" and value.strip():
                    return value.strip().strip("\"'")
    return ""


class SessionRequest(BaseModel):
    hands_free: bool = True


class SpeakRequest(BaseModel):
    text: str = Field(min_length=1, max_length=600)
    voice: str = "default-female"


def session_config(hands_free: bool) -> dict:
    slr = {"model": "iris.5.glance", "interim": {"model": "iris.5.glimpse", "rate_hz": 2}, "fps": 30}
    if hands_free:
        slr["sign_activity_detection"] = {"enabled": True, "autotrigger": True}
    return {"expires_after_seconds": 60, "session": {"modalities": ["slr", "asr"], "slr": slr, "asr": {"model": "asr.1"}}}


# What the page says when Sign-Speak refuses. Its own message can hold account details, so it is not passed on.
REASONS = {401: "The Sign-Speak key was not accepted.", 402: "The Sign-Speak account is out of credit.",
           403: "This Sign-Speak key cannot open live sessions.", 429: "Sign-Speak is busy or the quota is used up. Try again in a minute."}


def create_app(key: str | None = None, transport: httpx.AsyncBaseTransport | None = None,
               code: str = "", phone_url: str = "", hearing: lips.Lips | None = None) -> FastAPI:
    """code: only a browser that brought this code gets in (the phone's side). phone_url: shown as a QR code on this computer."""
    key = read_key() if key is None else key
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    # One client for all calls: a kept connection makes the voice start sooner.
    client = httpx.AsyncClient(transport=transport, timeout=30)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        # Others on the same Wi-Fi can reach the phone's address, so it opens only with the code from the QR code.
        if code:
            if secrets.compare_digest(request.query_params.get("code", "").encode(), code.encode()):
                response = RedirectResponse("/", 303)
                response.set_cookie("code", code, httponly=True, secure=True, samesite="strict")
                return response
            if not secrets.compare_digest(request.cookies.get("code", "").encode(), code.encode()):
                return Response("Scan the QR code on the computer again.", 403)
        # Only our own page may spend credit: a foreign site can reach a local server through the browser.
        if request.method == "POST":
            origin = request.headers.get("origin")
            if not origin or origin.split("://", 1)[-1] != request.headers.get("host"):
                return Response(status_code=403)
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; connect-src 'self' https://api.sign-speak.com; media-src 'self' blob:; img-src 'self' data:; "
            "style-src 'self'; script-src 'self' 'wasm-unsafe-eval'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "camera=(self), microphone=(self)"
        response.headers["Cache-Control"] = "no-store" if request.url.path.startswith("/api/") else "no-cache"
        if request.url.path.startswith("/vision/") and response.status_code == 200:
            types = {".wasm": "application/wasm", ".task": "application/octet-stream", ".mjs": "text/javascript"}
            suffix = Path(request.url.path).suffix
            if suffix in types:
                response.headers["Content-Type"] = types[suffix]
            response.headers["Cache-Control"] = "private, max-age=604800"
        return response

    async def ask(path: str, body: dict, beta: str = "") -> httpx.Response:
        if not key:
            raise HTTPException(503, "No Sign-Speak key is set. The sample conversation still works.")
        headers = {"Authorization": f"Bearer {key}"} | ({"Sign-Speak-Beta": beta} if beta else {})
        try:
            r = await client.post(API + path, json=body, headers=headers)
        except httpx.HTTPError:
            raise HTTPException(502, "Sign-Speak could not be reached. Check the internet connection.") from None
        if r.status_code >= 300:
            raise HTTPException(502, REASONS.get(r.status_code, "Sign-Speak could not do this right now. Try again."))
        return r

    @app.get("/api/status")
    async def status():
        return {"live": bool(key), "sample_signer": (HERE / "static" / "sample-signer.mp4").is_file(),
                "lips": hearing.state if hearing else "off"}

    @app.get("/api/phone")
    async def phone_link(request: Request):
        # The address holds the code: only this computer's own page may read it.
        if not phone_url or request.url.hostname not in ("127.0.0.1", "localhost"):
            return {"url": "", "qr": ""}
        return {"url": phone_url, "qr": phone.svg(phone_url)}

    @app.post("/api/session")
    async def session(body: SessionRequest):
        r = (await ask("/realtime/client_secrets", session_config(body.hands_free), "sign-activity-detection" if body.hands_free else "")).json()
        return {"secret": r["client_secret"]["value"], "ice_servers": r.get("ice_servers", [])}

    @app.post("/api/speak")
    async def speak(body: SpeakRequest):
        voice = body.voice if body.voice in VOICES else VOICES[0]
        r = await ask("/audio/speech", {"model": "tts.1", "voice": voice, "input": body.text})
        return Response(r.content, media_type="audio/mpeg")

    @app.post("/api/lips")
    async def clean(request: Request):
        """The last seconds of sound and mouth pictures in, the sound of only that mouth out. See lips.Lips.clean."""
        if not hearing or hearing.state != "ready":
            raise HTTPException(503, "Not available.")
        body, limit = bytearray(), lips.LONGEST * lips.FRAME_BYTES
        async for part in request.stream():
            body += part
            if len(body) > limit:
                raise HTTPException(413, "Too long.")
        if len(body) % lips.FRAME_BYTES or len(body) < lips.SHORTEST * lips.FRAME_BYTES:
            raise HTTPException(422, "Wrong length.")
        voice = await asyncio.to_thread(hearing.clean, bytes(body))
        if voice is None:
            raise HTTPException(429, "Busy.")
        return Response(voice, media_type="application/octet-stream")

    @app.get("/")
    async def home():
        return FileResponse(HERE / "static" / "index.html")

    @app.get("/partner")
    async def partner():
        return FileResponse(HERE / "static" / "partner.html")

    app.mount("/", StaticFiles(directory=HERE / "static"))
    return app


async def serve(port: int, with_phone: bool):
    import uvicorn
    key, servers, url, hearing = read_key(), [], "", lips.Lips()
    hearing.start()
    if with_phone:
        ip, code = phone.address(), secrets.token_urlsafe(9)
        cert, cert_key = phone.certificate(ip)
        url = f"https://{ip}:{port + 1}/?code={code}"
        servers.append(uvicorn.Config(create_app(key, code=code, hearing=hearing), host=ip, port=port + 1, access_log=False,
                                      ssl_certfile=cert, ssl_keyfile=cert_key))
        print(f"Phone: open http://127.0.0.1:{port} on this computer, choose \"Use a phone\" and scan the code.")
    servers.append(uvicorn.Config(create_app(key, phone_url=url, hearing=hearing), host="127.0.0.1", port=port, access_log=False))
    await asyncio.gather(*(uvicorn.Server(c).serve() for c in servers))


if __name__ == "__main__":
    args = argparse.ArgumentParser(description="Both Ways")
    args.add_argument("--phone", action="store_true", help="also open the app to a phone on the same Wi-Fi")
    asyncio.run(serve(int(os.environ.get("PORT", "8920")), args.parse_args().phone))
