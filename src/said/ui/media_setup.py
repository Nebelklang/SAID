"""Shared, versioned media dependencies. Only the local UI owner installs."""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
from urllib.error import URLError
import venv
import zipfile

from said import voice_lava, voice_moss
from said.core.model_readiness import Artifact, _install_snapshot
from said.core.jobs import project_lock

LAVA = "https://github.com/Topping1/LavaSRcpp/releases/download/Alpha-v.01/"
MOSS = "https://huggingface.co/alibabasglab/MossFormer2_SR_48K/resolve/39eb1f25ea84f5e0315ade9ac0070fff216fc690/"
TOOLS = {
    "ffmpeg.exe":"ed8f66cb877087a96f5bbb40a2944f0e764f2ad8870d5cb647360d912e62bc07",
    "ffprobe.exe":"df0199f606faa88e9ad192732a7c3987acfb647663534c297772e17730611a08",
    "LICENSE":"8ceb4b9ee5adedde47b31e975c1d90c73ad27b6b165a1dcd80c7c545eb65b903",
}
FILES = {
    "lava":[Artifact(n,s,h,LAVA+n) for (n,h),s in zip(voice_lava.WEIGHTS.items(),(190195,51773440,7484,4263936),strict=True)],
    "moss":[Artifact(f"last_best_checkpoint_{k}.pt",s,voice_moss.WEIGHTS[k],MOSS+f"last_best_checkpoint_{k}.pt")
            for k,s in (("m",218471889),("g",220712702))],
    "media":[Artifact("tools.zip",119467219,"b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd",
                      "https://github.com/GyanD/codexffmpeg/releases/download/9.1/ffmpeg-9.1-essentials_build.zip")],
}


def verify(path, digest):
    with path.open("rb") as stream:
        if hashlib.file_digest(stream,"sha256").hexdigest()!=digest:
            raise ValueError("checksum")


def tools(root, archive):
    target=root/"ffmpeg-9.1"
    if not target.exists():
        verify(archive,FILES["media"][0].sha256)
        with tempfile.TemporaryDirectory(dir=root) as tmp, zipfile.ZipFile(archive) as z:
            folder=Path(tmp)/"tools"
            folder.mkdir()
            for name,digest in TOOLS.items():
                member="ffmpeg-9.1-essentials_build/"+("bin/" if name.endswith(".exe") else "")+name
                with z.open(member) as source, (folder/name).open("xb") as out:
                    shutil.copyfileobj(source,out)
                verify(folder/name,digest)
            folder.rename(target)
    for name,digest in TOOLS.items():
        verify(target/name,digest)
    location=str(target)
    if location not in os.get_exec_path():
        os.environ["PATH"]=location+os.pathsep+os.environ.get("PATH","")


