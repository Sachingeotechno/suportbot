"""Cheap language detection (design §7): Devanagari ratio, else 'auto' (mirror the user)."""

import re

YES_WORDS = {
    "yes", "y", "yeah", "yep", "ok", "okay", "sure", "confirm", "confirmed", "correct", "right",
    "haan", "han", "ha", "haa", "ji", "haan ji", "theek hai", "thik hai", "theek", "sahi", "हाँ", "हां", "जी", "ठीक है",
}


def devanagari_ratio(text: str) -> float:
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return 0.0
    return sum(1 for c in letters if "ऀ" <= c <= "ॿ") / len(letters)


def detect(text: str) -> str:
    """'hi' for Devanagari text, 'en' for plain ASCII English-looking text, else 'auto'."""
    r = devanagari_ratio(text)
    if r >= 0.3:
        return "hi"
    return "auto" if re.search(r"\b(kya|hai|hain|kaise|kab|kahan|mujhe|aap|nahi|karna|chahiye|ka|ki|ke)\b", text.lower()) else "en"


def is_short_confirmation(text: str) -> bool:
    t = re.sub(r"[^\w\sऀ-ॿ]", "", text.lower()).strip()
    return t in YES_WORDS


NO_WORDS = {
    "no", "n", "nope", "nah", "cancel", "stop", "dont", "don't", "do not", "not now", "never mind", "nevermind",
    "nahi", "nahin", "na", "mat karo", "rehne do", "नहीं", "ना", "रद्द",
}


def _norm(text: str) -> str:
    return re.sub(r"[^\w\s'ऀ-ॿ]", "", text.lower()).strip()


def is_yes(text: str) -> bool:
    t = _norm(text)
    return t in YES_WORDS or any(t == f"{a} {b}" for a in YES_WORDS for b in ("please", "confirm", "book it", "go ahead", "ji", "done"))


def is_no(text: str) -> bool:
    return _norm(text) in NO_WORDS
