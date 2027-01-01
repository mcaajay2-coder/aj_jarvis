import os
import re
import stat
import tempfile
from pathlib import Path

TEXT = {
    ".txt",
    ".md",
    ".json",
    ".csv",
    ".py",
    ".js",
    ".ts",
    ".css",
    ".html",
    ".toml",
    ".yaml",
    ".yml",
    ".log",
    ".rs",
}
MAX_TEXT = 128_000


def safe_path(root, name):
    part = Path(name)
    if (
        not name.strip()
        or part.is_absolute()
        or part.drive
        or part.root
        or not part.parts
    ):
        raise ValueError("Choose a relative workspace path.")
    current = root
    for component in part.parts:
        if (
            component.startswith(".")
            or component.endswith((" ", "."))
            or Path(component).is_reserved()
            or re.search(r'[<>:"|?*\x00-\x1f]', component)
        ):
            raise ValueError("Use a regular file or folder name.")
        current = current / component
        try:
            info = current.lstat()
            if info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError("Linked files and junctions cannot be used here.")
            if current.is_file() and info.st_nlink > 1:
                raise ValueError("Hard-linked files cannot be opened here.")
        except FileNotFoundError:
            pass
    if not current.resolve().is_relative_to(root.resolve()):
        raise ValueError("Choose a file inside the workspace.")
    return current


def read_text(path):
    if path.suffix.lower() not in TEXT or path.stat().st_size > MAX_TEXT:
        raise ValueError("Choose a text file smaller than 128 KB.")
    return path.read_text("utf-8-sig")


def save_text(root, name, content, before, backups):
    path = safe_path(root, name)
    if path.suffix.lower() not in TEXT or len(content.encode("utf-8")) > MAX_TEXT:
        raise ValueError(
            "Choose a supported text extension and keep the file under 128 KB."
        )
    if not path.parent.is_dir():
        raise ValueError("Select an existing folder.")
    if before is None:
        with path.open("x", encoding="utf-8", newline="") as handle:
            handle.write(content)
    else:
        if read_text(path) != before:
            raise ValueError("The file changed. Reopen it before saving.")
        backups.mkdir(parents=True, exist_ok=True)
        import uuid

        (backups / f"{uuid.uuid4().hex}-{path.name}").write_bytes(path.read_bytes())
        with tempfile.NamedTemporaryFile(
            "w", dir=path.parent, encoding="utf-8", newline="", delete=False
        ) as handle:
            temp = Path(handle.name)
            handle.write(content)
        try:
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)
    if read_text(path) != content.replace("\r\n", "\n").replace("\r", "\n"):
        raise ValueError("The saved file could not be verified.")
    return path


def extract(path):
    if path.stat().st_size > 12_000_000:
        raise ValueError("Choose a document smaller than 12 MB.")
    ext = path.suffix.lower()
    if ext in TEXT:
        return read_text(path)
    if ext == ".pdf":
        from pypdf import PdfReader

        return "\n".join(
            (page.extract_text() or "")[:16000] for page in PdfReader(path).pages[:100]
        )
    import zipfile

    if ext not in {".docx", ".pptx", ".xlsx"}:
        raise ValueError("Choose a PDF, Office document or text file.")
    with zipfile.ZipFile(path) as archive:
        if sum(item.file_size for item in archive.infolist()) > 48_000_000:
            raise ValueError("The expanded document exceeds 48 MB.")
    if ext == ".docx":
        from docx import Document

        return "\n".join(p.text for p in Document(path).paragraphs)
    if ext == ".pptx":
        from pptx import Presentation

        return "\n".join(
            s.text
            for slide in Presentation(path).slides
            for s in slide.shapes
            if s.has_text_frame
        )
    from openpyxl import load_workbook

    book = load_workbook(path, read_only=True, data_only=True)
    try:
        return "\n".join(
            " ".join(str(x) for x in row if x is not None)
            for sheet in book
            for row in sheet.iter_rows(
                max_row=min(sheet.max_row or 1000, 1000),
                max_col=min(sheet.max_column or 64, 64),
                values_only=True,
            )
        )
    finally:
        book.close()
