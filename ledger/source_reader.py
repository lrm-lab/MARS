"""Read PDF pages or a small sheet range from stdin. No filenames in the worker."""
import io
import json
import sys


def extract(stream, sheet, start, end):
    if sheet is None:
        from pypdf import PdfReader
        document = PdfReader(stream, strict=True)
        if document.is_encrypted:
            raise ValueError
        return document.pages[start - 1].extract_text()
    import defusedxml  # require protected XML handling for workbooks
    from openpyxl import load_workbook
    book = load_workbook(stream, read_only=True, data_only=False, keep_links=False)
    try:
        page = book[sheet]
        rows = list(page.iter_rows(min_row=start, max_row=end, max_col=26, values_only=True))
        if len(rows) != end - start + 1 or (page.max_row is not None and end > page.max_row):
            raise ValueError
        return "\n".join("\t".join("" if v is None else str(v) for v in row).rstrip()
                         for row in rows)
    finally:
        book.close()


def library(stream):
    from pypdf import PdfReader
    pdf = PdfReader(stream, strict=True)
    if pdf.is_encrypted:
        raise ValueError
    if len(pdf.pages) > 80:
        sys.exit(4)
    lines = []
    size = 0
    any_text = False
    for page in pdf.pages:
        text = page.extract_text().strip().replace("\r\n", "\n").replace("\r", "\n")
        if "\x00" in text:
            raise ValueError
        any_text |= bool(text)
        size += len(text.encode())
        if size > 262144:
            sys.exit(4)
        lines.append(text.replace("\n", "\u2028"))
    if not any_text:
        sys.exit(3)
    sys.stdout.buffer.write("\n".join(lines).encode())


if __name__ == "__main__":
    import resource
    resource.setrlimit(resource.RLIMIT_AS, (512 << 20, 512 << 20))
    resource.setrlimit(resource.RLIMIT_CPU, (4, 4))
    try:
        stream = io.BytesIO(sys.stdin.buffer.read())
        if sys.argv[1] == "library":
            library(stream)
            sys.exit(0)
        passage = extract(stream, *json.loads(sys.argv[1]))
        if not passage.strip() or len(passage) > 65536:
            raise ValueError
        sys.stdout.buffer.write(passage.encode())
    except ImportError:
        sys.exit(2)
    except Exception:
        sys.exit(1)
