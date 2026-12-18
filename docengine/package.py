"""Safe access to the parts of an untrusted DOCX file."""

import io
import posixpath
import zipfile

from lxml import etree

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"

MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_ENTRIES = 5000
MAX_UNPACKED_BYTES = 300 * 1024 * 1024
MAX_XML_BYTES = 60 * 1024 * 1024
# Ordinary documents compress well too, so the ratio only matters for large contents.
RATIO_CHECK_FROM_BYTES = 50 * 1024 * 1024
MAX_RATIO = 100

OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


class DocumentError(Exception):
    """The file cannot be checked. The code is safe to log and to translate."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def parse_xml(data: bytes) -> etree._Element:
    if len(data) > MAX_XML_BYTES:
        raise DocumentError("too_large")
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    try:
        root = etree.fromstring(data, parser)
    except etree.XMLSyntaxError:
        raise DocumentError("damaged") from None
    if root.getroottree().docinfo.doctype:
        raise DocumentError("unsafe_xml")
    return root


class DocxPackage:
    def __init__(self, data: bytes) -> None:
        self._zip = _open_zip(data)
        self._names = set(self._zip.namelist())
        if "[Content_Types].xml" not in self._names:
            raise DocumentError("not_docx")
        if b"macroEnabled" in self.read("[Content_Types].xml") or any(
            name.lower().endswith("vbaproject.bin") for name in self._names
        ):
            raise DocumentError("macros")
        self.document_name = self._find_document()
        self.document = self.xml(self.document_name)
        if self.document.tag != W + "document" or self.document.find(W + "body") is None:
            raise DocumentError("not_docx")
        self.relations = self._read_relations(self.document_name)

    def names(self) -> list[str]:
        return self._zip.namelist()

    def read(self, name: str) -> bytes:
        try:
            return self._zip.read(name)
        except Exception:  # A broken archive raises many unrelated types, such as zlib.error.
            raise DocumentError("damaged") from None

    def xml(self, name: str) -> etree._Element:
        return parse_xml(self.read(name))

    def related(self, kind: str) -> etree._Element | None:
        """The part of the given relationship kind, such as "styles"."""
        name = self.related_name(kind)
        return self.xml(name) if name else None

    def related_name(self, kind: str) -> str | None:
        for target_kind, target in self.relations.values():
            if target_kind == kind and target in self._names:
                return target
        return None

    def related_by_id(self, relation_id: str | None) -> etree._Element | None:
        _, target = self.relations.get(relation_id or "", ("", ""))
        return self.xml(target) if target in self._names else None

    def _find_document(self) -> str:
        for kind, target in self._read_relations("").values():
            if kind == "officeDocument" and target in self._names:
                return target
        raise DocumentError("not_docx")

    def _read_relations(self, part: str) -> dict[str, tuple[str, str]]:
        folder, base = posixpath.split(part)
        name = posixpath.join(folder, "_rels", f"{base}.rels")
        if name not in self._names:
            return {}
        relations = {}
        for relation in self.xml(name):
            if relation.get("TargetMode") == "External":
                continue
            target = relation.get("Target", "")
            path = target.lstrip("/") if target.startswith("/") else posixpath.join(folder, target)
            kind = relation.get("Type", "").rsplit("/", 1)[-1]
            relations[relation.get("Id", "")] = (kind, posixpath.normpath(path))
        return relations

    def rebuild(self, parts: dict[str, bytes]) -> bytes:
        """A new file in which the given parts are replaced or added."""
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as copy:
            for name in dict.fromkeys([*self.names(), *parts]):
                copy.writestr(name, parts[name] if name in parts else self.read(name))
        return output.getvalue()


def is_encrypted_container(data: bytes) -> bool:
    return "EncryptedPackage".encode("utf-16-le") in data


def _open_zip(data: bytes) -> zipfile.ZipFile:
    if len(data) > MAX_FILE_BYTES:
        raise DocumentError("too_large")
    if data.startswith(OLE_MAGIC):
        # An encrypted DOCX is wrapped in the same container as an old DOC.
        raise DocumentError("encrypted" if is_encrypted_container(data) else "not_docx")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, ValueError):
        raise DocumentError("not_docx") from None
    entries = archive.infolist()
    if any(entry.flag_bits & 0x1 for entry in entries):
        raise DocumentError("encrypted")
    # zipfile never unpacks more than the declared size, so checking it is enough.
    unpacked = sum(entry.file_size for entry in entries)
    if len(entries) > MAX_ENTRIES or unpacked > MAX_UNPACKED_BYTES:
        raise DocumentError("zip_bomb")
    if unpacked > RATIO_CHECK_FROM_BYTES and unpacked > MAX_RATIO * len(data):
        raise DocumentError("zip_bomb")
    return archive
