"""Build a separate Windows bundle for an explicit, loader-specific address map."""
import hashlib
import io
import json
import os
import re
import struct
import subprocess
import uuid
import wave
from pathlib import Path

from said.core.capabilities import decode
from said.core.provenance import hash_bytes, hash_file
from said.game import mod, package
from said.game.survey import _unity_version
from said.review.files import read_stable_bytes

EDITORS = {"6000.0.54f1": "8a3f032aa700adc40427a0a1e6702fad429a730d14926d5a744916a21e95f8b0"}
ADDRESS = re.compile(r"[a-z0-9][a-z0-9_.-]*(?:/[a-z0-9][a-z0-9_.-]*)*")
LIMIT = 256 * 1024 * 1024
WORKER = r"""using UnityEngine;
using UnityEditor;
using System;
using System.IO;
using System.Linq;

public static class SaidAudioBuilder {
    [Serializable] public class Map { public string version; public string[] names; }
    public static void Build() {
        var map = JsonUtility.FromJson<Map>(File.ReadAllText("input.json"));
        if (Application.unityVersion != map.version) throw new Exception("Wrong editor");
        var paths = new string[map.names.Length];
        for (int i = 0; i < paths.Length; ++i) {
            string path = paths[i] = "Assets/Voice" + i + ".wav";
            var a = (AudioImporter)AssetImporter.GetAtPath(path);
            a.forceToMono = false;
            a.loadInBackground = false;
            a.ambisonic = false;
            var settings = a.defaultSampleSettings;
            settings.loadType = AudioClipLoadType.DecompressOnLoad;
            settings.sampleRateSetting = AudioSampleRateSetting.PreserveSampleRate;
            settings.compressionFormat = AudioCompressionFormat.PCM;
            a.defaultSampleSettings = settings;
            a.SaveAndReimport();
            a = (AudioImporter)AssetImporter.GetAtPath(path);
            if (a.forceToMono || a.ContainsSampleSettingsOverride("Standalone") ||
                a.defaultSampleSettings.compressionFormat != AudioCompressionFormat.PCM ||
                a.defaultSampleSettings.sampleRateSetting != AudioSampleRateSetting.PreserveSampleRate)
                throw new Exception("Import settings changed");
        }
        var build = new AssetBundleBuild { assetBundleName = "voices.bundle",
            assetNames = paths, addressableNames = map.names };
        var manifest = BuildPipeline.BuildAssetBundles("Output", new [] {build},
            BuildAssetBundleOptions.StrictMode | BuildAssetBundleOptions.ChunkBasedCompression,
            BuildTarget.StandaloneWindows64);
        if (!manifest || !manifest.GetAllAssetBundles().SequenceEqual(new [] {"voices.bundle"}) ||
            manifest.GetAllDependencies("voices.bundle").Length != 0) throw new Exception("Build failed");
        var bundle = AssetBundle.LoadFromFile(Path.GetFullPath("Output/voices.bundle"));
        if (!bundle) throw new Exception("Cannot load bundle");
        try {
            var names = bundle.GetAllAssetNames();
            if (names.Length != map.names.Length || !names.All(n => map.names.Contains(n)))
                throw new Exception("Bundle addresses changed");
            for (int i = 0; i < map.names.Length; ++i) {
                var clip = bundle.LoadAsset<AudioClip>(map.names[i]);
                if (!clip || clip.samples <= 0 || clip.channels < 1 || clip.channels > 2)
                    throw new Exception("Missing audio");
                var samples = new float[checked(clip.samples * clip.channels)];
                if (!clip.GetData(samples, 0)) throw new Exception("No samples");
                using (var file = new BinaryWriter(File.Open("Output/" + i + ".check", FileMode.CreateNew))) {
                    file.Write(clip.channels);
                    file.Write(clip.frequency);
                    file.Write(clip.samples);
                    var pcm = new byte[checked(samples.Length * 2)];
                    for (int j = 0; j < samples.Length; j++) {
                        float value = samples[j] * 32768f;
                        if (!(value >= -32768 && value <= 32767) || value != (int)value)
                            throw new Exception("Inexact PCM16");
                        int n = (int)value;
                        pcm[2*j] = (byte)(n & 255);
                        pcm[2*j+1] = (byte)((n >> 8) & 255);
                    }
                    using (var sha = System.Security.Cryptography.SHA256.Create())
                        file.Write(sha.ComputeHash(pcm));
                }
            }
        } finally { bundle.Unload(true); }
        using (var stream = File.OpenRead("Output/voices.bundle"))
        using (var sha = System.Security.Cryptography.SHA256.Create())
            File.WriteAllBytes("Output/bundle.sha256", sha.ComputeHash(stream));
        File.WriteAllText("Output/verified.txt", Application.unityVersion);
    }
}
"""


