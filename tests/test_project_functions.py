"""
module for testing project_functions.py


pytest -s -vv test_project_functions.py
"""

import pytest
import gzip
import os
import sys
import json
import tablib
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from boris import project_functions
from boris import config


@pytest.mark.parametrize("suffix", [".boris", ".boris.gz"])
def test_write_project_replaces_complete_document(tmp_path, suffix):
    directory = tmp_path / "saved"
    directory.mkdir()
    filename = directory / ("project" + suffix)
    project_functions.write_project_json(str(filename), {"name": "first"}, None)
    project_functions.write_project_json(str(filename), {"name": "Mélodie", "time": Decimal("12.375")}, 2)
    raw = filename.read_bytes()
    text = gzip.decompress(raw).decode("utf-8") if suffix.endswith(".gz") else raw.decode("utf-8")
    assert json.loads(text) == {"name": "Mélodie", "time": 12.375}
    assert list(directory.iterdir()) == [filename]


@pytest.mark.parametrize("suffix", [".boris", ".boris.gz"])
@pytest.mark.parametrize("failure", ["partial_write", "interrupted", "commit"])
def test_unsuccessful_project_write_preserves_previous_file(tmp_path, monkeypatch, suffix, failure):
    directory = tmp_path / "saved"
    directory.mkdir()
    filename = directory / ("project" + suffix)
    project_functions.write_project_json(str(filename), {"name": "first"}, None)
    previous = filename.read_bytes()

    class FailedSave(project_functions.QSaveFile):
        def write(self, data):
            if failure == "commit":
                return super().write(data)
            assert super().write(data[:4]) == 4
            if failure == "interrupted":
                raise KeyboardInterrupt
            return 4

        def commit(self):
            assert failure == "commit"
            return False

    with monkeypatch.context() as m:
        m.setattr(project_functions, "QSaveFile", FailedSave)
        with pytest.raises(KeyboardInterrupt if failure == "interrupted" else OSError):
            project_functions.write_project_json(str(filename), {"name": "second"}, None)
    assert filename.read_bytes() == previous
    assert list(directory.iterdir()) == [filename]
    project_functions.write_project_json(str(filename), {"name": "second"}, None)
    assert filename.read_bytes() != previous


class Test_behavior_category(object):
    def test_1(self):
        pj = json.loads(Path("files/test.boris").read_text())
        assert project_functions.behavior_category(pj[config.ETHOGRAM]) == {"p": "", "s": "", "q": "", "r": "", "m": ""}


class Test_project2dataframe(object):
    def test_media_source_duration_and_fps_follow_concatenated_media(self):
        pj = {
            config.INDEPENDENT_VARIABLES: {},
            config.ETHOGRAM: {
                "0": {
                    "type": config.POINT_EVENT,
                    "key": "p",
                    "code": "P",
                    "description": "",
                    "color": "",
                    "category": "",
                    "modifiers": {},
                }
            },
            config.OBSERVATIONS: {
                "obs1": {
                    "date": "2026-06-26T10:00:00",
                    "description": "",
                    "type": config.MEDIA,
                    config.FILE: {config.PLAYER1: ["video1.mp4", "video2.mp4"]},
                    config.MEDIA_INFO: {
                        config.LENGTH: {"video1.mp4": 1.0, "video2.mp4": 2.0},
                        config.FPS: {"video1.mp4": 25.0, "video2.mp4": 50.0},
                    },
                    config.INDEPENDENT_VARIABLES: {},
                    config.EVENTS: [
                        [0.5, "S1", "P", "", "", 0],
                        [1.0, "S1", "P", "", "", 0],
                        [1.2, "S1", "P", "", "", 0],
                        [3.0, "S1", "P", "", "", 0],
                    ],
                }
            },
        }

        message, df = project_functions.project2dataframe(pj, ["obs1"])

        assert message == ""
        assert df["Source"].tolist() == ["video1.mp4", "video2.mp4", "video2.mp4", "video2.mp4"]
        assert df["Media duration (s)"].tolist() == [1.0, 2.0, 2.0, 2.0]
        assert df["FPS (frame/s)"].tolist() == [25.0, 50.0, 50.0, 50.0]


class Test_check_coded_behaviors(object):
    def test_1(self):
        pj = json.loads(Path("files/test.boris").read_text())
        assert project_functions.check_coded_behaviors(pj) == set()


class Test_check_if_media_available(object):
    def test_media_not_available(self):
        pj = json.loads(Path("files/test.boris").read_text())

        assert project_functions.check_if_media_available(pj[config.OBSERVATIONS]["offset positif"], "files/test.boris") == (
            False,
            "Media file <b>video_test_25fps_360s.mp4</b> was not found",
        )

    def test_live_observation(self):
        pj = json.loads(Path("files/test.boris").read_text())

        assert project_functions.check_if_media_available(pj[config.OBSERVATIONS]["live"], "files/test.boris") == (True, "")

    """
    def test_media_available(self):
        pj = json.loads(Path("files/test_without_media_files_paths.boris").read_text())

        assert project_functions.check_if_media_available(pj[OBSERVATIONS]["geese1"],
                                                          'files/test.boris') == (True, "")
    """


