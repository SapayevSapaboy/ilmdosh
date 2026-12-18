"""LibreOffice: conversion to PDF and the approximate page of every block."""

import io
import os
import signal
import subprocess
import tempfile
from pathlib import Path

from lxml import etree
from pypdf import PdfReader

from docengine.document import body_blocks
from docengine.package import (
    OLE_MAGIC,
    DocumentError,
    DocxPackage,
    W,
    is_encrypted_container,
    parse_xml,
)
from docengine.rules.base import PageMap

# Letters only: LibreOffice escapes other characters in destination names.
BOOKMARK = "ilmdoshblock"
PDF_FILTER = (
    'pdf:writer_pdf_Export:{"ExportBookmarksToPDFDestination":{"type":"boolean","value":"true"}}'
)


def convert_to_pdf(docx: bytes, timeout: float = 120) -> bytes:
    """Raises DocumentError("render_failed")."""
    return _convert(docx, "docx", "pdf", PDF_FILTER, timeout)


def is_old_word(data: bytes) -> bool:
    """A DOC of Word 97-2003. An encrypted DOCX uses the same container."""
    return data.startswith(OLE_MAGIC) and not is_encrypted_container(data)


def convert_to_docx(doc: bytes, timeout: float = 120) -> bytes:
    """Convert an old DOC. Raises DocumentError("doc_failed")."""
    try:
        return _convert(doc, "doc", "docx", "docx:MS Word 2007 XML", timeout)
    except DocumentError:
        raise DocumentError("doc_failed") from None


def _convert(data: bytes, suffix: str, target: str, export: str, timeout: float) -> bytes:
    """Run LibreOffice in a throwaway profile."""
    with tempfile.TemporaryDirectory(prefix="ilmdosh-") as folder:
        source = Path(folder, f"document.{suffix}")
        source.write_bytes(data)
        command = [
            "soffice",
            "--headless",
            "--norestore",
            f"-env:UserInstallation={Path(folder, 'profile').as_uri()}",
            "--convert-to",
            export,
            "--outdir",
            folder,
            str(source),
        ]
        # The launcher starts child processes, so the whole group is stopped on timeout.
        process = subprocess.Popen(
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        try:
            process.wait(timeout)
            return Path(folder, f"document.{target}").read_bytes()
        except (subprocess.TimeoutExpired, OSError):
            raise DocumentError("render_failed") from None
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()


def locate_pages(package: DocxPackage, timeout: float = 120) -> PageMap:
    """Find pages through bookmarks placed in a temporary copy. The original is not changed."""
    pdf = PdfReader(io.BytesIO(convert_to_pdf(_bookmarked_copy(package), timeout)))
    pages: dict[int, int] = {}
    for raw_name, destination in pdf.named_destinations.items():
        name = raw_name.lstrip("/")
        if name.startswith(BOOKMARK):
            number = pdf.get_destination_page_number(destination)
            if number is not None and number >= 0:
                pages[int(name.removeprefix(BOOKMARK))] = number + 1
    if not pages:
        raise DocumentError("render_failed")
    return PageMap(pages, len(pdf.pages))


def _bookmarked_copy(package: DocxPackage) -> bytes:
    document = parse_xml(package.read(package.document_name))
    for index, block in enumerate(list(body_blocks(document))):
        paragraph = block if block.tag == W + "p" else next(block.iter(W + "p"), None)
        if paragraph is None:
            continue
        attributes = {W + "id": str(1_000_000 + index)}
        start = etree.Element(W + "bookmarkStart", attributes | {W + "name": f"{BOOKMARK}{index}"})
        end = etree.Element(W + "bookmarkEnd", attributes)
        position = _text_position(paragraph)
        paragraph[position:position] = [start, end]

    parts = {
        name: _without_external_links(package.read(name))
        for name in package.names()
        if name.endswith(".rels")
    }
    parts[package.document_name] = etree.tostring(document, xml_declaration=True, encoding="UTF-8")
    return package.rebuild(parts)


def _text_position(paragraph: etree._Element) -> int:
    """Just before the first text: a page break may stand earlier in the same paragraph."""
    for position, child in enumerate(paragraph):
        if any(text.text and text.text.strip() for text in child.iter(W + "t")):
            return position
    return 1 if paragraph.find(W + "pPr") is not None else 0


def _without_external_links(data: bytes) -> bytes:
    """Linked pictures and templates would make LibreOffice open addresses from the file."""
    root = parse_xml(data)
    for relation in root:
        external = relation.get("TargetMode") == "External"
        if external and not relation.get("Type", "").endswith("/hyperlink"):
            relation.set("Target", "about:blank")
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8")
