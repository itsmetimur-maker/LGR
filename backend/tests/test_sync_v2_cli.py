from __future__ import annotations

import pytest

from sync_v2 import _log_path, build_parser, CliError


def test_parser_requires_explicit_folder():
    with pytest.raises(SystemExit):
        build_parser().parse_args(["exchange"])


def test_log_path_uses_one_fixed_filename(tmp_path):
    folder = tmp_path / "cloud"
    folder.mkdir()
    assert _log_path(folder) == folder / "lifegraph.lgrsync"


def test_conflicting_dropbox_copy_stops_sync(tmp_path):
    folder = tmp_path / "cloud"
    folder.mkdir()
    (folder / "lifegraph.lgrsync").write_bytes(b"main")
    (folder / "lifegraph (conflicted copy).lgrsync").write_bytes(b"copy")

    with pytest.raises(CliError, match="дополнительный файл синхронизации"):
        _log_path(folder)


def test_any_second_lgrsync_file_blocks_exchange_even_without_conflict_keyword(tmp_path):
    folder = tmp_path / "cloud"
    folder.mkdir()
    (folder / "lifegraph.lgrsync").write_bytes(b"main")
    (folder / "lifegraph (1).lgrsync").write_bytes(b"copy")

    with pytest.raises(CliError, match="дополнительный файл синхронизации"):
        _log_path(folder)


def test_init_refuses_folder_with_legacy_snapshots(tmp_path):
    folder = tmp_path / "cloud"
    folder.mkdir()
    (folder / "5bc7f34c2a924e41a2d569ce2fb182bf.lgrsync").write_bytes(b"old snapshot")

    with pytest.raises(CliError, match="Команда init работает только с новой пустой папкой"):
        from sync_v2 import _ensure_new_cloud_folder
        _ensure_new_cloud_folder(folder)
