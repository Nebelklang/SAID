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


def german_ui():
    import ctypes
    return sys.platform == "win32" and ctypes.windll.kernel32.GetUserDefaultUILanguage() & 1023 == 7


def choose_tools(de, saved=None):
    labels = {"1":"text","2":"speech","3":"studio"}
    print("""
Welche Werkzeuge brauchst du? Das kannst du spaeter aendern.
1  Text       Texte und vorhandene Untertitel bearbeiten
2  Sprache    Auch Aufnahmen in Text umwandeln
3  Studio     Spiele synchronisieren, Filme vertonen oder Comics bearbeiten
""" if de else """
Which tools do you need? You can change this later.
1  Text       Edit text and existing subtitles
2  Speech     Also transcribe recordings
3  Studio     Dub games and films or edit comics
""")
    print("Den Projekttyp waehlst du spaeter. Grosse KI-Modelle sind separate Downloads." if de else
          "Choose the project type later. Large AI models download separately.")
    default = saved if saved in labels.values() else "studio"
    display = "Sprache" if de and default == "speech" else default.title()
    if saved in labels.values():
        print(("Bisher: " if de else "Current: ") + display)
    while True:
        answer=input(f"1 / 2 / 3  [Enter = {display}]: ").strip().lower() or default
        if answer in labels or answer in labels.values():
            return labels.get(answer,answer)
        print("Bitte 1, 2 oder 3 eingeben." if de else "Enter 1, 2 or 3.")


