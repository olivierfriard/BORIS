"""
BORIS
Behavioral Observation Research Interactive Software
Copyright 2012-2026 Olivier Friard

This file is part of BORIS.

  BORIS is free software; you can redistribute it and/or modify
  it under the terms of the GNU General Public License as published by
  the Free Software Foundation; either version 3 of the License, or
  any later version.

  BORIS is distributed in the hope that it will be useful,
  but WITHOUT ANY WARRANTY; without even the implied warranty of
  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
  GNU General Public License for more details.

  You should have received a copy of the GNU General Public License
  along with this program; if not see <http://www.gnu.org/licenses/>.

"""

import datetime as dt
import html
import logging
import os
import subprocess
import sys
import tempfile
import time
from collections import deque
from decimal import Decimal as dec
from math import floor, log2
from pathlib import Path

from matplotlib import pyplot
from PySide6 import QtTest
from PySide6.QtCore import QDateTime, Qt, QTimer
from PySide6.QtGui import QFont, QIcon, QTextCursor
from PySide6.QtWidgets import (
    QComboBox,
    QDateTimeEdit,
    QDockWidget,
    QFileDialog,
    QMainWindow,
    QMessageBox,
    QSlider,
    QTableWidgetItem,
)

from . import config as cfg
from . import (
    dialog,
    gui_utilities,
    menu_options,
    observation,
    player_dock_widget,
    plot_data_module,
    plot_spectrogram_rt,
    plot_waveform_rt,
    project_functions,
    select_observations,
    state_events,
    video_operations,
)
from . import utilities as util

logger = logging.getLogger(__name__)


def _shutdown_mpv_player(player, player_number: int, ipc_mode: bool, release_video_output=None) -> None:
    """Stop playback, release the render context, and terminate the player.

    Function written by Codex - ChatGPT 6.
    """
    try:
        player.stop()
    except Exception as exc:
        logger.warning(f"Error stopping MPV player #{player_number}: {exc}")

    if ipc_mode:
        process = getattr(player, "process", None)
        if process is None:
            return

        try:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
        except Exception as exc:
            logger.warning(f"Error stopping MPV process #{player_number}: {exc}")
        return

    if hasattr(player, "_log_handler"):
        player._log_handler = None

    if release_video_output is not None:
        release_video_output()

    terminate = getattr(player, "terminate", None)
    if terminate is None:
        return

    try:
        terminate()
    except Exception as exc:
        logger.warning(f"Error terminating MPV player #{player_number}: {exc}")


def close_observation(self):
    """
    close current observation
    """

    logger.info(f"Close observation (player type: {self.playerType})")

    # check observation state events

    flag_ok, msg = project_functions.check_state_events_obs(
        self.observationId,
        self.pj[cfg.ETHOGRAM],
        self.pj[cfg.OBSERVATIONS][self.observationId],
        time_format=cfg.HHMMSS,
    )

    if not flag_ok:
        out = f"The current observation has state event(s) that are not PAIRED:<br><br>{msg}"
        results = dialog.Results_dialog_exit_code()
        results.setWindowTitle(f"{cfg.programName} - Check selected observations")
        results.ptText.setReadOnly(True)
        results.ptText.appendHtml(out)

        results.pb1.setText("Close observation")
        results.pb2.setText("Return to observation")
        if self.playerType == cfg.IMAGES:
            results.pb3.setVisible(False)
        else:
            results.pb3.setText("Fix unpaired state events")

        r = results.exec()
        if r == 2:  # Return to observation
            return
        if r == 3:  # Fix unpaired state events
            state_events.fix_unpaired_events(self, silent_mode=True)

    self.saved_state = self.saveState()

    if self.playerType == cfg.MEDIA:
        self.media_scan_sampling_mem = []
        logger.info("Stop plot timer")
        self.plot_timer.stop()

        if self.MPV_IPC_MODE:
            self.main_window_activation_timer.stop()

        observation_files = self.pj[cfg.OBSERVATIONS][self.observationId][cfg.FILE]
        for i, player_dock in enumerate(self.dw_player):
            player_number = str(i + 1)
            if observation_files.get(player_number, None):
                logging.info(f"Stop player #{player_number}")

                if self.MPV_IPC_MODE:
                    player_dock.player.stop()
                    try:
                        if hasattr(player_dock.player, "close"):
                            player_dock.player.close()
                        player_dock.player.process.terminate()
                        try:
                            player_dock.player.process.wait(timeout=3)  # wait up to 3s
                        except subprocess.TimeoutExpired:
                            player_dock.player.process.kill()  # force if still alive
                    except Exception as e:
                        logging.warning(f"Error stopping MPV process #{i}: {e}")
                else:
                    _shutdown_mpv_player(
                        player_dock.player,
                        i + 1,
                        self.MPV_IPC_MODE,
                        release_video_output=getattr(player_dock, "release_video_output", None),
                    )

        # for i, player in enumerate(self.dw_player):
        #    if (
        #        str(i + 1) in self.pj[cfg.OBSERVATIONS][self.observationId][cfg.FILE]
        #        and self.pj[cfg.OBSERVATIONS][self.observationId][cfg.FILE][str(i + 1)]
        #    ):
        #        logging.info(f"Stop player #{i + 1}")
        #        player.player.stop()
        #
        #        if self.MPV_IPC_MODE:
        #            try:
        #                if hasattr(player.player, "close"):
        #                    player.player.close()
        #                player.player.process.terminate()
        #                try:
        #                    player.player.process.wait(timeout=3)  # wait up to 3s
        #                except subprocess.TimeoutExpired:
        #                    player.player.process.kill()  # force if still alive
        #            except Exception as e:
        #                logging.warning(f"Error stopping MPV process #{i}: {e}")
        # if player_number in observation_files and observation_files[player_number]:

        # self.verticalLayout_3.removeWidget(self.video_slider)
        self.verticalLayout_9.removeWidget(self.video_slider)

        if self.video_slider is not None:
            self.video_slider.setVisible(False)
            self.video_slider.deleteLater()
            self.video_slider = None

    if self.playerType == cfg.LIVE:
        self.live_timer.stop()
        self.pb_live_obs.setEnabled(False)
        self.w_live.setVisible(False)
        self.liveObservationStarted = False
        self.liveStartTime = None

    if cfg.PLOT_DATA in self.pj[cfg.OBSERVATIONS][self.observationId] and self.pj[cfg.OBSERVATIONS][self.observationId][cfg.PLOT_DATA]:
        for x in self.ext_data_timer_list:
            x.stop()
        for pd in self.plot_data:
            self.plot_data[pd].close_plot()

    logger.info("close tool window")

    self.close_observation_tools()

    self.observationId = ""

    # delete undo queue
    self.undo_queue = deque()
    self.undo_description = deque()

    if self.playerType in (cfg.MEDIA, cfg.IMAGES):
        for dw in self.dw_player:
            logger.info("remove dock widget")
            dw.setObjectName("")
            self.removeDockWidget(dw)
            dw.deleteLater()
        self.dw_player = []

    self.statusbar.showMessage("", 0)

    self.dwEvents.setVisible(False)
    self.dw_info.setVisible(False)

    self.w_obs_info.setVisible(False)

    self.lb_current_media_time.clear()
    self.lb_player_status.clear()
    self.lb_video_info.clear()
    self.lb_zoom_level.clear()

    self.currentSubject = ""
    self.lbFocalSubject.setText(cfg.NO_FOCAL_SUBJECT)

    # clear current state(s) column in subjects table
    for i in range(self.twSubjects.rowCount()):
        self.twSubjects.item(i, len(cfg.subjectsFields)).setText("")

    for w in (self.lbTimeOffset, self.lb_obs_time_interval):
        w.clear()
    self.play_rate, self.playerType = 1, ""

    menu_options.update_menu(self)

    logger.info(f"Observation {self.playerType} closed")


def export_observations_list_clicked(self):
    """
    export the list of observations
    """

    resultStr, selected_observations = select_observations.select_observations2(self, cfg.MULTIPLE)
    if not resultStr or not selected_observations:
        return

    file_formats = (
        cfg.TSV,
        cfg.CSV,
        cfg.ODS,
        cfg.XLSX,
        cfg.XLS,
        cfg.HTML,
    )

    file_name, filter_ = QFileDialog().getSaveFileName(self, "Export list of selected observations", "", ";;".join(file_formats))

    if not file_name:
        return

    output_format = cfg.FILE_NAME_SUFFIX[filter_]
    if Path(file_name).suffix != "." + output_format:
        file_name = str(Path(file_name)) + "." + output_format
        # check if file name with extension already exists
        if Path(file_name).is_file():
            if (
                dialog.MessageDialog(
                    cfg.programName,
                    f"The file {file_name} already exists.",
                    (cfg.CANCEL, cfg.OVERWRITE),
                )
                == cfg.CANCEL
            ):
                return

    r, msg = project_functions.export_observations_list(self.pj, selected_observations, file_name, output_format)
    if r:
        QMessageBox.warning(self, cfg.programName, f"File not created due to an error: {msg}")


def observations_list(self):
    """
    show list of all observations of current project
    """

    logger.debug("observations list")

    if self.playerType in cfg.VIEWERS:
        close_observation(self)

    result, selected_obs = select_observations.select_observations2(self, cfg.SINGLE)

    if not selected_obs:
        # activate main window
        self.activateWindow()
        return

    if self.observationId:
        self.hide_data_files()
        response = dialog.MessageDialog(
            cfg.programName,
            "The current observation will be closed. Do you want to continue?",
            (cfg.YES, cfg.NO),
        )
        if response == cfg.NO:
            self.show_data_files()
            # activate main window
            self.activateWindow()

            return ""
        else:
            close_observation(self)

        QtTest.QTest.qWait(1000)

    if result == cfg.OPEN:
        load_observation(self, selected_obs[0], cfg.OBS_START)

    if result == cfg.VIEW:
        load_observation(self, selected_obs[0], cfg.VIEW)

    if result == cfg.EDIT:
        if self.observationId != selected_obs[0]:
            new_observation(self, mode=cfg.EDIT, obsId=selected_obs[0])  # observation id to edit
        else:
            QMessageBox.warning(
                self,
                cfg.programName,
                (f"The observation <b>{self.observationId}</b> is running!<br>Close it before editing."),
            )

    logger.debug("end observations list")
    # activate main window
    self.activateWindow()


def open_observation(self, mode: str) -> str:
    """
    start or view an observation

    Args:
        mode (str): "start" to start observation
                    "view" to view observation
    """

    logger.debug("open observation")

    # check if current observation must be closed to open a new one
    if self.observationId:
        self.hide_data_files()
        response = dialog.MessageDialog(
            cfg.programName,
            "The current observation will be closed. Do you want to continue?",
            (cfg.YES, cfg.NO),
        )
        if response == cfg.NO:
            self.show_data_files()
            return ""
        else:
            close_observation(self)
    selected_observations = []
    if mode == cfg.OBS_START:
        _, selected_observations = select_observations.select_observations2(self, cfg.OPEN)
    if mode == cfg.VIEW:
        _, selected_observations = select_observations.select_observations2(self, cfg.VIEW)

    if selected_observations:
        return load_observation(self, selected_observations[0], mode)
    else:
        return ""


def load_observation(self, obs_id: str, mode: str = cfg.OBS_START) -> str:
    """
    load observation obs_id

    Args:
        obsId (str): observation id
        mode (str): "start" to start observation
                    "view"  to view observation
    """

    logger.debug("load observation")

    if obs_id not in self.pj[cfg.OBSERVATIONS]:
        return "Error: Observation not found"

    if self.pj[cfg.OBSERVATIONS][obs_id][cfg.TYPE] not in (
        cfg.IMAGES,
        cfg.LIVE,
        cfg.MEDIA,
    ):
        return f"Error: Observation type {self.pj[cfg.OBSERVATIONS][obs_id][cfg.TYPE]} not found"

    self.observationId = obs_id

    if self.pj[cfg.OBSERVATIONS][self.observationId][cfg.TYPE] == cfg.IMAGES:
        self.image_idx = 0
        self.images_list = []

        if mode == cfg.OBS_START:
            self.playerType = cfg.IMAGES
            initialize_new_images_observation(self)

        if mode == cfg.VIEW:
            self.playerType = cfg.VIEWER_IMAGES
            self.dwEvents.setVisible(True)
            self.dw_info.setVisible(True)

    if self.pj[cfg.OBSERVATIONS][self.observationId][cfg.TYPE] == cfg.LIVE:
        if mode == cfg.OBS_START:
            initialize_new_live_observation(self)

        if mode == cfg.VIEW:
            self.playerType = cfg.VIEWER_LIVE
            self.dwEvents.setVisible(True)
            self.dw_info.setVisible(True)

    if self.pj[cfg.OBSERVATIONS][self.observationId][cfg.TYPE] == cfg.MEDIA:
        if mode == cfg.OBS_START and not initialize_new_media_observation(self):
            close_observation(self)
            return "Error: loading observation problem"

        if mode == cfg.VIEW:
            self.playerType = cfg.VIEWER_MEDIA
            self.dwEvents.setVisible(True)
            self.dw_info.setVisible(True)

    self.load_tw_events(self.observationId)

    menu_options.update_menu(self)
    # title of dock widget  “  ”
    self.dwEvents.setWindowTitle(f"Events for “{self.observationId}” observation")
    self.dw_info.setWindowTitle("Information")

    logger.debug("end load observation")
    return ""


def edit_observation(self, edit_current_observation: bool = False) -> None:
    """
    edit observation
    """

    logger.debug("edit_observation function")

    mem_observationId: str | None = None
    # check if current observation must be closed to open a new one
    if self.observationId:
        mem_observationId = self.observationId
        # hide data plot
        self.hide_data_files()
        if (
            dialog.MessageDialog(
                cfg.programName,
                "The current observation will be closed. Do you want to continue?",
                (cfg.YES, cfg.NO),
            )
            == cfg.NO
        ):
            # restore plots
            self.show_data_files()
            return
        else:
            close_observation(self)

    if edit_current_observation and mem_observationId is not None:
        selected_observations = [mem_observationId]
    else:
        _, selected_observations = select_observations.select_observations2(self, cfg.EDIT, windows_title="Edit observation")

    if selected_observations:
        new_observation(self, mode=cfg.EDIT, obsId=selected_observations[0])


