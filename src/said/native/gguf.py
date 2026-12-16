"""Identify local Drama 3 layouts without reading the weight payload."""


def layout(path):
    try:
        with path.open("rb") as stream:
            return _layout(stream, path.stat().st_size)
    except (ValueError, OverflowError) as exc:
        raise ValueError("unknown_drama_model") from exc


def _layout(stream, size):
    limit = min(size, 128 << 20)

    def read(n):
        if n > limit - stream.tell():
            raise ValueError
        data = stream.read(n)
        if len(data) != n:
            raise ValueError
        return data

    def integer(n=4):
        return int.from_bytes(read(n), "little")

    def string():
        length = integer(8)
        if length > 4096:
            raise ValueError
        return read(length).decode("utf8")

    def skip(n):
        if n > limit - stream.tell():
            raise ValueError
        stream.seek(n, 1)

    if read(4) != b"GGUF" or integer() not in (2, 3):
        raise ValueError
    count, keys = integer(8), integer(8)
    if not 3 <= count <= 65536 or keys > 65536:
        raise ValueError
    meta = {}
    widths = {0:1, 1:1, 2:2, 3:2, 4:4, 5:4, 6:4, 7:1, 10:8, 11:8, 12:8}
    remaining = 2000000
    alignment = 32
    for _ in range(keys):
        key, kind = string(), integer()
        if key in meta:
            raise ValueError
        meta[key] = None
        if key in ("general.architecture", "audiocpp.model_spec.family"):
            if kind != 8:
                raise ValueError
            meta[key] = string()
        elif key == "general.alignment":
            alignment = integer()
            if kind != 4 or not 1 <= alignment <= 4096 or alignment & (alignment - 1):
                raise ValueError
        else:
            amount = 1
            if kind == 9:
                kind, amount = integer(), integer(8)
            remaining -= amount if kind == 8 else 0
            if remaining < 0:
                raise ValueError
            if kind == 8:
                for _ in range(amount):
                    skip(integer(8))
            elif kind in widths:
                skip(widths[kind] * amount)
            else:
                raise ValueError
    names = set()
    offsets = set()
    for _ in range(count):
        name, rank = string(), integer()
        if not name or name in names or not 1 <= rank <= 4:
            raise ValueError
        names.add(name)
        if any(not 0 < integer(8) <= 2**32 for _ in range(rank)):
            raise ValueError
        kind, offset = integer(), integer(8)
        if kind >= 256 or offset in offsets or offset % alignment:
            raise ValueError
        offsets.add(offset)
    start = (stream.tell() + alignment - 1) // alignment * alignment
    if start + max(offsets) >= size:
        raise ValueError
    arch = meta.get("general.architecture")
    if (arch == "audiocpp" and meta.get("audiocpp.model_spec.family") == "fish_drama3"
            and {"model_weights/model.language_model.embed_tokens.weight",
                 "model_weights/audio_decoder.codebook_embeddings.weight",
                 "codec_weights/decoder.model.0.conv.weight"} <= names):
        return "drama3-lowmem"
    if arch == "drama3" and {"token_embd", "ad.codebook_embd", "codec.dec.out_conv.weight"} <= names:
        return "speech.cpp"
    raise ValueError
