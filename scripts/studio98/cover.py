"""Canonicalize iTunes artwork and audiobook kind without remuxing media."""
import hashlib
import io
import json
import mmap
import os
import struct
import tempfile
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageOps

MAX_IMAGE = 32 * 1024**2
MAX_MOOV = 128 * 1024**2


@dataclass(frozen=True)
class Atom:
    kind: bytes
    start: int
    payload: int
    end: int
    open_ended: bool = False


def atoms(content, start=0, end=None):
    """Read bounded atom spans from one ISO Base Media File Format level."""
    end = len(content) if end is None else end
    while start < end:
        if end - start < 8:
            raise ValueError("Incomplete MP4 box header")
        size, kind = struct.unpack_from(">I4s", content, start)
        header = 8
        open_ended = size == 0
        if open_ended:
            size = end - start
        elif size == 1:
            if end - start < 16:
                raise ValueError("Incomplete extended MP4 box header")
            size = struct.unpack_from(">Q", content, start + 8)[0]
            header = 16
        if kind == b"uuid":
            header += 16
        if size < header or start + size > end:
            raise ValueError(f"Invalid MP4 box size for {kind!r}")
        yield Atom(kind, start, start + header, start + size, open_ended)
        start += size


def box(kind, payload):
    return struct.pack(">I4s", 8 + len(payload), kind) + payload


def find(content, kind, start=0):
    children = list(atoms(content, start))
    if any(span.open_ended for span in children):
        raise ValueError("Open-ended movie metadata boxes are unsupported")
    individual = [span for span in children if span.kind == kind]
    if len(individual) > 1:
        raise ValueError(f"Ambiguous duplicate metadata container {kind!r}")
    return individual[0] if individual else None


def substitute(content, previous, binary):
    if previous is None:
        return content + binary
    return content[:previous.start] + binary + content[previous.end:]


def image_for_cover(binary):
    if not binary or len(binary) > MAX_IMAGE:
        raise ValueError("Cover must be between 1 byte and 32 MiB")
    with Image.open(io.BytesIO(binary)) as image:
        if getattr(image, "n_frames", 1) != 1 or image.width * image.height > 24_000_000:
            raise ValueError("Cover must be a single image of at most 24 megapixels")
        if image.format in ("JPEG", "PNG"):
            kind = 13 if image.format == "JPEG" else 14
            image.verify()
            return kind, binary
        raster = ImageOps.exif_transpose(image)
        if raster.mode not in ("RGB", "RGBA", "L", "LA", "P", "I;16"):
            raster = raster.convert("RGBA" if "A" in raster.getbands() else "RGB")
        encoded = io.BytesIO()
        raster.save(encoded, format="PNG")
        if encoded.tell() > MAX_IMAGE:
            raise ValueError("Normalized PNG cover exceeds 32 MiB")
        return 14, encoded.getvalue()


def data_box(kind, data):
    return box(b"data", struct.pack(">II", kind, 0) + data)