def checked_release(base, signal):
    raw = signal.read_text(encoding="ascii").removesuffix("\ndeferred")
    name, separator, pin = raw.partition("\n")
    if (not separator or not name.startswith("release-") or not name[8:].replace("_","").isalnum()
            or (base/name).resolve()!=base/name
            or hashlib.sha256((base/name/"MANIFEST.sha256").read_bytes()).hexdigest()!=pin):
        raise SystemExit("Update changed. Restart SAID to keep the current version.")
    return name, pin


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--original",action="store_true")
    parser.add_argument("--repair",action="store_true")
    parser.add_argument("--check",action="store_true")
    parser.add_argument("--offline",action="store_true")
    parser.add_argument("--no-open",action="store_true")
    parser.add_argument("--features",choices=["text","speech","studio","choose"])
    argv = sys.argv[1:] if argv is None else argv
    args=parser.parse_args(argv)
    if sys.version_info[:2] != (3,12) or sys.maxsize <= 2**32:
        raise SystemExit("Install 64-bit Python 3.12 with pip and venv, then restart.")
    root=Path(__file__).resolve().parent
    os.chdir(root)
    wheels=root/"wheelhouse"
    stamp=hashlib.sha256((root/"MANIFEST.sha256").read_bytes()).hexdigest()[:16]
    base=Path(os.environ["LOCALAPPDATA"])/"SAID-Runtime"/stamp
    active=base/"current.txt"
    def forget_active(name):
        # Preserve the pointer for diagnosis while falling back to this
        # verified launcher. Never remove a version's source or project data.
        expected = name.encode("ascii") if isinstance(name,str) else name
        if active.exists() and active.read_bytes()==expected:
            active.replace(base/("previous-"+secrets.token_hex(16)))

    def fallback(name, forwarded):
        forget_active(name)
        print("Update failed. Starting the previous version.", flush=True)
        env = dict(os.environ, SAID_UPDATE_RECOVERY="1")
        return subprocess.run([sys.executable,"-I","-B",str(root/"setup_said.py"),*forwarded],
                              check=True,env=env).returncode

    def launch(name, forwarded):
        if not name.startswith("release-") or not name[8:].replace("_","").isalnum():
            raise SystemExit("Invalid installation. Use --original.")
        entry=base/name/"setup_said.py"
        if entry.resolve()!=entry or not entry.is_file():
            raise SystemExit("Missing installation. Use --original.")
        manifest=entry.parent/"MANIFEST.sha256"
        receipt=base/(name+".sha256")
        if not receipt.is_file():
            raise SystemExit("Missing update verification. Use --original.")
        if hashlib.sha256(manifest.read_bytes()).hexdigest()!=receipt.read_text(encoding="ascii"):
            raise SystemExit("Changed manifest. Use --original.")
        for row in manifest.read_text(encoding="utf-8").splitlines():
            path=entry.parent/row[66:]
            if (path.resolve()!=path or not path.is_relative_to(entry.parent)
                    or hashlib.sha256(path.read_bytes()).hexdigest()!=row[:64]):
                raise SystemExit("Changed installation. Use --original.")
        rollback=base/("back-"+secrets.token_hex(16))
        child=dict(os.environ,SAID_SETUP_BACK=str(rollback))
        subprocess.run([sys.executable,"-I","-B",str(entry),*forwarded],check=True,env=child)
        if rollback.exists():
            if rollback.read_text(encoding="ascii")!=name or active.read_text(encoding="ascii")!=name:
                raise SystemExit("Installation changed. Restart SAID.")
            active.replace(base/("previous-"+secrets.token_hex(16)))
            rollback.unlink()
            os.environ["SAID_UPDATE_RECOVERY"]="1"
            return main(argv)
    if active.exists() and not args.original and not args.check:
        selected = active.read_bytes()
        try:
            return launch(selected.decode("ascii"), argv)
        except (OSError,ValueError,subprocess.CalledProcessError,SystemExit) as exc:
            if isinstance(exc,subprocess.CalledProcessError) and exc.returncode in (130,-2,-1073741510,3221225786):
                raise
            return fallback(selected,argv)
    selection=base/"features.txt"
    de=german_ui()
    saved=selection.read_text().strip() if selection.exists() else None
    features = args.features or saved or "studio"
    if features not in ("text","speech","studio"):
        features = choose_tools(de, saved)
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
    env["SAID_TOOLSET"]=features
    print(("Werkzeuge wechseln: " if de else "Change tools: ") +
          "Choose-SAID.cmd")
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
            print("Studio richtet fehlende Medienwerkzeuge ein (LavaSR v2, FFmpeg/FFprobe, bis zu 176 MB extra)." if de else "Studio starts with LavaSR v2 and FFmpeg/FFprobe if missing (up to 176 MB extra). MOSS is optional.")
        if not offline and env.pop("SAID_SETUP_APPROVED",None)!="1" and input(
                (f"Werkzeuge fuer {features} herunterladen? [j/N] " if de else
                 f"Download {features} tools? [y/N] ")).strip().lower() not in ("j","ja","y","yes"):
            print("Abgebrochen. Kein Download gestartet." if de else "Cancelled. No download started.")
            if args.check:
                raise SystemExit(1)
            return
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
                modules+=", PIL, cv2, onnxruntime, scipy, soundfile, parselmouth, tinycss2, psd_tools, yt_dlp"
            if subprocess.run([str(python),"-I","-c",modules],env=env).returncode:
                raise SystemExit("A required library could not load. Check the Microsoft C++ runtime, then run --repair.")
        ready.touch()
    if saved!=features and (not args.check or not saved):
        pending=selection.with_suffix("."+secrets.token_hex(8))
        pending.write_text(features,encoding="ascii")
        pending.replace(selection)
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
            env.setdefault("SAID_UPDATE_PUBLIC_KEY","9f13216cd986aed1010d4ed83e20c2300fd9869d2026125666e61ed471059a9a")
            env.update(SAID_SETUP_HOME=str(base),SAID_SETUP_SOURCE=str(root),SAID_SETUP_PYTHON=sys.executable,
                       SAID_SETUP_FEATURES=features,SAID_SETUP_SIGNAL=signal.name,SAID_SETUP_PINNED="1", SAID_SETUP_DEFERRED="1")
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
            deferred = name.endswith("\ndeferred")
            name,pin=checked_release(base,signal)
            with (base/(name+".sha256")).open("x",encoding="ascii") as receipt:
                receipt.write(pin)
                receipt.flush()
                os.fsync(receipt.fileno())
            with signal.open("w",encoding="ascii") as marker:
                marker.write(name)
                marker.flush()
                os.fsync(marker.fileno())
            signal.replace(active)
            if deferred:
                return
            try:
                launch(name, ["--features", features] + (["--no-open"] if args.no_open else []))
            except (OSError,ValueError,subprocess.CalledProcessError,SystemExit) as exc:
                if isinstance(exc,subprocess.CalledProcessError) and exc.returncode in (130,-2,-1073741510,3221225786):
                    raise
                return fallback(name,["--features",features]+(["--no-open"] if args.no_open else []))


if __name__=="__main__":
    main()