class Test_check_project_integrity(object):
    def test_observation_not_paired(self):
        """
        one observation not paired
        """
        pj = json.loads(Path("files/test.boris").read_text())

        results = project_functions.check_project_integrity(pj, config.HHMMSS, "files/test.boris", media_file_available=False)

        assert (
            "Observation: <b>live not paired</b><br>"
            "The behavior <b>s</b>  is not PAIRED for subject \"<b>No focal subject</b>\" at <b>00:00:26.862</b>"
        ) in results

    def test_modifiers_with_trailing_spaces(self):
        """
        Project containing some modifiers with trailing spaces
        """

        pj = json.loads(Path("files/test_with_leading_trailing_spaces_in_modifiers.boris").read_text())

        results = project_functions.check_project_integrity(
            pj, config.HHMMSS, "files/test_with_leading_trailing_spaces_in_modifiers.boris", media_file_available=False
        )

        # print(results)
        # assert results == '''The following modifier defined in ethogram has leading/trailing spaces: <b>a&#9608;&#9608;&#9608;</b><br><br>The following modifier defined in ethogram has leading/trailing spaces: <b>c&#9608;&#9608;</b><br><br>The following modifier defined in ethogram has leading/trailing spaces: <b>c&#9608;</b><br><br>The following modifier defined in ethogram has leading/trailing spaces: <b>d&#9608;&#9608;</b>'''
        assert (
            "The following <b>modifier</b> defined in ethogram has leading/trailing spaces or special chars: <b>a&#9608;&#9608;&#9608;</b>"
            "<br><br>The following <b>modifier</b> defined in ethogram has leading/trailing spaces or special chars: <b>c&#9608;&#9608;</b>"
            "<br><br>The following <b>modifier</b> defined in ethogram has leading/trailing spaces or special chars: <b>c&#9608;</b>"
            "<br><br>The following <b>modifier</b> defined in ethogram has leading/trailing spaces or special chars: <b>d&#9608;&#9608;</b>"
        ) in results


class Test_check_state_events_obs(object):
    def test_observation_ok(self):
        pj = json.loads(Path("files/test.boris").read_text())

        results = project_functions.check_state_events_obs(
            "offset positif", pj[config.ETHOGRAM], pj[config.OBSERVATIONS]["offset positif"], config.HHMMSS
        )
        # print(results)

        assert results == (True, "No problem detected")

    def test_observation_not_paired(self):
        pj = json.loads(Path("files/test.boris").read_text())

        results = project_functions.check_state_events_obs(
            "live not paired", pj[config.ETHOGRAM], pj[config.OBSERVATIONS]["live not paired"], config.HHMMSS
        )
        # print(results)

        assert results == (False, 'The behavior <b>s</b>  is not PAIRED for subject "<b>No focal subject</b>" at <b>00:00:26.862</b><br>')


class Test_export_observations_list(object):
    @pytest.mark.usefixtures("before")
    def test1(self):
        pj = json.loads(Path("files/test2.boris").read_text())
        selected_observations = [x for x in pj[config.OBSERVATIONS]]

        result = project_functions.export_observations_list(
            pj=pj, file_name="output/export_observations_list_test1.tsv", selected_observations=selected_observations, output_format="tsv"
        )
        assert result == (0, "")
        dataset = tablib.Dataset().load(Path("output/export_observations_list_test1.tsv").read_text(), format="tsv")
        assert dataset.headers[:5] == ["Observation id", "Date", "Description", "Subjects", "Observation duration (s)"]
        assert len(dataset) == len(selected_observations)


class Test_media_full_path(object):
    def test_file_and_dir(self):
        expected = str(Path.cwd() / "files" / "geese1.mp4")
        assert project_functions.full_path("geese1.mp4", os.getcwd() + "/files/test.boris") == expected

    def test_file_not_found(self):
        assert project_functions.full_path("geese1.xxx", os.getcwd() + "/files/test.boris") == ""

    def test_project_file_not_found(self):
        assert project_functions.full_path("geese1.xxx", os.getcwd() + "/files/test.xxx.boris") == ""


class Test_remove_media_files_path(object):
    def test_1(self, monkeypatch):
        """
        test the deletion of the media files path in project
        """

        pj = json.loads(Path("files/test2.boris").read_text())
        monkeypatch.setattr(project_functions.dialog, "MessageDialog", lambda *args: config.YES)
        changed = project_functions.remove_media_files_path(pj, "files/test2.boris")

        assert changed is True
        assert pj == json.loads(Path("files/test_without_media_files_paths.boris").read_text())


"""

def test_observation_total_length1():
    out = project_functions.observation_total_length(pj[OBSERVATIONS]["live"])
    assert out == Decimal("26.63")
    return out

def test_observation_total_length2():
    out = project_functions.observation_total_length(pj[OBSERVATIONS]["observation #1"])
    assert out == Decimal("225.6399999999999863575794734")
    return out


for f in [test_remove_media_files_path,
          test_media_full_path1,
          test_observation_total_length1,
          test_observation_total_length2,
          ]:
    print(f)
    print(f())
    print("=====================================")

"""
