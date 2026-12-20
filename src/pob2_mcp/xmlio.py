"""Low level XML input/output for PoB2 build files.

The :class:`Document` class owns an lxml element tree and is the single source
of truth for a loaded build.  Untouched documents serialize back to exactly
the bytes they were read from (including XML declaration, comments, CDATA,
attribute order, indentation and CRLF line endings).  Edits are applied
directly to the lxml tree, so surrounding formatting survives.
"""

from __future__ import annotations

import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Iterator, Optional, Union

from lxml import etree

from .constants import ROOT_TAGS, SECTION_ORDER
from .exceptions import EditError, ParseError, SaveError

__all__ = ["Document", "set_attribute", "set_text_block", "append_child", "insert_child_after"]

_DECL_RE = re.compile(rb"^\s*<\?xml[^>]*\?>\s*\r?\n?")
_ENCODING_RE = re.compile(rb"encoding\s*=\s*[\"']([A-Za-z0-9._-]+)[\"']")
_ATTR_RE = re.compile(rb'="([^"]*)"')

PathLike = Union[str, Path]


def _parser() -> etree.XMLParser:
    return etree.XMLParser(
        remove_blank_text=False,
        remove_comments=False,
        strip_cdata=False,
        resolve_entities=False,
        no_network=True,
        huge_tree=True,
        recover=False,
    )


_CONTROL_CHARS = (
    (b"\r", b"&#13;"),
    (b"\n", b"&#10;"),
    (b"\t", b"&#9;"),
)

#: Private-use placeholder used while parsing/serializing, never written out.
#: It marks an apostrophe that the source file spelled ``&apos;`` inside
#: element *text* (attributes are handled separately), so a forced
#: re-serialization reproduces the source's spelling instead of picking one.
_APOS_MARK = "\ue000"
_APOS_MARK_BYTES = _APOS_MARK.encode("utf-8")
_APOS_REF = b"&#xE000;"


def _escape_apostrophes_in_attributes(data: bytes) -> bytes:
    """Normalise double quoted attribute values before parsing.

    Two things happen here, both because of how PoB writes XML:

    * ``'`` is escaped as ``&apos;`` (PoB escapes it, lxml would not), which
      keeps diffs against PoB-written files minimal on save;
    * literal newlines/tabs/CR inside an attribute value are turned into
      character references.  XML attribute-value normalisation would otherwise
      collapse them to spaces, losing data - PoB writes quest-reward values
      such as ``"30% increased Charm Charges Gained\\n+1 Charm Slot"`` as raw
      newlines inside the attribute.
    """

    def repl(match: "re.Match[bytes]") -> bytes:
        value = match.group(1)
        new = value
        for raw, ref in _CONTROL_CHARS:
            if raw in new:
                new = new.replace(raw, ref)
        if b"'" in new:
            new = new.replace(b"'", b"&apos;")
        if new is value or new == value:
            return match.group(0)
        return b'="' + new + b'"'

    return _ATTR_RE.sub(repl, data)


def _escape_invisibles_in_attributes(data: bytes) -> bytes:
    """Turn literal newline/tab/CR inside attribute values into character refs.

    Applied to the raw bytes *before* parsing: XML attribute-value
    normalisation would otherwise collapse them to spaces.  PoB writes
    quest-reward values such as
    ``"30% increased Charm Charges Gained\\n+1 Charm Slot"`` as raw newlines
    inside the attribute.
    """

    def repl(match: "re.Match[bytes]") -> bytes:
        value = match.group(1)
        new = value
        for raw, ref in _CONTROL_CHARS:
            if raw in new:
                new = new.replace(raw, ref)
        if new == value:
            return match.group(0)
        return b'="' + new + b'"'

    return _ATTR_RE.sub(repl, data)


