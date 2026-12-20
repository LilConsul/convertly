"""Brand detection for ISO Base Media File Format containers."""

_FTYP_HEADER_SIZE = 12  # box size (4) + "ftyp" (4) + major brand (4)
_AVIF_BRANDS = {b"avif", b"avis"}
_HEIF_BRANDS = {b"mif1", b"msf1"}
_HEIC_BRANDS = {b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"hevm", b"hevs"}


def ftyp_brands(head: bytes) -> list[bytes]:
    """The major brand followed by compatible brands, or [] without an ftyp header."""
    if head[4:8] != b"ftyp" or len(head) < _FTYP_HEADER_SIZE:
        return []
    size = min(int.from_bytes(head[:4], "big"), len(head))
    return [head[8:12]] + [head[i : i + 4] for i in range(16, size - 3, 4)]


def image_format(brands: list[bytes]) -> str | None:
    """The raster format of the container, if its major brand identifies it as an image."""
    if not brands:
        return None
    major = brands[0]
    if major in _AVIF_BRANDS or (major in _HEIF_BRANDS and not _AVIF_BRANDS.isdisjoint(brands)):
        return "avif"
    if major in _HEIC_BRANDS or major in _HEIF_BRANDS:
        return "heic"
    return None
