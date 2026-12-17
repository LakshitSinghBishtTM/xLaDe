"""
xlade.core.bundle
~~~~~~~~~~~~~~~~~

Run bundles: one tar file that carries a recorded run to another machine.

A bundle holds the run record (run.json) and, when the run's project was a git
checkout, a git bundle of the project up to the recorded revision
(project.bundle). Only those two fixed names are ever read, and the project is
written where the caller says, never under a name taken from the archive, so a
bundle cannot place files anywhere else.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import tarfile

RECORD = "run.json"
PROJECT = "project.bundle"
CAPSULE = "capsule.json"

# A run record is a few kilobytes. The limit only stops a hostile bundle from filling memory.
_MAX_RECORD = 10 * 1024 * 1024


class BundleError(Exception):
    """The file is not a usable run bundle."""


def create(
    path: str,
    record: dict,
    project_bundle: str | None = None,
    capsule: dict | None = None,
) -> None:
    """
    Write a bundle to path, which must not exist yet.

    Raises FileExistsError if it does, and OSError if it cannot be written;
    a half-written file is removed.
    """
    data = (json.dumps(record, indent=2) + "\n").encode()
    try:
        with tarfile.open(path, "x:") as tar:
            info = tarfile.TarInfo(RECORD)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
            if project_bundle is not None:
                tar.add(project_bundle, arcname=PROJECT, recursive=False)
            if capsule is not None:
                cap_bytes = (json.dumps(capsule, indent=2) + "\n").encode()
                cap_info = tarfile.TarInfo(CAPSULE)
                cap_info.size = len(cap_bytes)
                tar.addfile(cap_info, io.BytesIO(cap_bytes))
    except FileExistsError:
        raise
    except BaseException:
        if os.path.exists(path):
            os.remove(path)
        raise


def read(path: str, project_dest: str) -> dict:
    """
    Read a bundle and return its run record.

    If the bundle carries a project it is written to project_dest. Raises
    BundleError if the file is not a bundle, and OSError if it cannot be read.
    """
    try:
        with tarfile.open(path, "r:") as tar:
            members = {member.name: member for member in tar.getmembers()}
            extra = sorted(set(members) - {RECORD, PROJECT, CAPSULE})
            if extra:
                raise BundleError(f"unexpected file in the bundle: {extra[0]}")
            if RECORD not in members or not members[RECORD].isreg():
                raise BundleError(f"the bundle has no {RECORD}")
            if members[RECORD].size > _MAX_RECORD:
                raise BundleError(f"{RECORD} is too large to be a run record")

            try:
                record = json.loads(tar.extractfile(members[RECORD]).read())
            except ValueError as exc:
                raise BundleError(f"{RECORD} is not valid JSON: {exc}") from exc
            if not isinstance(record, dict):
                raise BundleError(f"{RECORD} is not a run record")

            capsule_member = members.get(CAPSULE)
            if capsule_member is not None:
                if not capsule_member.isreg() or capsule_member.size > _MAX_RECORD:
                    raise BundleError(f"{CAPSULE} is not a valid capsule file")
                try:
                    capsule_data = json.loads(tar.extractfile(capsule_member).read())
                except ValueError as exc:
                    raise BundleError(f"{CAPSULE} is not valid JSON: {exc}") from exc
                if not isinstance(capsule_data, dict):
                    raise BundleError(f"{CAPSULE} is not a capsule object")
                record.setdefault("capsule", capsule_data)

            project = members.get(PROJECT)
            if project is not None:
                if not project.isreg():
                    raise BundleError(f"{PROJECT} is not a file")
                os.makedirs(os.path.dirname(os.path.abspath(project_dest)), exist_ok=True)
                with tar.extractfile(project) as source, open(project_dest, "wb") as target:
                    shutil.copyfileobj(source, target)
    except tarfile.TarError as exc:
        raise BundleError(f"not a run bundle: {exc}") from exc
    return record
