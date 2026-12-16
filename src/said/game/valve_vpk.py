"""Valve VPK v1/2 directories and a single-file Source v1 audio overlay."""
import struct
import zlib

from said.core.pack_catalog import plain_path, safe_relative_path
from said.game.disc import stamp

MAGIC = b"\x34\x12\xaa\x55"
INLINE = 0x7fff


def directory(stream):
    magic, version, length = struct.unpack("<4sII",stream.read(12))
    if magic != MAGIC or version not in (1,2) or not 1 <= length <= 64 << 20:
        raise ValueError("Invalid VPK")
    size = struct.unpack("<4I",stream.read(16))[0] if version == 2 else None
    tree = stream.read(length)
    if len(tree) != length:
        raise ValueError("Truncated VPK")
    base, pos, count = stream.tell(), 0, 0

    def text():
        nonlocal pos
        end = tree.index(b"\0",pos,pos+1025)
        value = tree[pos:end].decode("utf8")
        pos = end+1
        return value

    while ext := text():
        while folder := text():
            while stem := text():
                crc, preload, part, offset, n, stop = struct.unpack_from("<IHHIIH",tree,pos)
                pos += 18
                count += 1
                if stop != 65535 or pos+preload > length or count > 500000:
                    raise ValueError("Invalid VPK entry")
                name = ("" if folder==" " else folder+"/")+stem+"."+ext
                if part==INLINE:
                    if size is not None and offset+n > size:
                        raise ValueError("VPK data outside payload")
                    offset += base
                yield count, name, part, offset, n, base-length+pos, preload, crc
                pos += preload
    if pos != length:
        raise ValueError("Unexpected VPK tree data")


def sounds(path, extensions, limit):
    siblings = {}
    with path.open("rb") as stream:
        for i,name,part,offset,n,pos,preload,crc in directory(stream):
            if (not 0 < n+preload <= limit or not safe_relative_path(name)
                    or "."+name.rsplit(".",1)[-1].lower() not in extensions):
                continue
            if part not in siblings:
                if part==INLINE:
                    target = path
                elif path.stem.lower().endswith("_dir") and part<=999:
                    target = path.with_name(path.stem[:-4]+f"_{part:03d}.vpk")
                else:
                    continue
                try:
                    siblings[part]=(target,stamp(plain_path(target)))
                except (ValueError,OSError):
                    siblings[part]=None
            pair = siblings[part]
            if n and (pair is None or offset+n > pair[1][2]):
                continue
            yield i,name,n+preload,("Valve",pair,offset,n,pos,preload,crc)


def read(path, ref):
    _,pair,offset,n,pos,preload,crc = ref
    with path.open("rb") as f:
        f.seek(pos)
        data = f.read(preload)
    if n:
        from said.game.disc import source
        with source(*pair) as (f,_,_):
            f.seek(offset)
            data += f.read(n)
    if len(data)!=preload+n or zlib.crc32(data)!=crc:
        raise ValueError("Changed VPK member")
    return data


def pack(name,data):
    if not safe_relative_path(name) or not name.startswith("sound/") or not name.endswith(".wav"):
        raise ValueError("target")
    folder, base = name.rsplit("/",1)
    tree = b"wav\0"+folder.encode()+b"\0"+base[:-4].encode()+b"\0"
    tree += struct.pack("<IHHIIH",zlib.crc32(data),0,INLINE,0,len(data),65535)+bytes(3)
    return struct.pack("<4sII",MAGIC,1,len(tree))+tree+data
