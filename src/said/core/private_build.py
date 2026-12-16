"""Bind an installed private profile to a single, already materialized take."""
from pathlib import Path

from .pack_catalog import PATH_COMPONENT, SHA256, PackError, plain_path, safe_relative_path


def validate_binding(pack, data, catalog, read):
    if (data.keys() != {"schema", "profile", "build_id", "take"}
            or data["schema"] != "said.private.build.v1"
            or not pack.path.startswith("private-builds/")
            or not isinstance(data["profile"], str)
            or pack.inherits != (data["profile"],)):
        raise PackError("Invalid private build profile binding")
    title = catalog.packs[data["profile"]]
    if title.kind != "title":
        raise PackError("Private build must inherit one title profile")
    profile = read(title.path, title.size)
    identity = profile.get("build_identity")
    build = data["build_id"]
    if (profile.get("schema") != "said.game.profile.v1" or profile.get("kind") != "title"
            or profile.get("profile_id") != title.id.split(":", 1)[1]
            or not isinstance(build, str) or not PATH_COMPONENT.fullmatch(build)
            or not isinstance(identity, dict) or identity.get("build_id") != build):
        raise PackError("Private build ID does not match the title profile")
    take = data["take"]
    if (not isinstance(take, dict) or take.keys() != {"id", "path", "pcm_sha256"}
            or not isinstance(take["id"], str) or not PATH_COMPONENT.fullmatch(take["id"])
            or not isinstance(take["path"], str) or not safe_relative_path(take["path"])
            or not take["path"].casefold().endswith(".wav")
            or not isinstance(take["pcm_sha256"], str) or not SHA256.fullmatch(take["pcm_sha256"])):
        raise PackError("Invalid private take binding")
    return data


def read_take(take, source_root):
    from said.review.audio import read_audio

    path = Path(source_root).expanduser().absolute()
    components = take["path"].split("/")
    for component in components:
        plain_path(path, directory=True)
        path /= component
    plain_path(path)
    identity, _ = read_audio(path)
    if identity["sha256"] != take["pcm_sha256"]:
        raise PackError("Private take PCM does not match the installed build binding")
    return {"id": take["id"], **identity}
