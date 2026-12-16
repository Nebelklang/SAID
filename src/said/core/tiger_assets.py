"""Verified dialogue assets for the existing resumable model queue."""
from pathlib import Path
import io
import os
import zipfile

from ..game import tiger_worker
from .jobs import atomic_new
from .pack_catalog import plain_path

REV = "b7a59560bbca10febbcd46fb01600f868e587f57"
CODE = "9f18d4a10a7137e1ce8052cfb62215179f1287b6"
SOURCES = (
    ("LICENSE",1072,"edc64d62aa021be7612337d2ced140375f52e4fd064b2f9cf6e656913d01bfa6"),
    ("models/tiger.py",23531,"a90ec403c5c024a1c6722a5143e0bd37bb642edec0e1506787ea212a65b287fe"),
    ("models/tiger_dnr.py",30378,"89605593bdfc05669e70f2b8647514077197f9870d32b5dd745913f6e03b50e0"),
    ("layers/activations.py",1283,"bc3707fd81e8783007b1dfe7fd23f9cdde5fc5c087028a62e7c1415e70d3cfc1"),
    ("layers/normalizations.py",6228,"5d8305d3b45afde0ff635fd7ebd3fa31a92ff6047ed610a19b9090896cba73b9"),
)


def preset():
    folder, config, weights = tiger_worker.PINS["tiger-dnr"]
    files = [dict(filename=name, size=size, sha256=digest,
                  url=f"https://huggingface.co/JusperLee/TIGER-DnR/resolve/{REV}/{name}")
             for name,size,digest in (("config.json",250,config),("model.safetensors",17130568,weights))]
    for name,size,digest in SOURCES:
        rel = name if name=="LICENSE" else "look2hear/"+name
        files.append(dict(filename=Path(name).name, size=size, sha256=digest,
                          url=f"https://raw.githubusercontent.com/JusperLee/TIGER/{CODE}/{rel}"))
    return dict(id="tiger-dnr",folder=folder,revision=REV,files=files)


def install(parent, progress):
    from .model_readiness import Artifact, _install_snapshot
    pin=preset()
    return _install_snapshot(parent,pin["folder"],[Artifact(**f) for f in pin["files"]],pin,"tiger",progress)


def runtime(root):
    # Rebuild the exact worker archive without importing any downloaded source.
    from hashlib import sha256
    target=root/"tiger-runtime.zip"
    if not os.path.lexists(target):
        buf=io.BytesIO()
        with zipfile.ZipFile(buf,"w") as archive:
            def add(name,data):
                info=zipfile.ZipInfo("said_tiger/"+name)
                info.create_system=0
                archive.writestr(info,data)
            for name in ("","models/","layers/"):
                add(name+"__init__.py",b"")
            for name,size,digest in SOURCES:
                path=root/"DnR"/Path(name).name
                if plain_path(path).st_size!=size:
                    raise ValueError("Invalid runtime source")
                add(name,tiger_worker.checked(path,digest))
                if name=="LICENSE":
                    add("UPSTREAM.txt",f"https://github.com/JusperLee/TIGER/tree/{CODE}\nFour model/layer sources unchanged. Local minimal nn.Module base without repository access.\n")
            add("models/base_model.py","from torch import nn\nclass BaseModel(nn.Module):\n    def __init__(self, sample_rate):\n        super().__init__()\n        self.sample_rate = sample_rate\n")
        data=buf.getvalue()
        if sha256(data).hexdigest()!=tiger_worker.RUNTIME:
            raise ValueError("Unexpected TIGER archive")
        try:
            atomic_new(target,lambda tmp:tmp.write_bytes(data))
        except FileExistsError:
            pass
    plain_path(target)
    tiger_worker.inputs(root,"tiger-dnr")
