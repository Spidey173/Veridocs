"""
PyMuPDF (fitz) parser backend with OCR fallback for low-text pages and table extraction.
Supports pypdf and pytesseract/RapidOCR fallbacks.
"""

import io
import re
import shutil
import subprocess
import logging
from pathlib import Path
from typing import List, Dict, Any, Optional
from PIL import Image, ImageOps, ImageFilter
import numpy as np

from core.config import get_settings
from services.ingestion.base import ParserBackend, ParsedDocument, Page, TableData
from services.ingestion.headings import SectionTracker

logger = logging.getLogger(__name__)


def deskew_image(img_gray: Image.Image) -> Image.Image:
    """
    Deskew a grayscale image using horizontal projection profile variance optimization.
    Evaluates small rotational angles [-8, 8] degrees to maximize row variance.
    """
    arr = np.array(img_gray)
    h, w = arr.shape
    if h < 50 or w < 50:
        return img_gray

    # Subsample for fast angle detection
    step = 2 if (h < 1500 and w < 1500) else 4
    sub_arr = arr[::step, ::step]
    sub_img = Image.fromarray(sub_arr)

    best_angle = 0.0
    max_variance = -1.0

    for angle in np.linspace(-6.0, 6.0, 13):
        rotated = sub_img.rotate(float(angle), resample=Image.Resampling.BILINEAR, fillcolor=255)
        rot_arr = np.array(rotated)
        bin_arr = (rot_arr < 128).astype(np.float32)
        row_sums = np.sum(bin_arr, axis=1)
        var = float(np.var(row_sums))
        if var > max_variance:
            max_variance = var
            best_angle = float(angle)

    if abs(best_angle) >= 0.5:
        return img_gray.rotate(best_angle, resample=Image.Resampling.BICUBIC, fillcolor=255)
    return img_gray


