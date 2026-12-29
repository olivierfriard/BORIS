"""
Media file names are data: shell syntax in them must reach FFmpeg unchanged and never be run.

$(...) is expanded by /bin/sh even inside double quotes, and %NAME% by cmd.exe,
so the name below breaks on every platform if a command is built as a shell string.
"""

import shutil
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from boris import config as cfg
from boris import events_snapshots, utilities

MEDIA_NAME = "geese $(echo x) %OS%.mp4"


@pytest.fixture
def media(tmp_path: Path) -> str:
    path = tmp_path / MEDIA_NAME
    shutil.copyfile(Path(__file__).parent / "files" / "geese1.mp4", path)
    return str(path)


def test_ffprobe_analysis(media):
    r = utilities.accurate_media_analysis("ffmpeg", media)

    assert r.get("error") is None
    assert r["frames_number"] == 1548


def test_ffmpeg_analysis_when_ffprobe_fails(media, monkeypatch):
    monkeypatch.setattr(utilities, "ffprobe_media_analysis", lambda *args: {"error": "no ffprobe"})

    r = utilities.accurate_media_analysis("ffmpeg", media)

    assert r.get("error") is None
    assert float(r["duration"]) == pytest.approx(61.92, abs=0.1)


def test_extract_wav(media, tmp_path):
    r = utilities.extract_wav(ffmpeg_bin="ffmpeg", media_file_path=media, tmp_dir=str(tmp_path))

    assert Path(r) == tmp_path / f"{MEDIA_NAME}.wav"
    assert Path(r).is_file()


def test_missing_ffmpeg_is_reported_and_not_raised(media, tmp_path, monkeypatch):
    monkeypatch.setattr(utilities, "ffprobe_media_analysis", lambda *args: {"error": "no ffprobe"})

    assert "error" in utilities.accurate_media_analysis("no-such-ffmpeg", media)
    assert utilities.extract_wav(ffmpeg_bin="no-such-ffmpeg", media_file_path=media, tmp_dir=str(tmp_path)) == ""


class _Events:
    """Stands in for the sqlite cursor: one point event at 5 seconds."""

    def execute(self, *args):
        pass

    def fetchall(self):
        return [{"occurence": 5.0, cfg.MODIFIERS: ""}]


def _window(monkeypatch, media: str, export_dir: Path, choice: str):
    """Answer every dialog of the two extraction functions and return a stand-in for the main window."""
    export_dir.mkdir()
    mod = events_snapshots

    class Input_dialog:
        def __init__(self, label_caption, elements_list, title):
            self.elements = {
                elements_list[0][1]: SimpleNamespace(value=lambda: 0.0),
                elements_list[1][1]: SimpleNamespace(currentText=lambda: choice),
            }

        def exec_(self):
            return True

    parameters = {cfg.SELECTED_SUBJECTS: ["subject"], cfg.SELECTED_BEHAVIORS: ["behavior"], cfg.INCLUDE_MODIFIERS: False}
    monkeypatch.setattr(mod.select_observations, "select_observations2", lambda *a, **k: (None, ["obs"]))
    monkeypatch.setattr(mod.project_functions, "check_state_events", lambda pj, obs: (False, obs))
    monkeypatch.setattr(mod.project_functions, "event_type", lambda *a: cfg.POINT_EVENT_TYPES[0])
    monkeypatch.setattr(mod.project_functions, "full_path", lambda path, project: path)
    monkeypatch.setattr(mod.select_subj_behav, "choose_obs_subj_behav_category", lambda *a, **k: parameters)
    monkeypatch.setattr(mod.db_functions, "load_events_in_db", lambda *a, **k: _Events())
    monkeypatch.setattr(mod.dialog, "Input_dialog", Input_dialog)
    monkeypatch.setattr(mod.QFileDialog, "getExistingDirectory", lambda *a, **k: str(export_dir))

    observation = {
        cfg.TYPE: cfg.MEDIA,
        cfg.FILE: {"1": [media]},
        cfg.TIME_OFFSET: Decimal(0),
        cfg.MEDIA_INFO: {
            cfg.LENGTH: {media: Decimal("61.92")},
            cfg.HAS_VIDEO: {media: True},
            cfg.HAS_AUDIO: {media: True},
            cfg.FPS: {media: 25.0},
        },
    }
    status = SimpleNamespace(showMessage=lambda *a: None)
    return SimpleNamespace(
        pj={cfg.OBSERVATIONS: {"obs": observation}, cfg.ETHOGRAM: {}},
        projectFileName="",
        ffmpeg_bin="ffmpeg",
        statusbar=status,
        statusBar=lambda: status,
    )


def test_extract_frames(media, tmp_path, monkeypatch):
    export_dir = tmp_path / "frames"
    window = _window(monkeypatch, media, export_dir, "JPG - small size / low quality")

    events_snapshots.extract_media_snapshots(window)

    assert [p.suffix for p in export_dir.iterdir()] == [".jpg"]


@pytest.mark.parametrize(
    "tracks, suffix",
    [("Video and audio", ".mp4"), ("Only video", ".mp4"), ("Only audio", ".wav")],
)
def test_extract_clips(media, tmp_path, monkeypatch, tracks, suffix):
    export_dir = tmp_path / "clips"
    window = _window(monkeypatch, media, export_dir, tracks)

    events_snapshots.extract_media_clips(window)

    clips = list(export_dir.iterdir())
    assert [p.suffix for p in clips] == [suffix]
    assert clips[0].stat().st_size > 0