def _mark_text_apostrophes(data: bytes) -> tuple[bytes, int]:
    """Replace ``&apos;`` that occurs in *text* with a private-use placeholder.

    ``Imported build.xml`` is written by PoB with apostrophes escaped in item
    text (``Analyst&apos;s Thawing Charm``), while 37 other real builds carry a
    raw ``'`` in item text.  Both decode to the same character, so a writer has
    to remember which spelling the source used; the placeholder carries that
    bit through the parse and is turned back into ``&apos;``/``'`` on save.

    ``&apos;`` inside tags (attribute values) and inside CDATA/comments/PIs is
    left alone — there it is not entity text and must not be rewritten.
    Returns the rewritten bytes and how many occurrences were marked.
    """

    if b"&apos;" not in data or _APOS_MARK_BYTES in data:
        return data, 0

    out = bytearray()
    i, n = 0, len(data)
    in_tag = False
    quote = 0
    marks = 0
    while i < n:
        if not in_tag:
            if data.startswith(b"<![CDATA[", i):
                end = data.find(b"]]>", i + 9)
                end = n if end < 0 else end + 3
                out += data[i:end]
                i = end
                continue
            if data.startswith(b"<!--", i):
                end = data.find(b"-->", i + 4)
                end = n if end < 0 else end + 3
                out += data[i:end]
                i = end
                continue
            if data.startswith(b"<?", i):
                end = data.find(b"?>", i + 2)
                end = n if end < 0 else end + 2
                out += data[i:end]
                i = end
                continue
            if data.startswith(b"&apos;", i):
                out += _APOS_REF
                i += 6
                marks += 1
                continue
            if data[i] == 0x3C:  # '<'
                in_tag = True
                quote = 0
            out.append(data[i])
            i += 1
            continue

        char = data[i]
        if quote:
            if char == quote:
                quote = 0
        elif char in (0x22, 0x27):  # ' or "
            quote = char
        elif char == 0x3E:  # '>'
            in_tag = False
        out.append(char)
        i += 1
    return bytes(out), marks


def _restore_control_char_refs(data: bytes) -> bytes:
    """Write raw newlines/tabs in attribute values, the way PoB does.

    lxml escapes a preserved newline inside an attribute as ``&#10;``; PoB's
    own writer emits a literal LF, even in a CRLF document (confirmed against
    ``Builds/Imported build.xml``).  Restoring the literal form keeps the
    serialization byte-identical to the source file.
    """
    for raw, ref in _CONTROL_CHARS:
        data = data.replace(ref, raw)
    return data