def remove_observations(self):
    """
    remove observations from project file
    """

    _, selected_observations = select_observations.select_observations2(self, cfg.MULTIPLE, windows_title="Remove observations")
    if not selected_observations:
        return

    if len(selected_observations) > 1:
        msg = "all the selected observations"
    else:
        msg = "the selected observation"
    response = dialog.MessageDialog(
        cfg.programName,
        (
            "<b>The removal of observations is irreversible (better make a backup of your project before?)</b>."
            f"<br>Are you sure to remove {msg}?<br><br>"
            f"{'<br>'.join(selected_observations)}"
        ),
        (cfg.YES, cfg.CANCEL),
    )
    if response == cfg.YES:
        # ask to close the current observation if it must be removed from the project
        if self.observationId in selected_observations:
            self.hide_data_files()
            if (
                dialog.MessageDialog(
                    cfg.programName,
                    "The current observation will be removed from the projject. Do you want to continue?",
                    (cfg.YES, cfg.NO),
                )
                == cfg.NO
            ):
                self.show_data_files()
                return
            else:
                close_observation(self)

        for obs_id in selected_observations:
            del self.pj[cfg.OBSERVATIONS][obs_id]
            self.project_changed()


def coding_time(observations: dict, observations_list: list) -> tuple[dec | None, dec | None, dec | None]:
    """
    returns first even timestamp, last event timestamp and duration of observation

    Args:
        observations (dict): observations of project
        observations_list (list): list of selected observations

    Returns:
        decimal.Decimal: time of first coded event, None if no event, dec(NaN) if no timestamp
        decimal.Decimal: time of last coded event, None if no event, dec(NaN) if no timestamp
        decimal.Decimal: duration of coding, None if no event, dec(NaN) if no timestamp

    """
    start_coding_list = []
    end_coding_list = []
    for obs_id in observations_list:
        observation = observations[obs_id]
        if observation[cfg.EVENTS]:
            event_times = [dec(str(event[cfg.EVENT_TIME_FIELD_IDX])) for event in observation[cfg.EVENTS]]
            # check if events contain a NA timestamp
            if [event_time for event_time in event_times if event_time.is_nan()]:
                return dec("NaN"), dec("NaN"), dec("NaN")
            start_coding_list.append(event_times[0])
            end_coding_list.append(event_times[-1])

    if not start_coding_list:
        start_coding = None
    else:
        if start_coding_list == [x for x in start_coding_list if not x.is_nan()]:
            start_coding = min([x for x in start_coding_list if not x.is_nan()])
        else:
            start_coding = dec("NaN")

    if not end_coding_list:
        end_coding = None
    else:
        if end_coding_list == [x for x in end_coding_list if not x.is_nan()]:
            end_coding = min([x for x in end_coding_list if not x.is_nan()])
        else:
            end_coding = dec("NaN")

    if any((start_coding is None, end_coding is None)):
        coding_duration = None
    elif any((start_coding.is_nan(), end_coding.is_nan())):
        coding_duration = dec("NaN")
    else:
        coding_duration = end_coding - start_coding

    return start_coding, end_coding, coding_duration


def time_intervals_range(observations: dict, observations_list: list) -> tuple[dec | None, dec | None]:
    """
    returns earliest start interval and latest end interval

    Args:
        observations (dict): observations of project
        observations_list (list): list of selected observations

    Returns:
        decimal.Decimal: time of earliest start interval
        decimal.Decimal: time of latest end interval

    """
    start_interval_list: list = []
    end_interval_list: list = []
    for obs_id in observations_list:
        observation = observations[obs_id]
        offset = observation[cfg.TIME_OFFSET]
        # check if observation interval is defined
        if (
            not observation.get(cfg.OBSERVATION_TIME_INTERVAL, [None, None])[0]
            and not observation.get(cfg.OBSERVATION_TIME_INTERVAL, [None, None])[1]
        ):
            return None, None

        start_interval_list.append(dec(observation[cfg.OBSERVATION_TIME_INTERVAL][0]) + offset)
        end_interval_list.append(dec(observation[cfg.OBSERVATION_TIME_INTERVAL][1]) + offset)

    if not start_interval_list:
        earliest_start_interval = None
    else:
        earliest_start_interval = min([x for x in start_interval_list])

    if not end_interval_list:
        latest_end_interval = None
    else:
        latest_end_interval = max([x for x in end_interval_list])

    return earliest_start_interval, latest_end_interval


def observation_total_length(observation: dict) -> dec:
    """
    Observation media duration (if any)

    media observation: if media duration is not available returns 0
                       if more media are queued, returns sum of media duration
                       if the last event is recorded after the length of media returns the last event time

    live observation: returns last event time

    observation from pictures: returns last event
                               if no events returns dec(0)
                               if no time returns dec(-2)


    Args:
        observation (dict): observation dictionary

    Returns:
        decimal.Decimal: total length in seconds (-2 if observation from pictures)

    """

    if observation[cfg.TYPE] == cfg.IMAGES:
        if observation[cfg.EVENTS]:
            try:
                first_event = obs_length = min(observation[cfg.EVENTS])[cfg.TW_OBS_FIELD[cfg.IMAGES]["time"]]
                last_event = obs_length = max(observation[cfg.EVENTS])[cfg.TW_OBS_FIELD[cfg.IMAGES]["time"]]
                obs_length = last_event - first_event
            except Exception:
                logger.critical("Length of observation from images not available")
                obs_length = dec(-2)
        else:
            obs_length = dec(0)
        return obs_length

    if observation[cfg.TYPE] == cfg.LIVE:
        if observation[cfg.EVENTS]:
            obs_length = max(observation[cfg.EVENTS])[cfg.EVENT_TIME_FIELD_IDX]
        else:
            obs_length = dec(0)
        return obs_length

    if observation[cfg.TYPE] == cfg.MEDIA:
        media_max_total_length = dec(0)

        media_total_length = {}

        for nplayer in observation[cfg.FILE]:
            if not observation[cfg.FILE][nplayer]:
                continue

            media_total_length[nplayer] = dec(0)
            for mediaFile in observation[cfg.FILE][nplayer]:
                mediaLength = 0
                try:
                    mediaLength = observation[cfg.MEDIA_INFO][cfg.LENGTH][mediaFile]
                    media_total_length[nplayer] += dec(mediaLength)
                except Exception:
                    logger.critical(f"media length not found for {mediaFile}")
                    mediaLength = -1
                    media_total_length[nplayer] = -1
                    break

        if -1 in [media_total_length[x] for x in media_total_length]:
            return dec(-1)

        # totalMediaLength = max([total_media_length[x] for x in total_media_length])

        media_max_total_length = max([media_total_length[x] for x in media_total_length])

        if observation[cfg.EVENTS]:
            media_max_total_length = max(media_max_total_length, max(observation[cfg.EVENTS])[cfg.EVENT_TIME_FIELD_IDX])

        return media_max_total_length

    logger.critical("observation not LIVE nor MEDIA")

    return dec(0)


def media_duration(observations: dict, selected_observations: list) -> tuple[dec | None, dec | None]:
    """
    maximum media duration and total media duration of selected observations

    Args:
        observations (dict): observations dict
        selected_observations (list): list of selected observations

    Returns:
        decimal.Decimal: maximum media duration for all observations, None if observation not from media
        decimal.Decimal: total media duration for all observations, None if observation not from media
    """
    max_media_duration_all_obs = dec("0.0")
    total_media_duration_all_obs = dec("0.0")
    for obs_id in selected_observations:
        if observations[obs_id][cfg.TYPE] != cfg.MEDIA:
            return None, None
        total_media_duration = dec(0)

        nplayer = "1"  # check only player 1 as it must contain the longest media file
        for media_file in observations[obs_id][cfg.FILE][nplayer]:
            try:
                media_duration = observations[obs_id][cfg.MEDIA_INFO][cfg.LENGTH][media_file]
                total_media_duration += dec(media_duration)
            except Exception:
                logger.critical(f"media length not found for {media_file}")
                return None, None
        total_media_duration_all_obs += total_media_duration
        max_media_duration_all_obs = max(max_media_duration_all_obs, total_media_duration)

    return max_media_duration_all_obs, total_media_duration_all_obs


def observation_length(pj: dict, selected_observations: list) -> tuple:
    """
    max length of selected observations
    total media length

    Args:
        selected_observations (list): list of selected observations

    Returns:
        decimal.Decimal: maximum media length for all observations
        decimal.Decimal: total media length for all observations
    """
    selectedObsTotalMediaLength = dec("0.0")
    max_obs_length = dec(0)
    for obs_id in selected_observations:
        obs_length = observation_total_length(pj[cfg.OBSERVATIONS][obs_id])
        if obs_length == dec(-2):  # IMAGES OBS with time not available
            selectedObsTotalMediaLength = dec(-2)
            break
        if obs_length in [dec(0), dec(-1)]:
            selectedObsTotalMediaLength = dec(-1)
            break
        max_obs_length = max(max_obs_length, obs_length)
        selectedObsTotalMediaLength += obs_length

    # an observation media length is not available
    if selectedObsTotalMediaLength == -1:
        # propose to user to use max event time
        if (
            dialog.MessageDialog(
                cfg.programName,
                (f"The observation length is not available (<b>{obs_id}</b>).<br>Use last event time as observation length?"),
                (cfg.YES, cfg.NO),
            )
            == cfg.YES
        ):
            try:
                maxTime = dec(0)  # max length for all events all subjects
                max_length = dec(0)
                for obs_id in selected_observations:
                    if pj[cfg.OBSERVATIONS][obs_id][cfg.EVENTS]:
                        maxTime += max(pj[cfg.OBSERVATIONS][obs_id][cfg.EVENTS])[0]
                        max_length = max(max_length, max(pj[cfg.OBSERVATIONS][obs_id][cfg.EVENTS])[0])

                logger.debug(f"max time all events all subjects: {maxTime}")

                max_obs_length = max_length
                selectedObsTotalMediaLength = maxTime
            except Exception:
                max_obs_length = dec(-1)
                selectedObsTotalMediaLength = dec(-1)

        else:
            max_obs_length = dec(-1)
            selectedObsTotalMediaLength = dec(-1)

    if selectedObsTotalMediaLength == dec(-2):  # IMAGES OBS with time not available
        max_obs_length = dec("NaN")
        selectedObsTotalMediaLength = dec("NaN")

    return (max_obs_length, selectedObsTotalMediaLength)


