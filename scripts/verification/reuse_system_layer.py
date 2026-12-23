"""Put a previous release's system layer under freshly built application layers.

`docker save` archives of two images go in: the previous release image (whose
first layer is kept as it is) and the image built from the Dockerfile's
`app-image` target (whose data and code layers are new).  A `docker load`
archive comes out: the previous first layer, then the new ones, with the
application image's configuration and a layer list that names exactly those.
The first layer is never rebuilt, so its diff_id is the previous release's by
construction; the caller still reads the loaded image back and compares.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
from pathlib import Path
import tarfile
from typing import Any, NamedTuple


class ReuseFailure(RuntimeError):
    pass


class SavedImage(NamedTuple):
    config: dict[str, Any]
    diff_ids: list[str]
    layers: list[Path]  # uncompressed layer tars, in diff_id order


def _manifest_entry(archive: tarfile.TarFile) -> dict[str, Any]:
    try:
        manifest = json.loads(archive.extractfile("manifest.json").read())  # type: ignore[union-attr]
    except (KeyError, AttributeError, json.JSONDecodeError) as error:
        raise ReuseFailure("the saved image has no readable manifest.json") from error
    if not isinstance(manifest, list) or len(manifest) != 1 or not isinstance(manifest[0], dict):
        raise ReuseFailure("the saved image must hold exactly one image manifest")
    return manifest[0]


def _extract_uncompressed(archive: tarfile.TarFile, member: str, target: Path) -> str:
    """Write the layer `member` to `target`, decompressed when it is gzip, and return its sha256."""
    try:
        source = archive.extractfile(member)
    except KeyError as error:
        raise ReuseFailure(f"the saved image lacks its layer {member}") from error
    if source is None:
        raise ReuseFailure(f"the saved image's layer {member} is not a file")
    with source:
        head = source.read(2)
        source.seek(0)
        stream: Any = gzip.GzipFile(fileobj=source) if head == b"\x1f\x8b" else source
        digest = hashlib.sha256()
        with target.open("wb") as out:
            for chunk in iter(lambda: stream.read(1 << 20), b""):
                digest.update(chunk)
                out.write(chunk)
    return digest.hexdigest()


def read_saved_image(archive_path: Path, workdir: Path) -> SavedImage:
    """The configuration and uncompressed layers of a `docker save` archive,
    each layer checked against its diff_id."""
    workdir.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive_path) as archive:
        entry = _manifest_entry(archive)
        try:
            config = json.loads(archive.extractfile(entry["Config"]).read())  # type: ignore[union-attr]
            names = list(entry["Layers"])
            diff_ids = list(config["rootfs"]["diff_ids"])
        except (KeyError, AttributeError, TypeError, json.JSONDecodeError) as error:
            raise ReuseFailure("the saved image's configuration or layer list is unreadable") from error
        if len(names) != len(diff_ids) or not names:
            raise ReuseFailure("the saved image's layer list and diff_ids disagree")
        layers = []
        for index, (name, diff_id) in enumerate(zip(names, diff_ids)):
            target = workdir / f"layer-{index}.tar"
            if "sha256:" + _extract_uncompressed(archive, name, target) != diff_id:
                raise ReuseFailure(f"layer {index} of the saved image does not match its diff_id")
            layers.append(target)
    return SavedImage(config, diff_ids, layers)


def composed_config(previous: SavedImage, app: SavedImage) -> dict[str, Any]:
    """The application image's configuration over [previous first layer, *application layers]."""
    # The final stage and app-image differ only in the system COPY, so the
    # application image holds every layer of the previous image but the first
    # (data, code, and the empty layer WORKDIR records).
    if len(app.layers) < 2 or len(app.layers) != len(previous.layers) - 1:
        raise ReuseFailure(
            f"the application image holds {len(app.layers)} layers; the previous image's "
            f"{len(previous.layers)} less its system layer were expected"
        )
    first = [entry for entry in previous.config.get("history", []) if not entry.get("empty_layer")][:1]
    if not first:
        raise ReuseFailure("the previous image's history names no layer")
    app_history = app.config.get("history", [])
    if sum(1 for entry in app_history if not entry.get("empty_layer")) != len(app.layers):
        raise ReuseFailure("the application image's history does not name each of its layers")
    config = json.loads(json.dumps(app.config))
    config["rootfs"] = {"type": "layers", "diff_ids": [previous.diff_ids[0], *app.diff_ids]}
    config["history"] = [*first, *app_history]
    return config


def _add(archive: tarfile.TarFile, name: str, data: bytes | Path, epoch: int) -> None:
    info = tarfile.TarInfo(name)
    info.mtime, info.mode, info.uid, info.gid, info.uname, info.gname = epoch, 0o644, 0, 0, "", ""
    if isinstance(data, Path):
        info.size = data.stat().st_size
        with data.open("rb") as handle:
            archive.addfile(info, handle)
    else:
        info.size = len(data)
        archive.addfile(info, io.BytesIO(data))


def compose_archive(
    previous: SavedImage, app: SavedImage, *, tag: str, destination: Path, epoch: int
) -> list[str]:
    """Write the `docker load` archive; return its diff_ids.  Same inputs give the same bytes."""
    config = composed_config(previous, app)
    diff_ids = config["rootfs"]["diff_ids"]
    config_bytes = json.dumps(config, sort_keys=True, separators=(",", ":")).encode("utf-8")
    config_name = hashlib.sha256(config_bytes).hexdigest() + ".json"
    layers = [previous.layers[0], *app.layers]
    names = [diff_id.removeprefix("sha256:") + "/layer.tar" for diff_id in diff_ids]
    manifest = [{"Config": config_name, "RepoTags": [tag], "Layers": names}]
    with destination.open("wb") as raw, tarfile.open(fileobj=raw, mode="w", format=tarfile.USTAR_FORMAT) as archive:
        written = set()
        for name, path in sorted(zip(names, layers)):
            if name not in written:
                _add(archive, name, path, epoch)
                written.add(name)
        _add(archive, config_name, config_bytes, epoch)
        _add(archive, "manifest.json", json.dumps(manifest, sort_keys=True).encode("utf-8"), epoch)
    return diff_ids


def verify_loaded(previous_inspection: dict[str, Any], loaded_inspection: dict[str, Any],
                  expected_diff_ids: list[str]) -> None:
    """The loaded image's layers are exactly the composed ones and its first is the previous image's."""
    try:
        previous_first = previous_inspection["RootFS"]["Layers"][0]
        loaded = list(loaded_inspection["RootFS"]["Layers"])
    except (KeyError, IndexError, TypeError) as error:
        raise ReuseFailure("cannot read the layers of the previous or the loaded image") from error
    if len(loaded) < 3 or loaded != expected_diff_ids or loaded[0] != previous_first:
        raise ReuseFailure(
            "the loaded image's first layer is not the previous release's system layer "
            f"(expected {previous_first}, loaded layers {loaded})"
        )
