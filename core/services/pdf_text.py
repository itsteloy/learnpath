import re
from dataclasses import dataclass
from pathlib import Path


class PdfTextExtractionError(Exception):
    """Raised when a PDF cannot be used as an AI quiz source."""


@dataclass
class ExtractedPdfText:
    text: str
    page_count: int
    character_count: int


MIN_TEXT_CHARACTERS = 800
MAX_TEXT_CHARACTERS = 45000


def _normalize_text(text):
    text = re.sub(r"[ \t]+", " ", text or "")
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def extract_text_from_pdf(path):
    pdf_path = Path(path)
    if not pdf_path.exists():
        raise PdfTextExtractionError("The selected PDF file could not be found.")
    if pdf_path.suffix.lower() != ".pdf":
        raise PdfTextExtractionError("Only PDF lesson modules can be used.")

    try:
        import fitz
    except ImportError as exc:
        raise PdfTextExtractionError(
            "PDF text extraction is not installed yet. Please install PyMuPDF."
        ) from exc

    try:
        document = fitz.open(str(pdf_path))
    except Exception as exc:
        raise PdfTextExtractionError("The selected PDF could not be opened.") from exc

    page_text = []
    try:
        for page_index, page in enumerate(document, start=1):
            extracted = _normalize_text(page.get_text("text"))
            if extracted:
                page_text.append(f"[Page {page_index}]\n{extracted}")
    finally:
        document.close()

    text = _normalize_text("\n\n".join(page_text))
    alpha_count = sum(1 for char in text if char.isalpha())
    if len(text) < MIN_TEXT_CHARACTERS or alpha_count < MIN_TEXT_CHARACTERS // 2:
        raise PdfTextExtractionError(
            "This PDF appears to be scanned or image-based. Please upload a text-based PDF module."
        )

    if len(text) > MAX_TEXT_CHARACTERS:
        text = text[:MAX_TEXT_CHARACTERS].rsplit(" ", 1)[0].strip()

    return ExtractedPdfText(
        text=text,
        page_count=len(page_text),
        character_count=len(text),
    )