def new_observation(self, mode: str = cfg.NEW, obsId: str = "") -> None:
    """
    define a new observation or edit an existing observation

    Args:
        mode (str): NEW or EDIT
        obsId (str): observation Id to be edited

    Retruns:
        None

    """
    logger.debug("new_observation function")

    # check if current observation must be closed to create a new one
    if mode == cfg.NEW and self.observationId:
        self.hide_data_files()
        if (
            dialog.MessageDialog(
                cfg.programName,
                "The current observation will be closed. Do you want to continue?",
                (cfg.YES, cfg.NO),
            )
            == cfg.NO
        ):
            self.show_data_files()
            return
        else:
            close_observation(self)

    observationWindow = observation.Observation(
        tmp_dir=self.ffmpeg_cache_dir if (self.ffmpeg_cache_dir and Path(self.ffmpeg_cache_dir).is_dir()) else tempfile.gettempdir(),
        project_path=self.projectFileName,
        converters=self.pj.get(cfg.CONVERTERS, {}),
        time_format=self.config_param["time_format"],
    )

    observationWindow.pj = dict(self.pj)
    observationWindow.sw_observation_type.setCurrentIndex(0)  # no observation type
    observationWindow.mode = mode
    observationWindow.mem_obs_id = obsId
    observationWindow.chunk_length = self.chunk_length
    observationWindow.dteDate.setDateTime(QDateTime.currentDateTime())
    # observationWindow.de_date_offset.setDateTime(QDateTime.currentDateTime())
    observationWindow.ffmpeg_bin = self.ffmpeg_bin
    observationWindow.project_file_name = self.projectFileName
    observationWindow.rb_no_time.setChecked(True)

    # add independent variables
    if cfg.INDEPENDENT_VARIABLES in self.pj:
        observationWindow.twIndepVariables.setRowCount(0)
        for i in util.sorted_keys(self.pj[cfg.INDEPENDENT_VARIABLES]):
            observationWindow.twIndepVariables.setRowCount(observationWindow.twIndepVariables.rowCount() + 1)

            # label
            item = QTableWidgetItem()
            indepVarLabel = self.pj[cfg.INDEPENDENT_VARIABLES][i]["label"]
            item.setText(indepVarLabel)
            item.setFlags(Qt.ItemIsEnabled)
            observationWindow.twIndepVariables.setItem(observationWindow.twIndepVariables.rowCount() - 1, 0, item)

            # var type
            item = QTableWidgetItem()
            item.setText(self.pj[cfg.INDEPENDENT_VARIABLES][i]["type"])
            item.setFlags(Qt.ItemIsEnabled)  # not modifiable
            observationWindow.twIndepVariables.setItem(observationWindow.twIndepVariables.rowCount() - 1, 1, item)

            # var value
            item = QTableWidgetItem()
            # check if obs has independent variables and var label is a key
            if (
                mode == cfg.EDIT
                and cfg.INDEPENDENT_VARIABLES in self.pj[cfg.OBSERVATIONS][obsId]
                and indepVarLabel in self.pj[cfg.OBSERVATIONS][obsId][cfg.INDEPENDENT_VARIABLES]
            ):
                txt = self.pj[cfg.OBSERVATIONS][obsId][cfg.INDEPENDENT_VARIABLES][indepVarLabel]

            elif mode == cfg.NEW:
                txt = self.pj[cfg.INDEPENDENT_VARIABLES][i]["default value"]
            else:
                txt = ""

            if self.pj[cfg.INDEPENDENT_VARIABLES][i]["type"] == cfg.SET_OF_VALUES:
                comboBox = QComboBox()
                comboBox.addItems(self.pj[cfg.INDEPENDENT_VARIABLES][i]["possible values"].split(","))
                if txt in self.pj[cfg.INDEPENDENT_VARIABLES][i]["possible values"].split(","):
                    comboBox.setCurrentIndex(self.pj[cfg.INDEPENDENT_VARIABLES][i]["possible values"].split(",").index(txt))
                observationWindow.twIndepVariables.setCellWidget(observationWindow.twIndepVariables.rowCount() - 1, 2, comboBox)

            elif self.pj[cfg.INDEPENDENT_VARIABLES][i]["type"] == cfg.TIMESTAMP:
                cal = QDateTimeEdit()
                cal.setDisplayFormat("yyyy-MM-dd hh:mm:ss.zzz")
                cal.setCalendarPopup(True)
                if len(txt) == len("yyyy-MM-ddThh:mm:ss"):
                    txt += ".000"
                cal.setDateTime(QDateTime.fromString(txt, "yyyy-MM-ddThh:mm:ss.zzz"))

                observationWindow.twIndepVariables.setCellWidget(observationWindow.twIndepVariables.rowCount() - 1, 2, cal)
            else:
                item.setText(txt)
                observationWindow.twIndepVariables.setItem(observationWindow.twIndepVariables.rowCount() - 1, 2, item)

        observationWindow.twIndepVariables.resizeColumnsToContents()

    # adapt time offset for current time format
    if self.config_param["time_format"] == cfg.S:
        observationWindow.obs_time_offset.rb_seconds.setChecked(True)
    if self.config_param["time_format"] == cfg.HHMMSS:
        observationWindow.obs_time_offset.rb_time.setChecked(True)

    observationWindow.obs_time_offset.set_time(dec(0))

    if mode == cfg.EDIT:
        observationWindow.setWindowTitle(f'Edit observation "{obsId}"')
        observationWindow.leObservationId.setText(obsId)

        # check date format for old versions of BORIS app
        try:
            time.strptime(self.pj[cfg.OBSERVATIONS][obsId]["date"], "%Y-%m-%d %H:%M")
            self.pj[cfg.OBSERVATIONS][obsId]["date"] = self.pj[cfg.OBSERVATIONS][obsId]["date"].replace(" ", "T") + ":00.000"
            logger.info("Old observation date/time format was converted")
        except ValueError:
            pass

        # test new date (with msec)
        if len(self.pj[cfg.OBSERVATIONS][obsId]["date"]) == len("yyyy-MM-ddThh:mm:ss.zzz"):
            observationWindow.dteDate.setDateTime(QDateTime.fromString(self.pj[cfg.OBSERVATIONS][obsId]["date"], "yyyy-MM-ddThh:mm:ss.zzz"))
        elif len(self.pj[cfg.OBSERVATIONS][obsId]["date"]) == len("yyyy-MM-ddThh:mm:ss"):
            observationWindow.dteDate.setDateTime(QDateTime.fromString(self.pj[cfg.OBSERVATIONS][obsId]["date"], "yyyy-MM-ddThh:mm:ss"))

        observationWindow.teDescription.setPlainText(self.pj[cfg.OBSERVATIONS][obsId][cfg.DESCRIPTION])

        try:
            observationWindow.mediaDurations = self.pj[cfg.OBSERVATIONS][obsId][cfg.MEDIA_INFO][cfg.LENGTH]
            observationWindow.mediaFPS = self.pj[cfg.OBSERVATIONS][obsId][cfg.MEDIA_INFO][cfg.FPS]
        except Exception:
            observationWindow.mediaDurations = {}
            observationWindow.mediaFPS = {}

        try:
            if cfg.HAS_VIDEO in self.pj[cfg.OBSERVATIONS][obsId][cfg.MEDIA_INFO]:
                observationWindow.mediaHasVideo = self.pj[cfg.OBSERVATIONS][obsId][cfg.MEDIA_INFO][cfg.HAS_VIDEO]
            if cfg.HAS_AUDIO in self.pj[cfg.OBSERVATIONS][obsId][cfg.MEDIA_INFO]:
                observationWindow.mediaHasAudio = self.pj[cfg.OBSERVATIONS][obsId][cfg.MEDIA_INFO][cfg.HAS_AUDIO]
        except Exception:
            logger.info("No Video/Audio information")

        # offset
        if self.pj[cfg.OBSERVATIONS][obsId][cfg.TIME_OFFSET] > cfg.DATE_CUTOFF:
            observationWindow.obs_time_offset.rb_datetime.setChecked(True)

        # time offset
        if self.pj[cfg.OBSERVATIONS][obsId][cfg.TIME_OFFSET]:
            observationWindow.cb_time_offset.setChecked(True)
            observationWindow.obs_time_offset.set_time(self.pj[cfg.OBSERVATIONS][obsId][cfg.TIME_OFFSET])

        if self.pj[cfg.OBSERVATIONS][obsId]["type"] == cfg.MEDIA:
            observationWindow.rb_media_files.setChecked(True)

            observationWindow.twVideo1.setRowCount(0)
            for player in self.pj[cfg.OBSERVATIONS][obsId][cfg.FILE]:
                for mediaFile in self.pj[cfg.OBSERVATIONS][obsId][cfg.FILE].get(player, []):
                    observationWindow.twVideo1.setRowCount(observationWindow.twVideo1.rowCount() + 1)
                    combobox = QComboBox()
                    combobox.addItems(cfg.ALL_PLAYERS)
                    combobox.setCurrentIndex(int(player) - 1)
                    observationWindow.twVideo1.setCellWidget(observationWindow.twVideo1.rowCount() - 1, 0, combobox)

                    # set media file offset
                    try:
                        observationWindow.twVideo1.setItem(
                            observationWindow.twVideo1.rowCount() - 1,
                            cfg.PLAYER_OFFSET_IDX,
                            QTableWidgetItem(str(self.pj[cfg.OBSERVATIONS][obsId][cfg.MEDIA_INFO]["offset"][player])),
                        )
                    except Exception:
                        observationWindow.twVideo1.setItem(
                            observationWindow.twVideo1.rowCount() - 1,
                            cfg.PLAYER_OFFSET_IDX,
                            QTableWidgetItem("0.0"),
                        )

                    # display
                    # IMPROVED SPECTRO / WAVEFORM
                    # observationWindow.twVideo1.setItem(
                    #    observationWindow.twVideo1.rowCount() - 1, cfg.PLAYER_DISPLAY_IDX, QTableWidgetItem("Not implemented")
                    # )

                    combobox_display = QComboBox()
                    combobox_display.addItems(cfg.DISPLAY_FROM_MEDIA)

                    combobox_display.setCurrentText(
                        self.pj[cfg.OBSERVATIONS][obsId][cfg.MEDIA_INFO].get(cfg.PLAYER_PLOT_DISPLAY, {}).get(mediaFile, cfg.NOTHING)
                    )
                    observationWindow.twVideo1.setCellWidget(
                        observationWindow.twVideo1.rowCount() - 1,
                        cfg.PLAYER_DISPLAY_IDX,
                        combobox_display,
                    )

                    # media file path
                    item = QTableWidgetItem(mediaFile)
                    item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                    observationWindow.twVideo1.setItem(
                        observationWindow.twVideo1.rowCount() - 1,
                        cfg.MEDIA_FILE_PATH_IDX,
                        item,
                    )

                    # duration and FPS
                    try:
                        item = QTableWidgetItem(util.seconds2time(self.pj[cfg.OBSERVATIONS][obsId][cfg.MEDIA_INFO][cfg.LENGTH][mediaFile]))
                        item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                        observationWindow.twVideo1.setItem(
                            observationWindow.twVideo1.rowCount() - 1,
                            cfg.MEDIA_DURATION_IDX,
                            item,
                        )

                        item = QTableWidgetItem(f"{self.pj[cfg.OBSERVATIONS][obsId][cfg.MEDIA_INFO][cfg.FPS][mediaFile]:.2f}")
                        item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                        observationWindow.twVideo1.setItem(
                            observationWindow.twVideo1.rowCount() - 1,
                            cfg.MEDIA_FPS_IDX,
                            item,
                        )
                    except Exception:
                        pass

                    # has_video has_audio
                    try:
                        item = QTableWidgetItem(str(self.pj[cfg.OBSERVATIONS][obsId][cfg.MEDIA_INFO][cfg.HAS_VIDEO][mediaFile]))
                        item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                        observationWindow.twVideo1.setItem(
                            observationWindow.twVideo1.rowCount() - 1,
                            cfg.HAS_VIDEO_IDX,
                            item,
                        )

                        item = QTableWidgetItem(str(self.pj[cfg.OBSERVATIONS][obsId][cfg.MEDIA_INFO][cfg.HAS_AUDIO][mediaFile]))
                        item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                        observationWindow.twVideo1.setItem(
                            observationWindow.twVideo1.rowCount() - 1,
                            cfg.HAS_AUDIO_IDX,
                            item,
                        )
                    except Exception:
                        pass

            observationWindow.cbCloseCurrentBehaviorsBetweenVideo.setEnabled(observationWindow.twVideo1.rowCount() > 0)
            # spectrogram
            # observationWindow.cbVisualizeSpectrogram.setEnabled(True)
            observationWindow.cbVisualizeSpectrogram.setChecked(self.pj[cfg.OBSERVATIONS][obsId].get(cfg.VISUALIZE_SPECTROGRAM, False))
            # waveform
            # observationWindow.cb_visualize_waveform.setEnabled(True)
            observationWindow.cb_visualize_waveform.setChecked(self.pj[cfg.OBSERVATIONS][obsId].get(cfg.VISUALIZE_WAVEFORM, False))
            # use Creation date metadata tag as offset
            observationWindow.cb_media_creation_date_as_offset.setEnabled(True)

            # DEVELOPMENT (REMOVE BEFORE RELEASE)
            # observationWindow.cb_media_creation_date_as_offset.setEnabled(False)

            observationWindow.cb_media_creation_date_as_offset.setChecked(
                self.pj[cfg.OBSERVATIONS][obsId].get(cfg.MEDIA_CREATION_DATE_AS_OFFSET, False)
            )

            # scan sampling
            observationWindow.sb_media_scan_sampling.setValue(self.pj[cfg.OBSERVATIONS][obsId].get(cfg.MEDIA_SCAN_SAMPLING_DURATION, 0))
            # image display duration
            observationWindow.sb_image_display_duration.setValue(self.pj[cfg.OBSERVATIONS][obsId].get(cfg.IMAGE_DISPLAY_DURATION, 1))

            # plot data
            if cfg.PLOT_DATA in self.pj[cfg.OBSERVATIONS][obsId]:
                if self.pj[cfg.OBSERVATIONS][obsId][cfg.PLOT_DATA]:
                    observationWindow.tw_data_files.setRowCount(0)
                    for idx2 in util.sorted_keys(self.pj[cfg.OBSERVATIONS][obsId][cfg.PLOT_DATA]):
                        observationWindow.tw_data_files.setRowCount(observationWindow.tw_data_files.rowCount() + 1)
                        for idx3 in cfg.DATA_PLOT_FIELDS:
                            if idx3 == cfg.PLOT_DATA_PLOTCOLOR_IDX:
                                combobox = QComboBox()
                                combobox.addItems(cfg.DATA_PLOT_STYLES)
                                combobox.setCurrentIndex(
                                    cfg.DATA_PLOT_STYLES.index(
                                        self.pj[cfg.OBSERVATIONS][obsId][cfg.PLOT_DATA][idx2][cfg.DATA_PLOT_FIELDS[idx3]]
                                    )
                                )

                                observationWindow.tw_data_files.setCellWidget(
                                    observationWindow.tw_data_files.rowCount() - 1,
                                    cfg.PLOT_DATA_PLOTCOLOR_IDX,
                                    combobox,
                                )
                            elif idx3 == cfg.PLOT_DATA_SUBSTRACT1STVALUE_IDX:
                                combobox2 = QComboBox()
                                combobox2.addItems(["False", "True"])
                                combobox2.setCurrentIndex(
                                    ["False", "True"].index(
                                        self.pj[cfg.OBSERVATIONS][obsId][cfg.PLOT_DATA][idx2][cfg.DATA_PLOT_FIELDS[idx3]]
                                    )
                                )

                                observationWindow.tw_data_files.setCellWidget(
                                    observationWindow.tw_data_files.rowCount() - 1,
                                    cfg.PLOT_DATA_SUBSTRACT1STVALUE_IDX,
                                    combobox2,
                                )
                            elif idx3 == cfg.PLOT_DATA_CONVERTERS_IDX:
                                # convert dict to str
                                observationWindow.tw_data_files.setItem(
                                    observationWindow.tw_data_files.rowCount() - 1,
                                    idx3,
                                    QTableWidgetItem(
                                        str(self.pj[cfg.OBSERVATIONS][obsId][cfg.PLOT_DATA][idx2][cfg.DATA_PLOT_FIELDS[idx3]])
                                    ),
                                )

                            else:
                                observationWindow.tw_data_files.setItem(
                                    observationWindow.tw_data_files.rowCount() - 1,
                                    idx3,
                                    QTableWidgetItem(self.pj[cfg.OBSERVATIONS][obsId][cfg.PLOT_DATA][idx2][cfg.DATA_PLOT_FIELDS[idx3]]),
                                )

        if self.pj[cfg.OBSERVATIONS][obsId]["type"] == cfg.IMAGES:
            observationWindow.rb_images.setChecked(True)
            observationWindow.lw_images_directory.addItems(self.pj[cfg.OBSERVATIONS][obsId].get(cfg.DIRECTORIES_LIST, []))
            observationWindow.rb_use_exif.setChecked(self.pj[cfg.OBSERVATIONS][obsId].get(cfg.USE_EXIF_DATE, False))
            if self.pj[cfg.OBSERVATIONS][obsId].get(cfg.TIME_LAPSE, 0):
                observationWindow.rb_time_lapse.setChecked(True)
                observationWindow.sb_time_lapse.setValue(self.pj[cfg.OBSERVATIONS][obsId].get(cfg.TIME_LAPSE, 0))

        if self.pj[cfg.OBSERVATIONS][obsId]["type"] == cfg.LIVE:
            observationWindow.rb_live.setChecked(True)
            # sampling time
            observationWindow.sbScanSampling.setValue(self.pj[cfg.OBSERVATIONS][obsId].get(cfg.SCAN_SAMPLING_TIME, 0))
            # start from current time
            observationWindow.cb_start_from_current_time.setChecked(
                self.pj[cfg.OBSERVATIONS][obsId].get(cfg.START_FROM_CURRENT_TIME, False)
                or self.pj[cfg.OBSERVATIONS][obsId].get(cfg.START_FROM_CURRENT_EPOCH_TIME, False)
            )
            # day/epoch time
            observationWindow.rb_day_time.setChecked(self.pj[cfg.OBSERVATIONS][obsId].get(cfg.START_FROM_CURRENT_TIME, False))
            observationWindow.rb_epoch_time.setChecked(self.pj[cfg.OBSERVATIONS][obsId].get(cfg.START_FROM_CURRENT_EPOCH_TIME, False))

        # observation time interval
        observationWindow.cb_observation_time_interval.setEnabled(True)
        if self.pj[cfg.OBSERVATIONS][obsId].get(cfg.OBSERVATION_TIME_INTERVAL, [0, 0]) != [0, 0]:
            observationWindow.cb_observation_time_interval.setChecked(True)
            observationWindow.observation_time_interval = self.pj[cfg.OBSERVATIONS][obsId].get(cfg.OBSERVATION_TIME_INTERVAL, [0, 0])
            observationWindow.cb_observation_time_interval.setText(
                "Limit observation to a time interval: "
                f"{self.pj[cfg.OBSERVATIONS][obsId].get(cfg.OBSERVATION_TIME_INTERVAL, [0, 0])[0]} - "
                f"{self.pj[cfg.OBSERVATIONS][obsId].get(cfg.OBSERVATION_TIME_INTERVAL, [0, 0])[1]}"
            )

        observationWindow.cbCloseCurrentBehaviorsBetweenVideo.setChecked(
            self.pj[cfg.OBSERVATIONS][obsId].get(cfg.CLOSE_BEHAVIORS_BETWEEN_VIDEOS, cfg.CLOSE_BEHAVIORS_BETWEEN_VIDEOS_DEFAULT_VALUE)
        )
    rv = observationWindow.exec()

    # save geometry
    gui_utilities.save_geometry(observationWindow, "new observation")

    if rv:
        self.project_changed()

        new_obs_id = observationWindow.leObservationId.text().strip()

        if mode == cfg.NEW:
            self.observationId = new_obs_id
            self.pj[cfg.OBSERVATIONS][self.observationId] = {
                cfg.FILE: [],
                cfg.TYPE: "",
                "date": "",
                cfg.DESCRIPTION: "",
                cfg.TIME_OFFSET: 0,
                cfg.EVENTS: [],
                cfg.OBSERVATION_TIME_INTERVAL: [0, 0],
            }

        # check if id changed
        if mode == cfg.EDIT and new_obs_id != obsId:
            logger.info(f"observation id {obsId} changed in {new_obs_id}")

            self.pj[cfg.OBSERVATIONS][new_obs_id] = dict(self.pj[cfg.OBSERVATIONS][obsId])
            del self.pj[cfg.OBSERVATIONS][obsId]

        # observation date
        self.pj[cfg.OBSERVATIONS][new_obs_id]["date"] = observationWindow.dteDate.dateTime().toString("yyyy-MM-ddTHH:mm:ss.zzz")
        # observation description
        self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.DESCRIPTION] = observationWindow.teDescription.toPlainText()

        # observation type: read project type from radio buttons
        if observationWindow.rb_media_files.isChecked():
            self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.TYPE] = cfg.MEDIA
        if observationWindow.rb_live.isChecked():
            self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.TYPE] = cfg.LIVE
        if observationWindow.rb_images.isChecked():
            self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.TYPE] = cfg.IMAGES

        # independent variables for observation
        self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.INDEPENDENT_VARIABLES] = {}
        for r in range(observationWindow.twIndepVariables.rowCount()):
            # set dictionary as label (col 0) => value (col 2)
            if observationWindow.twIndepVariables.item(r, 1).text() == cfg.SET_OF_VALUES:
                self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.INDEPENDENT_VARIABLES][observationWindow.twIndepVariables.item(r, 0).text()] = (
                    observationWindow.twIndepVariables.cellWidget(r, 2).currentText()
                )
            elif observationWindow.twIndepVariables.item(r, 1).text() == cfg.TIMESTAMP:
                self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.INDEPENDENT_VARIABLES][observationWindow.twIndepVariables.item(r, 0).text()] = (
                    observationWindow.twIndepVariables.cellWidget(r, 2).dateTime().toString(Qt.ISODate)
                )
            else:
                self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.INDEPENDENT_VARIABLES][observationWindow.twIndepVariables.item(r, 0).text()] = (
                    observationWindow.twIndepVariables.item(r, 2).text()
                )

        # observation time offset
        if observationWindow.cb_time_offset.isChecked():
            self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.TIME_OFFSET] = observationWindow.obs_time_offset.get_time()
        else:
            self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.TIME_OFFSET] = dec("0.0")

        # add date (epoch) if date offset checked
        # if observationWindow.cb_date_offset.isChecked():
        #    print(f"{observationWindow.de_date_offset.date().toString(Qt.ISODate)=}")
        #    date_timestamp = dec(dt.datetime.strptime(observationWindow.de_date_offset.date().toString(Qt.ISODate), "%Y-%m-%d").timestamp())
        #    self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.TIME_OFFSET] += date_timestamp

        if observationWindow.cb_observation_time_interval.isChecked():
            self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.OBSERVATION_TIME_INTERVAL] = observationWindow.observation_time_interval

        self.display_statusbar_info(new_obs_id)

        # visualize spectrogram
        self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.VISUALIZE_SPECTROGRAM] = observationWindow.cbVisualizeSpectrogram.isChecked()

        # visualize waveform
        self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.VISUALIZE_WAVEFORM] = observationWindow.cb_visualize_waveform.isChecked()
        # use Creation date metadata tag as offset
        self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.MEDIA_CREATION_DATE_AS_OFFSET] = (
            observationWindow.cb_media_creation_date_as_offset.isChecked()
        )

        # media scan sampling
        self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.MEDIA_SCAN_SAMPLING_DURATION] = observationWindow.sb_media_scan_sampling.value()
        # image display duration
        self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.IMAGE_DISPLAY_DURATION] = observationWindow.sb_image_display_duration.value()

        # time interval for observation
        self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.OBSERVATION_TIME_INTERVAL] = observationWindow.observation_time_interval

        # plot data
        if observationWindow.tw_data_files.rowCount():
            self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.PLOT_DATA] = {}
            for row in range(observationWindow.tw_data_files.rowCount()):
                self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.PLOT_DATA][str(row)] = {}
                for idx2 in cfg.DATA_PLOT_FIELDS:
                    if idx2 in [
                        cfg.PLOT_DATA_PLOTCOLOR_IDX,
                        cfg.PLOT_DATA_SUBSTRACT1STVALUE_IDX,
                    ]:
                        self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.PLOT_DATA][str(row)][cfg.DATA_PLOT_FIELDS[idx2]] = (
                            observationWindow.tw_data_files.cellWidget(row, idx2).currentText()
                        )

                    elif idx2 == cfg.PLOT_DATA_CONVERTERS_IDX:
                        if observationWindow.tw_data_files.item(row, idx2).text():
                            self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.PLOT_DATA][str(row)][cfg.DATA_PLOT_FIELDS[idx2]] = eval(
                                observationWindow.tw_data_files.item(row, idx2).text()
                            )
                        else:
                            self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.PLOT_DATA][str(row)][cfg.DATA_PLOT_FIELDS[idx2]] = {}

                    else:
                        self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.PLOT_DATA][str(row)][cfg.DATA_PLOT_FIELDS[idx2]] = (
                            observationWindow.tw_data_files.item(row, idx2).text()
                        )

        # Close current behaviors between video
        self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.CLOSE_BEHAVIORS_BETWEEN_VIDEOS] = (
            observationWindow.cbCloseCurrentBehaviorsBetweenVideo.isChecked()
        )

        if self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.TYPE] == cfg.LIVE:
            self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.SCAN_SAMPLING_TIME] = observationWindow.sbScanSampling.value()
            self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.START_FROM_CURRENT_TIME] = (
                observationWindow.cb_start_from_current_time.isChecked() and observationWindow.rb_day_time.isChecked()
            )
            self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.START_FROM_CURRENT_EPOCH_TIME] = (
                observationWindow.cb_start_from_current_time.isChecked() and observationWindow.rb_epoch_time.isChecked()
            )

        # images dir
        if self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.TYPE] == cfg.IMAGES:
            self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.DIRECTORIES_LIST] = [
                observationWindow.lw_images_directory.item(i).text() for i in range(observationWindow.lw_images_directory.count())
            ]

            # check if exif data must be used
            self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.USE_EXIF_DATE] = observationWindow.rb_use_exif.isChecked()

            # ask if the value of the exif date time of the first picture must be substracted
            # TODO: improve this
            if self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.USE_EXIF_DATE]:
                response = dialog.MessageDialog(
                    cfg.programName,
                    "You choose to use the EXIF metadata. Do you want to substract the date time value of the first picture?",
                    (cfg.YES, cfg.NO),
                )
                self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.SUBSTRACT_FIRST_EXIF_DATE] = response == cfg.YES

            # check if time lapse
            if observationWindow.rb_time_lapse.isChecked():
                self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.TIME_LAPSE] = observationWindow.sb_time_lapse.value()
            else:
                self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.TIME_LAPSE] = 0

        # media file
        self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.FILE] = {}

        # media
        if self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.TYPE] == cfg.MEDIA:
            self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.MEDIA_INFO] = {
                cfg.LENGTH: observationWindow.mediaDurations,
                cfg.FPS: observationWindow.mediaFPS,
            }

            if self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.MEDIA_CREATION_DATE_AS_OFFSET]:
                self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.MEDIA_INFO][cfg.MEDIA_CREATION_TIME] = observationWindow.media_creation_time

            try:
                self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.MEDIA_INFO][cfg.HAS_VIDEO] = observationWindow.mediaHasVideo
                self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.MEDIA_INFO][cfg.HAS_AUDIO] = observationWindow.mediaHasAudio
            except Exception:
                logger.warning("error with media_info information")

            self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.MEDIA_INFO][cfg.MEDIA_INFO_OFFSET] = {}

            logger.debug(f"media_info: {self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.MEDIA_INFO]}")

            for i in range(cfg.N_PLAYER):
                self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.FILE][str(i + 1)] = []

            for row in range(observationWindow.twVideo1.rowCount()):
                self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.FILE][observationWindow.twVideo1.cellWidget(row, 0).currentText()].append(
                    observationWindow.twVideo1.item(row, cfg.MEDIA_FILE_PATH_IDX).text()  # file path
                )
                # store offset for media player
                self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.MEDIA_INFO][cfg.MEDIA_INFO_OFFSET][
                    observationWindow.twVideo1.cellWidget(row, cfg.PLAYER_NUMBER_IDX).currentText()
                ] = float(observationWindow.twVideo1.item(row, cfg.PLAYER_OFFSET_IDX).text())

                # store display for media (None / Spectrogram / Waveform)
                # IMPROVED SPECTRO / WAVEFORM
                if cfg.PLAYER_PLOT_DISPLAY not in self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.MEDIA_INFO]:
                    self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.MEDIA_INFO][cfg.PLAYER_PLOT_DISPLAY] = {}

                self.pj[cfg.OBSERVATIONS][new_obs_id][cfg.MEDIA_INFO][cfg.PLAYER_PLOT_DISPLAY][
                    # observationWindow.twVideo1.cellWidget(row, cfg.PLAYER_NUMBER_IDX).currentText()
                    observationWindow.twVideo1.item(row, cfg.MEDIA_FILE_PATH_IDX).text()
                ] = observationWindow.twVideo1.cellWidget(row, cfg.PLAYER_DISPLAY_IDX).currentText()

        if rv == 1:  # save
            self.observationId = ""
            menu_options.update_menu(self)

        if rv == 2:  # start
            self.observationId = new_obs_id

            # title of dock widget
            self.dwEvents.setWindowTitle(f"Events for “{self.observationId}“ observation")
            self.dw_info.setWindowTitle("Information")

            if self.pj[cfg.OBSERVATIONS][self.observationId][cfg.TYPE] == cfg.LIVE:
                self.playerType = cfg.LIVE
                initialize_new_live_observation(self)

            if self.pj[cfg.OBSERVATIONS][self.observationId][cfg.TYPE] == cfg.MEDIA:
                self.playerType = cfg.MEDIA
                if not initialize_new_media_observation(self):
                    close_observation(self)
                    return "Observation not launched"

            if self.pj[cfg.OBSERVATIONS][self.observationId][cfg.TYPE] == cfg.IMAGES:
                initialize_new_images_observation(self)

            self.load_tw_events(self.observationId)
            menu_options.update_menu(self)


