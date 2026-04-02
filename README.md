# Bank Statement Transaction Extractor

Trích xuất giao dịch từ sao kê ngân hàng (PDF, Excel, CSV, ảnh) sử dụng multi-engine pipeline với tự động nhận diện cột.

Hỗ trợ sao kê từ các ngân hàng Việt Nam: BIDV, MBBank, TPBank, TechcomBank, LPBank, ACB, BPCE, Esunbank, v.v.

## Tính năng

- **Multi-engine cascade** — Tự động chọn engine tốt nhất cho từng loại file
- **Dynamic column discovery** — Nhận diện cột tự động dựa trên header keywords (tiếng Việt + tiếng Anh) và nội dung cell
- **Noise filtering** — Loại bỏ dòng tổng cộng, page markers, disclaimers ngân hàng, dòng trống
- **Smart money parsing** — Xử lý format tiền VND (`1.234.567`), tách merged cells, nhận diện CR/DR
- **Balance validation** — Kiểm tra tính liên tục số dư (tự detect thứ tự ngược/xuôi)
- **Dual output** — Xuất cả Markdown table và JSON có schema

## Kiến trúc

```
Input File
  │
  ▼
Orchestrator
  │
  ├─ Engine Selection (dựa vào file type + text layer detection)
  │   ├─ PdfplumberEngine   — PDF có text layer (2 strategies: merge mini-tables + word-bbox)
  │   ├─ PandasEngine       — Excel (.xlsx/.xls) và CSV
  │   ├─ DoclingEngine       — PDF scan / ảnh (IBM TableFormer + OCR)
  │   └─ Img2TableEngine     — PDF scan / ảnh (OpenCV + Tesseract OCR)
  │
  ├─ Best Result Selection (theo confidence score)
  │
  ├─ Post-processing Pipeline
  │   ├─ Noise row filtering
  │   ├─ Inline noise cleaning
  │   ├─ Column type inference (date, money, text, ID + semantic hints)
  │   ├─ Cell value parsing
  │   └─ Transaction validation
  │
  ▼
Output: Markdown + JSON
```

## Cài đặt

### Yêu cầu

- Python 3.9+

### Cài đặt cơ bản (PDF text-based + Excel/CSV)

```bash
# Clone hoặc tải project
cd "Document Extraction"

# Tạo virtual environment
python -m venv venv
source venv/bin/activate  # macOS/Linux
# venv\Scripts\activate   # Windows

# Cài dependencies core
pip install pdfplumber PyMuPDF Pillow pandas openpyxl
```

### Cài thêm OCR (cho PDF scan / ảnh)

```bash
# Docling — AI-powered table extraction (IBM)
pip install docling

# img2table + Tesseract OCR
pip install "img2table[paddle]"

# Tesseract phải được cài riêng trên hệ thống:
# macOS
brew install tesseract tesseract-lang

# Ubuntu/Debian
sudo apt install tesseract-ocr tesseract-ocr-vie

# Windows — tải installer từ https://github.com/UB-Mannheim/tesseract/wiki
```

### Cài tất cả từ requirements.txt

```bash
pip install -r requirements.txt
```

## Sử dụng

### Xử lý một file

```bash
python main.py /path/to/statement.pdf
```

Output sẽ được tạo cùng thư mục với file input:
- `statement_transactions.md` — Bảng Markdown
- `statement_transactions.json` — JSON có schema

### Xử lý cả thư mục

```bash
python main.py /path/to/folder/
```

Tự động tìm và xử lý tất cả file hỗ trợ trong thư mục (đệ quy).

### Chỉ định thư mục output

```bash
python main.py /path/to/statement.pdf --output-dir ./output/
```

### Bật debug

```bash
python main.py /path/to/statement.pdf --debug
```

Hiển thị thông tin chi tiết: engine nào chạy, confidence score, số cột/dòng mỗi engine tìm được.

## File types hỗ trợ

| Định dạng | Extensions | Engine sử dụng |
|-----------|-----------|----------------|
| PDF (có text) | `.pdf` | PdfplumberEngine |
| PDF (scan) | `.pdf` | DoclingEngine, Img2TableEngine |
| Excel | `.xlsx`, `.xls` | PandasEngine |
| CSV | `.csv` | PandasEngine |
| Ảnh | `.png`, `.jpg`, `.jpeg`, `.webp`, `.bmp`, `.tiff`, `.tif` | DoclingEngine, Img2TableEngine |

## Output

### Markdown

```markdown
# Extracted Transactions

- **Source**: `statement.pdf`
- **Engine**: `pdfplumber`
- **Rows extracted**: **42**

| # | Ngày GD | Nội dung | Ghi nợ | Ghi có | Số dư |
|---|---------|----------|--------|--------|-------|
| 1 | 02/01/2025 | Chuyen tien | 5,000,000 |  | 295,000,000 |
| 2 | 03/01/2025 | Nhan tien |  | 10,000,000 | 305,000,000 |
```

### JSON

```json
{
  "source": "statement.pdf",
  "engine_used": "pdfplumber",
  "total_rows": 42,
  "columns": [
    { "name": "Ngày GD", "type": "date", "semantic": "date" },
    { "name": "Nội dung", "type": "text", "semantic": "description" },
    { "name": "Ghi nợ", "type": "money", "semantic": "debit" },
    { "name": "Ghi có", "type": "money", "semantic": "credit" },
    { "name": "Số dư", "type": "money", "semantic": "balance" }
  ],
  "rows": [
    { "Ngày GD": "02/01/2025", "Nội dung": "Chuyen tien", "Ghi nợ": 5000000, "Ghi có": null, "Số dư": 295000000 }
  ],
  "validation": {
    "issues_count": 0,
    "issues": []
  }
}
```

## Cấu trúc project

```
main.py                     CLI entry point
src/
├── models.py               Data models (RawTableResult, ParsedTable, ColumnMeta, ...)
├── utils.py                Utility functions
├── orchestrator.py         Pipeline orchestrator
├── engines/
│   ├── base.py             Abstract base class
│   ├── pdfplumber_engine.py    Text-based PDF extraction
│   ├── pandas_engine.py        Excel/CSV extraction
│   ├── docling_engine.py       Scanned PDF/image (TableFormer + OCR)
│   └── img2table_engine.py     Image table detection (OpenCV + Tesseract)
├── postprocessing/
│   ├── noise_filter.py     Loại bỏ noise rows
│   ├── type_inference.py   Suy luận kiểu cột + semantic hints
│   ├── data_parser.py      Parse giá trị cell (money, date, ...)
│   └── validator.py        Validate dữ liệu (balance continuity, ...)
└── output/
    ├── markdown.py         Xuất Markdown
    └── json_output.py      Xuất JSON
```

## Semantic Column Types

Pipeline tự động nhận diện ý nghĩa của từng cột:

| Semantic | Mô tả | Ví dụ header |
|----------|-------|-------------|
| `date` | Ngày giao dịch | Ngày GD, Transaction Date, Ngày hiệu lực |
| `debit` | Số tiền rút/nợ | Ghi nợ, Phát sinh nợ, Withdrawal |
| `credit` | Số tiền gửi/có | Ghi có, Phát sinh có, Deposit |
| `balance` | Số dư | Số dư, Balance, Running Balance |
| `description` | Nội dung giao dịch | Nội dung, Diễn giải, Details |
| `transaction_id` | Mã giao dịch | Số GD, Mã tham chiếu, Reference |