def update_metadata(movie, explicit, *, author=None):
    if find(movie, b"cmov") or find(movie, b"mvex"):
        raise ValueError("Compressed or fragmented movie metadata is unsupported")
    user_atom = find(movie, b"udta")
    user = movie[user_atom.payload:user_atom.end] if user_atom else b""
    meta_atom = find(user, b"meta")
    # FullBox prefix plus iTunes metadata handler. Preserve the existing
    # handler when the file already declares a compatible metadata namespace.
    meta = user[meta_atom.payload:meta_atom.end] if meta_atom else (
        bytes(4) + box(b"hdlr", bytes(8) + b"mdirappl" + bytes(9))
    )
    if len(meta) < 4:
        raise ValueError("Incomplete metadata FullBox")
    handler = find(meta, b"hdlr", 4)
    if handler and meta[handler.payload + 8:handler.payload + 12] != b"mdir":
        raise ValueError("Expected an iTunes item-list metadata namespace")
    list_atom = find(meta, b"ilst", 4)
    items = meta[list_atom.payload:list_atom.end] if list_atom else b""
    previous_cover = find(items, b"covr")
    existing = None
    if explicit is None and previous_cover is not None:
        entries = [item for item in atoms(items, previous_cover.payload, previous_cover.end)
                   if item.kind == b"data"]
        if not entries or entries[0].end - entries[0].payload < 8:
            raise ValueError("Malformed embedded artwork. Supply --cover to replace it.")
        existing = items[entries[0].payload + 8:entries[0].end]
    artwork = image_for_cover(explicit if explicit is not None else existing) if (
        explicit is not None or existing is not None) else None
    if artwork:
        items = substitute(items, previous_cover, box(b"covr", data_box(*artwork)))
    items = substitute(items, find(items, b"stik"), box(b"stik", data_box(21, b"\x02")))
    meta = substitute(meta, list_atom, box(b"ilst", items))
    user = substitute(user, meta_atom, box(b"meta", meta))
    movie = substitute(movie, user_atom, box(b"udta", user))
    if author is None:
        return movie, artwork
    encoded = author.encode("utf-8")
    if not encoded or len(encoded) > 65535:
        raise ValueError("Invalid QuickTime author length")
    # Keep the iTunes artwork metadata and the Apple QuickTime namespace side by side.
    if find(movie, b"meta") is not None:
        raise ValueError("Refusing to overwrite existing movie-level QuickTime metadata")
    qt_key = b"com.apple.quicktime.author"
    qt_meta = bytes(4) + box(b"hdlr", bytes(8)+b"mdta"+bytes(13))
    qt_meta += box(b"keys", bytes(4)+struct.pack(">I",1)+box(b"mdta",qt_key))
    qt_meta += box(b"ilst",box(struct.pack(">I",1),data_box(1,encoded)))
    return movie+box(b"meta",qt_meta), artwork



def copy_range(output, source, start, end):
    for offset in range(start, end, 1024**2):
        output.write(source[offset:min(end, offset + 1024**2)])


def write_free(output, size):
    """Retire the old moov while keeping every existing media offset fixed."""
    output.write(struct.pack(">I4s", size, b"free"))
    remaining = size - 8
    blank = bytes(min(remaining, 1024**2))
    while remaining:
        n = min(remaining, len(blank))
        output.write(blank[:n])
        remaining -= n


def repair_cover(source: Path, destination: Path, cover: Path | None = None, *, author=None) -> dict:
    """Write a new file beside the requested destination atomically, without overwrite."""
    source, destination = Path(source), Path(destination)
    if destination.exists() or destination.is_symlink() or source.resolve() == destination.resolve():
        raise FileExistsError(destination)
    if cover is not None:
        with Path(cover).open("rb") as stream:
            explicit = stream.read(MAX_IMAGE + 1)
    else:
        explicit = None
    partial = None
    try:
        with source.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as media:
            top = list(atoms(media))
            movies = [span for span in top if span.kind == b"moov"]
            if len(movies) != 1 or not any(span.kind == b"mdat" for span in top):
                raise ValueError("Expected one moov and at least one mdat")
            if any(span.kind in (b"moof", b"mfra", b"sidx", b"ssix") or span.open_ended for span in top):
                raise ValueError("Fragmented, indexed, or open-ended MP4 files are unsupported")
            old = movies[0]
            if old.end - old.start > MAX_MOOV:
                raise ValueError("Movie metadata exceeds 128 MiB")
            payload = media[old.payload:old.end]
            updated, artwork = update_metadata(payload, explicit, author=author)
            changed = payload != updated
            with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".cover-", delete=False) as out:
                partial = Path(out.name)
                if changed:
                    copy_range(out, media, 0, old.start)
                    write_free(out, old.end - old.start)
                    copy_range(out, media, old.end, len(media))
                    out.write(box(b"moov", updated))
                else:
                    copy_range(out, media, 0, len(media))
                out.flush()
                os.fsync(out.fileno())
        os.link(partial, destination)
    finally:
        if partial is not None:
            partial.unlink(missing_ok=True)
    return {"output": str(destination), "changed": changed, "media_kind": 2,
            "cover_format": {13:"jpeg", 14:"png"}[artwork[0]] if artwork else None,
            "cover_sha256": hashlib.sha256(artwork[1]).hexdigest() if artwork else None,
            "same_media_offsets": True, "movie_metadata_at_end": changed or old == top[-1]}


