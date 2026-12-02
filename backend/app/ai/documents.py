"""Knowledge document validation, text extraction, personal-data screening and chunking
(Milestone 6, Stage 2). Pure functions: no database, no network.

Supported formats: plain text (.txt), Markdown (.md, .markdown) and PDF (.pdf, via pypdf).
The file type is decided by extension AND content (PDF magic bytes / valid UTF-8 text), never
by the client's declared content type alone. Every failure raises DocumentRejected with a
stable `code`; messages never include document text.
"""

from __future__ import annotations

import io
import re
import unicodedata
import uuid
from dataclasses import dataclass

from app.models.knowledge import KnowledgeFormat

MAX_PDF_PAGES = 500
MAX_EXTRACTED_CHARS = 2_000_000
MAX_CHUNKS = 2_000
_EXTENSIONS = {
    ".txt": KnowledgeFormat.TEXT,
    ".md": KnowledgeFormat.MARKDOWN,
    ".markdown": KnowledgeFormat.MARKDOWN,
    ".pdf": KnowledgeFormat.PDF,
}
VECTOR_NAMESPACE = uuid.UUID("6f1c7a52-3f7e-4f3b-9d0e-6b8f6a0d2c11")


class DocumentRejected(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True, slots=True)
class Page:
    number: int | None  # 1-based for PDFs; None for text formats
    text: str


@dataclass(frozen=True, slots=True)
class Chunk:
    index: int
    page: int | None
    section: str | None
    text: str


def vector_id(document_id: uuid.UUID, chunk_index: int) -> uuid.UUID:
    """Stable id of a chunk's vector: re-processing overwrites instead of duplicating."""
    return uuid.uuid5(VECTOR_NAMESPACE, f"{document_id}:{chunk_index}")


def clean_filename(filename: str | None) -> str:
    name = (filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(ch for ch in name if ch.isprintable()).strip()
    return name[:200] or "document"


def detect_format(filename: str, data: bytes, *, max_bytes: int) -> KnowledgeFormat:
    """Validate size and type; returns the format or raises DocumentRejected."""
    dot = filename.rfind(".")
    fmt = _EXTENSIONS.get(filename[dot:].lower()) if dot >= 0 else None
    if fmt is None:
        raise DocumentRejected(
            "unsupported_file_type", "Only .txt, .md and .pdf documents are supported."
        )
    if not data:
        raise DocumentRejected("empty_document", "The file is empty.")
    if len(data) > max_bytes:
        raise DocumentRejected(
            "document_too_large", f"The file is larger than the {max_bytes:,}-byte limit."
        )
    if fmt is KnowledgeFormat.PDF:
        if not data.startswith(b"%PDF-"):
            raise DocumentRejected("invalid_document", "The file is not a valid PDF.")
    else:
        text = _decode_text(data)
        if not text.strip():
            raise DocumentRejected("empty_document", "The document contains no text.")
    return fmt


def _decode_text(data: bytes) -> str:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise DocumentRejected("invalid_document", "Text files must be UTF-8 encoded.") from exc
    if "\x00" in text:
        raise DocumentRejected("invalid_document", "The file looks binary, not text.")
    return text


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).replace("\r\n", "\n").replace("\r", "\n")
    text = "".join(ch for ch in text if ch in "\n\t" or unicodedata.category(ch)[0] != "C")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def extract_pages(fmt: KnowledgeFormat | str, data: bytes) -> list[Page]:
    if fmt == KnowledgeFormat.PDF:
        pages = _pdf_pages(data)
    else:
        pages = [Page(None, _normalize(_decode_text(data)))]
    pages = [page for page in pages if page.text]
    total = sum(len(page.text) for page in pages)
    if total == 0:
        raise DocumentRejected(
            "no_extractable_text",
            "No text could be extracted (scanned/image-only PDFs are not supported).",
        )
    if total > MAX_EXTRACTED_CHARS:
        raise DocumentRejected("document_too_large", "The document contains too much text.")
    return pages


def _pdf_pages(data: bytes) -> list[Page]:
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise DocumentRejected(
                "encrypted_document", "Password-protected PDFs are not supported."
            )
        if len(reader.pages) > MAX_PDF_PAGES:
            raise DocumentRejected(
                "too_many_pages", f"PDFs may have at most {MAX_PDF_PAGES} pages."
            )
        return [
            Page(number, _normalize(page.extract_text() or ""))
            for number, page in enumerate(reader.pages, start=1)
        ]
    except DocumentRejected:
        raise
    except Exception as exc:  # pypdf raises many types for damaged files
        raise DocumentRejected("corrupted_document", "The PDF could not be read.") from exc


