# Windows setup and repair

Extract the ZIP into a writable folder. Use 64-bit Python 3.12 with pip
and venv. For speech or studio install the
[Microsoft Visual C++ x64 runtime](https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist/)
first. For offline use, transfer the signed x64 installer separately and
wait for Python setup to finish before starting it. Double-click Start-SAID.cmd for Studio. For a smaller setup open Choose-SAID.cmd first. Choose 1 for text, 2 for local
transcription or 3 for image and audio editing plus transcription.
Use only a release from a trusted source. The launcher installs packages
into a per-user environment for this version. Studio includes the tools for game dubbing. This choice is saved for the installation.
To change it, close SAID and double-click **Choose-SAID.cmd** in the extracted folder.
Press Enter to keep your current tools. On first use, Enter selects Studio.
To select Studio directly from PowerShell, run

    .\Start-SAID.cmd --features studio

Replace studio with choose to reopen the menu, or text or speech for a smaller toolset. Switching keeps your projects
and previous environments. Studio may fetch LavaSR v2 and FFmpeg tools on startup.
Large voice and recognition models are separate. Start with the game folder and
check what SAID can read before downloading a voice model.

For offline operation, on a connected Windows computer with the same Python
version prepare wheels in the extracted folder before transferring it.

```powershell
py -3.12 -m pip wheel --wheel-dir wheelhouse "setuptools>=70,<81" wheel cryptography ".[speech,audio,texture,print-reader,print-translation,print-psd]"
```

Include the wheelhouse directory when transferring. The launcher uses
it automatically and does not fall back to a network download. If a
dependency is missing, rebuild the wheelhouse on the connected machine.
For a check or repair, open a terminal in the extracted folder.

```powershell
.\Start-SAID.cmd --features studio --offline --check
.\Start-SAID.cmd --features studio --offline --repair --check
```

