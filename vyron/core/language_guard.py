"""Foreign/gibberish language guard (Alpha 0.16.1).

Whisper language mis-detection turned Hinglish speech into
Turkish-like gibberish. That text then polluted persisted chat
history, so even later *typed* messages got "what do you mean by
that?" clarifications. This guard is shared by STT (reject/retry),
the brain context builder (quarantine garbled turns) and reply
validation (never show a foreign reply; fall back instead).
VYRON replies only in Roman Hinglish, English, or Devanagari Hindi.
"""

from __future__ import annotations

_TURKISH_MARKERS = {
    "bir", "mi", "mu", "mü", "çok", "için", "değil", "hakkını",
    "hakkini", "deniyor", "kompleks", "arif", "davata", "abi",
    "nasıl", "nasil", "evet", "hayır", "hayir", "tamam", "şimdi",
    "simdi", "böyle", "boyle", "şey", "sey", "kadar", "sonra",
}
_TURKISH_CHARS = set("ışğİŞĞ")


def looks_foreign(text: str) -> bool:
    """True for Turkish-like gibberish from language mis-detection."""
    cleaned = (text or "").strip()
    if not cleaned:
        return False
    if any(ch in _TURKISH_CHARS for ch in cleaned):
        return True
    words = [w.strip(".,!?").lower() for w in cleaned.split()]
    hits = sum(1 for w in words if w in _TURKISH_MARKERS)
    return hits >= 2 or (hits >= 1 and len(words) <= 4)
