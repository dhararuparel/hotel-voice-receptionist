"""Pure-Python PCM16 audio validation, resampling, and Exotel chunking utilities."""

from array import array
import base64
import binascii
import sys

EXOTEL_ALIGNMENT_BYTES = 320
EXOTEL_MIN_CHUNK_BYTES = 3200  # 3.2 KB minimum per Exotel AgentStream spec
EXOTEL_MAX_CHUNK_BYTES = 9600  # Well under Exotel's 100 KB maximum (~100-300ms)
SUPPORTED_SAMPLE_RATES = {8000, 16000, 24000}


def frame_bytes_for_rate(sample_rate: int) -> int:
    """Return the exact byte count for one 20 ms mono PCM16 frame."""
    if sample_rate not in SUPPORTED_SAMPLE_RATES:
        return EXOTEL_ALIGNMENT_BYTES
    return int(sample_rate * 2 * 0.02)  # 8k->320, 16k->640, 24k->960


class AudioFormatError(ValueError):
    """Raised when an incoming telephony audio frame is invalid."""


def validate_pcm16(data: bytes) -> bool:
    """Return True if data represents aligned 16-bit signed linear PCM samples."""
    return len(data) > 0 and len(data) % 2 == 0


def decode_base64_pcm(payload: str, *, max_bytes: int = 256_000) -> bytes:
    """Decode and validate a base64-encoded 16-bit PCM payload."""
    if not isinstance(payload, str) or not payload.strip():
        raise AudioFormatError("Audio payload must be a non-empty base64 string.")
    try:
        raw = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise AudioFormatError("Audio payload is not valid base64.") from exc
    if not raw:
        raise AudioFormatError("Decoded audio payload is empty.")
    if len(raw) > max_bytes:
        raise AudioFormatError(
            f"Decoded audio payload exceeds maximum frame size ({max_bytes} bytes)."
        )
    if len(raw) % 2 != 0:
        raise AudioFormatError("PCM16 audio byte length must be even.")
    return raw


def encode_base64_pcm(pcm_bytes: bytes) -> str:
    """Encode raw PCM bytes to an ASCII base64 string."""
    return base64.b64encode(pcm_bytes).decode("ascii")


def resample_pcm16(pcm_bytes: bytes, src_rate: int, dst_rate: int) -> bytes:
    """Resample mono 16-bit little-endian signed PCM using linear interpolation."""
    if src_rate not in SUPPORTED_SAMPLE_RATES or dst_rate not in SUPPORTED_SAMPLE_RATES:
        raise AudioFormatError(
            f"Unsupported sample rate conversion: {src_rate} -> {dst_rate}. "
            f"Supported: {sorted(SUPPORTED_SAMPLE_RATES)}."
        )
    if not pcm_bytes:
        return b""
    if len(pcm_bytes) % 2 != 0:
        pcm_bytes = pcm_bytes[:-1]
    if not pcm_bytes or src_rate == dst_rate:
        return pcm_bytes

    samples = array("h")
    samples.frombytes(pcm_bytes)
    if sys.byteorder != "little":
        samples.byteswap()

    in_count = len(samples)
    if in_count == 1:
        out_count = max(1, round(dst_rate / src_rate))
        out = array("h", [samples[0]] * out_count)
    else:
        out_count = max(1, int(round(in_count * dst_rate / src_rate)))
        ratio = (in_count - 1) / max(1, out_count - 1)
        out = array("h", [0] * out_count)
        for i in range(out_count):
            pos = i * ratio
            idx = int(pos)
            frac = pos - idx
            s0 = samples[idx]
            s1 = samples[idx + 1] if idx + 1 < in_count else s0
            interpolated = int(round(s0 + (s1 - s0) * frac))
            if interpolated > 32767:
                interpolated = 32767
            elif interpolated < -32768:
                interpolated = -32768
            out[i] = interpolated

    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes()


class ExotelAudioChunker:
    """Buffers outbound PCM16 audio into Exotel-compliant 320-byte-aligned chunks.

    Exotel AgentStream requires outbound media chunks to be:
    - Raw 16-bit LE mono PCM
    - Multiples of 320 bytes
    - Between 3.2 KB (3,200 bytes) and 100 KB (100,000 bytes)
    """

    def __init__(
        self,
        *,
        sample_rate: int = 8000,
        min_chunk_bytes: int = EXOTEL_MIN_CHUNK_BYTES,
        max_chunk_bytes: int = EXOTEL_MAX_CHUNK_BYTES,
        alignment: int | None = None,
    ) -> None:
        effective_alignment = alignment if alignment is not None else frame_bytes_for_rate(sample_rate)
        self._alignment = effective_alignment
        # Ensure min_chunk_bytes is both >= 3.2 KB and a whole multiple of the 20 ms frame size.
        min_frames = max(1, (min_chunk_bytes + effective_alignment - 1) // effective_alignment)
        self._min = min_frames * effective_alignment
        max_frames = max(min_frames, max_chunk_bytes // effective_alignment)
        self._max = max_frames * effective_alignment
        self._buffer = bytearray()

    def push(self, pcm_bytes: bytes) -> list[bytes]:
        """Append PCM bytes and return any ready chunks meeting Exotel constraints."""
        if not pcm_bytes:
            return []
        self._buffer.extend(pcm_bytes)
        chunks: list[bytes] = []
        while len(self._buffer) >= self._min:
            take = min(len(self._buffer), self._max)
            aligned_take = (take // self._alignment) * self._alignment
            if aligned_take < self._min:
                break
            chunks.append(bytes(self._buffer[:aligned_take]))
            del self._buffer[:aligned_take]
        return chunks

    def flush(self) -> list[bytes]:
        """Pad any trailing audio with silence to a valid Exotel chunk size and clear."""
        if not self._buffer:
            return []
        rem = bytearray(self._buffer)
        self._buffer.clear()
        target = max(self._min, len(rem))
        if target % self._alignment != 0:
            target += self._alignment - (target % self._alignment)
        rem.extend(b"\x00" * (target - len(rem)))
        return [bytes(rem)]

    def clear(self) -> None:
        """Discard all buffered outbound audio (used on caller barge-in/interruption)."""
        self._buffer.clear()

    @property
    def buffered_bytes(self) -> int:
        return len(self._buffer)


def mask_phone_number(number: str | None) -> str | None:
    """Mask caller phone numbers so raw PII is not exposed in dashboard APIs."""
    if not number:
        return None
    cleaned = number.strip()
    if not cleaned:
        return None
    if len(cleaned) <= 4:
        return "*" * len(cleaned)
    prefix = cleaned[:3] if cleaned.startswith("+") else cleaned[:2]
    suffix = cleaned[-4:]
    stars = "*" * max(3, len(cleaned) - len(prefix) - len(suffix))
    return f"{prefix}{stars}{suffix}"