def moss_python(root):
    folder=root/"clearvoice-0.1.2-cpu"
    python=folder/"Scripts/python.exe"
    ready=folder/"ready"
    if not ready.exists():
        venv.create(folder,with_pip=True)
        def run(*cmd):
            subprocess.run([str(python),"-I","-B",*cmd],stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=1800,check=True,
                           creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        pip=("-m","pip","--isolated","install","--disable-pip-version-check","--no-input")
        run(*pip,"--index-url","https://download.pytorch.org/whl/cpu",
            "torch==2.5.1+cpu","torchaudio==2.5.1+cpu","torchvision==0.20.1+cpu")
        run(*pip,"setuptools>=70,<81","clearvoice==0.1.2","numpy==1.26.4")
        run("-m","pip","check")
        run("-c","from clearvoice.models.mossformer2_sr.mossformer2_sr_wrapper import MossFormer2_SR_48K; "
            "from clearvoice.utils.decode import decode_one_audio_mossformer2_sr_48k")
        ready.touch()
    return python


class MediaSetup:
    def __init__(self, base):
        self.root=base/"media-runtime"
        self.lock=threading.Condition()
        self.pending=[]
        self.progress={}
        self.thread=None
        self.closing=False
        self.states={}
        self.online=os.getenv("SAID_OFFLINE")!="1"
        for key in FILES:
            present={"lava":voice_lava.configured,"moss":voice_moss.configured,
                     "media":lambda:all(shutil.which(x) for x in ("ffmpeg","ffprobe"))}[key]()
            self.states[key]="ready" if present else "missing"

    def start(self):
        for key in FILES:
            if self.states[key]=="ready":
                continue
            if (self.root/(key+"-1")/"said-install.json").is_file() or (
                    key=="media" and (self.root/"ffmpeg-9.1").exists()):
                self.enqueue(key,local=True)
            elif key!="moss" and self.online and os.getenv("SAID_AUTO_MEDIA")=="1":
                self.enqueue(key)

    def enqueue(self,key,local=False):
        with self.lock:
            if not local and not self.online:
                return
            if self.closing or self.states[key] in ("ready","queued","installing"):
                return
            self.pending.append((key,local))
            self.progress.pop(key,None)
            self.states[key]="queued"
            if self.thread is None:
                self.thread=threading.Thread(target=self.worker,name="media-setup",daemon=False)
                self.thread.start()

    def worker(self):
        while True:
            with self.lock:
                if self.closing or not self.pending:
                    self.thread=None
                    return
                key,local=self.pending.pop(0)
                self.states[key]="installing"
            try:
                for delay in (1,3,None):
                    try:
                        self.install(key,local)
                        break
                    except (URLError, ConnectionError, TimeoutError):
                        if not delay or local or self.closing:
                            raise
                        with self.lock:
                            if self.lock.wait_for(lambda:self.closing,delay):
                                raise RuntimeError("closing")
                result="ready"
            except Exception:
                result="failed"
            with self.lock:
                self.states[key]=result
                self.lock.notify_all()

    def wait_lava(self):
        with self.lock:
            self.lock.wait_for(lambda:self.states["lava"] not in ("queued","installing") or self.closing)

    def queue_font(self, family):
        from said.game import print_fonts
        if not isinstance(family, str) or family not in print_fonts.CATALOG:
            raise ValueError("Unknown font")
        key = "font:" + family
        with self.lock:
            if self.closing or not self.online:
                raise RuntimeError("Unavailable")
            if self.states.get(key) not in ("queued", "installing"):
                self.states[key] = "missing"
                self.enqueue(key)

    def install(self,key,local):
        if key.startswith("font:"):
            from said.game import print_fonts
            print_fonts.install(key[5:], cancelled=lambda: self.closing)
            return
        self.root.mkdir(parents=True,exist_ok=True)
        if self.root.resolve()!=self.root:
            raise ValueError("destination")
        total=sum(item.size for item in FILES[key])
        def progress(done):
            with self.lock:
                if self.closing:
                    raise RuntimeError("download_interrupted")
                self.progress[key]=int(100*done/total)
        with project_lock(self.root,"media-setup",write_status=False):
            folder=self.root/(key+"-1")
            if key=="media" and (self.root/"ffmpeg-9.1").exists():
                return tools(self.root,None)
            if key=="lava":
                import onnxruntime
            if not local and not folder.exists():
                _install_snapshot(self.root,folder.name,FILES[key],{"id":key,"version":1},"media",progress)
            if key=="media":
                archive=folder/"tools.zip"
                tools(self.root,archive)
                archive.unlink(missing_ok=True)
                return
            for f in FILES[key]:
                verify(folder/f.filename,f.sha256)
            if key=="lava":
                os.environ["SAID_LAVASR_MODEL"]=str(folder)
            else:
                if local and not (self.root/"clearvoice-0.1.2-cpu/ready").is_file():
                    raise ValueError("runtime")
                with self.lock:
                    self.progress[key]="runtime"
                python=moss_python(self.root)
                if not python.is_file():
                    raise ValueError("runtime")
                os.environ.update(SAID_MOSS_PYTHON=str(python),SAID_MOSS_MODEL=str(folder))

    def close(self):
        with self.lock:
            self.closing=True
            self.lock.notify_all()
            thread=self.thread
        if thread:
            thread.join()
