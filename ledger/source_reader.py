"""Read one page or a small sheet range from stdin. No filenames in the worker."""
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


if __name__ == "__main__":
    import resource
    resource.setrlimit(resource.RLIMIT_AS, (512 << 20, 512 << 20))
    resource.setrlimit(resource.RLIMIT_CPU, (4, 4))
    try:
        passage = extract(io.BytesIO(sys.stdin.buffer.read()), *json.loads(sys.argv[1]))
        if not passage.strip() or len(passage) > 65536:
            raise ValueError
        sys.stdout.buffer.write(passage.encode())
    except ImportError:
        sys.exit(2)
    except Exception:
        sys.exit(1)
