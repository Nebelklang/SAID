"""Verify the signed update path independently of GitHub."""
import hashlib
import io
import json
import zipfile
import pytest
from said.ui import updates


def test_signed_source_channel(tmp_path, monkeypatch):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    key=Ed25519PrivateKey.generate()
    monkeypatch.setattr(updates,"PUBLISHER",key.public_key().public_bytes_raw().hex())
    monkeypatch.setenv("SAID_UPDATE_PUBLIC_KEY",updates.PUBLISHER)
    files={"setup_said.py":b"pass","pyproject.toml":b'[project]\nversion="8.0.0"',
           "src/said/__init__.py":b""}
    def manifest():
        return "".join(hashlib.sha256(files[n]).hexdigest()+"  "+n+"\n" for n in sorted(files)).encode()
    digest=hashlib.sha256(manifest()).hexdigest()
    message=f"SAID-update-v1\n8.0.0\n{digest}\n".encode()
    meta=json.dumps(dict(version="8.0.0",digest=digest,signature=key.sign(message).hex())).encode()
    files["UPDATE.json"]=meta
    def fetch(url,limit):
        if url==updates.CHANNEL:
            return meta
        buf=io.BytesIO()
        with zipfile.ZipFile(buf,"w") as archive:
            for n,data in {**files,"MANIFEST.sha256":manifest()}.items():
                archive.writestr("SAID-main/"+n,data)
        return buf.getvalue()
    monkeypatch.setattr(updates,"fetch",fetch)
    assert updates.check()=="8.0.0"
    updates.unpack(updates.source_archive("8.0.0"),tmp_path,"8.0.0")
    files["setup_said.py"]=b"changed"
    with pytest.raises(ValueError,match="signed inventory"):
        updates.source_archive("8.0.0")


def test_whisper_prefers_active_ending():
    np=pytest.importorskip("numpy")
    from said.native.runtime import whisper_penalty
    def penalty(n):
        active=np.arange(80)<n
        return whisper_penalty({"st":np.full(80,np.nan),"active":active},np.flatnonzero(active)[-50:])
    assert penalty(75)==0 and penalty(51)>0