def adaptive_threshold_numpy(img_gray: Image.Image, block_size: int = 25, c: int = 8) -> Image.Image:
    """
    Adaptive thresholding via local neighborhood mean comparison.
    Produces crisp black characters on white background, eliminating uneven lighting and scan artifacts.
    """
    blurred = img_gray.filter(ImageFilter.BoxBlur(radius=block_size // 2))
    arr = np.array(img_gray, dtype=np.int16)
    blur_arr = np.array(blurred, dtype=np.int16)

    binary = np.where(arr < (blur_arr - c), 0, 255).astype(np.uint8)
    return Image.fromarray(binary)


def preprocess_image_for_ocr(pil_image: Image.Image) -> Image.Image:
    """
    Full OCR preprocessing pipeline:
    1. Grayscale conversion
    2. Auto-contrast normalization
    3. Deskewing via projection profile
    4. Adaptive local thresholding
    """
    # 1. Grayscale and normalize dark-mode polarity before thresholding
    gray = ImageOps.grayscale(pil_image)
    if float(np.mean(np.array(gray))) < 115.0:
        gray = ImageOps.invert(gray)

    # 2. Auto-contrast
    stretched = ImageOps.autocontrast(gray, cutoff=1)

    # 3. Deskew
    deskewed = deskew_image(stretched)

    # 4. Adaptive threshold
    thresh = adaptive_threshold_numpy(deskewed)
    return thresh


def _extract_tables_from_text(text: str, page_number: int) -> List[TableData]:
    """Fallback table extraction using markdown/pipe structure heuristics."""
    tables = []
    lines = text.split("\n")
    table_lines = []
    in_table = False

    for line in lines:
        s = line.strip()
        if "|" in s and s.count("|") >= 2:
            table_lines.append(s)
            in_table = True
        else:
            if in_table and len(table_lines) >= 2:
                # Process table
                md = "\n".join(table_lines)
                header = [c.strip() for c in table_lines[0].split("|") if c.strip()]
                rows = []
                for row_line in table_lines[1:]:
                    if re.match(r"^[\s|:-]+$", row_line):
                        continue
                    cols = [c.strip() for c in row_line.split("|") if c.strip()]
                    if cols:
                        rows.append(cols)
                tables.append(
                    TableData(
                        page_number=page_number,
                        markdown=md,
                        json_data={"headers": header, "rows": rows},
                        bbox=None,
                    )
                )
            table_lines = []
            in_table = False

    if in_table and len(table_lines) >= 2:
        md = "\n".join(table_lines)
        header = [c.strip() for c in table_lines[0].split("|") if c.strip()]
        rows = []
        for row_line in table_lines[1:]:
            if re.match(r"^[\s|:-]+$", row_line):
                continue
            cols = [c.strip() for c in row_line.split("|") if c.strip()]
            if cols:
                rows.append(cols)
        tables.append(
            TableData(
                page_number=page_number,
                markdown=md,
                json_data={"headers": header, "rows": rows},
                bbox=None,
            )
        )

    return tables


class PyMuPDFBackend(ParserBackend):
    """
    Primary/Fallback parser: extracts digital text layer and tables via PyMuPDF.
    Automatically applies OCR (pytesseract or rapidocr) on pages with low text density.
    """

    def __init__(self):
        self.settings = get_settings()

    def _ocr_image(self, pil_image: Image.Image) -> tuple[str, float]:
        """
        Perform OCR on an image with preprocessing (300+ DPI, grayscale, deskew, adaptive threshold)
        and return (text, confidence).
        """
        # Apply preprocessing pipeline
        processed_img = preprocess_image_for_ocr(pil_image)

        # 1. Try pytesseract
        try:
            import pytesseract

            data = pytesseract.image_to_data(processed_img, output_type=pytesseract.Output.DICT)
            text_tokens = []
            confidences = []
            n_boxes = len(data.get("text", []))
            for i in range(n_boxes):
                word = data["text"][i].strip()
                conf = float(data["conf"][i])
                if word:
                    text_tokens.append(word)
                    if conf > 0:
                        confidences.append(conf / 100.0)

            full_text = " ".join(text_tokens)
            if full_text:
                avg_conf = sum(confidences) / max(len(confidences), 1) if confidences else 0.8
                return full_text, round(avg_conf, 2)
        except Exception as e:
            logger.debug(f"Pytesseract not available or failed: {e}")

        # 2. Try rapidocr
        try:
            from rapidocr_onnxruntime import RapidOCR

            ocr = RapidOCR()
            result, _ = ocr(np.array(processed_img))
            if result:
                lines = [line[1] for line in result]
                confs = [float(line[2]) for line in result]
                full_text = "\n".join(lines)
                avg_conf = sum(confs) / max(len(confs), 1) if confs else 0.85
                return full_text, round(avg_conf, 2)
        except Exception as e:
            logger.debug(f"RapidOCR not available or failed: {e}")

        # 3. Try system tesseract CLI if installed (cross-platform: env var, PATH, macOS, Linux, Windows)
        import os

        tess_candidates = [
            os.getenv("TESSERACT_CMD", "").strip() or None,
            shutil.which("tesseract"),
            "/opt/homebrew/bin/tesseract",
            "/usr/local/bin/tesseract",
            "/usr/bin/tesseract",
            r"C:\Program Files\Tesseract-OCR\tesseract.exe",
            r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
        ]
        tess_bin = next((c for c in tess_candidates if c and Path(c).exists()), None)
        if tess_bin:
            try:
                import tempfile

                with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp_f:
                    processed_img.save(tmp_f.name)
                    tmp_path = tmp_f.name
                res = subprocess.run([tess_bin, tmp_path, "stdout"], capture_output=True, text=True, timeout=10)
                Path(tmp_path).unlink(missing_ok=True)
                if res.returncode == 0 and res.stdout.strip():
                    return res.stdout.strip(), 0.88
            except Exception as e:
                logger.debug(f"System tesseract CLI execution failed: {e}")

        logger.warning(
            "No OCR engine available or OCR returned no text (checked pytesseract, rapidocr_onnxruntime, and tesseract CLI)."
        )
        return "", 0.0

    def parse_pdf(self, file_path: Path, filename: str) -> ParsedDocument:
        pages: List[Page] = []
        min_chars = self.settings.OCR_TEXT_LAYER_MIN_CHARS

        # Attempt PyMuPDF (fitz)
        try:
            import fitz

            doc = fitz.open(str(file_path))
            tracker = SectionTracker()
            for page_idx, page in enumerate(doc):
                page_num = page_idx + 1
                text = page.get_text("text").strip()
                tables: List[TableData] = []
                page_blocks: List[Dict[str, Any]] = []

                # Extract structured blocks with font size & bold hints for heading detection
                try:
                    raw_dict = page.get_text("dict")
                    span_sizes: List[float] = []
                    line_entries: List[tuple[str, bool, Optional[float]]] = []
                    for b in raw_dict.get("blocks", []):
                        if b.get("type", 0) != 0:
                            continue
                        for line_obj in b.get("lines", []):
                            spans = line_obj.get("spans", [])
                            line_text = "".join(s.get("text", "") for s in spans).strip()
                            if not line_text:
                                continue
                            sizes = [float(s.get("size", 0)) for s in spans if s.get("size")]
                            flags = [int(s.get("flags", 0)) for s in spans]
                            max_size = max(sizes) if sizes else None
                            is_bold = any((f & 16) != 0 for f in flags)
                            if max_size:
                                span_sizes.append(max_size)
                            line_entries.append((line_text, is_bold, max_size))

                    median_size = float(np.median(span_sizes)) if span_sizes else None
                    for line_text, is_bold, f_size in line_entries:
                        page_blocks.append(
                            tracker.process_line(
                                line_text,
                                is_bold=is_bold,
                                font_size=f_size,
                                median_font_size=median_size,
                            )
                        )
                except Exception as e:
                    logger.debug(f"PyMuPDF dict heading parse failed: {e}")

                # Table extraction using PyMuPDF table finder if available
                if hasattr(page, "find_tables"):
                    try:
                        tabs = page.find_tables()
                        for tab in tabs:
                            df_list = tab.extract()
                            if df_list and len(df_list) > 1:
                                headers = [str(c or "") for c in df_list[0]]
                                rows = [[str(cell or "") for cell in row] for row in df_list[1:]]
                                # Format as markdown
                                md_lines = ["| " + " | ".join(headers) + " |"]
                                md_lines.append("| " + " | ".join(["---"] * len(headers)) + " |")
                                for r in rows:
                                    md_lines.append("| " + " | ".join(r) + " |")
                                md_table = "\n".join(md_lines)
                                bbox = {"x0": tab.bbox[0], "y0": tab.bbox[1], "x1": tab.bbox[2], "y1": tab.bbox[3]}
                                tables.append(
                                    TableData(
                                        page_number=page_num,
                                        markdown=md_table,
                                        json_data={"headers": headers, "rows": rows},
                                        bbox=bbox,
                                        section_path=tracker.current_path,
                                    )
                                )
                    except Exception as e:
                        logger.debug(f"PyMuPDF table extraction failed: {e}")

                # If no native tables found, check pipe format in text
                if not tables and "|" in text:
                    tables.extend(_extract_tables_from_text(text, page_num))
                    for t in tables:
                        t.section_path = t.section_path or tracker.current_path

                # Decide on text layer vs OCR
                if len(text) >= min_chars or not self.settings.OCR_FALLBACK:
                    if not page_blocks and text:
                        page_blocks = [tracker.process_line(ln) for ln in text.splitlines() if ln.strip()]
                    pages.append(
                        Page(
                            number=page_num,
                            text=text,
                            blocks=page_blocks,
                            tables=tables,
                            extraction_method="text_layer",
                            ocr_confidence=None,
                            has_tables=len(tables) > 0,
                        )
                    )
                else:
                    # Low or zero text layer: Render page at >=300 DPI and run OCR
                    logger.info(
                        f"Page {page_num} has only {len(text)} chars (< {min_chars}). Running >=300 DPI OCR fallback..."
                    )
                    pix = page.get_pixmap(dpi=300)
                    img = Image.open(io.BytesIO(pix.tobytes("png")))
                    ocr_text, ocr_conf = self._ocr_image(img)
                    final_text = ocr_text if ocr_text else text

                    if not tables and "|" in final_text:
                        tables.extend(_extract_tables_from_text(final_text, page_num))
                        for t in tables:
                            t.section_path = t.section_path or tracker.current_path

                    ocr_blocks = [tracker.process_line(ln) for ln in final_text.splitlines() if ln.strip()]
                    pages.append(
                        Page(
                            number=page_num,
                            text=final_text,
                            blocks=ocr_blocks,
                            tables=tables,
                            extraction_method="ocr",
                            ocr_confidence=ocr_conf,
                            has_tables=len(tables) > 0,
                        )
                    )

            doc.close()
            return ParsedDocument(filename=filename, pages=pages, total_pages=len(pages))

        except ImportError:
            logger.info("PyMuPDF (fitz) not installed. Using pypdf fallback backend.")

        # Fallback to pypdf with OCR detection on sparse pages
        import pypdf

        reader = pypdf.PdfReader(str(file_path))
        tracker = SectionTracker()
        for page_idx, page in enumerate(reader.pages):
            page_num = page_idx + 1
            try:
                text = page.extract_text() or ""
            except Exception:
                text = ""

            clean_text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)
            clean_text = re.sub(r"\n{3,}", "\n\n", clean_text).strip()
            tables = _extract_tables_from_text(clean_text, page_num) if "|" in clean_text else []

            if len(clean_text) >= min_chars or not self.settings.OCR_FALLBACK:
                blocks = [tracker.process_line(ln) for ln in clean_text.splitlines() if ln.strip()]
                for t in tables:
                    t.section_path = t.section_path or tracker.current_path
                pages.append(
                    Page(
                        number=page_num,
                        text=clean_text,
                        blocks=blocks,
                        tables=tables,
                        extraction_method="text_layer",
                        ocr_confidence=None,
                        has_tables=len(tables) > 0,
                    )
                )
            else:
                # Sparse/scanned page: Attempt image extraction from PDF page
                ocr_text = ""
                ocr_conf = 0.0
                try:
                    if hasattr(page, "images") and len(page.images) > 0:
                        img_obj = page.images[0]
                        pil_img = Image.open(io.BytesIO(img_obj.data))
                        ocr_t, ocr_c = self._ocr_image(pil_img)
                        if ocr_t:
                            ocr_text = ocr_t
                        if ocr_c > 0:
                            ocr_conf = ocr_c
                except Exception as e:
                    logger.debug(f"Pypdf page image extraction failed: {e}")

                final_text = ocr_text or clean_text
                if not tables and "|" in final_text:
                    tables = _extract_tables_from_text(final_text, page_num)

                blocks = [tracker.process_line(ln) for ln in final_text.splitlines() if ln.strip()]
                for t in tables:
                    t.section_path = t.section_path or tracker.current_path
                pages.append(
                    Page(
                        number=page_num,
                        text=final_text,
                        blocks=blocks,
                        tables=tables,
                        extraction_method="ocr",
                        ocr_confidence=ocr_conf,
                        has_tables=len(tables) > 0,
                    )
                )

        return ParsedDocument(filename=filename, pages=pages, total_pages=len(pages))

    def parse_txt(self, file_path: Path, filename: str) -> ParsedDocument:
        """Parse raw text files into virtual pages of ~2500 characters."""
        raw = file_path.read_bytes()
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("latin-1", errors="replace")

        text = text.strip()
        page_size = 2500
        pages: List[Page] = []
        tracker = SectionTracker()
        total_len = len(text)
        page_num = 1
        start = 0

        while start < total_len:
            end = min(start + page_size, total_len)
            if end < total_len:
                boundary = text.rfind("\n\n", start, end)
                if boundary != -1 and boundary > start + 1000:
                    end = boundary + 2
                else:
                    space_boundary = text.rfind(". ", start, end)
                    if space_boundary != -1 and space_boundary > start + 1000:
                        end = space_boundary + 2

            chunk_str = text[start:end].strip()
            if chunk_str:
                tables = _extract_tables_from_text(chunk_str, page_num) if "|" in chunk_str else []
                blocks = [tracker.process_line(ln) for ln in chunk_str.splitlines() if ln.strip()]
                for t in tables:
                    t.section_path = t.section_path or tracker.current_path
                pages.append(
                    Page(
                        number=page_num,
                        text=chunk_str,
                        blocks=blocks,
                        tables=tables,
                        extraction_method="text_layer",
                        ocr_confidence=None,
                        has_tables=len(tables) > 0,
                    )
                )
                page_num += 1
            start = end

        if not pages:
            pages.append(Page(number=1, text=text, extraction_method="text_layer"))

        return ParsedDocument(filename=filename, pages=pages, total_pages=len(pages))

    def parse(self, file_path: Path, filename: Optional[str] = None) -> ParsedDocument:
        fname = filename or file_path.name
        ext = file_path.suffix.lower()

        if ext == ".txt":
            return self.parse_txt(file_path, fname)
        if ext == ".pdf":
            return self.parse_pdf(file_path, fname)
        if ext in (".png", ".jpg", ".jpeg", ".tiff", ".tif"):
            # Image files: Run OCR on the image
            img = Image.open(file_path)
            ocr_text, ocr_conf = self._ocr_image(img)
            tables = _extract_tables_from_text(ocr_text, 1) if "|" in ocr_text else []
            return ParsedDocument(
                filename=fname,
                pages=[
                    Page(
                        number=1,
                        text=ocr_text,
                        tables=tables,
                        extraction_method="ocr",
                        ocr_confidence=ocr_conf,
                        has_tables=len(tables) > 0,
                    )
                ],
                total_pages=1,
            )
        raise ValueError(f"Unsupported file extension: {ext}")