def check_creation_date(self) -> tuple[int, dict]:
    """
    check if media file exists
    check if Creation Date tag is present in metadata of media file

    Returns:
        int: 0 if OK else error code: 1 -> media file date not used, 2 -> media file not found

    """

    not_tagged_media_list: list = []
    media_creation_time: dict = {}

    for nplayer in cfg.ALL_PLAYERS:
        if nplayer in self.pj[cfg.OBSERVATIONS][self.observationId].get(cfg.FILE, {}):
            for media_file in self.pj[cfg.OBSERVATIONS][self.observationId][cfg.FILE][nplayer]:
                media_path = project_functions.full_path(media_file, self.projectFileName)
                media_info = util.accurate_media_analysis(self.ffmpeg_bin, media_path)

                if cfg.MEDIA_CREATION_TIME not in media_info or media_info[cfg.MEDIA_CREATION_TIME] == cfg.NA:
                    not_tagged_media_list.append(media_path)
                else:
                    creation_time_epoch = int(dt.datetime.strptime(media_info[cfg.MEDIA_CREATION_TIME], "%Y-%m-%d %H:%M:%S").timestamp())
                    media_creation_time[media_path] = creation_time_epoch

    """
    for row in range(self.twVideo1.rowCount()):
        if self.twVideo1.item(row, 2).text() not in media_not_found_list:
            media_info = util.accurate_media_analysis(self.ffmpeg_bin, self.twVideo1.item(row, 2).text())
            if cfg.MEDIA_CREATION_TIME not in media_info or media_info[cfg.MEDIA_CREATION_TIME] == cfg.NA:
                not_tagged_media_list.append(self.twVideo1.item(row, 2).text())
            else:
                creation_time_epoch = int(dt.datetime.strptime(media_info[cfg.MEDIA_CREATION_TIME], "%Y-%m-%d %H:%M:%S").timestamp())
                self.media_creation_time[self.twVideo1.item(row, 2).text()] = creation_time_epoch
    """

    if not_tagged_media_list:
        dlg = dialog.Results_dialog()
        dlg.setWindowTitle("BORIS")
        dlg.pbOK.setText("Yes")
        dlg.pbCancel.setVisible(True)
        dlg.pbCancel.setText("No")

        dlg.ptText.clear()
        dlg.ptText.appendHtml(
            "Some media file does not contain the <b>Creation date/time</b> metadata tag:<br>"
            f"{'<br>'.join(not_tagged_media_list)}<br><br>"
            "Use the media file date/time instead?"
        )
        dlg.ptText.moveCursor(QTextCursor.MoveOperation.Start)
        ret = dlg.exec_()

        if ret == 1:  #  use file creation time
            for media in not_tagged_media_list:
                media_creation_time[media] = Path(media).stat().st_ctime
            return (0, media_creation_time)  # OK use media file creation date/time
        else:
            return (1, {})
    else:
        return (0, media_creation_time)  # OK all media have a 'creation time' tag


