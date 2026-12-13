import json

import pytest

from burrow.core.file_paths import PathRequest, list_folder, path_text, resolve_path
from burrow.ui.system_picker import dialog_args


@pytest.mark.parametrize(
    ("raw", "windows", "expected"),
    [
        ("/tmp/My file.json", False, "/tmp/My file.json"),
        (r"/tmp/My\ file.json", False, "/tmp/My file.json"),
        ("'/tmp/My file.json'", False, "/tmp/My file.json"),
        ("'/tmp/part /child.json'", False, "/tmp/part /child.json"),
        ("file:///tmp/My%20file.json\r\n", False, "/tmp/My file.json"),
        ("'file:///tmp/My%20file.json'", False, "/tmp/My file.json"),
        ("# file list\r\nfile://localhost/tmp/na%C3%AFve.json\r\n", False, "/tmp/naïve.json"),
        ('"C:\\Users\\Team files\\message.json"', True, r"C:\Users\Team files\message.json"),
        ("'C:\\Team\\Sam''s file.json'", True, r"C:\Team\Sam's file.json"),
        ("file:///C:/test%20directory/payload.json", True, r"C:\test directory\payload.json"),
        ("file://server/share/fixture.json", True, r"\\server\share\fixture.json"),
        ("~/fixture.json", False, "~/fixture.json"),
    ],
)
def test_accepts_terminal_drop_formats(raw, windows, expected):
    assert path_text(raw, windows=windows) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "/tmp/first /tmp/second",
        "file:///tmp/first\nfile:///tmp/second",
        "'/tmp/first' '/tmp/second'",
        '"C:\\one" "D:\\two"',
        "https://example.test/read.json",
        "file://remote/path",
        "file:///tmp/file%00name",
        "file:///tmp/file.json?surplus=true",
    ],
)
def test_rejects_multiple_paths_remote_uris_and_controls(raw):
    with pytest.raises(ValueError):
        path_text(raw, windows=raw.startswith('"C:'))


def test_browser_modes_respect_existing_types_and_do_not_write(tmp_path):
    folder = tmp_path / "a"
    folder.mkdir()
    payload = tmp_path / "b.json"
    payload.write_text("original")
    assert list_folder(tmp_path, folders_only=False) == [(folder, True), (payload, False)]
    assert list_folder(tmp_path, folders_only=True) == [(folder, True)]
    assert PathRequest("Open", "open").validate(payload) == payload
    with pytest.raises(ValueError, match="existing file"):
        PathRequest("Open", "open").validate(folder)
    with pytest.raises(ValueError, match="already exists"):
        PathRequest("Save", "save").validate(payload)
    assert PathRequest("Database", "save", existing=True).validate(payload) == payload
    with pytest.raises(ValueError, match="filename ending"):
        PathRequest("CSV", "save", suffixes=(".csv",)).validate(payload)
    destination = folder / "new" / "data.csv"
    assert PathRequest("CSV", "save", new_folder=True).validate(destination) == destination
    assert (
        PathRequest("Output", "folder", new_folder=True).validate(destination.parent)
        == destination.parent
    )
    assert not destination.parent.exists()
    assert payload.read_text() == "original"
    assert resolve_path("a/../b.json", tmp_path) == payload
    with pytest.raises(ValueError, match="control characters"):
        resolve_path("bad\x1bname", tmp_path, literal=True)


def test_native_adapters_pass_paths_as_data(tmp_path):
    request = PathRequest("Save results", "save", suffixes=(".jsonl", ".csv"))
    name = "A path with spaces.csv"
    windows, env = dialog_args("powershell.exe", request, tmp_path, name)
    assert name not in windows[-1]
    assert json.loads(env["BURROW_PICKER_OPTIONS"]) == {
        "title": "Save results",
        "mode": "save",
        "directory": str(tmp_path),
        "name": name,
        "filter": "*.jsonl;*.csv",
        "new_folder": False,
    }
    mac, _ = dialog_args("/usr/bin/osascript", request, tmp_path, name)
    assert mac[-4:] == ["save", "Save results", str(tmp_path), name]
    kde, _ = dialog_args("/usr/bin/kdialog", request, tmp_path, name)
    assert kde[-3:] == ["--getsavefilename", str(tmp_path / name), "*.jsonl *.csv"]
    gnome, _ = dialog_args("/usr/bin/zenity", request, tmp_path, name)
    assert "--save" in gnome
    assert f"--filename={tmp_path / name}" in gnome
