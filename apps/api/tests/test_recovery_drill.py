from pathlib import Path

import pytest


def test_backup_integrity_before_restore(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "scripts"))
    from rehearse_recovery import digest, verify_archive

    archive = tmp_path / "sample.dump"
    archive.write_bytes(b"synthetic fixture")
    expected = digest(archive)
    verify_archive(archive, expected)
    archive.write_bytes(b"synthetic fixturE")
    with pytest.raises(RuntimeError, match="checksum mismatch"):
        verify_archive(archive, expected)
