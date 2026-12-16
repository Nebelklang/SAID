"""Optional, revision-pinned lettering. No network access on document open."""
from pathlib import Path
from hashlib import sha256
from functools import lru_cache

REVISION = "214da10a99e5a6d390cb7465c4bd217f4d3f41ce"
CATALOG = {
    "bangers-regular": ('Bangers-Regular.ttf', '4160a7311de9342674cce9160cde9fcbb30f48190397d86ff1b70b455af65824', '630dd5a307c0657b094d324e069b390edf90182fe5003639e06c02a0e5769af7'),
    "comicneue-bold": ('ComicNeue-Bold.ttf', '3e7e5fccfd7e0788f317b43312151c1bd5cf058c9697a8d83eac3939050bd61e', '7c38a22e5878e60fe423360553e63dd7be23d29f1f60336034935dbfc96e8320'),
    "kalam-bold": ('Kalam-Bold.ttf', '2f6576601db015d4f6c08678120277fc8510b98c06e932ce7a6a9cbff4cbdded', 'f62ef357d3a1c3d27edd35a6e1ba350e8a8d13499797964eeadefbf0b3b15d1f'),
    "kalam-regular": ('Kalam-Regular.ttf', '57cecb63d4608019371954274ae1d8c397764debd5b19d4a33c1efa4dc923c0b', 'f62ef357d3a1c3d27edd35a6e1ba350e8a8d13499797964eeadefbf0b3b15d1f'),
    "mali-medium": ('Mali-Medium.ttf', 'aa3320845e281de05d7076aed9be5a09df4bf11e6c46165027a0b57a0c8f5dc9', 'bc1175730d609233043cde47e48f69831f012e85537c5ec1a2cf4836757c1540'),
    "nanumpenscript-regular": ('NanumPenScript-Regular.ttf', '6f0d1ab29c7894010dc88831fb7a0a51edb79136e450344183de5b1a8b52bd43', 'eeacf16032901d0ed0456876ec77b8f0fda6b3fecec7d972f8543eb602e6c30f'),
    "pangolin-regular": ('Pangolin-Regular.ttf', 'cf4f0a46704c7859d4943320fce6c6d06cc7dc450ef971c3676ef36f9f482299', 'b4fc1d55ce610f255c5712f8169543f9610536d002deb99bbc99bfbba9f8a560'),
    "yomogi-regular": ('Yomogi-Regular.ttf', 'ec280f473a03187292905618f24fdb08a6dcbf8620b52637e3b589fe745259b9', 'bc0330d5973ab1f200553f51b4cb4ef11b81187fdcd0249f7f83992726c02a48'),
}


SIZES = {'bangers-regular': 97627, 'comicneue-bold': 60106, 'kalam-bold': 465269, 'kalam-regular': 431733, 'mali-medium': 117261, 'nanumpenscript-regular': 3206198, 'pangolin-regular': 597797, 'yomogi-regular': 4050313}


def options():
    return {key: {"name": file[:-4].replace("-", " "), "bytes": SIZES[key]}
            for key, (file, _, _) in CATALOG.items()}


def directory():
    return Path.home() / ".said" / "fonts" / REVISION


@lru_cache(maxsize=32)
def _verified(path, digest, stamp):
    return sha256(path.read_bytes()).hexdigest() == digest


def resolve(key):
    name, digest, license_hash = CATALOG[key]
    folder = directory()
    for filename, expected in ((name, digest), (name + ".OFL.txt", license_hash)):
        path = folder / filename
        stat = path.stat()
        if stat.st_size > 16_000_000 or not _verified(path, expected, (stat.st_mtime_ns, stat.st_size, stat.st_ino)):
            raise OSError("Lettering file failed verification")
    return str(folder / name)


def installed():
    result = {}
    for key, (name, _, _) in CATALOG.items():
        try:
            resolve(key)
        except OSError:
            continue
        result[key] = name[:-4].replace("-", " ")
    return result


def conflict(key):
    name, digest, license_hash = CATALOG[key]
    folder = directory()
    for filename, expected in ((name, digest), (name + ".OFL.txt", license_hash)):
        path = folder / filename
        if path.exists() and (path.stat().st_size > 16_000_000 or sha256(path.read_bytes()).hexdigest() != expected):
            return True
    return False


def install(key, *, cancelled=lambda: False):
    from urllib.request import urlopen
    from tempfile import NamedTemporaryFile

    import os
    if os.getenv("SAID_OFFLINE") == "1":
        raise RuntimeError("Offline mode")
    name, digest, license_hash = CATALOG[key]
    family = name.split("-")[0].lower()
    folder = directory()
    if conflict(key):
        raise OSError("Existing lettering file differs")
    folder.mkdir(parents=True, exist_ok=True)
    for remote, local, expected in (("OFL.txt", name + ".OFL.txt", license_hash), (name, name, digest)):
        path = folder / local
        if path.exists():
            if path.stat().st_size > 16_000_000 or sha256(path.read_bytes()).hexdigest() != expected:
                raise OSError("Existing lettering file differs")
            continue
        if cancelled():
            raise RuntimeError("Closing")
        url = f"https://raw.githubusercontent.com/google/fonts/{REVISION}/ofl/{family}/{remote}"
        with urlopen(url, timeout=30) as response:
            data = response.read(16_000_001)
        if sha256(data).hexdigest() != expected:
            raise OSError("Unexpected lettering download")
        with NamedTemporaryFile(dir=folder, delete=False) as handle:
            tmp = Path(handle.name)
            try:
                handle.write(data)
                handle.close()
                path.hardlink_to(tmp)
            finally:
                handle.close()
                tmp.unlink(missing_ok=True)
    resolve(key)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Install optional Google Fonts with OFL notices")
    parser.add_argument("families", nargs="+", choices=sorted(CATALOG))
    for item in parser.parse_args().families:
        install(item)
        print(item)
