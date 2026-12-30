"""Lets a phone on the same Wi-Fi open the app. Nothing here is reachable from the internet.

A phone browser gives camera and microphone only to an https page, so this makes a certificate for this computer's
own address. No authority signed it, which is why the phone shows a warning the first time.
"""
import shutil
import socket
import subprocess
from pathlib import Path

HOME = Path(__file__).resolve().parent / ".phone"


def address() -> str:
    """This computer's address on the local network. A UDP connect only picks the route: no packet is sent."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))
        except OSError:
            raise SystemExit("This computer is not on a network, so a phone cannot reach it.") from None
        return s.getsockname()[0]


def certificate(ip: str) -> tuple[str, str]:
    cert, key = HOME / f"{ip}.crt", HOME / f"{ip}.key"
    if not (cert.exists() and key.exists()):
        openssl = shutil.which("openssl") or next(
            (p for p in (r"C:\Program Files\Git\mingw64\bin\openssl.exe", r"C:\Program Files\Git\usr\bin\openssl.exe") if Path(p).exists()), None)
        if not openssl:
            raise SystemExit("Phone use needs OpenSSL to make a certificate. It comes with Git.")
        HOME.mkdir(exist_ok=True)
        subprocess.run([openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "30", "-subj", "/CN=Both Ways",
                        "-addext", f"subjectAltName=IP:{ip}", "-addext", "extendedKeyUsage=serverAuth",
                        "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)
    return str(cert), str(key)


def qr(text: str) -> list[list[bool]]:
    """A QR code of one fixed kind, enough for our address: version 3 (29x29), level L, mask 0, at most 53 bytes."""
    data, n = text.encode(), 29
    if len(data) > 53:
        raise ValueError("The address is too long for this QR code.")
    bits = "0100" + f"{len(data):08b}" + "".join(f"{b:08b}" for b in data) + "0000"
    words = [int(bits[i:i + 8].ljust(8, "0"), 2) for i in range(0, len(bits), 8)][:55]
    words += [(236, 17)[i % 2] for i in range(55 - len(words))]

    def times(a, b):  # in the field GF(256) that QR codes use
        out = 0
        while b:
            out ^= a if b & 1 else 0
            a, b = (a << 1) ^ (0x11D if a & 128 else 0), b >> 1
        return out

    generator, root = [1], 1
    for _ in range(15):
        generator = [x ^ times(y, root) for x, y in zip(generator + [0], [0] + generator)]
        root = times(root, 2)
    rest = words + [0] * 15
    for i in range(55):
        rest[i:i + 16] = [x ^ times(g, rest[i]) for x, g in zip(rest[i:i + 16], generator)]
    stream = "".join(f"{w:08b}" for w in words + rest[55:]) + "0" * 7

    grid = [[None] * n for _ in range(n)]
    for top, left in ((0, 0), (0, n - 7), (n - 7, 0)):
        for y in range(-1, 8):
            for x in range(-1, 8):
                if 0 <= top + y < n and 0 <= left + x < n:
                    grid[top + y][left + x] = max(abs(y - 3), abs(x - 3)) in (0, 1, 3)
    for y in range(-2, 3):
        for x in range(-2, 3):
            grid[22 + y][22 + x] = max(abs(y), abs(x)) != 1
    for i in range(8, n - 8):
        grid[6][i] = grid[i][6] = i % 2 == 0
    fmt = 0b111011111000100  # level L, mask 0
    for i in range(15):
        bit = bool(fmt >> i & 1)
        grid[i if i < 6 else i + 1 if i < 8 else n - 15 + i][8] = bit
        grid[8][n - 1 - i if i < 8 else 7 if i == 8 else 14 - i] = bit
    grid[n - 8][8] = True

    place, up = iter(stream), True
    for right in (28, 26, 24, 22, 20, 18, 16, 14, 12, 10, 8, 5, 3, 1):
        for y in (range(n - 1, -1, -1) if up else range(n)):
            for x in (right, right - 1):
                if grid[y][x] is None:
                    grid[y][x] = (next(place) == "1") ^ ((x + y) % 2 == 0)
        up = not up
    return grid


def svg(text: str) -> str:
    path = "".join(f"M{x + 4} {y + 4}h1v1h-1z" for y, row in enumerate(qr(text)) for x, dark in enumerate(row) if dark)
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 37 37"><path fill="#fff" d="M0 0h37v37H0z"/><path d="{path}"/></svg>'