def _editor(version):
    if os.name != "nt" or version not in EDITORS:
        raise ValueError("Unsupported Windows Unity editor")
    root = Path(os.environ["ProgramFiles"]) / "Unity/Hub/Editor" / version / "Editor"
    exe = root / "Unity.exe"
    if (not (root / "Data/Managed/UnityEditor.xml").is_file()
            or not (root / "Data/PlaybackEngines/WindowsStandaloneSupport").is_dir()
            or not exe.is_file() or hash_file(exe) != EDITORS[version]):
        raise ValueError("Required Unity editor missing, incomplete or changed")
    return exe


def _fingerprint(data):
    try:
        with wave.open(io.BytesIO(data)) as wav:
            channels, width, rate, frames = wav.getparams()[:4]
            if width != 2 or channels not in (1, 2) or not frames or not 8000 <= rate <= 192000:
                raise ValueError("Expected mono or stereo PCM16")
            pcm = wav.readframes(frames)
            if len(pcm) != frames * channels * 2:
                raise ValueError("Truncated WAV")
            return struct.pack("<III", channels, rate, frames) + hashlib.sha256(pcm).digest()
    except (wave.Error, EOFError, struct.error) as error:
        raise ValueError("Invalid PCM WAV") from error


def _plan(folder, mapping):
    config = mapping if isinstance(mapping, bytes) else read_stable_bytes(mapping, limit=1024 * 1024)
    manifest = read_stable_bytes(folder / "package.json", limit=16 * 1024 * 1024)
    spec, doc = decode(config.decode("utf8")), decode(manifest.decode("utf8"))
    if (not isinstance(spec, dict) or set(spec) != {"schema", "editor", "platform", "addresses"}
            or spec["schema"] != "said.unity.audio.v1" or spec["platform"] != "StandaloneWindows64"
            or not isinstance(spec["editor"], str) or spec["editor"] not in EDITORS
            or not isinstance(spec["addresses"], dict)):
        raise ValueError("Invalid Unity audio map or unsupported target")
    addresses = spec["addresses"]
    if (not isinstance(doc, dict) or doc.get("schema") != package.SCHEMA
            or not isinstance(doc.get("items"), list) or not 0 < len(doc["items"]) <= 4096):
        raise ValueError("Invalid Unity work package")
    lines = []
    for item in doc["items"]:
        if (not isinstance(item, dict) or "godot_base" in item or "unreal_base" in item or not isinstance(item.get("line"), str)
                or not package.SAFE_ID.fullmatch(item["line"])):
            raise ValueError("Expected a Unity work package with line IDs")
        lines.append(item["line"])
    if (len(lines) != len(addresses) or set(lines) != set(addresses)
            or any(not isinstance(n, str) or len(n) > 240 or not ADDRESS.fullmatch(n) or n.endswith(".")
                   for n in addresses.values()) or len(set(addresses.values())) != len(lines)):
        raise ValueError("Map each line exactly once to a unique lowercase bundle address")
    takes = mod.find_takes(folder)
    total = 0
    rows = []
    for line in sorted(lines):
        files = takes.get(line, [])
        if len(files) != 1 or files[0].suffix.lower() != ".wav":
            raise ValueError("Expected one WAV take per line")
        raw, _ = mod.read_take(files[0], max_bytes=min(mod.MAX_TAKE, LIMIT - total))
        total += len(raw)
        rows.append((addresses[line], files[0], hash_bytes(raw), _fingerprint(raw)))
    return spec["editor"], rows, hash_bytes(config), hash_bytes(manifest)