def initialize_new_media_observation(self) -> bool:
    """
    initialize new observation from media file(s)
    """

    logger.debug("function: initialize new observation for media file(s)")

    for dw in (self.dwEthogram, self.dwSubjects, self.dwEvents, self.dw_info):
        dw.setVisible(True)

    ok, msg = project_functions.check_if_media_available(self.pj[cfg.OBSERVATIONS][self.observationId], self.projectFileName)

    if not ok:
        QMessageBox.critical(
            self,
            cfg.programName,
            (
                f"{msg}<br><br>The observation will be opened in VIEW mode.<br>"
                "It will not be possible to log events.<br>"
                "Modify the media path to point an existing media file "
                "to log events or copy media file in the BORIS project directory."
            ),
            QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Default,
            QMessageBox.StandardButton.NoButton,
        )
        self.playerType = cfg.VIEWER_MEDIA
        return True

    self.playerType = cfg.MEDIA
    self.fps = 0

    self.pb_live_obs.setEnabled(False)
    self.w_live.setVisible(False)
    self.w_obs_info.setVisible(True)

    font = QFont()
    font.setPointSize(15)
    self.lb_current_media_time.setFont(font)
    self.lb_video_info.setFont(font)
    self.lb_zoom_level.setFont(font)

    # initialize video slider
    self.video_slider = QSlider(Qt.Orientation.Horizontal, self)
    self.video_slider.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    self.video_slider.setMaximum(cfg.SLIDER_MAXIMUM)
    self.video_slider.sliderMoved.connect(self.video_slider_sliderMoved)
    self.video_slider.sliderReleased.connect(self.video_slider_sliderReleased)
    # self.verticalLayout_3.addWidget(self.video_slider)
    self.verticalLayout_9.addWidget(self.video_slider)

    # add all media files to media lists
    self.setDockOptions(QMainWindow.DockOption.AnimatedDocks | QMainWindow.DockOption.AllowNestedDocks)
    self.dw_player = []

    # check if media creation time used as offset
    # TODO check if cfg.MEDIA_CREATION_TIME dict is present
    """
    if self.pj[cfg.OBSERVATIONS][self.observationId].get(cfg.MEDIA_CREATION_DATE_AS_OFFSET, False):
        r, media_creation_time = check_creation_date(self)

        if r:
            return False
        self.pj[cfg.OBSERVATIONS][self.observationId][cfg.MEDIA_INFO][cfg.MEDIA_CREATION_TIME] = dict(media_creation_time)
    """

    # create dock widgets for players
    for i in range(cfg.N_PLAYER):
        n_player = str(i + 1)
        if (
            n_player not in self.pj[cfg.OBSERVATIONS][self.observationId][cfg.FILE]
            or not self.pj[cfg.OBSERVATIONS][self.observationId][cfg.FILE][n_player]
        ):
            continue

        # Not pretty but the unique solution I have found to capture the click signal for each player

        if i == 0:  # first player
            p0 = player_dock_widget.DW_player(0, self)

            if not self.MPV_IPC_MODE:

                @p0.player.property_observer("time-pos")
                def time_observer(_name, value):
                    if value is not None:
                        self.time_observer_signal.emit(value)

                @p0.player.property_observer("eof-reached")
                def eof_reached(_name, value):
                    if value is not None:
                        self.mpv_eof_reached_signal.emit(value)

                @p0.player.on_key_press("MBTN_LEFT")
                def mbtn_left0():
                    self.video_click_signal.emit(0, "MBTN_LEFT")

                @p0.player.on_key_press("MBTN_RIGHT")
                def mbtn_right0():
                    self.video_click_signal.emit(0, "MBTN_RIGHT")

                @p0.player.on_key_press("MBTN_LEFT_DBL")
                def mbtn_left_dbl0():
                    self.video_click_signal.emit(0, "MBTN_LEFT_DBL")

                @p0.player.on_key_press("MBTN_RIGHT_DBL")
                def mbtn_right_dbl0():
                    self.video_click_signal.emit(0, "MBTN_RIGHT_DBL")

                @p0.player.on_key_press("Ctrl+WHEEL_UP")
                def ctrl_wheel_up0():
                    self.video_click_signal.emit(0, "Ctrl+WHEEL_UP")

                @p0.player.on_key_press("Ctrl+WHEEL_DOWN")
                def ctrl_wheel_down0():
                    self.video_click_signal.emit(0, "Ctrl+WHEEL_DOWN")

                @p0.player.on_key_press("WHEEL_UP")
                def wheel_up0():
                    self.video_click_signal.emit(0, "WHEEL_UP")

                @p0.player.on_key_press("WHEEL_DOWN")
                def wheel_down0():
                    self.video_click_signal.emit(0, "WHEEL_DOWN")

                @p0.player.on_key_press("Shift+WHEEL_UP")
                def shift_wheel_up0():
                    self.video_click_signal.emit(0, "Shift+WHEEL_UP")

                @p0.player.on_key_press("Shift+WHEEL_DOWN")
                def shift_wheel_down0():
                    self.video_click_signal.emit(0, "Shift+WHEEL_DOWN")

                @p0.player.on_key_press("Shift+MBTN_LEFT")
                def shift_mbtn_left0():
                    self.video_click_signal.emit(0, "Shift+MBTN_LEFT")

            self.dw_player.append(p0)

        if i == 1:  # second player
            p1 = player_dock_widget.DW_player(1, self)

            if not self.MPV_IPC_MODE:

                @p1.player.on_key_press("MBTN_LEFT")
                def mbtn_left1():
                    self.video_click_signal.emit(1, "MBTN_LEFT")

                @p1.player.on_key_press("MBTN_RIGHT")
                def mbtn_right1():
                    self.video_click_signal.emit(1, "MBTN_RIGHT")

                @p1.player.on_key_press("MBTN_LEFT_DBL")
                def mbtn_left_dbl1():
                    self.video_click_signal.emit(1, "MBTN_LEFT_DBL")

                @p1.player.on_key_press("MBTN_RIGHT_DBL")
                def mbtn_right_dbl1():
                    self.video_click_signal.emit(1, "MBTN_RIGHT_DBL")

                @p1.player.on_key_press("Ctrl+WHEEL_UP")
                def ctrl_wheel_up1():
                    self.video_click_signal.emit(1, "Ctrl+WHEEL_UP")

                @p1.player.on_key_press("Ctrl+WHEEL_DOWN")
                def ctrl_wheel_down1():
                    self.video_click_signal.emit(1, "Ctrl+WHEEL_DOWN")

                @p1.player.on_key_press("WHEEL_UP")
                def wheel_up1():
                    self.video_click_signal.emit(1, "WHEEL_UP")

                @p1.player.on_key_press("WHEEL_DOWN")
                def wheel_down1():
                    self.video_click_signal.emit(1, "WHEEL_DOWN")

                @p1.player.on_key_press("Shift+WHEEL_UP")
                def shift_wheel_up1():
                    self.video_click_signal.emit(1, "Shift+WHEEL_UP")

                @p1.player.on_key_press("Shift+WHEEL_DOWN")
                def shift_wheel_down1():
                    self.video_click_signal.emit(1, "Shift+WHEEL_DOWN")

                @p1.player.on_key_press("Shift+MBTN_LEFT")
                def shift_mbtn_left1():
                    self.video_click_signal.emit(1, "Shift+MBTN_LEFT")

            self.dw_player.append(p1)

        if i == 2:
            p2 = player_dock_widget.DW_player(2, self)

            if not self.MPV_IPC_MODE:

                @p2.player.on_key_press("MBTN_LEFT")
                def mbtn_left2():
                    self.video_click_signal.emit(2, "MBTN_LEFT")

                @p2.player.on_key_press("MBTN_RIGHT")
                def mbtn_right2():
                    self.video_click_signal.emit(2, "MBTN_RIGHT")

                @p2.player.on_key_press("MBTN_LEFT_DBL")
                def mbtn_left_dbl2():
                    self.video_click_signal.emit(2, "MBTN_LEFT_DBL")

                @p2.player.on_key_press("MBTN_RIGHT_DBL")
                def mbtn_right_dbl2():
                    self.video_click_signal.emit(2, "MBTN_RIGHT_DBL")

                @p2.player.on_key_press("Ctrl+WHEEL_UP")
                def ctrl_wheel_up2():
                    self.video_click_signal.emit(2, "Ctrl+WHEEL_UP")

                @p2.player.on_key_press("Ctrl+WHEEL_DOWN")
                def ctrl_wheel_down2():
                    self.video_click_signal.emit(2, "Ctrl+WHEEL_DOWN")

                @p2.player.on_key_press("WHEEL_UP")
                def wheel_up2():
                    self.video_click_signal.emit(2, "WHEEL_UP")

                @p2.player.on_key_press("WHEEL_DOWN")
                def wheel_down2():
                    self.video_click_signal.emit(2, "WHEEL_DOWN")

                @p2.player.on_key_press("Shift+WHEEL_UP")
                def shift_wheel_up2():
                    self.video_click_signal.emit(2, "Shift+WHEEL_UP")

                @p2.player.on_key_press("Shift+WHEEL_DOWN")
                def shift_wheel_down2():
                    self.video_click_signal.emit(2, "Shift+WHEEL_DOWN")

                @p2.player.on_key_press("Shift+MBTN_LEFT")
                def shift_mbtn_left2():
                    self.video_click_signal.emit(2, "Shift+MBTN_LEFT")

            self.dw_player.append(p2)

        if i == 3:
            p3 = player_dock_widget.DW_player(3, self)

            if not self.MPV_IPC_MODE:

                @p3.player.on_key_press("MBTN_LEFT")
                def mbtn_left3():
                    self.video_click_signal.emit(3, "MBTN_LEFT")

                @p3.player.on_key_press("MBTN_RIGHT")
                def mbtn_right3():
                    self.video_click_signal.emit(3, "MBTN_RIGHT")

                @p3.player.on_key_press("MBTN_LEFT_DBL")
                def mbtn_left_dbl3():
                    self.video_click_signal.emit(3, "MBTN_LEFT_DBL")

                @p3.player.on_key_press("MBTN_RIGHT_DBL")
                def mbtn_right_dbl3():
                    self.video_click_signal.emit(3, "MBTN_RIGHT_DBL")

                @p3.player.on_key_press("Ctrl+WHEEL_UP")
                def ctrl_wheel_up3():
                    self.video_click_signal.emit(3, "Ctrl+WHEEL_UP")

                @p3.player.on_key_press("Ctrl+WHEEL_DOWN")
                def ctrl_wheel_down3():
                    self.video_click_signal.emit(3, "Ctrl+WHEEL_DOWN")

                @p3.player.on_key_press("WHEEL_UP")
                def wheel_up3():
                    self.video_click_signal.emit(3, "WHEEL_UP")

                @p3.player.on_key_press("WHEEL_DOWN")
                def wheel_down3():
                    self.video_click_signal.emit(3, "WHEEL_DOWN")

                @p3.player.on_key_press("Shift+WHEEL_UP")
                def shift_wheel_up3():
                    self.video_click_signal.emit(3, "Shift+WHEEL_UP")

                @p3.player.on_key_press("Shift+WHEEL_DOWN")
                def shift_wheel_down3():
                    self.video_click_signal.emit(3, "Shift+WHEEL_DOWN")

                @p3.player.on_key_press("Shift+MBTN_LEFT")
                def shift_mbtn_left3():
                    self.video_click_signal.emit(3, "Shift+MBTN_LEFT")

            self.dw_player.append(p3)

        if i == 4:
            p4 = player_dock_widget.DW_player(4, self)

            if not self.MPV_IPC_MODE:

                @p4.player.on_key_press("MBTN_LEFT")
                def mbtn_left4():
                    self.video_click_signal.emit(4, "MBTN_LEFT")

                @p4.player.on_key_press("MBTN_RIGHT")
                def mbtn_right4():
                    self.video_click_signal.emit(4, "MBTN_RIGHT")

                @p4.player.on_key_press("MBTN_LEFT_DBL")
                def mbtn_left_dbl4():
                    self.video_click_signal.emit(4, "MBTN_LEFT_DBL")

                @p4.player.on_key_press("MBTN_RIGHT_DBL")
                def mbtn_right_dbl4():
                    self.video_click_signal.emit(4, "MBTN_RIGHT_DBL")

                @p4.player.on_key_press("Ctrl+WHEEL_UP")
                def ctrl_wheel_up4():
                    self.video_click_signal.emit(4, "Ctrl+WHEEL_UP")

                @p4.player.on_key_press("Ctrl+WHEEL_DOWN")
                def ctrl_wheel_down4():
                    self.video_click_signal.emit(4, "Ctrl+WHEEL_DOWN")

                @p4.player.on_key_press("WHEEL_UP")
                def wheel_up4():
                    self.video_click_signal.emit(4, "WHEEL_UP")

                @p4.player.on_key_press("WHEEL_DOWN")
                def wheel_down4():
                    self.video_click_signal.emit(4, "WHEEL_DOWN")

                @p4.player.on_key_press("Shift+WHEEL_UP")
                def shift_wheel_up4():
                    self.video_click_signal.emit(4, "Shift+WHEEL_UP")

                @p4.player.on_key_press("Shift+WHEEL_DOWN")
                def shift_wheel_down4():
                    self.video_click_signal.emit(4, "Shift+WHEEL_DOWN")

                @p4.player.on_key_press("Shift+MBTN_LEFT")
                def shift_mbtn_left4():
                    self.video_click_signal.emit(4, "Shift+MBTN_LEFT")

            self.dw_player.append(p4)

        if i == 5:
            p5 = player_dock_widget.DW_player(5, self)

            if not self.MPV_IPC_MODE:

                @p5.player.on_key_press("MBTN_LEFT")
                def mbtn_left5():
                    self.video_click_signal.emit(5, "MBTN_LEFT")

                @p5.player.on_key_press("MBTN_RIGHT")
                def mbtn_right5():
                    self.video_click_signal.emit(5, "MBTN_RIGHT")

                @p5.player.on_key_press("MBTN_LEFT_DBL")
                def mbtn_left_dbl5():
                    self.video_click_signal.emit(5, "MBTN_LEFT_DBL")

                @p5.player.on_key_press("MBTN_RIGHT_DBL")
                def mbtn_right_dbl5():
                    self.video_click_signal.emit(5, "MBTN_RIGHT_DBL")

                @p5.player.on_key_press("Ctrl+WHEEL_UP")
                def ctrl_wheel_up5():
                    self.video_click_signal.emit(5, "Ctrl+WHEEL_UP")

                @p5.player.on_key_press("Ctrl+WHEEL_DOWN")
                def ctrl_wheel_down5():
                    self.video_click_signal.emit(5, "Ctrl+WHEEL_DOWN")

                @p5.player.on_key_press("WHEEL_UP")
                def wheel_up5():
                    self.video_click_signal.emit(5, "WHEEL_UP")

                @p5.player.on_key_press("WHEEL_DOWN")
                def wheel_down5():
                    self.video_click_signal.emit(5, "WHEEL_DOWN")

                @p5.player.on_key_press("Shift+WHEEL_UP")
                def shift_wheel_up5():
                    self.video_click_signal.emit(5, "Shift+WHEEL_UP")

                @p5.player.on_key_press("Shift+WHEEL_DOWN")
                def shift_wheel_down5():
                    self.video_click_signal.emit(5, "Shift+WHEEL_DOWN")

                @p5.player.on_key_press("Shift+MBTN_LEFT")
                def shift_mbtn_left5():
                    self.video_click_signal.emit(5, "Shift+MBTN_LEFT")

            self.dw_player.append(p5)

        if i == 6:
            p6 = player_dock_widget.DW_player(6, self)
            if not self.MPV_IPC_MODE:

                @p6.player.on_key_press("MBTN_LEFT")
                def mbtn_left6():
                    self.video_click_signal.emit(6, "MBTN_LEFT")

                @p6.player.on_key_press("MBTN_RIGHT")
                def mbtn_right6():
                    self.video_click_signal.emit(6, "MBTN_RIGHT")

                @p6.player.on_key_press("MBTN_LEFT_DBL")
                def mbtn_left_dbl6():
                    self.video_click_signal.emit(6, "MBTN_LEFT_DBL")

                @p6.player.on_key_press("MBTN_RIGHT_DBL")
                def mbtn_right_dbl6():
                    self.video_click_signal.emit(6, "MBTN_RIGHT_DBL")

                @p6.player.on_key_press("Ctrl+WHEEL_UP")
                def ctrl_wheel_up6():
                    self.video_click_signal.emit(6, "Ctrl+WHEEL_UP")

                @p6.player.on_key_press("Ctrl+WHEEL_DOWN")
                def ctrl_wheel_down6():
                    self.video_click_signal.emit(6, "Ctrl+WHEEL_DOWN")

                @p6.player.on_key_press("WHEEL_UP")
                def wheel_up6():
                    self.video_click_signal.emit(6, "WHEEL_UP")

                @p6.player.on_key_press("WHEEL_DOWN")
                def wheel_down6():
                    self.video_click_signal.emit(6, "WHEEL_DOWN")

                @p6.player.on_key_press("Shift+WHEEL_UP")
                def shift_wheel_up6():
                    self.video_click_signal.emit(6, "Shift+WHEEL_UP")

                @p6.player.on_key_press("Shift+WHEEL_DOWN")
                def shift_wheel_down6():
                    self.video_click_signal.emit(6, "Shift+WHEEL_DOWN")

                @p6.player.on_key_press("Shift+MBTN_LEFT")
                def shift_mbtn_left6():
                    self.video_click_signal.emit(6, "Shift+MBTN_LEFT")

            self.dw_player.append(p6)

        if i == 7:
            p7 = player_dock_widget.DW_player(7, self)

            if not self.MPV_IPC_MODE:

                @p7.player.on_key_press("MBTN_LEFT")
                def mbtn_left7():
                    self.video_click_signal.emit(7, "MBTN_LEFT")

                @p7.player.on_key_press("MBTN_RIGHT")
                def mbtn_right7():
                    self.video_click_signal.emit(7, "MBTN_RIGHT")

                @p7.player.on_key_press("MBTN_LEFT_DBL")
                def mbtn_left_dbl7():
                    self.video_click_signal.emit(7, "MBTN_LEFT_DBL")

                @p7.player.on_key_press("MBTN_RIGHT_DBL")
                def mbtn_right_dbl7():
                    self.video_click_signal.emit(7, "MBTN_RIGHT_DBL")

                @p7.player.on_key_press("Ctrl+WHEEL_UP")
                def ctrl_wheel_up7():
                    self.video_click_signal.emit(7, "Ctrl+WHEEL_UP")

                @p7.player.on_key_press("Ctrl+WHEEL_DOWN")
                def ctrl_wheel_down7():
                    self.video_click_signal.emit(7, "Ctrl+WHEEL_DOWN")

                @p7.player.on_key_press("WHEEL_UP")
                def wheel_up7():
                    self.video_click_signal.emit(7, "WHEEL_UP")

                @p7.player.on_key_press("WHEEL_DOWN")
                def wheel_down7():
                    self.video_click_signal.emit(7, "WHEEL_DOWN")

                @p7.player.on_key_press("Shift+WHEEL_UP")
                def shift_wheel_up7():
                    self.video_click_signal.emit(7, "Shift+WHEEL_UP")

                @p7.player.on_key_press("Shift+WHEEL_DOWN")
                def shift_wheel_down7():
                    self.video_click_signal.emit(7, "Shift+WHEEL_DOWN")

                @p7.player.on_key_press("Shift+MBTN_LEFT")
                def shift_mbtn_left7():
                    self.video_click_signal.emit(7, "Shift+MBTN_LEFT")

            self.dw_player.append(p7)

        self.dw_player[-1].setFloating(False)
        self.dw_player[-1].setVisible(False)
        self.dw_player[-1].setFeatures(QDockWidget.DockWidgetFeature.DockWidgetFloatable | QDockWidget.DockWidgetFeature.DockWidgetMovable)

        # place 4 players at the top of the main window and 4 at the bottom
        self.addDockWidget(
            Qt.DockWidgetArea.TopDockWidgetArea if i < 4 else Qt.DockWidgetArea.BottomDockWidgetArea,
            self.dw_player[-1],
        )

        # share the width of the dock area between the players (a new player is squeezed to its minimum width)
        # the video widget can not display the video with a null width (macOS)
        same_area = [dw for dw in self.dw_player if self.dockWidgetArea(dw) == self.dockWidgetArea(self.dw_player[-1])]
        self.resizeDocks(same_area, [self.width() // len(same_area)] * len(same_area), Qt.Orientation.Horizontal)

        self.dw_player[i].setVisible(True)

        # for receiving mouse event from frame viewer
        self.dw_player[i].frame_viewer.mouse_pressed_signal.connect(self.frame_image_clicked)

        # On Windows the embedded MPV child window does not forward mouse
        # button events through MPV, so receive the click from its Qt parent.
        if sys.platform.startswith("win") and not self.MPV_IPC_MODE:
            self.dw_player[i].videoframe.left_clicked_signal.connect(lambda player_id: self.video_click_signal.emit(player_id, "MBTN_LEFT"))

        # for receiving key event from dock widget
        self.dw_player[i].key_pressed_signal.connect(self.signal_from_widget)

        # for receiving event from volume slider
        self.dw_player[i].volume_slider_moved_signal.connect(self.set_volume)

        # for receiving event from mute toolbutton
        self.dw_player[i].mute_action_triggered_signal.connect(self.set_mute)

        # for receiving resize event from dock widget
        self.dw_player[i].resize_signal.connect(self.resize_dw)

        # add durations list
        self.dw_player[i].media_durations = []
        self.dw_player[i].cumul_media_durations = [0]  # [idx for idx,x in enumerate(l) if l[idx-1]<pos<=x]

        # add fps list
        self.dw_player[i].fps = {}

        if self.MPV_IPC_MODE:
            # wait for the mpv IPC server (stop if mpv exited or did not start in 10 s)
            start_time = time.monotonic()
            while not util.test_mpv_ipc(f"{cfg.MPV_SOCKET}{i}"):
                if self.dw_player[i].player.process.poll() is not None or time.monotonic() - start_time > 10:
                    logger.critical(f"The mpv process #{i + 1} did not start")
                    QMessageBox.critical(
                        self,
                        cfg.programName,
                        (
                            "The mpv player could not be started.<br><br>"
                            f"<pre>{html.escape(self.dw_player[i].player.log_tail())}</pre>"
                            f"mpv messages: {self.dw_player[i].player.log_path}"
                        ),
                        QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Default,
                        QMessageBox.StandardButton.NoButton,
                    )
                    return False
                time.sleep(0.05)
            logger.debug("MPV IPC started")

            # start timer for activating the main window
            self.main_window_activation_timer = QTimer()
            self.main_window_activation_timer.setInterval(500)
            self.main_window_activation_timer.timeout.connect(self.activate_main_window)
            self.main_window_activation_timer.start()

        # macOS: the video widget must be ready before loading the media files
        self.dw_player[i].wait_for_video_output()

        for mediaFile in self.pj[cfg.OBSERVATIONS][self.observationId][cfg.FILE][n_player]:
            logger.debug(f"media file: {mediaFile}")

            media_full_path = project_functions.full_path(mediaFile, self.projectFileName)

            logger.debug(f"media_full_path: {media_full_path}")

            # media duration
            try:
                mediaLength = self.pj[cfg.OBSERVATIONS][self.observationId][cfg.MEDIA_INFO][cfg.LENGTH][mediaFile] * 1000
                mediaFPS = self.pj[cfg.OBSERVATIONS][self.observationId][cfg.MEDIA_INFO][cfg.FPS][mediaFile]
            except Exception:  # noqa: BLE001
                logger.debug("media_info key not found in project")

                r = util.accurate_media_analysis(self.ffmpeg_bin, media_full_path)
                if "error" not in r:
                    if cfg.MEDIA_INFO not in self.pj[cfg.OBSERVATIONS][self.observationId]:
                        self.pj[cfg.OBSERVATIONS][self.observationId][cfg.MEDIA_INFO] = {
                            cfg.LENGTH: {},
                            cfg.FPS: {},
                        }
                        if cfg.LENGTH not in self.pj[cfg.OBSERVATIONS][self.observationId][cfg.MEDIA_INFO]:
                            self.pj[cfg.OBSERVATIONS][self.observationId][cfg.MEDIA_INFO][cfg.LENGTH] = {}
                        if cfg.FPS not in self.pj[cfg.OBSERVATIONS][self.observationId][cfg.MEDIA_INFO]:
                            self.pj[cfg.OBSERVATIONS][self.observationId][cfg.MEDIA_INFO][cfg.FPS] = {}

                    self.pj[cfg.OBSERVATIONS][self.observationId][cfg.MEDIA_INFO][cfg.LENGTH][mediaFile] = r["duration"]
                    self.pj[cfg.OBSERVATIONS][self.observationId][cfg.MEDIA_INFO][cfg.FPS][mediaFile] = r[cfg.FPS]

                    mediaLength = r["duration"] * 1000
                    mediaFPS = r[cfg.FPS]

                    self.project_changed()

            self.dw_player[i].media_durations.append(int(mediaLength))
            self.dw_player[i].cumul_media_durations.append(self.dw_player[i].cumul_media_durations[-1] + int(mediaLength))

            self.dw_player[i].fps[mediaFile] = mediaFPS

            # add media file to playlist
            self.dw_player[i].player.playlist_append(media_full_path)

        # add first media file name to player window title
        self.dw_player[i].setWindowTitle(f"Player #{i + 1} ({Path(self.dw_player[i].player.playlist[0]['filename']).name})")

        # media duration cumuled in seconds
        self.dw_player[i].cumul_media_durations_sec = [round(dec(x / 1000), 3) for x in self.dw_player[i].cumul_media_durations]

        # check if BORIS is running on a Windows VM with the 'WMIC COMPUTERSYSTEM GET SERIALNUMBER' command
        # because "auto" or "auto-safe" crash in Windows VM
        # see https://superuser.com/questions/1128339/how-can-i-detect-if-im-within-a-vm-or-not

        if not self.MPV_IPC_MODE:
            flag_vm = False
            if sys.platform.startswith("win"):
                p = subprocess.Popen(
                    ["WMIC", "BIOS", "GET", "SERIALNUMBER"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    shell=True,
                )
                out, _ = p.communicate()
                flag_vm = b"SerialNumber  \r\r\n0 " in out
                logger.debug(f"Running on Windows VM: {flag_vm}")

            if not flag_vm:
                self.dw_player[i].player.hwdec = self.config_param.get(cfg.MPV_HWDEC, cfg.MPV_HWDEC_DEFAULT_VALUE)
            else:
                self.dw_player[i].player.hwdec = cfg.MPV_HWDEC_NO

            logger.debug(f"Player hwdec of player #{i} set to: {self.dw_player[i].player.hwdec}")
            self.config_param[cfg.MPV_HWDEC] = self.dw_player[i].player.hwdec

        self.dw_player[i].player.playlist_pos = 0
        self.dw_player[i].player.wait_until_playing()
        self.dw_player[i].player.pause = True
        time.sleep(0.2)
        # self.dw_player[i].player.wait_until_paused()
        self.dw_player[i].player.seek(0, "absolute")
        # do not close when playing finished
        self.dw_player[i].player.keep_open = True
        self.dw_player[i].player.keep_open_pause = False

        self.dw_player[i].player.image_display_duration = self.pj[cfg.OBSERVATIONS][self.observationId].get(cfg.IMAGE_DISPLAY_DURATION, 1)

        # position media
        self.seek_mediaplayer(
            int(self.pj[cfg.OBSERVATIONS][self.observationId].get(cfg.OBSERVATION_TIME_INTERVAL, [0, 0])[0]),
            player=i,
        )

        # restore video zoom level
        if cfg.ZOOM_LEVEL in self.pj[cfg.OBSERVATIONS][self.observationId][cfg.MEDIA_INFO]:
            self.dw_player[i].player.video_zoom = log2(
                # zoom level is stored as 2**video_zoom: 1 if no zoom (0 crashed with players without zoom level)
                self.pj[cfg.OBSERVATIONS][self.observationId][cfg.MEDIA_INFO][cfg.ZOOM_LEVEL].get(n_player, 1)
            )

        # restore video pan
        if cfg.PAN_X in self.pj[cfg.OBSERVATIONS][self.observationId][cfg.MEDIA_INFO]:
            self.dw_player[i].player.video_pan_x = self.pj[cfg.OBSERVATIONS][self.observationId][cfg.MEDIA_INFO][cfg.PAN_X].get(n_player, 0)
        if cfg.PAN_Y in self.pj[cfg.OBSERVATIONS][self.observationId][cfg.MEDIA_INFO]:
            self.dw_player[i].player.video_pan_y = self.pj[cfg.OBSERVATIONS][self.observationId][cfg.MEDIA_INFO][cfg.PAN_Y].get(n_player, 0)

        # restore rotation angle
        if cfg.ROTATION_ANGLE in self.pj[cfg.OBSERVATIONS][self.observationId][cfg.MEDIA_INFO]:
            self.dw_player[i].player.video_rotate = self.pj[cfg.OBSERVATIONS][self.observationId][cfg.MEDIA_INFO][cfg.ROTATION_ANGLE].get(
                n_player, 0
            )

        # restore subtitle visibility
        if cfg.DISPLAY_MEDIA_SUBTITLES in self.pj[cfg.OBSERVATIONS][self.observationId][cfg.MEDIA_INFO]:
            self.dw_player[i].player.sub_visibility = self.pj[cfg.OBSERVATIONS][self.observationId][cfg.MEDIA_INFO][
                cfg.DISPLAY_MEDIA_SUBTITLES
            ].get(n_player, True)

        # restore overlays
        if cfg.OVERLAY in self.pj[cfg.OBSERVATIONS][self.observationId][cfg.MEDIA_INFO]:
            if n_player in self.pj[cfg.OBSERVATIONS][self.observationId][cfg.MEDIA_INFO][cfg.OVERLAY]:
                self.overlays[i] = self.dw_player[i].player.create_image_overlay()
                self.resize_dw(i)

    menu_options.update_menu(self)

    if self.MPV_IPC_MODE:
        # activate timer
        self.ipc_mpv_timer = QTimer()
        self.ipc_mpv_timer.setInterval(500)
        self.ipc_mpv_timer.timeout.connect(self.mpv_timer_out)

    else:
        self.ipc_mpv_timer = None
        self.time_observer_signal.connect(self.mpv_timer_out)

    self.mpv_eof_reached_signal.connect(self.mpv_eof_reached)
    self.video_click_signal.connect(self.player_clicked)

    self.actionPlay.setIcon(QIcon(f":/play_{gui_utilities.theme_mode()}"))

    self.display_statusbar_info(self.observationId)

    self.currentSubject = ""
    # store state behaviors for subject current state
    self.state_behaviors_codes = tuple(util.state_behavior_codes(self.pj[cfg.ETHOGRAM]))

    video_operations.display_play_rate(self)
    video_operations.display_zoom_level(self)

    for media, display_type in self.pj[cfg.OBSERVATIONS][self.observationId][cfg.MEDIA_INFO].get(cfg.PLAYER_PLOT_DISPLAY, {}).items():
        if cfg.SPECTROGRAM_PLOT in display_type or cfg.WAVEFORM_PLOT in display_type:
            wav_file_path = self.generate_wav_file_from_media_file(media)

            media_full_path = project_functions.full_path(
                media,
                self.projectFileName,
            )

        if cfg.SPECTROGRAM_PLOT in display_type:
            self.spectro[media_full_path] = plot_spectrogram_rt.Plot_spectrogram_RT()
            self.spectro[media_full_path].setWindowFlags(Qt.WindowType.WindowStaysOnTopHint)
            self.spectro[media_full_path].setWindowFlags(
                self.spectro[media_full_path].windowFlags() & ~Qt.WindowType.WindowMinimizeButtonHint
            )
            self.spectro[media_full_path].interval = self.config_param["spectrogram_time_interval"]
            self.spectro[media_full_path].cursor_color = cfg.REALTIME_PLOT_CURSOR_COLOR
            self.spectro[media_full_path].config_param = self.config_param

            # color palette
            try:
                self.spectro[media_full_path].spectro_color_map = pyplot.get_cmap(self.config_param["spectrogram_color_map"])
            except ValueError:
                self.spectro[media_full_path].spectro_color_map = pyplot.get_cmap("viridis")

            r = self.spectro[media_full_path].load_wav(wav_file_path)
            if "error" in r:
                logger.warning(f"spectro_load_wav error: {r['error']}")
                QMessageBox.warning(
                    self,
                    cfg.programName,
                    f"Error in spectrogram generation: {r['error']}",
                    QMessageBox.StandardButton.Ok,
                    QMessageBox.StandardButton.NoButton,
                )
                del self.spectro[media_full_path]
                return

            self.pj[cfg.OBSERVATIONS][self.observationId][cfg.VISUALIZE_SPECTROGRAM] = True
            self.spectro[media_full_path].sendEvent.connect(self.signal_from_widget)
            self.spectro[media_full_path].sb_freq_min.setValue(0)
            self.spectro[media_full_path].sb_freq_max.setValue(int(self.spectro[media_full_path].frame_rate / 2))

            self.actionShow_spectrogram.setChecked(True)

        if cfg.WAVEFORM_PLOT in display_type:
            self.waveform[media_full_path] = plot_waveform_rt.Plot_waveform_RT()
            self.waveform[media_full_path].setWindowFlags(Qt.WindowType.WindowStaysOnTopHint)
            self.waveform[media_full_path].setWindowFlags(
                self.waveform[media_full_path].windowFlags() & ~Qt.WindowType.WindowMinimizeButtonHint
            )
            self.waveform[media_full_path].interval = self.config_param["spectrogram_time_interval"]
            self.waveform[media_full_path].cursor_color = cfg.REALTIME_PLOT_CURSOR_COLOR

            r = self.waveform[media_full_path].load_wav(wav_file_path)
            if "error" in r:
                logger.warning(f"waveform: load wav error: {r['error']}")
                QMessageBox.warning(
                    self,
                    cfg.programName,
                    f"Error in waveform generation: {r['error']}",
                    QMessageBox.StandardButton.Ok,
                    QMessageBox.StandardButton.NoButton,
                )
                del self.waveform[media_full_path]
                return

            self.pj[cfg.OBSERVATIONS][self.observationId][cfg.VISUALIZE_WAVEFORM] = True
            self.waveform[media_full_path].sendEvent.connect(self.signal_from_widget)
            self.actionShow_the_sound_waveform.setChecked(True)

    self.show_plot_widget(cfg.SPECTROGRAM_PLOT)
    self.show_plot_widget(cfg.WAVEFORM_PLOT)

    # external data plot
    if cfg.PLOT_DATA in self.pj[cfg.OBSERVATIONS][self.observationId] and self.pj[cfg.OBSERVATIONS][self.observationId][cfg.PLOT_DATA]:
        self.plot_data = {}
        self.ext_data_timer_list = []
        count = 0
        for idx in self.pj[cfg.OBSERVATIONS][self.observationId][cfg.PLOT_DATA]:
            if count == 0:
                data_ok: bool = True
                data_file_path = project_functions.full_path(
                    self.pj[cfg.OBSERVATIONS][self.observationId][cfg.PLOT_DATA][idx]["file_path"],
                    self.projectFileName,
                )
                if not data_file_path:
                    QMessageBox.critical(
                        self,
                        cfg.programName,
                        "Data file not found:\n{}".format(self.pj[cfg.OBSERVATIONS][self.observationId][cfg.PLOT_DATA][idx]["file_path"]),
                    )
                    data_ok = False
                    # return False

                w1 = plot_data_module.Plot_data(
                    data_file_path,
                    int(self.pj[cfg.OBSERVATIONS][self.observationId][cfg.PLOT_DATA][idx]["time_interval"]),
                    str(self.pj[cfg.OBSERVATIONS][self.observationId][cfg.PLOT_DATA][idx]["time_offset"]),
                    self.pj[cfg.OBSERVATIONS][self.observationId][cfg.PLOT_DATA][idx]["color"],
                    self.pj[cfg.OBSERVATIONS][self.observationId][cfg.PLOT_DATA][idx]["title"],
                    self.pj[cfg.OBSERVATIONS][self.observationId][cfg.PLOT_DATA][idx]["variable_name"],
                    self.pj[cfg.OBSERVATIONS][self.observationId][cfg.PLOT_DATA][idx]["columns"],
                    self.pj[cfg.OBSERVATIONS][self.observationId][cfg.PLOT_DATA][idx]["substract_first_value"],
                    self.pj[cfg.CONVERTERS] if cfg.CONVERTERS in self.pj else {},
                    self.pj[cfg.OBSERVATIONS][self.observationId][cfg.PLOT_DATA][idx]["converters"],
                    log_level=logging.getLogger().getEffectiveLevel(),
                )

                if w1.error_msg:
                    QMessageBox.critical(
                        self,
                        cfg.programName,
                        (
                            "Impossible to plot data from file "
                            f"{os.path.basename(self.pj[cfg.OBSERVATIONS][self.observationId][cfg.PLOT_DATA][idx]['file_path'])}:\n"
                            f"{w1.error_msg}"
                        ),
                    )
                    del w1
                    data_ok = False
                    # return False

                if data_ok:
                    w1.setWindowFlags(Qt.WindowType.WindowStaysOnTopHint)
                    w1.sendEvent.connect(self.signal_from_widget)  # keypress event

                    w1.show()

                    self.ext_data_timer_list.append(QTimer())
                    self.ext_data_timer_list[-1].setInterval(w1.time_out)
                    self.ext_data_timer_list[-1].timeout.connect(lambda: self.timer_plot_data_out(w1))
                    self.timer_plot_data_out(w1)

                    self.plot_data[count] = w1

            if count == 1:
                data_ok: bool = True
                data_file_path = project_functions.full_path(
                    self.pj[cfg.OBSERVATIONS][self.observationId][cfg.PLOT_DATA][idx]["file_path"],
                    self.projectFileName,
                )
                if not data_file_path:
                    QMessageBox.critical(
                        self,
                        cfg.programName,
                        "Data file not found:\n{}".format(self.pj[cfg.OBSERVATIONS][self.observationId][cfg.PLOT_DATA][idx]["file_path"]),
                    )
                    data_ok = False
                    # return False

                w2 = plot_data_module.Plot_data(
                    data_file_path,
                    int(self.pj[cfg.OBSERVATIONS][self.observationId][cfg.PLOT_DATA][idx]["time_interval"]),
                    str(self.pj[cfg.OBSERVATIONS][self.observationId][cfg.PLOT_DATA][idx]["time_offset"]),
                    self.pj[cfg.OBSERVATIONS][self.observationId][cfg.PLOT_DATA][idx]["color"],
                    self.pj[cfg.OBSERVATIONS][self.observationId][cfg.PLOT_DATA][idx]["title"],
                    self.pj[cfg.OBSERVATIONS][self.observationId][cfg.PLOT_DATA][idx]["variable_name"],
                    self.pj[cfg.OBSERVATIONS][self.observationId][cfg.PLOT_DATA][idx]["columns"],
                    self.pj[cfg.OBSERVATIONS][self.observationId][cfg.PLOT_DATA][idx]["substract_first_value"],
                    self.pj[cfg.CONVERTERS] if cfg.CONVERTERS in self.pj else {},
                    self.pj[cfg.OBSERVATIONS][self.observationId][cfg.PLOT_DATA][idx]["converters"],
                    log_level=logging.getLogger().getEffectiveLevel(),
                )

                if w2.error_msg:
                    QMessageBox.critical(
                        self,
                        cfg.programName,
                        (
                            f"Impossible to plot data from file "
                            f"{os.path.basename(self.pj[cfg.OBSERVATIONS][self.observationId][cfg.PLOT_DATA][idx]['file_path'])}:\n{w2.error_msg}"
                        ),
                    )
                    del w2
                    data_ok = False
                    # return False

                if data_ok:
                    w2.setWindowFlags(Qt.WindowStaysOnTopHint)
                    w2.sendEvent.connect(self.signal_from_widget)

                    w2.show()
                    self.ext_data_timer_list.append(QTimer())
                    self.ext_data_timer_list[-1].setInterval(w2.time_out)
                    self.ext_data_timer_list[-1].timeout.connect(lambda: self.timer_plot_data_out(w2))
                    self.timer_plot_data_out(w2)

                    self.plot_data[count] = w2

            count += 1

    # check if "filtered behaviors"
    if cfg.FILTERED_BEHAVIORS in self.pj[cfg.OBSERVATIONS][self.observationId]:
        self.load_behaviors_in_twEthogram(self.pj[cfg.OBSERVATIONS][self.observationId][cfg.FILTERED_BEHAVIORS])

    # restore windows state: dockwidget positions ...
    if self.saved_state is None:
        self.saved_state = self.saveState()
        self.restoreState(self.saved_state)
    else:
        try:
            self.restoreState(self.saved_state)
        except TypeError:
            logger.critical("state not restored: Type error")
            self.saved_state = self.saveState()
            self.restoreState(self.saved_state)

    for player in self.dw_player:
        player.setVisible(True)

    # bring back on screen the floating players restored out of reach (e.g. monitor disconnected)
    QTimer.singleShot(0, lambda: gui_utilities.fit_floating_dock_widgets(self))

    self.load_tw_events(self.observationId)

    # initial synchro
    if not self.MPV_IPC_MODE:
        for n_player in range(1, len(self.dw_player)):
            self.sync_time(n_player, 0)

    self.mpv_timer_out(value=0.0)

    """
    if self.pj[cfg.OBSERVATIONS][self.observationId][cfg.MEDIA_INFO].get(cfg.OVERLAY, {}):
        for i in range(cfg.N_PLAYER):
            # restore overlays
            if str(i + 1) in self.pj[cfg.OBSERVATIONS][self.observationId][cfg.MEDIA_INFO][cfg.OVERLAY]:
                self.overlays[i] = self.dw_player[i].player.create_image_overlay()
                self.resize_dw(i)
    """

    return True


def initialize_new_live_observation(self):
    """
    initialize a new live observation
    """
    logger.debug(f"function: initialize new live obs: {self.observationId}")

    self.playerType = cfg.LIVE

    self.pb_live_obs.setMinimumHeight(60)

    font = QFont()
    font.setPointSize(48)
    self.lb_current_media_time.setFont(font)

    for dw in (self.dwEthogram, self.dwSubjects, self.dwEvents, self.dw_info):
        dw.setVisible(True)

    # button start enabled
    self.pb_live_obs.setEnabled(True)

    self.w_live.setVisible(True)
    self.w_obs_info.setVisible(True)

    menu_options.update_menu(self)

    self.liveObservationStarted = False
    self.pb_live_obs.setText("Start live observation")

    if self.pj[cfg.OBSERVATIONS][self.observationId].get(cfg.START_FROM_CURRENT_TIME, False):
        current_time = util.seconds_of_day(dt.datetime.now())
    elif self.pj[cfg.OBSERVATIONS][self.observationId].get(cfg.START_FROM_CURRENT_EPOCH_TIME, False):
        current_time = time.mktime(dt.datetime.now().timetuple())
    else:
        current_time = 0

    self.lb_current_media_time.setText(util.convertTime(self.config_param["time_format"], current_time))

    # display observation time interval (if any)
    self.lb_obs_time_interval.setVisible(True)
    self.display_statusbar_info(self.observationId)

    self.currentSubject = ""
    # store state behaviors for subject current state
    self.state_behaviors_codes = tuple(util.state_behavior_codes(self.pj[cfg.ETHOGRAM]))

    self.lbCurrentStates.setText("")

    self.liveStartTime = None
    self.live_timer.stop()

    self.load_tw_events(self.observationId)

    self.get_events_current_row()


def initialize_new_images_observation(self):
    """
    initialize a new observation from directories of images
    """

    for dw in (self.dwEthogram, self.dwSubjects, self.dwEvents, self.dw_info):
        dw.setVisible(True)
    # disable start live button
    self.pb_live_obs.setEnabled(False)
    self.w_live.setVisible(False)

    # check if directories are available
    ok, msg = project_functions.check_directories_availability(self.pj[cfg.OBSERVATIONS][self.observationId], self.projectFileName)

    if not ok:
        QMessageBox.critical(
            self,
            cfg.programName,
            (
                f"{msg}<br><br>The observation will be opened in VIEW mode.<br>"
                "It will not be possible to log events.<br>"
                "Modify the directoriy path(s) to point existing directory "
            ),
            QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Default,
            QMessageBox.StandardButton.NoButton,
        )
        self.playerType = cfg.VIEWER_IMAGES
        return

    # count number of images in all directories
    tot_images_number = 0
    for dir_path in self.pj[cfg.OBSERVATIONS][self.observationId].get(cfg.DIRECTORIES_LIST, []):
        full_dir_path = project_functions.full_path(dir_path, self.projectFileName)
        result = util.dir_images_number(full_dir_path)
        tot_images_number += result.get("number of images", 0)

    if not tot_images_number:
        QMessageBox.critical(
            self,
            cfg.programName,
            (
                "No images were found in directory(ies).<br><br>The observation will be opened in VIEW mode.<br>"
                "It will not be possible to log events.<br>"
                "Modify the directoriy path(s) to point existing directory "
            ),
            QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Default,
            QMessageBox.StandardButton.NoButton,
        )
        self.playerType = cfg.VIEWER_IMAGES
        return

    self.playerType = cfg.IMAGES
    # load image paths
    # directories user order is maintained
    # images are sorted inside each directory
    self.images_list: list = []
    for dir_path in self.pj[cfg.OBSERVATIONS][self.observationId].get(cfg.DIRECTORIES_LIST, []):
        full_dir_path = project_functions.full_path(dir_path, self.projectFileName)
        for pattern in cfg.IMAGE_EXTENSIONS:
            self.images_list.extend(
                sorted(
                    list(
                        set(
                            [str(x) for x in Path(full_dir_path).glob(pattern)]
                            + [str(x) for x in Path(full_dir_path).glob(pattern.upper())]
                        )
                    )
                )
            )

    # logger.debug(self.images_list)

    self.image_idx = 0
    self.image_time_ref = None

    self.setDockOptions(QMainWindow.DockOption.AnimatedDocks | QMainWindow.DockOption.AllowNestedDocks)
    self.dw_player = []
    i = 0
    self.dw_player.append(player_dock_widget.DW_player(i, self))
    self.addDockWidget(Qt.DockWidgetArea.TopDockWidgetArea, self.dw_player[i])
    self.dw_player[i].setFeatures(QDockWidget.DockWidgetFeature.DockWidgetFloatable | QDockWidget.DockWidgetFeature.DockWidgetMovable)

    self.dw_player[i].setVisible(True)

    # for receiving mouse event from frame viewer
    self.dw_player[i].frame_viewer.mouse_pressed_signal.connect(self.frame_image_clicked)

    # for receiving key event from dock widget
    self.dw_player[i].key_pressed_signal.connect(self.signal_from_widget)

    # for receiving resize event from dock widget
    self.dw_player[i].resize_signal.connect(self.resize_dw)

    self.dw_player[i].stack.setCurrentIndex(cfg.PICTURE_VIEWER)

    menu_options.update_menu(self)

    self.display_statusbar_info(self.observationId)

    self.currentSubject = ""
    # store state behaviors for subject current state
    self.state_behaviors_codes = tuple(util.state_behavior_codes(self.pj[cfg.ETHOGRAM]))

    # check if "filtered behaviors"
    if cfg.FILTERED_BEHAVIORS in self.pj[cfg.OBSERVATIONS][self.observationId]:
        self.load_behaviors_in_twEthogram(self.pj[cfg.OBSERVATIONS][self.observationId][cfg.FILTERED_BEHAVIORS])

    # restore windows state: dockwidget positions ...
    if self.saved_state is None:
        self.saved_state = self.saveState()
        self.restoreState(self.saved_state)
    else:
        try:
            self.restoreState(self.saved_state)
        except TypeError:
            logger.critical("state not restored: Type error")
            self.saved_state = self.saveState()
            self.restoreState(self.saved_state)

    # bring back on screen the floating players restored out of reach (e.g. monitor disconnected)
    QTimer.singleShot(0, lambda: gui_utilities.fit_floating_dock_widgets(self))

    self.extract_frame(self.dw_player[i])
    self.w_obs_info.setVisible(True)

    self.get_events_current_row()


def event2media_file_name(observation: dict, timestamp: dec) -> str | None:
    """
    returns the media file name corresponding to the event (start time in case of state event)

    Args:
        observation (dict): observation
        timestamp (dec): time stamp

    Returns:
        str: path of media file containing the event
    """
    if observation.get(cfg.MEDIA_CREATION_DATE_AS_OFFSET, False):
        # media creation date/time was used for coding
        video_file_name = None
        for media_path in observation[cfg.MEDIA_INFO].get(cfg.MEDIA_CREATION_TIME, {}):
            start_media = observation[cfg.MEDIA_INFO][cfg.MEDIA_CREATION_TIME][media_path]
            duration = observation[cfg.MEDIA_INFO][cfg.LENGTH][media_path]
            if start_media <= timestamp <= start_media + duration:
                video_file_name = media_path
                break

    else:  # no media creation date
        cumul_media_durations: list = [dec(0)]
        for media_file in observation[cfg.FILE][cfg.PLAYER1]:
            try:
                media_duration = observation[cfg.MEDIA_INFO][cfg.LENGTH][media_file]
                # cut off media duration to 3 decimal places as that is how fine the player is
                media_duration = floor(media_duration * 10**3) / dec(10**3)
                cumul_media_durations.append(floor((cumul_media_durations[-1] + media_duration) * 10**3) / dec(10**3))
            except KeyError:
                return None

        """
        cumul_media_durations: list = [dec(0)]
        for media_file in observation[cfg.FILE][cfg.PLAYER1]:
            try:
                media_duration = dec(str(observation[cfg.MEDIA_INFO][cfg.LENGTH][media_file]))
                cumul_media_durations.append(round(cumul_media_durations[-1] + media_duration, 3))
            except KeyError:
                return None
        """

        cumul_media_durations.remove(dec(0))

        logger.debug(f"{cumul_media_durations=}")

        # test if timestamp is at end of last media
        if timestamp == cumul_media_durations[-1]:
            player_idx = len(observation[cfg.FILE][cfg.PLAYER1]) - 1
        else:
            player_idx = None
            for idx, value in enumerate(cumul_media_durations):
                start = 0 if idx == 0 else cumul_media_durations[idx - 1]
                if start <= timestamp < value:
                    player_idx = idx
                    break

        video_file_name = observation[cfg.FILE][cfg.PLAYER1][player_idx] if player_idx is not None else None

    return video_file_name


def create_observations(self):
    """
    Create observations from a directory of media files
    """

    if not (dir_path := QFileDialog.getExistingDirectory(None, "Select directory", os.getenv("HOME"))):
        return

    elements_list: list = []
    if util.is_subdir(Path(dir_path), Path(self.projectFileName).parent):
        elements_list.append(("cb", "Use relative paths", False))

    elements_list.extend(
        [
            (cfg.CHECKBOX, "Recurse the subdirectories", False),
            (cfg.CHECKBOX, "Visualize spectrogram", False),
            (cfg.CHECKBOX, "Visualize waveform", False),
            (cfg.CHECKBOX, "Media creation date as offset", False),
            (cfg.CHECKBOX, "Close behaviors between videos", False),
            (cfg.DOUBLE_SPINBOX, "Time offset (in seconds)", 0.0, 86400, 1, 0, 3),
            (
                cfg.DOUBLE_SPINBOX,
                "Media scan sampling duration (in seconds)",
                0.0,
                86400,
                1,
                0,
                3,
            ),
        ]
    )

    dlg = dialog.Input_dialog(
        label_caption="Set the following observation parameters",
        elements_list=elements_list,
        title="Observation parameters",
    )
    if not dlg.exec_():
        return

    file_count: int = 0

    if dlg.elements["Recurse the subdirectories"].isChecked():
        files_list = Path(dir_path).rglob("*")
    else:
        files_list = Path(dir_path).glob("*")

    for file in files_list:
        if not file.is_file():
            continue
        r = util.accurate_media_analysis(ffmpeg_bin=self.ffmpeg_bin, file_name=str(file))
        if "error" not in r:
            if not r.get("frames_number", 0):
                continue

            if "Use relative paths" in dlg.elements and dlg.elements["Use relative paths"].isChecked():
                media_file = str(file.relative_to(Path(self.projectFileName).parent))
            else:
                media_file = str(file)

            if media_file in self.pj[cfg.OBSERVATIONS]:
                QMessageBox.critical(
                    self,
                    cfg.programName,
                    (f"The observation <b>{media_file}</b> already exists.<br><br>Aborting the creation of observations"),
                )
                return

            # check display for player: waveform, spectro or None
            player_display: list = []
            if dlg.elements["Visualize spectrogram"].isChecked():
                player_display.append(cfg.SPECTROGRAM_PLOT)
            if dlg.elements["Visualize waveform"].isChecked():
                player_display.append(cfg.WAVEFORM_PLOT)
            if not player_display:
                player_display.append("Nothing")

            self.pj[cfg.OBSERVATIONS][media_file] = {
                cfg.FILE: {
                    "1": [media_file],
                    "2": [],
                    "3": [],
                    "4": [],
                    "5": [],
                    "6": [],
                    "7": [],
                    "8": [],
                },
                "type": cfg.MEDIA,
                "date": dt.datetime.now().replace(microsecond=0).isoformat(),
                cfg.DESCRIPTION: "",
                cfg.TIME_OFFSET: dec(str(round(dlg.elements["Time offset (in seconds)"].value(), 3))),
                cfg.EVENTS: [],
                cfg.OBSERVATION_TIME_INTERVAL: [0, 0],
                cfg.INDEPENDENT_VARIABLES: {},
                cfg.VISUALIZE_SPECTROGRAM: dlg.elements["Visualize spectrogram"].isChecked(),
                cfg.VISUALIZE_WAVEFORM: dlg.elements["Visualize waveform"].isChecked(),
                cfg.MEDIA_CREATION_DATE_AS_OFFSET: dlg.elements["Media creation date as offset"].isChecked(),
                cfg.MEDIA_SCAN_SAMPLING_DURATION: round(dlg.elements["Media scan sampling duration (in seconds)"].value(), 3),
                cfg.IMAGE_DISPLAY_DURATION: 1,
                cfg.CLOSE_BEHAVIORS_BETWEEN_VIDEOS: dlg.elements["Close behaviors between videos"].isChecked(),
                cfg.MEDIA_INFO: {
                    cfg.LENGTH: {media_file: r["duration"]},
                    cfg.FPS: {media_file: r["fps"]},
                    cfg.HAS_VIDEO: {media_file: r["has_video"]},
                    cfg.HAS_AUDIO: {media_file: r["has_audio"]},
                    cfg.MEDIA_INFO_OFFSET: {"1": 0.0},
                    cfg.PLAYER_PLOT_DISPLAY: {media_file: ",".join(player_display)},
                },
            }

            file_count += 1
            self.project_changed()

    if file_count:
        message: str = f"{file_count} observation(s) were created" if file_count > 1 else "One observation was created"
    else:
        message: str = f"No media file were found in {dir_path}"

    menu_options.update_menu(self)

    QMessageBox.information(self, cfg.programName, message)