class Document:
    """A parsed PoB2 XML document with byte-faithful serialization."""

    __slots__ = (
        "root",
        "path",
        "declaration",
        "prologue",
        "epilogue",
        "newline",
        "encoding",
        "original_bytes",
        "_dirty",
        "apos_texts",
    )

    def __init__(
        self,
        root: etree._Element,
        *,
        declaration: bytes = b"",
        prologue: bytes = b"",
        epilogue: bytes = b"",
        newline: bytes = b"\n",
        encoding: str = "UTF-8",
        original_bytes: Optional[bytes] = None,
        path: Optional[PathLike] = None,
        apos_texts: frozenset[str] = frozenset(),
    ) -> None:
        self.root = root
        self.path = Path(path) if path is not None else None
        self.declaration = declaration
        self.prologue = prologue
        self.epilogue = epilogue
        self.newline = newline
        self.encoding = encoding
        self.original_bytes = original_bytes
        self.apos_texts = apos_texts
        self._dirty = False

    # ------------------------------------------------------------------ parse
    @classmethod
    def from_bytes(cls, data: Union[bytes, str], path: Optional[PathLike] = None) -> "Document":
        if isinstance(data, str):
            data = data.encode("utf-8")
        if not data.strip():
            raise ParseError("empty document", path=str(path) if path else None)

        declaration = b""
        match = _DECL_RE.match(data)
        body = data
        if match:
            declaration = match.group(0).rstrip(b"\r\n")
            body = data[match.end():]

        try:
            marked_body, marks = _mark_text_apostrophes(body)
            root = etree.fromstring(
                _escape_invisibles_in_attributes(marked_body), parser=_parser()
            )
        except etree.XMLSyntaxError as exc:
            raise ParseError(
                str(exc.msg) if hasattr(exc, "msg") else str(exc),
                line=getattr(exc, "lineno", None),
                column=getattr(exc, "offset", None),
                path=str(path) if path else None,
            ) from exc

        if root.tag not in ROOT_TAGS:
            raise ParseError(
                f"unexpected root element <{root.tag}>, expected <PathOfBuilding2>",
                path=str(path) if path else None,
            )

        encoding = "UTF-8"
        enc_match = _ENCODING_RE.search(declaration)
        if enc_match:
            encoding = enc_match.group(1).decode("ascii", "replace")

        newline = b"\r\n" if b"\r\n" in body else b"\n"
        prologue, epilogue = _split_outside_root(body, root.tag)

        apos_texts: set[str] = set()
        if marks:
            for element in root.iter():
                for field in ("text", "tail"):
                    value = getattr(element, field, None)
                    if value and _APOS_MARK in value:
                        decoded = value.replace(_APOS_MARK, "'")
                        apos_texts.add(decoded)
                        setattr(element, field, decoded)

        return cls(
            root,
            declaration=declaration,
            prologue=prologue,
            epilogue=epilogue,
            newline=newline,
            encoding=encoding,
            original_bytes=data,
            path=path,
            apos_texts=frozenset(apos_texts),
        )

    @classmethod
    def from_file(cls, path: PathLike) -> "Document":
        p = Path(path)
        try:
            data = p.read_bytes()
        except FileNotFoundError as exc:
            raise ParseError("file not found", path=str(p)) from exc
        except OSError as exc:
            raise ParseError(f"cannot read file: {exc}", path=str(p)) from exc
        return cls.from_bytes(data, path=p)

    # ------------------------------------------------------------- navigation
    @property
    def root_tag(self) -> str:
        return str(self.root.tag)

    def sections(self, name: str) -> list[etree._Element]:
        """Return every top level element named *name*, in document order."""
        return [child for child in self.root if child.tag == name]

    def section(self, name: str) -> Optional[etree._Element]:
        for child in self.root:
            if child.tag == name:
                return child
        return None

    def iter_sections(self) -> Iterator[etree._Element]:
        for child in self.root:
            if isinstance(child.tag, str):
                yield child

    def ensure_section(self, name: str) -> etree._Element:
        """Return top level section *name*, creating it in canonical order."""
        existing = self.section(name)
        if existing is not None:
            return existing

        element = etree.Element(name)
        if name not in SECTION_ORDER:
            append_child(self.root, element)
        else:
            rank = SECTION_ORDER.index(name)
            inserted = False
            for child in self.root:
                if child.tag in SECTION_ORDER and SECTION_ORDER.index(child.tag) > rank:
                    child.addprevious(element)
                    element.tail = child.tail
                    inserted = True
                    break
            if not inserted:
                append_child(self.root, element)
        self.touch()
        return element

    # ------------------------------------------------------------------ edits
    def touch(self) -> None:
        self._dirty = True

    @property
    def dirty(self) -> bool:
        return self._dirty

    # ------------------------------------------------------------ serializing
    def to_bytes(self, force: bool = False) -> bytes:
        """Serialize the document.

        Returns the original bytes verbatim when nothing was modified and
        *force* is false, guaranteeing byte-identical round-trips.
        """
        if not force and not self._dirty and self.original_bytes is not None:
            return self.original_bytes

        restored: list[tuple[etree._Element, str, str]] = []
        if self.apos_texts:
            for element in self.root.iter():
                for field in ("text", "tail"):
                    value = getattr(element, field, None)
                    if value and "'" in value and value in self.apos_texts:
                        restored.append((element, field, value))
                        setattr(element, field, value.replace("'", _APOS_MARK))
        try:
            encoded = etree.tostring(self.root, encoding=self.encoding, xml_declaration=False)
        finally:
            for element, field, value in restored:
                setattr(element, field, value)
        encoded = encoded.replace(_APOS_MARK_BYTES, b"&apos;")
        encoded = _escape_apostrophes_in_attributes(encoded)
        if self.newline != b"\n":
            encoded = encoded.replace(b"\r\n", b"\n").replace(b"\n", self.newline)
        encoded = _restore_control_char_refs(encoded)

        chunks = [self.declaration + self.newline if self.declaration else b""]
        chunks.append(self.prologue)
        chunks.append(encoded)
        chunks.append(self.epilogue)
        return b"".join(chunks)

    def to_xml(self) -> str:
        return self.to_bytes().decode(self.encoding, "replace")

    # ------------------------------------------------------------------- save
    def write_atomic(
        self,
        path: Optional[PathLike] = None,
        *,
        backup: bool = False,
        atomic: bool = True,
    ) -> Path:
        target = Path(path) if path is not None else self.path
        if target is None:
            raise SaveError("no output path given and document has no source path")

        data = self.to_bytes()
        target.parent.mkdir(parents=True, exist_ok=True)

        if backup and target.exists():
            backup_path = target.with_suffix(target.suffix + ".bak")
            try:
                shutil.copy2(target, backup_path)
            except OSError as exc:
                raise SaveError(f"cannot create backup {backup_path}: {exc}") from exc

        try:
            if atomic:
                fd, tmp_name = tempfile.mkstemp(
                    prefix=target.name + ".", suffix=".tmp", dir=str(target.parent)
                )
                try:
                    with os.fdopen(fd, "wb") as handle:
                        handle.write(data)
                        handle.flush()
                        os.fsync(handle.fileno())
                    os.replace(tmp_name, target)
                except BaseException:
                    try:
                        os.unlink(tmp_name)
                    except OSError:
                        pass
                    raise
            else:
                target.write_bytes(data)
        except OSError as exc:
            raise SaveError(f"cannot write {target}: {exc}") from exc

        self.path = target
        self.original_bytes = data
        self._dirty = False
        return target


