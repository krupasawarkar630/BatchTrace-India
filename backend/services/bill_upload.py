"""In-memory medicine bill upload validation, PDF text extraction, and local RapidOCR.

Milestone 2A:
- Accepts only PDF, JPG, JPEG, and PNG up to 10 MiB.
- Validates actual file signatures, PDF active content, and Pillow image integrity.
- Processes all uploaded bytes strictly in memory (zero disk, /tmp, or Databricks persistence).
- Extracts digital PDF text via `pypdf` and falls back to local `RapidOCR` (via `pypdfium2`
  in-memory page rendering) for scanned PDFs and image bills.
- Never logs raw OCR text, patient details, or uploaded content.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import io
import logging
import re
import threading
from typing import Any, Callable, Iterator, Optional, Sequence

from PIL import Image, UnidentifiedImageError
import pypdf
from pypdf.errors import PdfReadError

from ingestion.pdf_extractor import (
    DEFAULT_MAX_CHARS_PER_PAGE,
    DEFAULT_NEAR_EMPTY_CHAR_THRESHOLD,
    DocumentExtractionStatus,
    PageExtractionStatus,
)
from ingestion.validators import sanitize_filename

logger = logging.getLogger("batchtrace.bill_upload")

MAX_BILL_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MiB
DEFAULT_MAX_BILL_PAGES = 25
DEFAULT_MAX_BILL_OCR_PAGES = 10
DEFAULT_MAX_IMAGE_PIXELS = 25_000_000
DEFAULT_MAX_IMAGE_DIMENSION = 8000
DEFAULT_MAX_OCR_IMAGE_DIMENSION = 2000
DEFAULT_OCR_RENDER_SCALE = 1.5

_PIL_LIMIT_LOCK = threading.RLock()
_OCR_INFERENCE_LOCK = threading.Lock()

ALLOWED_BILL_EXTENSIONS: dict[str, str] = {
    ".pdf": "pdf",
    ".jpg": "jpeg",
    ".jpeg": "jpeg",
    ".png": "png",
}

_PDF_HEADER_SCAN_BYTES = 1024
_PDF_ACTIVE_TOKEN_RE = re.compile(rb"/(?:JavaScript|JS|Launch|OpenAction|AA|RichMedia)\b")
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_JPEG_MAGIC = b"\xff\xd8\xff"

# Extended status constants preserving ingestion.pdf_extractor conventions.
STATUS_EXTRACTED = DocumentExtractionStatus.EXTRACTED.value
STATUS_OCR_COMPLETED = "OCR_COMPLETED"
STATUS_OCR_PENDING = DocumentExtractionStatus.OCR_PENDING.value
STATUS_OCR_UNAVAILABLE = "OCR_UNAVAILABLE"
STATUS_EMPTY = PageExtractionStatus.EMPTY.value
STATUS_ENCRYPTED = DocumentExtractionStatus.ENCRYPTED.value
STATUS_CORRUPTED = DocumentExtractionStatus.CORRUPTED.value
STATUS_ERROR = PageExtractionStatus.ERROR.value
STATUS_PARTIAL = DocumentExtractionStatus.PARTIAL.value
STATUS_SKIPPED_LIMIT_EXCEEDED = DocumentExtractionStatus.SKIPPED_LIMIT_EXCEEDED.value


@dataclass(frozen=True)
class BillUploadValidationResult:
    """Outcome of validating an in-memory uploaded medicine bill."""

    valid: bool
    safe_filename: Optional[str]
    detected_type: Optional[str]  # "pdf" | "jpeg" | "png"
    file_size_bytes: int
    sha256_hash: Optional[str]
    error_code: Optional[str] = None
    error_detail: Optional[str] = None


@dataclass(frozen=True)
class BillExtractionConfig:
    """Bounded resource limits for in-memory bill text & OCR extraction."""

    max_file_size_bytes: int = MAX_BILL_UPLOAD_BYTES
    max_pages: int = DEFAULT_MAX_BILL_PAGES
    max_ocr_pages: int = DEFAULT_MAX_BILL_OCR_PAGES
    near_empty_char_threshold: int = DEFAULT_NEAR_EMPTY_CHAR_THRESHOLD
    max_chars_per_page: int = DEFAULT_MAX_CHARS_PER_PAGE
    max_image_pixels: int = DEFAULT_MAX_IMAGE_PIXELS
    max_image_dimension: int = DEFAULT_MAX_IMAGE_DIMENSION
    max_ocr_image_dimension: int = DEFAULT_MAX_OCR_IMAGE_DIMENSION
    ocr_render_scale: float = DEFAULT_OCR_RENDER_SCALE


@dataclass(frozen=True)
class BillPageExtraction:
    """Extracted text and provenance for one 1-based page or uploaded image."""

    page_number: int
    extracted_text: str
    char_count: int
    extraction_status: str
    extraction_method: str  # "digital_pdf" | "local_ocr" | "none"
    confidence_score: Optional[float] = None
    truncated: bool = False
    error_detail: Optional[str] = None


@dataclass(frozen=True)
class BillExtractionResult:
    """Complete in-memory extraction output for one uploaded medicine bill."""

    filename: str
    file_type: str
    file_size_bytes: int
    sha256_hash: str
    extraction_status: str
    extraction_method: str  # "digital_pdf" | "local_ocr" | "mixed" | "none"
    page_count: int
    pages: tuple[BillPageExtraction, ...]
    ocr_available: bool
    average_confidence: Optional[float] = None
    error_detail: Optional[str] = None


def _detect_signature(data: bytes) -> Optional[str]:
    if data.startswith(_PNG_MAGIC):
        return "png"
    if data.startswith(_JPEG_MAGIC):
        return "jpeg"
    head = data[:_PDF_HEADER_SCAN_BYTES]
    if b"%PDF-" in head:
        return "pdf"
    return None


def _validate_pdf_bytes(data: bytes) -> tuple[Optional[str], Optional[str]]:
    if _PDF_ACTIVE_TOKEN_RE.search(data):
        return (
            "SUSPICIOUS_ACTIVE_CONTENT",
            "Uploaded PDF contains active script/launch tokens and was rejected for safety.",
        )
    try:
        reader = pypdf.PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted:
            return (
                STATUS_ENCRYPTED,
                "Uploaded PDF is encrypted or password-protected and cannot be read.",
            )
        _ = len(reader.pages)
    except PdfReadError as exc:
        return (STATUS_CORRUPTED, f"Uploaded PDF is malformed or corrupted: {exc}")
    except Exception:
        return (STATUS_CORRUPTED, "Uploaded PDF could not be parsed safely.")
    return None, None


@contextmanager
def _bounded_pil_pixels(max_image_pixels: int) -> Iterator[None]:
    """Serialize temporary `Image.MAX_IMAGE_PIXELS` updates across threads."""
    with _PIL_LIMIT_LOCK:
        prev_limit = Image.MAX_IMAGE_PIXELS
        Image.MAX_IMAGE_PIXELS = max_image_pixels
        try:
            yield
        finally:
            Image.MAX_IMAGE_PIXELS = prev_limit


def _validate_image_bytes(
    data: bytes,
    *,
    expected_type: str,
    max_image_pixels: int,
    max_image_dimension: int,
) -> tuple[Optional[str], Optional[str]]:
    try:
        with _bounded_pil_pixels(max_image_pixels):
            with Image.open(io.BytesIO(data)) as img:
                fmt = (img.format or "").lower()
                if expected_type == "jpeg" and fmt != "jpeg":
                    return (
                        "SIGNATURE_MISMATCH",
                        "File content does not match JPEG image format.",
                    )
                if expected_type == "png" and fmt != "png":
                    return (
                        "SIGNATURE_MISMATCH",
                        "File content does not match PNG image format.",
                    )
                width, height = img.size
                if width <= 0 or height <= 0:
                    return ("INVALID_IMAGE", "Uploaded image has invalid dimensions.")
                if width > max_image_dimension or height > max_image_dimension:
                    return (
                        "IMAGE_TOO_LARGE",
                        f"Image dimensions ({width}x{height}) exceed maximum allowed ({max_image_dimension}px).",
                    )
                if (width * height) > max_image_pixels:
                    return (
                        "IMAGE_TOO_LARGE",
                        "Image pixel count exceeds safe processing limit.",
                    )
                img.verify()
    except Image.DecompressionBombError:
        return (
            "DECOMPRESSION_BOMB",
            "Uploaded image exceeds safe decompression limits and was rejected.",
        )
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError):
        return (
            "INVALID_IMAGE",
            "Uploaded image file is corrupted or unreadable.",
        )
    return None, None


def validate_bill_upload(
    filename: str,
    data: bytes,
    *,
    config: Optional[BillExtractionConfig] = None,
) -> BillUploadValidationResult:
    """Validate an uploaded medicine bill in memory without touching disk."""
    cfg = config or BillExtractionConfig()
    safe_name = sanitize_filename(filename or "")
    if safe_name is None:
        return BillUploadValidationResult(
            valid=False,
            safe_filename=None,
            detected_type=None,
            file_size_bytes=len(data) if data else 0,
            sha256_hash=None,
            error_code="INVALID_FILENAME",
            error_detail="Filename is invalid or contains unsupported path characters.",
        )

    dot_idx = safe_name.rfind(".")
    ext = safe_name[dot_idx:].lower() if dot_idx != -1 else ""
    expected_type = ALLOWED_BILL_EXTENSIONS.get(ext)
    if expected_type is None:
        return BillUploadValidationResult(
            valid=False,
            safe_filename=safe_name,
            detected_type=None,
            file_size_bytes=len(data) if data else 0,
            sha256_hash=None,
            error_code="UNSUPPORTED_EXTENSION",
            error_detail="Only PDF, JPG, JPEG, and PNG files are supported.",
        )

    if not isinstance(data, (bytes, bytearray)) or len(data) == 0:
        return BillUploadValidationResult(
            valid=False,
            safe_filename=safe_name,
            detected_type=expected_type,
            file_size_bytes=0,
            sha256_hash=None,
            error_code="EMPTY_FILE",
            error_detail="Uploaded file is empty (0 bytes).",
        )

    raw_bytes = bytes(data)
    size_bytes = len(raw_bytes)
    if size_bytes > cfg.max_file_size_bytes:
        return BillUploadValidationResult(
            valid=False,
            safe_filename=safe_name,
            detected_type=expected_type,
            file_size_bytes=size_bytes,
            sha256_hash=None,
            error_code="FILE_TOO_LARGE",
            error_detail=f"Uploaded file ({size_bytes} bytes) exceeds the 10 MiB limit.",
        )

    sig_type = _detect_signature(raw_bytes)
    if sig_type is None or sig_type != expected_type:
        return BillUploadValidationResult(
            valid=False,
            safe_filename=safe_name,
            detected_type=sig_type,
            file_size_bytes=size_bytes,
            sha256_hash=None,
            error_code="SIGNATURE_MISMATCH",
            error_detail=(
                f"File signature does not match the '{ext}' extension."
                if sig_type != expected_type
                else "Unrecognized or invalid file signature."
            ),
        )

    if expected_type == "pdf":
        err_code, err_detail = _validate_pdf_bytes(raw_bytes)
    else:
        err_code, err_detail = _validate_image_bytes(
            raw_bytes,
            expected_type=expected_type,
            max_image_pixels=cfg.max_image_pixels,
            max_image_dimension=cfg.max_image_dimension,
        )

    if err_code is not None:
        return BillUploadValidationResult(
            valid=False,
            safe_filename=safe_name,
            detected_type=expected_type,
            file_size_bytes=size_bytes,
            sha256_hash=None,
            error_code=err_code,
            error_detail=err_detail,
        )

    digest = hashlib.sha256(raw_bytes).hexdigest()
    return BillUploadValidationResult(
        valid=True,
        safe_filename=safe_name,
        detected_type=expected_type,
        file_size_bytes=size_bytes,
        sha256_hash=digest,
    )


def _prepare_ocr_image(
    image: Image.Image,
    *,
    max_dimension: int,
) -> tuple[Image.Image, bool]:
    """Return an RGB PIL image bounded to `max_dimension` without unnecessary copies."""
    working = image
    owns_temp = False
    width, height = working.size
    longest = max(width, height)
    if max_dimension > 0 and longest > max_dimension:
        scale = max_dimension / float(longest)
        new_size = (max(1, int(round(width * scale))), max(1, int(round(height * scale))))
        resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS", Image.BICUBIC)
        working = working.resize(new_size, resample=resample)
        owns_temp = True
    if working.mode != "RGB":
        converted = working.convert("RGB")
        if owns_temp:
            working.close()
        return converted, True
    return working, owns_temp


class LocalRapidOcrAdapter:
    """Thread-safe, lazy-initialized local RapidOCR adapter (zero external calls)."""

    def __init__(
        self,
        *,
        engine_factory: Optional[Callable[[], Any]] = None,
        max_image_dimension: int = DEFAULT_MAX_OCR_IMAGE_DIMENSION,
    ) -> None:
        self._engine_factory = engine_factory
        self._max_image_dimension = max_image_dimension
        self._lock = threading.RLock()
        self._engine: Any = None
        self._init_error: Optional[str] = None
        self._initialized = False

    def is_available(self) -> bool:
        return self._ensure_engine() is not None

    @property
    def init_error(self) -> Optional[str]:
        return self._init_error

    def _ensure_engine(self) -> Any:
        with self._lock:
            if self._initialized:
                return self._engine
            self._initialized = True
            try:
                if self._engine_factory is not None:
                    self._engine = self._engine_factory()
                else:
                    from rapidocr_onnxruntime import RapidOCR

                    self._engine = RapidOCR()
            except Exception as exc:
                self._engine = None
                self._init_error = f"Local OCR engine could not be initialized ({type(exc).__name__})."
                logger.warning("RapidOCR initialization failed (%s).", type(exc).__name__)
            return self._engine

    def run_on_pil_image(
        self,
        image: Image.Image,
        *,
        max_dimension: Optional[int] = None,
    ) -> tuple[str, Optional[float]]:
        """Run serialized local OCR on a bounded in-memory PIL image."""
        engine = self._ensure_engine()
        if engine is None:
            raise RuntimeError(self._init_error or "Local OCR engine is unavailable.")

        import numpy as np

        limit = self._max_image_dimension if max_dimension is None else max_dimension
        prepared, owns_temp = _prepare_ocr_image(image, max_dimension=limit)
        arr = None
        try:
            arr = np.asarray(prepared)
            # Serialize inference across threads so concurrent requests do not multiply ONNX/OpenCV buffers.
            with _OCR_INFERENCE_LOCK:
                raw_result, _elapse = engine(arr)
        finally:
            del arr
            if owns_temp:
                try:
                    prepared.close()
                except Exception:
                    pass
        if not raw_result:
            return "", None

        lines: list[str] = []
        confidences: list[float] = []
        for item in raw_result:
            if not isinstance(item, (list, tuple)) or len(item) < 2:
                continue
            text_part = str(item[1] or "").strip()
            if text_part:
                lines.append(text_part)
            if len(item) >= 3 and item[2] is not None:
                try:
                    conf = float(item[2])
                    if 0.0 <= conf <= 1.0:
                        confidences.append(conf)
                except (TypeError, ValueError):
                    pass

        avg_conf = round(sum(confidences) / len(confidences), 4) if confidences else None
        return "\n".join(lines), avg_conf


_DEFAULT_OCR_LOCK = threading.RLock()
_DEFAULT_OCR_ADAPTER: Optional[LocalRapidOcrAdapter] = None


def get_default_ocr_adapter() -> LocalRapidOcrAdapter:
    """Return a shared, lazily initialized local RapidOCR adapter."""
    global _DEFAULT_OCR_ADAPTER
    with _DEFAULT_OCR_LOCK:
        if _DEFAULT_OCR_ADAPTER is None:
            _DEFAULT_OCR_ADAPTER = LocalRapidOcrAdapter()
        return _DEFAULT_OCR_ADAPTER


def _truncate_text(text: str, max_chars: int) -> tuple[str, bool]:
    if len(text) <= max_chars:
        return text, False
    return text[:max_chars], True


def _render_pdf_page_pil(data: bytes, page_index_zero: int, scale: float) -> Image.Image:
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(data)
    try:
        page = doc[page_index_zero]
        try:
            bitmap = page.render(scale=scale)
            try:
                return bitmap.to_pil()
            finally:
                close_bitmap = getattr(bitmap, "close", None)
                if callable(close_bitmap):
                    close_bitmap()
        finally:
            page.close()
    finally:
        doc.close()


def extract_bill_from_bytes(
    filename: str,
    data: bytes,
    *,
    config: Optional[BillExtractionConfig] = None,
    ocr_adapter: Optional[LocalRapidOcrAdapter] = None,
    pdf_page_renderer: Optional[Callable[[bytes, int, float], Image.Image]] = None,
) -> BillExtractionResult:
    """Validate and extract text/OCR from an uploaded PDF, JPG, JPEG, or PNG bill in memory."""
    cfg = config or BillExtractionConfig()
    validation = validate_bill_upload(filename, data, config=cfg)
    if not validation.valid:
        status = (
            validation.error_code
            if validation.error_code in (STATUS_ENCRYPTED, STATUS_CORRUPTED)
            else STATUS_ERROR
        )
        return BillExtractionResult(
            filename=validation.safe_filename or (filename or "invalid"),
            file_type=validation.detected_type or "unknown",
            file_size_bytes=validation.file_size_bytes,
            sha256_hash=validation.sha256_hash or "",
            extraction_status=status,
            extraction_method="none",
            page_count=0,
            pages=(),
            ocr_available=False,
            error_detail=validation.error_detail,
        )

    adapter = ocr_adapter or get_default_ocr_adapter()
    safe_name = validation.safe_filename or filename
    file_type = validation.detected_type or "unknown"
    digest = validation.sha256_hash or ""

    if file_type in ("jpeg", "png"):
        return _extract_image_bill(
            safe_name=safe_name,
            file_type=file_type,
            data=bytes(data),
            digest=digest,
            cfg=cfg,
            adapter=adapter,
        )

    return _extract_pdf_bill(
        safe_name=safe_name,
        data=bytes(data),
        digest=digest,
        cfg=cfg,
        adapter=adapter,
        pdf_page_renderer=pdf_page_renderer or _render_pdf_page_pil,
    )


def _extract_image_bill(
    *,
    safe_name: str,
    file_type: str,
    data: bytes,
    digest: str,
    cfg: BillExtractionConfig,
    adapter: LocalRapidOcrAdapter,
) -> BillExtractionResult:
    if not adapter.is_available():
        return BillExtractionResult(
            filename=safe_name,
            file_type=file_type,
            file_size_bytes=len(data),
            sha256_hash=digest,
            extraction_status=STATUS_OCR_UNAVAILABLE,
            extraction_method="none",
            page_count=1,
            pages=(
                BillPageExtraction(
                    page_number=1,
                    extracted_text="",
                    char_count=0,
                    extraction_status=STATUS_OCR_UNAVAILABLE,
                    extraction_method="none",
                    error_detail=adapter.init_error or "Local RapidOCR engine is unavailable.",
                ),
            ),
            ocr_available=False,
            error_detail=adapter.init_error or "Local RapidOCR engine is unavailable.",
        )

    try:
        with _bounded_pil_pixels(cfg.max_image_pixels):
            with Image.open(io.BytesIO(data)) as img:
                text, avg_conf = adapter.run_on_pil_image(
                    img, max_dimension=cfg.max_ocr_image_dimension
                )
    except Exception as exc:
        logger.warning("Image bill OCR failed (%s).", type(exc).__name__)
        return BillExtractionResult(
            filename=safe_name,
            file_type=file_type,
            file_size_bytes=len(data),
            sha256_hash=digest,
            extraction_status=STATUS_ERROR,
            extraction_method="local_ocr",
            page_count=1,
            pages=(
                BillPageExtraction(
                    page_number=1,
                    extracted_text="",
                    char_count=0,
                    extraction_status=STATUS_ERROR,
                    extraction_method="local_ocr",
                    error_detail=f"OCR inference failed ({type(exc).__name__}).",
                ),
            ),
            ocr_available=True,
            error_detail=f"OCR inference failed ({type(exc).__name__}).",
        )

    text_out, truncated = _truncate_text(text.strip(), cfg.max_chars_per_page)
    page_status = STATUS_OCR_COMPLETED if text_out else STATUS_EMPTY
    doc_status = STATUS_OCR_COMPLETED if text_out else STATUS_EMPTY
    return BillExtractionResult(
        filename=safe_name,
        file_type=file_type,
        file_size_bytes=len(data),
        sha256_hash=digest,
        extraction_status=doc_status,
        extraction_method="local_ocr",
        page_count=1,
        pages=(
            BillPageExtraction(
                page_number=1,
                extracted_text=text_out,
                char_count=len(text_out),
                extraction_status=page_status,
                extraction_method="local_ocr",
                confidence_score=avg_conf,
                truncated=truncated,
            ),
        ),
        ocr_available=True,
        average_confidence=avg_conf,
    )


def _extract_pdf_bill(
    *,
    safe_name: str,
    data: bytes,
    digest: str,
    cfg: BillExtractionConfig,
    adapter: LocalRapidOcrAdapter,
    pdf_page_renderer: Callable[[bytes, int, float], Image.Image],
) -> BillExtractionResult:
    try:
        reader = pypdf.PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted:
            return BillExtractionResult(
                filename=safe_name,
                file_type="pdf",
                file_size_bytes=len(data),
                sha256_hash=digest,
                extraction_status=STATUS_ENCRYPTED,
                extraction_method="none",
                page_count=0,
                pages=(),
                ocr_available=False,
                error_detail="PDF is encrypted and cannot be extracted.",
            )
        total_pages = len(reader.pages)
    except Exception as exc:
        return BillExtractionResult(
            filename=safe_name,
            file_type="pdf",
            file_size_bytes=len(data),
            sha256_hash=digest,
            extraction_status=STATUS_CORRUPTED,
            extraction_method="none",
            page_count=0,
            pages=(),
            ocr_available=False,
            error_detail=f"PDF could not be read ({type(exc).__name__}).",
        )

    if total_pages > cfg.max_pages:
        return BillExtractionResult(
            filename=safe_name,
            file_type="pdf",
            file_size_bytes=len(data),
            sha256_hash=digest,
            extraction_status=STATUS_SKIPPED_LIMIT_EXCEEDED,
            extraction_method="none",
            page_count=total_pages,
            pages=(),
            ocr_available=False,
            error_detail=f"PDF has {total_pages} pages, exceeding the {cfg.max_pages}-page bill limit.",
        )

    pages: list[BillPageExtraction] = []
    ocr_pages_used = 0
    ocr_checked = False
    ocr_is_available = False
    digital_used = False
    ocr_used = False
    confidences: list[float] = []

    for idx in range(total_pages):
        page_num = idx + 1
        try:
            raw_text = (reader.pages[idx].extract_text() or "").strip()
        except Exception as exc:
            pages.append(
                BillPageExtraction(
                    page_number=page_num,
                    extracted_text="",
                    char_count=0,
                    extraction_status=STATUS_ERROR,
                    extraction_method="digital_pdf",
                    error_detail=f"Page text extraction failed ({type(exc).__name__}).",
                )
            )
            continue

        if len(raw_text) >= cfg.near_empty_char_threshold:
            text_out, truncated = _truncate_text(raw_text, cfg.max_chars_per_page)
            digital_used = True
            pages.append(
                BillPageExtraction(
                    page_number=page_num,
                    extracted_text=text_out,
                    char_count=len(text_out),
                    extraction_status=STATUS_EXTRACTED,
                    extraction_method="digital_pdf",
                    truncated=truncated,
                )
            )
            continue

        # Digital text is empty or near-empty -> attempt local OCR if within page cap.
        if not ocr_checked:
            ocr_is_available = adapter.is_available()
            ocr_checked = True

        if not ocr_is_available:
            pages.append(
                BillPageExtraction(
                    page_number=page_num,
                    extracted_text=raw_text,
                    char_count=len(raw_text),
                    extraction_status=STATUS_OCR_UNAVAILABLE,
                    extraction_method="none",
                    error_detail=adapter.init_error or "Local OCR engine is unavailable for scanned PDF pages.",
                )
            )
            continue

        if ocr_pages_used >= cfg.max_ocr_pages:
            pages.append(
                BillPageExtraction(
                    page_number=page_num,
                    extracted_text=raw_text,
                    char_count=len(raw_text),
                    extraction_status=STATUS_OCR_PENDING,
                    extraction_method="none",
                    error_detail=f"Skipped OCR after reaching {cfg.max_ocr_pages}-page OCR limit.",
                )
            )
            continue

        ocr_pages_used += 1
        pil_img: Optional[Image.Image] = None
        try:
            pil_img = pdf_page_renderer(data, idx, cfg.ocr_render_scale)
            ocr_text, avg_conf = adapter.run_on_pil_image(
                pil_img, max_dimension=cfg.max_ocr_image_dimension
            )
            ocr_clean = ocr_text.strip()
            ocr_used = True
            if ocr_clean:
                text_out, truncated = _truncate_text(ocr_clean, cfg.max_chars_per_page)
                if avg_conf is not None:
                    confidences.append(avg_conf)
                pages.append(
                    BillPageExtraction(
                        page_number=page_num,
                        extracted_text=text_out,
                        char_count=len(text_out),
                        extraction_status=STATUS_OCR_COMPLETED,
                        extraction_method="local_ocr",
                        confidence_score=avg_conf,
                        truncated=truncated,
                    )
                )
            else:
                pages.append(
                    BillPageExtraction(
                        page_number=page_num,
                        extracted_text=raw_text,
                        char_count=len(raw_text),
                        extraction_status=STATUS_EMPTY,
                        extraction_method="local_ocr",
                        confidence_score=avg_conf,
                    )
                )
        except Exception as exc:
            logger.warning("Scanned PDF page %d OCR failed (%s).", page_num, type(exc).__name__)
            pages.append(
                BillPageExtraction(
                    page_number=page_num,
                    extracted_text=raw_text,
                    char_count=len(raw_text),
                    extraction_status=STATUS_ERROR,
                    extraction_method="local_ocr",
                    error_detail=f"Page OCR failed ({type(exc).__name__}).",
                )
            )
        finally:
            if pil_img is not None:
                try:
                    pil_img.close()
                except Exception:
                    pass
                pil_img = None

    statuses = {p.extraction_status for p in pages}
    if digital_used and ocr_used:
        method = "mixed"
    elif ocr_used:
        method = "local_ocr"
    elif digital_used:
        method = "digital_pdf"
    else:
        method = "none"

    if not pages or statuses == {STATUS_EMPTY}:
        doc_status = STATUS_EMPTY
    elif statuses == {STATUS_OCR_UNAVAILABLE}:
        doc_status = STATUS_OCR_UNAVAILABLE
    elif statuses <= {STATUS_EXTRACTED}:
        doc_status = STATUS_EXTRACTED
    elif statuses <= {STATUS_OCR_COMPLETED}:
        doc_status = STATUS_OCR_COMPLETED
    elif STATUS_EXTRACTED in statuses or STATUS_OCR_COMPLETED in statuses:
        doc_status = STATUS_PARTIAL
    elif STATUS_OCR_UNAVAILABLE in statuses:
        doc_status = STATUS_OCR_UNAVAILABLE
    else:
        doc_status = STATUS_ERROR

    avg_doc_conf = round(sum(confidences) / len(confidences), 4) if confidences else None
    return BillExtractionResult(
        filename=safe_name,
        file_type="pdf",
        file_size_bytes=len(data),
        sha256_hash=digest,
        extraction_status=doc_status,
        extraction_method=method,
        page_count=total_pages,
        pages=tuple(pages),
        ocr_available=ocr_is_available,
        average_confidence=avg_doc_conf,
    )


__all__ = [
    "ALLOWED_BILL_EXTENSIONS",
    "BillExtractionConfig",
    "BillExtractionResult",
    "BillPageExtraction",
    "BillUploadValidationResult",
    "DEFAULT_MAX_BILL_OCR_PAGES",
    "DEFAULT_MAX_BILL_PAGES",
    "LocalRapidOcrAdapter",
    "MAX_BILL_UPLOAD_BYTES",
    "STATUS_CORRUPTED",
    "STATUS_EMPTY",
    "STATUS_ENCRYPTED",
    "STATUS_ERROR",
    "STATUS_EXTRACTED",
    "STATUS_OCR_COMPLETED",
    "STATUS_OCR_PENDING",
    "STATUS_OCR_UNAVAILABLE",
    "STATUS_PARTIAL",
    "STATUS_SKIPPED_LIMIT_EXCEEDED",
    "extract_bill_from_bytes",
    "get_default_ocr_adapter",
    "validate_bill_upload",
]
