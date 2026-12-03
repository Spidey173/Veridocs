# Ingestion Evaluation Benchmark Results

Evaluation across real digital documents, tables, contracts, and scanned fixtures.

**Detected OCR Engine:** Tesseract OCR (tesseract 5.5.5)

| Fixture | Pages | Character Accuracy | Table Cell Accuracy | Method Breakdown | Tables Detected |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `digital_doc.pdf` | 1 | **100.0%** | N/A | 1 Text / 0 OCR | 0 |
| `table_doc.pdf` | 1 | **100.0%** | 100.0% | 1 Text / 0 OCR | 1 |
| `contract.txt` | 1 | **100.0%** | N/A | 1 Text / 0 OCR | 0 |
| `scanned_doc.pdf` | 1 | **93.3%** | N/A | 0 Text / 1 OCR | 0 |
| `scanned_receipt.pdf` | 1 | **86.2%** | N/A | 0 Text / 1 OCR | 0 |
| `noisy_form.pdf` | 1 | **87.0%** | N/A | 0 Text / 1 OCR | 0 |
| `scanned_letter.png` | 1 | **91.5%** | N/A | 0 Text / 1 OCR | 0 |
| `scanned_invoice.png` | 1 | **90.0%** | N/A | 0 Text / 1 OCR | 0 |
| `financial_report.pdf` | 1 | **100.0%** | 100.0% | 1 Text / 0 OCR | 1 |
| `balance_sheet.pdf` | 1 | **100.0%** | 100.0% | 1 Text / 0 OCR | 1 |
| `service_tiers.pdf` | 1 | **100.0%** | 100.0% | 1 Text / 0 OCR | 1 |

### Ingestion & OCR Summary
- **Total Documents Evaluated**: 11
- **Total Pages Processed**: 11
- **Pages via Native Text Layer**: 6
- **Pages via OCR Fallback**: 5
- **Scanned Fixtures (`expected_ocr=True`)**: 5
- **Successful OCR Extractions**: 5
- **Failed OCR Extractions**: 0
- **Scanned OCR Extraction Success Rate**: 100.0%
- **Scanned Fixtures Mean Character Accuracy**: 89.6%
- **Digital Text-Layer Mean Character Accuracy**: 100.0%
- **Overall Mean Character Accuracy**: 95.3%

### Environment & Dependency Versions
- **Python**: `3.11.14`
- **OS / Architecture**: `macOS-27.2.1-arm64-arm-64bit`
- **Tesseract Binary**: `tesseract 5.5.5`
- **PyMuPDF (`fitz`)**: `1.25.1`
- **pypdf**: `5.1.0`
- **Pillow**: `12.3.0`
- **pytesseract**: `0.3.13`
- **rapidocr-onnxruntime**: `not installed`

> Ground truth evaluated via character-level normalized Levenshtein edit distance and structured cell token matching. Scanned fixtures require a real OCR engine (`tesseract-ocr` / `pytesseract` or optional `rapidocr-onnxruntime`); when unavailable, OCR honestly returns empty output.
