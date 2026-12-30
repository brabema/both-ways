"""Hearing one speaker in a noisy place by watching their mouth.

AV-MossFormer2 (Alibaba, ClearerVoice-Studio, Apache-2.0) gets the sound and the matching pictures of the mouth, and
gives back only the voice that belongs to that mouth. Needs `pip install -r requirements-lips.txt` and an NVIDIA GPU;
without them the app works as before. Pictures and sound are used in memory for one answer and then dropped.
"""
import hashlib
import os
import threading
from pathlib import Path
from types import SimpleNamespace as Settings

RATE, FPS, SIDE = 16000, 25, 112
SAMPLES = RATE // FPS                     # sound that belongs to one picture
FRAME_BYTES = SAMPLES * 2 + SIDE * SIDE   # 16-bit sound + 8-bit grey picture
SHORTEST, LONGEST = FPS, FPS * 3

URL = "https://huggingface.co/alibabasglab/AV_MossFormer2_TSE_16K/resolve/f168d2502161cf7ef5d55872d5f01f89e88e4c2e/last_best_checkpoint.pt"
SHA256 = "0e60209aab0b31c38deea4ab116100acbbf3a07db8bc559f796f118da1a767d5"
WEIGHTS = Path(__file__).resolve().parent / "weights.pt"

SETTINGS = Settings(
    causal=0,
    network_reference=Settings(cue="lip", backbone="resnet18", emb_size=256),
    network_audio=Settings(
        backbone="mossformer2", encoder_kernel_size=16, encoder_out_nchannels=512, encoder_in_nchannels=1,
        masknet_numspks=1, masknet_chunksize=250, masknet_numlayers=1, masknet_norm="ln",
        masknet_useextralinearlayer=False, masknet_extraskipconnection=True,
        intra_numlayers=24, intra_nhead=8, intra_dffn=1024, intra_dropout=0, intra_use_positional=True,
        intra_norm_before=True))


def download():
    """Fetches the model once (735 MB) and keeps only what is needed to run it."""
    import httpx
    import torch
    part, digest = WEIGHTS.with_suffix(".part"), hashlib.sha256()
    with httpx.stream("GET", URL, follow_redirects=True, timeout=60) as r, open(part, "wb") as f:
        r.raise_for_status()
        for block in r.iter_bytes(1 << 20):
            f.write(block)
            digest.update(block)
    if digest.hexdigest() != SHA256:
        part.unlink()
        raise SystemExit("The downloaded model is not the expected file.")
    state = torch.load(part, map_location="cpu", weights_only=True)["model"]
    torch.save({name.removeprefix("module."): value for name, value in state.items()}, WEIGHTS)
    part.unlink()


class Lips:
    """state: "off" (not installed), "loading" or "ready"."""

    def __init__(self):
        self.state, self._lock = "off", threading.Lock()

    def start(self):
        if WEIGHTS.is_file() and not os.environ.get("NO_LIPS"):
            self.state = "loading"
            threading.Thread(target=self._load, daemon=True).start()

    def _load(self):
        try:
            import torch
            from .model.av_mossformer2 import av_mossformer2
            if not torch.cuda.is_available():
                raise RuntimeError("needs an NVIDIA GPU")
            self._torch, model = torch, av_mossformer2(SETTINGS)
            model.load_state_dict(torch.load(WEIGHTS, map_location="cpu", weights_only=True))
            self._model = model.cuda().eval()
            self.clean(bytes(FRAME_BYTES * 2 * FPS))  # the first run is slow
            self.state = "ready"
        except Exception as error:
            self.state = "off"
            print("Lip-guided hearing is off:", type(error).__name__, str(error)[:200])

    def clean(self, body: bytes) -> bytes | None:
        """body: 16-bit mono sound at 16 kHz, then as many grey 112x112 mouth pictures as belong to it at 25 a second.
        Returns the same length of sound with only that person's voice, or None while another request is running."""
        import numpy as np
        torch, frames = self._torch, len(body) // FRAME_BYTES
        sound = np.frombuffer(body, "<i2", frames * SAMPLES).astype("f4") / 32768
        pictures = np.frombuffer(body, np.uint8, offset=frames * SAMPLES * 2).reshape(1, frames, SIDE, SIDE).astype("f4")
        peak = float(abs(sound).max())
        if not self._lock.acquire(blocking=False):
            return None
        try:
            if peak < 1e-4 and self.state == "ready":
                return bytes(frames * SAMPLES * 2)
            with torch.no_grad():
                voice = self._model(torch.from_numpy(sound / max(peak, 1e-4))[None].cuda(),
                                    torch.from_numpy((pictures / 255 - .4161) / .1688).cuda())
            voice = voice.flatten().cpu().numpy() * peak
        finally:
            self._lock.release()
        return (voice.clip(-1, 1) * 32767).astype("<i2").tobytes()


if __name__ == "__main__":
    download()
