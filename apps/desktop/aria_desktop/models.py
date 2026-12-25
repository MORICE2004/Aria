"""The speech models: what they are, where they come from, and getting them.

Every file is pinned to one SHA-256. A download that does not match is thrown
away, so a changed or damaged file is never loaded.
"""

from __future__ import annotations

import hashlib
import shutil
import tarfile
from collections.abc import Callable
from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path

import httpx

_BASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download/"


@dataclass(frozen=True)
class Model:
    url: str
    sha256: str
    size: int
    keep: tuple[str, ...] = ("*",)          # the rest of the archive is not needed


MODELS = {
    "voice-detector": Model(
        _BASE + "asr-models/silero_vad.int8.onnx",
        "c36d490aff5ab924ca6c7aeec4d8f6bd3d22db6fa17611b9c5b17eae58ac3a20", 212860),
    "wake": Model(
        _BASE + "kws-models/sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01.tar.bz2",
        "f170013b4716e41b62b9bfd809687c207cef798ef9bc6534d524e17af9b6561a", 17626723,
        ("encoder*chunk-16-left-64.int8.onnx", "decoder*chunk-16-left-64.onnx",
         "joiner*chunk-16-left-64.int8.onnx", "tokens.txt")),
    "text-en": Model(
        _BASE + "asr-models/sherpa-onnx-moonshine-base-en-quantized-2026-02-27.tar.bz2",
        "43232c1d13013d37317163baec3135bd771a186a4356f28c889bab453bb0e891", 111266225,
        ("*.ort", "tokens.txt", "LICENSE")),
    "text-sw": Model(
        _BASE + "asr-models/sherpa-onnx-omnilingual-asr-1600-languages-300M-ctc-v2-int8-2026-02-05.tar.bz2",
        "951b32409aade32bd525310bb39e9666773ba3fc611a39e817f620936d76c631", 292313120,
        ("*.onnx", "tokens.txt", "LICENSE")),
    "voice-en": Model(
        _BASE + "tts-models/vits-piper-en_GB-jenny_dioco-medium.tar.bz2",
        "a0888024569bafbefc05a4b48ddf8419d8dbbf3205f4af37cf7c6f1a87cc20c5", 67225842),
    "voice-sw": Model(
        _BASE + "tts-models/vits-piper-sw_CD-lanfrica-medium.tar.bz2",
        "93196704a0ae0c984806059480775d69dcc2419d0d545cddd0903d244dc66a72", 67217230),
}
TOTAL_MB = round(sum(m.size for m in MODELS.values()) / 1e6)


class ModelError(Exception):
    """Something to tell him, in words he can act on."""


def path(home: Path, name: str) -> Path:
    return home / "models" / name


def missing(home: Path) -> list[str]:
    return [name for name in MODELS if not path(home, name).exists()]


def install(home: Path, progress: Callable[[str, float], None] = lambda *_: None, *,
            client: httpx.Client | None = None) -> None:
    """Fetch what is missing. Safe to repeat: a model appears only when complete."""
    folder = home / "models"
    folder.mkdir(parents=True, exist_ok=True)
    needed = missing(home)
    total = sum(MODELS[n].size for n in needed) or 1
    if shutil.disk_usage(folder).free < total * 4:
        raise ModelError(f"Not enough free space: the voice needs about {total * 4 // 10**6} MB on this drive")
    done = 0
    for name in needed:
        model = MODELS[name]
        archive = folder / f"{name}.part"
        digest = hashlib.sha256()
        try:
            with (client or httpx).stream("GET", model.url, follow_redirects=True, timeout=60) as reply, \
                    archive.open("wb") as out:
                reply.raise_for_status()
                for block in reply.iter_bytes(1 << 18):
                    digest.update(block)
                    out.write(block)
                    done += len(block)
                    progress(name, min(done / total, 1.0))
            if digest.hexdigest() != model.sha256:
                raise ModelError("A download did not match its fingerprint and was thrown away. Try again")
            _place(archive, model, path(home, name))
        except (httpx.HTTPError, OSError, tarfile.TarError) as exc:
            raise ModelError(f"The voice could not be downloaded ({type(exc).__name__}). Check the internet") from exc
        finally:
            archive.unlink(missing_ok=True)


def _place(archive: Path, model: Model, target: Path) -> None:
    if not model.url.endswith(".tar.bz2"):
        archive.replace(target)
        return
    staging = target.with_suffix(".new")
    shutil.rmtree(staging, ignore_errors=True)
    with tarfile.open(archive, "r:bz2") as tar:
        for member in tar:
            inside = member.name.split("/", 1)[-1]
            if member.isfile() and any(fnmatch(inside, pattern) for pattern in model.keep):
                member.name = inside
                tar.extract(member, staging, filter="data")
    staging.replace(target)
