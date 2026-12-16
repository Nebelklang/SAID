"""First start and repair for a local Windows user. No elevated access."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import secrets
import subprocess
import sys
import venv


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--original",action="store_true")
    parser.add_argument("--repair",action="store_true")
    parser.add_argument("--check",action="store_true")
    parser.add_argument("--offline",action="store_true")
    parser.add_argument("--no-open",action="store_true")
    parser.add_argument("--features",choices=["text","speech","studio"])
    args=parser.parse_args()
    if sys.version_info[:2] != (3,12):
        raise SystemExit("Install 64-bit Python 3.12 with pip and venv, then restart.")
    root=Path(__file__).resolve().parent
    os.chdir(root)
    wheels=root/"wheelhouse"
    stamp=hashlib.sha256((root/"MANIFEST.sha256").read_bytes()).hexdigest()[:16]
    base=Path(os.environ["LOCALAPPDATA"])/"SAID-Runtime"/stamp
    active=base/"current.txt"
    def launch(name):
        if not name.startswith("release-") or not name[8:].replace("_","").isalnum():
            raise SystemExit("Invalid installation. Use --original.")
        entry=base/name/"setup_said.py"
        if entry.resolve()!=entry or not entry.is_file():
            raise SystemExit("Missing installation. Use --original.")
        manifest=entry.parent/"MANIFEST.sha256"
        receipt=base/(name+".sha256")
        if receipt.exists():
            if hashlib.sha256(manifest.read_bytes()).hexdigest()!=receipt.read_text(encoding="ascii"):
                raise SystemExit("Changed manifest. Use --original.")
            for row in manifest.read_text(encoding="utf-8").splitlines():
                path=entry.parent/row[66:]
                if (path.resolve()!=path or not path.is_relative_to(entry.parent)
                        or hashlib.sha256(path.read_bytes()).hexdigest()!=row[:64]):
                    raise SystemExit("Changed installation. Use --original.")
        rollback=base/("back-"+secrets.token_hex(16))
        child=dict(os.environ,SAID_SETUP_BACK=str(rollback))
        subprocess.run([sys.executable,"-I","-B",str(entry),*sys.argv[1:]],check=True,env=child)
        if rollback.exists():
            if rollback.read_text(encoding="ascii")!=name or active.read_text(encoding="ascii")!=name:
                raise SystemExit("Installation changed. Restart SAID.")
            active.replace(base/("previous-"+secrets.token_hex(16)))
            rollback.unlink()
            return main()
    if active.exists() and not args.original and not args.check:
        return launch(active.read_text(encoding="ascii"))
    selection=base/"features.txt"
    features=args.features or (selection.read_text().strip() if selection.exists() else None)
    if not features:
        print("1. Text and review   2. Speech recognition   3. Speech, images and audio")
        features={"1":"text","2":"speech","3":"studio"}.get(input("Choose 1, 2 or 3: ").strip())
    extras={"text":"","speech":"[speech]","studio":"[speech,audio,texture,print-reader,print-translation,print-psd,video-search]"}
    if features not in extras:
        raise SystemExit("Choose an installation type first.")
    if features!="text":
        import ctypes
        try:
            ctypes.WinDLL("msvcp140.dll")
        except OSError:
            raise SystemExit("Speech needs Microsoft Visual C++ v14 x64. Install the signed Microsoft runtime "
                             "from https://aka.ms/vc14/vc_redist.x64.exe and restart setup. "
                             "Offline: transfer the installer separately. Text mode works without it.")
    folder=base/features
    python=folder/"Scripts/python.exe"
    ready=folder/"ready"
    env=dict(os.environ,PYTHONNOUSERSITE="1",PYTHONDONTWRITEBYTECODE="1")
    env.pop("PYTHONPATH",None)
    online=not args.offline and not wheels.is_dir()
    env["SAID_AUTO_MEDIA"]="1" if online and features=="studio" else "0"
    env["SAID_OFFLINE"]="0" if online else "1"
    env["PATH"]=os.pathsep.join((str(root/"tools"),str(python.parent),env["PATH"]))
    def run(*cmd):
        subprocess.run([str(python),"-I","-B","-m",*cmd],env=env,check=True)
    if not ready.exists() or not python.exists() or args.repair:
        offline=args.offline or wheels.is_dir()
        if offline and not wheels.is_dir():
            raise SystemExit("Offline setup needs the wheelhouse folder. See docs/install.md.")
        if online and features=="studio":
            print("Studio starts with LavaSR v2 and FFmpeg/FFprobe if missing (up to 176 MB extra). MOSS is optional.")
        if not offline and env.pop("SAID_SETUP_APPROVED",None)!="1" and input("Download dependencies? [y/N] ").strip().lower()!="y":
            raise SystemExit("Setup cancelled. No download started.")
        if not python.exists():
            venv.create(folder,with_pip=True)
        pip=["pip","--isolated","install","--disable-pip-version-check","--only-binary=:all:"]
        if offline:
            pip.extend(["--no-index","--find-links",str(wheels)])
        if args.repair:
            ready.unlink(missing_ok=True)
            pip.append("--force-reinstall")
        run(*pip,"setuptools>=70,<81","wheel")
        run(*pip,"--no-build-isolation","."+extras[features],"cryptography","certifi")
    if not ready.exists() or args.check:
        run("pip","check")
        run("said","agent","check")
        if features!="text":
            modules="import faster_whisper, ctranslate2, numpy"
            if features=="studio":
                modules+=", PIL, cv2, onnxruntime, scipy, soundfile, tinycss2, psd_tools, yt_dlp"
            if subprocess.run([str(python),"-I","-c",modules],env=env).returncode:
                raise SystemExit("A required library could not load. Check the Microsoft C++ runtime, then run --repair.")
        ready.touch()
    selection.write_text(features)
    for name in ("ffmpeg","ffprobe"):
        if env["SAID_AUTO_MEDIA"]!="1" and not shutil.which(name,path=env["PATH"]):
            print(name+" missing. For media input place it in tools or add it to PATH.",flush=True)
    if not args.check:
        # A fresh Windows profile can have a partially populated root store.
        # Python adds these roots to Windows trust. Respect explicit site policy.
        roots=folder/"Lib/site-packages/certifi/cacert.pem"
        if roots.is_file():
            env.setdefault("SSL_CERT_FILE",str(roots))
        signal=base/("next-"+secrets.token_hex(16))
        if not args.offline and not args.original and not wheels.is_dir():
            env.update(SAID_SETUP_HOME=str(base),SAID_SETUP_SOURCE=str(root),SAID_SETUP_PYTHON=sys.executable,
                       SAID_SETUP_FEATURES=features,SAID_SETUP_SIGNAL=signal.name)
        run("said","ui","serve",*(["--no-open"] if args.no_open else []))
        if signal.exists():
            name=signal.read_text(encoding="ascii")
            if name=="rollback":
                back=Path(os.environ["SAID_SETUP_BACK"])
                if back.parent!=root.parent or not back.name.startswith("back-"):
                    raise SystemExit("Invalid rollback.")
                with back.open("x",encoding="ascii") as marker:
                    marker.write(root.name)
                return
            pin=hashlib.sha256((base/name/"MANIFEST.sha256").read_bytes()).hexdigest()
            with (base/(name+".sha256")).open("x",encoding="ascii") as receipt:
                receipt.write(pin)
                receipt.flush()
                os.fsync(receipt.fileno())
            signal.replace(active)
            try:
                launch(name)
            except (OSError,subprocess.CalledProcessError,SystemExit):
                if active.exists() and active.read_text(encoding="ascii")==name:
                    active.unlink()
                raise SystemExit("Update failed. Restart to return to the previous version.")


if __name__=="__main__":
    main()