# --- Personal data screening ---------------------------------------------------------------
# Knowledge documents must be general reference material. Anything that looks like personal
# contact details or a health/member record is refused (conservative by design).

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE = re.compile(r"(?<![\w.])\+?\(?\d[\d\s().-]{8,18}\d(?![\w.])")
_RECORD_LABELS = re.compile(
    r"\b(date of birth|d\.o\.b\b|dob\s*:|medical record|mrn\s*:|patient (name|id|number)|"
    r"member (id|number|no\.?)\s*:|diagnosis\s*:|blood (type|group)\s*:|"
    r"insurance (number|id|no\.?)|social security|"
    r"passport (number|no\.?)|citizenship (number|no\.?))",
    re.IGNORECASE,
)


def personal_data_findings(pages: list[Page]) -> list[str]:
    """Kinds of personal data found (e.g. ["email"]); never returns the matched text."""
    found: set[str] = set()
    for page in pages:
        if _EMAIL.search(page.text):
            found.add("email")
        for match in _PHONE.finditer(page.text):
            if 10 <= sum(ch.isdigit() for ch in match.group()) <= 15:
                found.add("phone_number")
                break
        if _RECORD_LABELS.search(page.text):
            found.add("personal_record_field")
    return sorted(found)


# --- Chunking -------------------------------------------------------------------------------

_HEADING = re.compile(r"^#{1,6}\s+(.+)$")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


def _split_long(block: str, limit: int) -> list[str]:
    if len(block) <= limit:
        return [block]
    pieces: list[str] = []
    current = ""
    for sentence in _SENTENCE_END.split(block):
        while len(sentence) > limit:  # one very long "sentence": cut at a word boundary
            cut = sentence.rfind(" ", 0, limit)
            cut = cut if cut > limit // 2 else limit
            if current:
                pieces.append(current)
                current = ""
            pieces.append(sentence[:cut].strip())
            sentence = sentence[cut:].strip()
        if current and len(current) + 1 + len(sentence) > limit:
            pieces.append(current)
            current = sentence
        else:
            current = f"{current} {sentence}".strip()
    if current:
        pieces.append(current)
    return [piece for piece in pieces if piece]


def _tail(text: str, overlap: int) -> str:
    if overlap <= 0 or len(text) <= overlap:
        return ""
    tail = text[-overlap:]
    space = tail.find(" ")
    return tail[space + 1 :].strip() if space >= 0 else tail.strip()


def chunk_pages(
    pages: list[Page], fmt: KnowledgeFormat | str, *, chunk_chars: int, overlap: int
) -> list[Chunk]:
    """Split pages into chunks of at most `chunk_chars` characters along paragraph and
    sentence boundaries, carrying ~`overlap` characters of context between neighbours.
    Chunks never span pages (so page citations stay exact); Markdown headings start a new
    chunk and are recorded as the chunk's section."""
    overlap = min(overlap, chunk_chars // 2)
    chunks: list[Chunk] = []
    section: str | None = None

    def emit(page_number: int | None, chunk_section: str | None, text: str) -> None:
        if text.strip():
            chunks.append(Chunk(len(chunks), page_number, chunk_section, text.strip()))

    for page in pages:
        buffer = ""
        for block in page.text.split("\n\n"):
            block = block.strip()
            if not block:
                continue
            heading = _HEADING.match(block.split("\n", 1)[0]) if fmt == "markdown" else None
            if heading:
                emit(page.number, section, buffer)
                buffer = ""
                section = heading.group(1).strip()[:200]
            for piece in _split_long(block, chunk_chars):
                if buffer and len(buffer) + 2 + len(piece) > chunk_chars:
                    carried = _tail(buffer, overlap)
                    emit(page.number, section, buffer)
                    fits = carried and len(carried) + 2 + len(piece) <= chunk_chars
                    buffer = carried if fits else ""
                buffer = f"{buffer}\n\n{piece}" if buffer else piece
        emit(page.number, section, buffer)
        if len(chunks) > MAX_CHUNKS:
            raise DocumentRejected("too_many_chunks", "The document is too long to index.")
    return chunks