def _split_outside_root(body: bytes, root_tag: str) -> tuple[bytes, bytes]:
    """Split bytes before/after the root element (comments, PIs, whitespace)."""
    open_re = re.compile(rb"<" + re.escape(root_tag.encode()) + rb"[\s/>]")
    open_match = open_re.search(body)
    if not open_match:
        return b"", b""
    prologue = body[: open_match.start()]

    close_tag = b"</" + root_tag.encode() + b">"
    close_at = body.rfind(close_tag)
    if close_at == -1:
        return prologue, b""
    return prologue, body[close_at + len(close_tag):]


def set_attribute(element: etree._Element, name: str, value: object) -> None:
    """Set an attribute, preserving position of existing attributes.

    ``None`` removes the attribute.  Booleans are written as ``true``/``false``.
    """
    if value is None:
        element.attrib.pop(name, None)
        return
    if isinstance(value, bool):
        value = "true" if value else "false"
    element.set(name, str(value))


def set_text_block(element: etree._Element, text: str) -> None:
    """Set the text of a content element while keeping its indentation."""
    original = element.text or ""

    if "\n" in original:
        prefix = original[: original.find("\n") + 1]
        closing = original[original.rfind("\n"):] if original.rfind("\n") > 0 else "\n"
    else:
        prefix = "\n\t"
        closing = "\n"

    if not original.strip():
        # whitespace-only body such as "\n\t\t\n\t": keep its exact framing
        if "\n" in original[1:]:
            prefix = original[: original.find("\n") + 1]
            closing = original[original.rfind("\n"):]
    else:
        prefix = original[: len(original) - len(original.lstrip())]
        if "\n" not in prefix:
            prefix = "\n" + prefix
        closing = original[len(original.rstrip()):]
        if "\n" not in closing:
            closing = "\n" + prefix.rsplit("\n", 1)[-1]

    if not text:
        element.text = prefix + closing
        return

    line_indent = prefix.rsplit("\n", 1)[-1]
    body = ("\n" + line_indent).join(text.split("\n"))
    element.text = prefix + body + closing


def _whitespace(value: Optional[str]) -> bool:
    return bool(value) and not value.strip()


def _own_indent(element: etree._Element) -> str:
    """Whitespace (newline + tabs) that precedes *element* in the source."""
    parent = element.getparent()
    if parent is None:
        return ""
    previous = element.getprevious()
    candidate = previous.tail if previous is not None and _whitespace(previous.tail) else parent.text
    if _whitespace(candidate) and "\n" in candidate:
        return candidate
    return "\n"


def append_child(parent: etree._Element, child: etree._Element) -> etree._Element:
    """Append *child* mimicking the surrounding indentation style."""
    if len(parent):
        child_indent = parent.text if _whitespace(parent.text) else _own_indent(parent) + "\t"
        close_indent = parent[-1].tail if _whitespace(parent[-1].tail) else _own_indent(parent)
        parent[-1].tail = child_indent
    else:
        own = _own_indent(parent)
        child_indent = own + "\t" if own else "\n\t"
        close_indent = own or "\n"
        if parent.text is None:
            parent.text = child_indent
    child.tail = close_indent
    parent.append(child)
    return child


def insert_child_after(
    parent: etree._Element, child: etree._Element, reference: Optional[etree._Element]
) -> etree._Element:
    if reference is None:
        return append_child(parent, child)
    indent = reference.tail if _whitespace(reference.tail) else _own_indent(reference)
    child.tail = indent
    reference.addnext(child)
    return child


def require_section(document: Document, name: str) -> etree._Element:
    section = document.section(name)
    if section is None:
        raise EditError(f"document has no <{name}> section")
    return section