def _run(exe, project):
    try:
        result = subprocess.run([str(exe), "-batchmode", "-nographics", "-quit", "-projectPath", str(project),
                                 "-executeMethod", "SaidAudioBuilder.Build", "-logFile", "-"],
                                cwd=project, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW,
                                timeout=600, check=False)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("Unity editor timed out") from exc
    if result.returncode:
        raise ValueError("Unity failed (exit code %d)" % result.returncode)


def _review(folder, plan):
    version, rows, map_pin, doc_pin = plan
    binding = [str(folder), version, map_pin, doc_pin, [[name, path.name, pin] for name, path, pin, _ in rows]]
    return {"format": "bundle", "editor": version, "members": len(rows), "total": len(rows),
            "payload_bytes": sum(path.stat().st_size for _, path, _, _ in rows), "skipped": {},
            "examples": [name for name, *_ in rows[:5]],
            "revision": hash_bytes(json.dumps(binding, ensure_ascii=False).encode("utf-8"))}


def preview_bundle(package_dir, mapping):
    folder = Path(package_dir).resolve()
    return _review(folder, _plan(folder, mapping))


def build_bundle(package_dir, mapping, out, *, expected_revision=None):
    folder, out = Path(package_dir).resolve(), Path(out)
    if not isinstance(mapping, bytes):
        mapping = Path(mapping)
    target = out.parent.resolve() / out.name
    if (target.suffix.lower() != ".bundle" or os.path.lexists(target) or not target.parent.is_dir()
            or any(target.is_relative_to(folder / part) for part in ("source", "takes"))):
        raise ValueError("Choose a new .bundle in a private work folder")
    plan = _plan(folder, mapping)
    if expected_revision is not None and _review(folder, plan)["revision"] != expected_revision:
        raise mod.ArchiveChanged("Unity inputs changed after preview")
    version, rows, map_pin, doc_pin = plan
    exe = _editor(version)
    project = target.parent / (".said-unity-" + uuid.uuid4().hex)
    project.mkdir(mode=0o700)
    for path in ("Assets/Editor", "ProjectSettings", "Packages", "Output"):
        (project / path).mkdir(parents=True)
    (project / "ProjectSettings/ProjectVersion.txt").write_text("m_EditorVersion: " + version + "\n", encoding="ascii")
    (project / "Packages/manifest.json").write_text(json.dumps({"dependencies": {
        "com.unity.modules.audio": "1.0.0", "com.unity.modules.assetbundle": "1.0.0"}}), encoding="ascii")
    (project / "Assets/Editor/SaidAudioBuilder.cs").write_text(WORKER, encoding="ascii")
    (project / "input.json").write_text(json.dumps({"version": version, "names": [r[0] for r in rows]}), encoding="ascii")
    for i, (_, path, pin, _) in enumerate(rows):
        raw, _ = mod.read_take(path, max_bytes=mod.MAX_TAKE)
        if hash_bytes(raw) != pin:
            raise mod.ArchiveChanged("Changed Unity take")
        with (project / f"Assets/Voice{i}.wav").open("xb") as stream:
            stream.write(raw)
    _run(exe, project)
    output = project / "Output"
    bundle = output / "voices.bundle"
    if (mod.is_linked(bundle) or not bundle.is_file() or _unity_version(bundle) != version
            or (output / "verified.txt").read_text(encoding="ascii") != version):
        raise ValueError("Unity did not verify this bundle")
    for i, (name, _, _, expected) in enumerate(rows):
        if read_stable_bytes(output / f"{i}.check", limit=44) != expected:
            raise ValueError("Unity changed samples or format for " + name)
    if _plan(folder, mapping) != plan:
        raise mod.ArchiveChanged("Unity package changed during build")
    digest = hash_file(bundle)
    if read_stable_bytes(output / "bundle.sha256", limit=32).hex() != digest:
        raise mod.ArchiveChanged("Verified bundle changed")
    size = bundle.stat().st_size
    mod.publish_new(bundle, target)
    return {"schema": "said.unity.bundle.v1", "out": str(target), "bytes": size, "sha256": digest,
            "editor": version, "platform": "StandaloneWindows64", "members": len(rows),
            "map_sha256": map_pin, "package_sha256": doc_pin, "pcm16_exact": True,
            "runtime_overlay": "unverified", "private_project": project.name}
