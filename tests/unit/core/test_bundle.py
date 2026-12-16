"""xlade.core.bundle: the tar file that carries a run, and what it refuses to read."""

import gzip
import io
import tarfile

import pytest

from xlade.core import bundle

RECORD = {"schema": 1, "run_id": "20261209-031500", "experiment_id": "exp-x", "environment": {"toolchain": "v4.29.0"}}


def make_tar(path, members):
    """Write a tar with (name, data) members, or (name, tarfile.TarInfo) for odd ones."""
    with tarfile.open(path, "w:") as tar:
        for name, content in members:
            if isinstance(content, tarfile.TarInfo):
                tar.addfile(content)
                continue
            info = tarfile.TarInfo(name)
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content))
    return path


# --- round trip ------------------------------------------------------------------------


def test_a_record_and_a_project_survive_a_round_trip(tmp_path):
    project = tmp_path / "project.bundle"
    project.write_bytes(b"pretend git bundle\x00\x01")

    bundle.create(str(tmp_path / "run.tar"), RECORD, str(project))
    record = bundle.read(str(tmp_path / "run.tar"), str(tmp_path / "out" / "project.bundle"))

    assert record == RECORD
    assert (tmp_path / "out" / "project.bundle").read_bytes() == b"pretend git bundle\x00\x01"


def test_a_bundle_without_a_project_writes_none(tmp_path):
    bundle.create(str(tmp_path / "run.tar"), RECORD)

    assert bundle.read(str(tmp_path / "run.tar"), str(tmp_path / "out" / "project.bundle")) == RECORD
    assert not (tmp_path / "out").exists()


def test_the_bundle_holds_only_the_two_fixed_names(tmp_path):
    project = tmp_path / "anything-at-all.bin"
    project.write_bytes(b"x")

    bundle.create(str(tmp_path / "run.tar"), RECORD, str(project))

    with tarfile.open(tmp_path / "run.tar") as tar:
        assert tar.getnames() == ["run.json", "project.bundle"]


def test_an_existing_file_is_never_overwritten(tmp_path):
    target = tmp_path / "run.tar"
    target.write_text("precious\n")

    with pytest.raises(FileExistsError):
        bundle.create(str(target), RECORD)

    assert target.read_text() == "precious\n"


def test_a_failed_write_leaves_no_half_made_file(tmp_path):
    with pytest.raises(OSError):
        bundle.create(str(tmp_path / "run.tar"), RECORD, str(tmp_path / "missing.bundle"))

    assert not (tmp_path / "run.tar").exists()


# --- what is refused -----------------------------------------------------------------------


def test_text_that_is_not_a_tar_is_refused(tmp_path):
    (tmp_path / "run.tar").write_text("just some text\n")

    with pytest.raises(bundle.BundleError, match="not a run bundle"):
        bundle.read(str(tmp_path / "run.tar"), str(tmp_path / "p"))


def test_an_empty_file_is_refused(tmp_path):
    (tmp_path / "run.tar").write_bytes(b"")

    with pytest.raises(bundle.BundleError):
        bundle.read(str(tmp_path / "run.tar"), str(tmp_path / "p"))


def test_a_compressed_tar_is_refused(tmp_path):
    plain = make_tar(tmp_path / "plain.tar", [("run.json", b"{}")])
    (tmp_path / "run.tar").write_bytes(gzip.compress(plain.read_bytes()))

    with pytest.raises(bundle.BundleError):
        bundle.read(str(tmp_path / "run.tar"), str(tmp_path / "p"))


def test_a_tar_without_a_run_record_is_refused(tmp_path):
    make_tar(tmp_path / "run.tar", [("project.bundle", b"x")])

    with pytest.raises(bundle.BundleError, match="no run.json"):
        bundle.read(str(tmp_path / "run.tar"), str(tmp_path / "p"))


@pytest.mark.parametrize("name", ["../escape.txt", "/etc/escape.txt", "nested/run.json", "notes.txt", "./run.json2"])
def test_any_other_name_is_refused_and_nothing_is_written(tmp_path, name):
    make_tar(tmp_path / "run.tar", [("run.json", b"{}"), (name, b"x")])
    destination = tmp_path / "out" / "project.bundle"

    with pytest.raises(bundle.BundleError, match="unexpected file"):
        bundle.read(str(tmp_path / "run.tar"), str(destination))

    assert not (tmp_path / "out").exists()
    assert not (tmp_path / "escape.txt").exists()


@pytest.mark.parametrize("content", [b"not json", b"[1, 2]", b'"text"', b"null"])
def test_a_record_that_is_not_a_json_object_is_refused(tmp_path, content):
    make_tar(tmp_path / "run.tar", [("run.json", content)])

    with pytest.raises(bundle.BundleError):
        bundle.read(str(tmp_path / "run.tar"), str(tmp_path / "p"))


def test_an_oversized_record_is_refused_without_reading_it(tmp_path, monkeypatch):
    monkeypatch.setattr(bundle, "_MAX_RECORD", 10)
    make_tar(tmp_path / "run.tar", [("run.json", b'{"padding": "' + b"x" * 100 + b'"}')])

    with pytest.raises(bundle.BundleError, match="too large"):
        bundle.read(str(tmp_path / "run.tar"), str(tmp_path / "p"))


@pytest.mark.parametrize("kind", [tarfile.DIRTYPE, tarfile.SYMTYPE])
def test_a_project_that_is_not_a_regular_file_is_refused(tmp_path, kind):
    odd = tarfile.TarInfo("project.bundle")
    odd.type = kind
    odd.linkname = "/etc/passwd" if kind == tarfile.SYMTYPE else ""
    make_tar(tmp_path / "run.tar", [("run.json", b"{}"), ("project.bundle", odd)])

    with pytest.raises(bundle.BundleError, match="not a file"):
        bundle.read(str(tmp_path / "run.tar"), str(tmp_path / "out" / "project.bundle"))

    assert not (tmp_path / "out" / "project.bundle").exists()


def test_a_record_that_is_a_link_is_refused(tmp_path):
    link = tarfile.TarInfo("run.json")
    link.type = tarfile.SYMTYPE
    link.linkname = "/etc/passwd"
    make_tar(tmp_path / "run.tar", [("run.json", link)])

    with pytest.raises(bundle.BundleError, match="no run.json"):
        bundle.read(str(tmp_path / "run.tar"), str(tmp_path / "p"))