For media import, supply trusted ffmpeg.exe and ffprobe.exe in tools
or on PATH. Select a local Faster Whisper directory in model setup.
It needs config.json, model.bin, tokenizer.json and the vocabulary files
from the same model. Start with a short recording. Confirm the dialogue
track and check the first and last words before starting a long job.
For optional Parakeet v3 recognition, select a local
`parakeet-tdt-0.6b-v3.nemo` file. Keep Faster Whisper configured for
unsupported languages and uncertain passages. SAID includes a local worker. Set `SAID_PARAKEET_PYTHON` to the absolute
path of a Python interpreter with NeMo ASR and PyTorch before starting SAID.
The main interpreter needs Faster Whisper for speech detection.
The worker checks the checkpoint hash before loading it. For a [Drama 3 sentence preview](../README.md#using-drama-3-as-a-language-compiler),
check the model and build prerequisites before the first run. A catalogue
entry alone does not establish that the runtime is ready.

## Opening a comic with missing fonts

Open a page in the print studio. **Missing fonts** lists the affected page
numbers. On the local Windows PC, select **Download font** and confirm the
family and size. The app fetches the font and its SIL Open Font License
from a pinned revision of Google Fonts on GitHub. It verifies both files
before offering the font. Opening a document alone starts no downloads.

Fonts are shared per user and stored outside the project. Set up any
required families before going offline. A paired device can use the
installed fonts. If a local file differs, SAID leaves it untouched.
Choose another font for the region or repair the local copy first.

Preview the actual words before exporting. A font that covers individual
characters may still need additional shaping support for connected scripts.

## Manual offline setup

Provision setuptools 70+ and wheel in a Python 3.12+ environment from local packages.

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install --no-index --find-links wheelhouse setuptools wheel
.venv\Scripts\python.exe -m pip install --no-index --no-build-isolation --no-deps .
.venv\Scripts\said.exe --help
.venv\Scripts\said.exe agent check
```

On POSIX use `.venv/bin/python` and `.venv/bin/said`. Activate the environment for workflow examples.

```sh
python examples/run_example.py --output example-run
```

| Capability | Input |
| --- | --- |
| Text | Supplied translations, JSON or LOCRES |
| Bible | Versioned facts and editorial decisions |
| Review | Existing WAV comparisons |
| Profiles | Structural metadata, [schema and profiles](game-profiles.md) |

Release status: [build report](../RELEASE-REPORT.json).

## Optional image tools

The minimal installation above covers the text demo. For the image editor
and local OCR, first provision the optional dependencies and their wheels
for your Python version in the local wheelhouse. From the release directory
with the same environment active, install the texture extra.

```sh
python -m pip install --no-index --find-links wheelhouse --no-build-isolation ".[texture]"
```

Check the output for missing wheels. Stop if installation fails. The
extra installs libraries only. Under **Models > Texture AI**, choose
**Read text · OCR**, select compatible local PP-OCRv6 files and use
**Save paths**. Check the displayed model status before opening a page.
If the files are missing, use manual regions. A separate download
requires the user's decision and the applicable model terms.

For German text suggestions, start with **Speech** or **Studio**. From the
editor, **Set up NLLB (new tab)** opens the NLLB-200 card. Save an existing
OpenNMT 1.3B CT2 int8 folder or choose a destination and review the 1.40 GB
download before confirming. After verification, copy the path to the form,
save it and select **Check again** in the editor. The model runs locally on
CPU for noncommercial use (CC BY-NC 4.0). Review every suggestion. Manual
translation and previously saved suggestions remain available without a model.

For layered PSD, EPUB preview or local translation, review the separate
`print-psd`, `print-reader` and `print-translation` extras in `pyproject.toml`.
None conveys rights to third-party weights, pictures or voices.

## Updates and shutdown

Save pending edits in every tab before using **Help > Shut down**. The
local owner waits for running requests and studio work. Interrupted
model downloads can resume on the next launch. Reopen saved projects
from the library. Browser drafts and arbitrary inference jobs cannot
be restored automatically. Closing a tab only disconnects that tab.

**Check for updates** checks signed release metadata on demand. Starting
with 0.2.0a3, the Windows launcher includes the public verification key.
For an earlier installation, download this version manually once.
The default channel downloads a source ZIP and checks every filename and
file against the signed inventory before running setup. An incomplete
download, changed snapshot or invalid signature stops the update.
Installations with a separate administrator-configured key use the
detached release signatures described below.
With a trusted signing key and a compatible Windows launcher, enable
**Automatic SAID updates** to check when the interface opens. When you
shut down SAID from Help, available signed updates are prepared and
verified. SAID starts the new version the next time you open it. If project
backups need extra space or a library is disconnected, automatic
installation waits for your manual approval. A failed launch returns to
the previous version and pauses automatic updates.
The Windows launcher can prepare a newer release in a separate folder
after approval, run setup checks, drain work and reopen the interface.
Keep your original installation. After an update from a launcher with
rollback support, use **Help > Start previous version** to go back one
release. This changes the application only. Saved projects stay in place.
An older release may reject a project saved with newer options, such as
source lettering or ink coverage. Reopen it with the newer release. To work
in the older release, restore a compatible snapshot as a separate copy.
Large snapshot inventories can span multiple verified parts. Keep the
whole `.said-history` folder. Use a release that understands multi-part
snapshots to restore them after a rollback.
Use `Start-SAID.cmd --original` for an emergency start of the first version.

The launcher tries to reuse the last automatically chosen loopback port,
starting with 8770. If Windows reserves it or another program has it open,
SAID chooses a free port. Use the new start link. Browser preferences
belong to the address and port, and unsaved drafts can be tab-specific.
Save edits before restarting. An explicit CLI port stays fixed unless
you request automatic allocation with `--port 0`.

Before switching, SAID snapshots accessible browser projects with a
start record. Identical blocks are reused and checked against their hashes.
Before switching, SAID checks the project list again and compares file names,
identities, sizes and timestamps to catch concurrent edits. Pause external
editors until the switch finishes. This check cannot lock other applications.
If verification fails, keep the current version and check the library and its
backup drive before retrying. Do not remove the history folder. If new backup data exceeds
128 MiB across libraries, the interface asks before copying it. The estimate
includes new file contents, compressed blocks, block lists and snapshot
manifests. Filesystem overhead and the application download are separate. Manual snapshots have no such prompt. Keep separate backups of
linked media, offline libraries and files outside these projects.

If a library was offline at startup, cancel the warning and reconnect it to
include it in the backup. Continuing without it skips that library for this
switch only. If a drive disappears during use, reconnect it before trying
again. A damaged or changed location list stops the switch. Close SAID
before restoring a verified copy of `project-locations.json`. SAID keeps
copies under `.said-history/locations/` in its data directory, named by
SHA-256. Preserve the damaged file separately and check the library entries
before choosing a copy. A second drive is still needed for disk failure.

The update also protects saved books, comics and manga in connected print
libraries. A separate snapshot for each work includes its pages, translation
history, embedded images and editable illustration drafts. Identical images
share storage within the library. Unapplied lettering trials stay in the tab.
Apply or discard them before updating.

In the print studio, open **Pre-update backups** on a work and select **Open
as copy**. If the original is missing, use **Recover a backed-up work** above
the editor. Choose the source library and a healthy destination, then **Find
backups** and **Recover a copy**. The copy needs space for its own pages.
The list shows the 50 newest distinct snapshots per work. Keep the hidden
'.said-history' folder with its library. Local history cannot protect you
from a drive failure. Keep another copy on a separate drive.

If a library moves, select its new folder in project storage and restart.
Keep the hidden library marker, index and history. A matching original
file can be reconnected for the session when a content hash is available.

The launcher verifies the signed ZIP and each listed file. A publisher
can also sign a smaller ZIP with the complete target manifest and only
changed files, named `SAID-<version>-from-<previous-manifest-sha256>.zip`.
If the optional asset is absent, SAID requests the full package.
A bad signature or mismatched file stops installation.
Offline installations and builds without a trusted publisher
key only offer a version check. Never accept a key from update metadata.

Studio setup installs yt-dlp along with its Python dependencies. Some
sites also require a compatible JavaScript runtime. FFmpeg and FFprobe
remain separate. Model weights are separate from the application.
On Windows, **Studio** sets up missing LavaSR v2 weights (56 MB) and
FFmpeg with FFprobe (119 MB download) in the background on first use
of the interface. Check progress or retry under **Models**. Existing
tools on PATH and configured weights take precedence. Studio needs
roughly 280 MB for these files after installation. Offline setup
does not start these downloads. Text work can continue independently.

Automatic voice finishing uses LavaSR v2 when available. Choose
**Models > MOSS > Install** only if you want to compare the slower
alternative. It downloads 439 MB of weights plus a separate CPU
environment with PyTorch and ClearVoice. Allow several GB of space.
Installing MOSS does not change the default. Neither model is bundled.

Sources are the LavaSRcpp Alpha-v.01 ONNX graphs, Gyan's FFmpeg 9.1
Essentials Windows build and the two MossFormer2_SR_48K checkpoints
from alibabasglab. Check their terms for your project. Downloads are
verified against the SHA-256 values in the installed application.
