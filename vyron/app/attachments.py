"""Local file attachments for the chat composer (Alpha 0.14).

A file is only read when the user explicitly picks it, and its text
excerpt is only included in the request the user then sends. Nothing
is uploaded silently: text excerpts travel with the chat request the
user submits (exactly like typed text), and files VYRON cannot read
yet (images, PDFs, Office documents, binaries) are attached by name
only with an honest note.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

MAX_ATTACH_BYTES = 256 * 1024
EXCERPT_CHARS = 4000

_TEXT_SUFFIXES = {
    ".txt", ".md", ".markdown", ".py", ".js", ".ts", ".tsx", ".jsx",
    ".json", ".csv", ".log", ".ini", ".cfg", ".toml", ".yaml", ".yml",
    ".html", ".htm", ".css", ".xml", ".sh", ".bat", ".ps1", ".java",
    ".c", ".cpp", ".h", ".hpp", ".rs", ".go", ".sql",
}
_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}
_DOC_SUFFIXES = {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx"}


@dataclass(frozen=True)
class Attachment:
    name: str
    path: str
    size_bytes: int
    kind: str  # "text" | "image" | "document" | "file"
    excerpt: str = ""
    note: str = ""

    @property
    def readable(self) -> bool:
        return bool(self.excerpt)

    @property
    def chip_label(self) -> str:
        size = self.size_bytes
        if size < 1024:
            shown = f"{size} B"
        elif size < 1024 * 1024:
            shown = f"{size / 1024:.0f} KB"
        else:
            shown = f"{size / (1024 * 1024):.1f} MB"
        return f"{self.name}  ·  {shown}"

    def context_block(self) -> str:
        """Text appended to the user's sent request, or an honest note."""
        if self.readable:
            return (
                f"\n\n[Attached file: {self.name}]\n"
                f"{self.excerpt}\n[End of attached file]"
            )
        return (
            f"\n\n[Attached file: {self.name} - {self.note}]"
        )


def load_attachment(
    path: str | Path,
    max_bytes: int = MAX_ATTACH_BYTES,
    excerpt_chars: int = EXCERPT_CHARS,
) -> Attachment:
    """Read a user-picked file locally; never raises for odd files."""
    file_path = Path(path)
    name = file_path.name or str(path)
    try:
        size = file_path.stat().st_size
    except OSError:
        return Attachment(
            name=name, path=str(path), size_bytes=0, kind="file",
            note="I could not access this file.",
        )
    suffix = file_path.suffix.lower()
    if suffix in _IMAGE_SUFFIXES:
        return Attachment(
            name=name, path=str(file_path), size_bytes=size,
            kind="image",
            note="image attached by name only; I cannot view images yet.",
        )
    if suffix in _DOC_SUFFIXES:
        return Attachment(
            name=name, path=str(file_path), size_bytes=size,
            kind="document",
            note="document attached by name only; I cannot read this "
                 "format yet. Plain text files I can read.",
        )
    if suffix not in _TEXT_SUFFIXES and suffix != "":
        return Attachment(
            name=name, path=str(file_path), size_bytes=size,
            kind="file",
            note="attached by name only; I cannot read this format yet.",
        )
    try:
        with file_path.open("rb") as handle:
            raw = handle.read(max_bytes + 1)
    except OSError:
        return Attachment(
            name=name, path=str(file_path), size_bytes=size,
            kind="text", note="I could not read this file.",
        )
    if b"\x00" in raw[:4096]:
        return Attachment(
            name=name, path=str(file_path), size_bytes=size,
            kind="file",
            note="attached by name only; this looks like a binary file.",
        )
    text = raw[:max_bytes].decode("utf-8", errors="replace").strip()
    truncated = size > max_bytes or len(text) > excerpt_chars
    excerpt = text[:excerpt_chars]
    if truncated and excerpt:
        excerpt += "\n[...file truncated...]"
    if not excerpt:
        return Attachment(
            name=name, path=str(file_path), size_bytes=size,
            kind="text", note="this text file is empty.",
        )
    return Attachment(
        name=name, path=str(file_path), size_bytes=size,
        kind="text", excerpt=excerpt,
    )
