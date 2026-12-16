"""Run a shipped CLI operation with forbidden dependencies actively blocked."""
import importlib.abc
import sys

BLOCKED = {"numpy", "scipy", "soundfile", "torch", "torchaudio", "librosa",
           "onnxruntime", "transformers", "faster_whisper", "whisper"}


class DependencyBlocker(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split(".")[0] in BLOCKED:
            raise RuntimeError("Dependency is blocked for the text-only proof: " + fullname)


def activate():
    assert not BLOCKED.intersection(sys.modules), "A forbidden module was already loaded"
    sys.meta_path.insert(0, DependencyBlocker())


if __name__ == "__main__":
    activate()
    from said.cli import main
    raise SystemExit(main())
