import threading
import os
import sys
import pytest
from unittest.mock import MagicMock, patch
from app import PodcastPrepApp


def _create_headless_app() -> PodcastPrepApp:
    """Instantiate PodcastPrepApp without opening a Tkinter GUI window."""
    app = PodcastPrepApp.__new__(PodcastPrepApp)
    app.file_queue = []
    app.completed_files = {}
    app.overwrite_mode = {}
    app.output_dir = ""
    app.is_processing = False
    app.cancel_event = threading.Event()
    app.active_process = None
    app.default_btn_color = "#1f6aa5"
    app.default_btn_hover = "#144870"

    # Mock Tkinter widget variables and UI methods
    app.format_var = MagicMock(get=MagicMock(return_value="MP3 (320 kbps)"))
    app.lufs_var = MagicMock(get=MagicMock(return_value="Podcast (-16 LUFS)"))
    app.trim_silence_var = MagicMock(get=MagicMock(return_value=True))
    app.mono_var = MagicMock(get=MagicMock(return_value=True))
    app.fade_in_var = MagicMock(get=MagicMock(return_value=0.0))
    app.fade_out_var = MagicMock(get=MagicMock(return_value=0.0))

    app.progress_bar = MagicMock()
    app.status_label = MagicMock()
    app.start_btn = MagicMock()
    app.queue_textbox = MagicMock()

    # Execute app.after(0, func, *args) synchronously during tests
    app.after = lambda delay, func, *args: func(*args)
    return app


# ---------------------------------------------------------------------------
# 1. Folder Media Collection Tests
# ---------------------------------------------------------------------------
def test_collect_folder_media_filters_supported_and_subfolders(tmp_path):
    """Verify _collect_folder_media finds valid media recursively and skips non-media."""
    ep1 = tmp_path / "episode1.mp4"
    ep1.write_text("fake video")

    sub = tmp_path / "Season 2"
    sub.mkdir()
    ep2 = sub / "interview.WAV"
    ep3 = sub / "bonus_clip.mkv"
    ep2.write_text("fake wav")
    ep3.write_text("fake mkv")

    notes = tmp_path / "show_notes.txt"
    cover = sub / "thumbnail.jpg"
    notes.write_text("notes")
    cover.write_bytes(b"\xff\xd8\xff")

    app = _create_headless_app()
    found = app._collect_folder_media(str(tmp_path))

    assert len(found) == 3
    assert str(ep1) in found
    assert str(ep2) in found
    assert str(ep3) in found
    assert str(notes) not in found
    assert str(cover) not in found


def test_collect_folder_media_all_supported_formats_and_unicode(tmp_path):
    """Verify all 8 supported extensions with spaces, emojis, and accents are collected."""
    valid_names = [
        "ep 01.mp4",
        "ep'02.mkv",
        "ep_03_éàü.mov",
        "🎙️_ep04.avi",
        "track 05.wav",
        "track.06.final.mp3",
        "lossless (07).flac",
        "voice memo #8.m4a",
    ]
    for name in valid_names:
        (tmp_path / name).write_text("dummy media")

    app = _create_headless_app()
    found = app._collect_folder_media(str(tmp_path))

    assert len(found) == len(valid_names)


# ---------------------------------------------------------------------------
# 2. Silent Re-Queue Ingestion Tests (_ingest_paths)
# ---------------------------------------------------------------------------
def test_ingest_paths_silently_resets_completed_files_without_popup():
    """Re-adding an already-completed file resets its [Done] status silently so settings can be changed."""
    app = _create_headless_app()
    ep1 = r"C:\Videos\ep1.mp4"
    app.file_queue = [ep1]
    app.completed_files = {ep1: "[Done in 2.1s]"}

    app._ingest_paths([ep1], "No media found")

    assert len(app.file_queue) == 1
    assert ep1 not in app.completed_files


@patch("app.messagebox.showinfo")
def test_ingest_paths_empty_shows_info_popup(mock_info):
    """Passing an empty candidate list triggers the informational popup."""
    app = _create_headless_app()
    app._ingest_paths([], "No supported files in folder.")

    mock_info.assert_called_once()
    assert app.file_queue == []


# ---------------------------------------------------------------------------
# 3. Pre-Batch Disk Collision & Custom Modal Dialog Tests (start_batch)
# ---------------------------------------------------------------------------
@patch("app.threading.Thread")
@patch("app.ConflictDialog")
def test_start_batch_skips_dialog_when_no_collision_on_disk(mock_dialog, mock_thread, tmp_path):
    """When target output file does not exist on disk, start_batch runs immediately without dialog."""
    ep1 = tmp_path / "ep1.mp4"
    ep1.write_text("video")

    app = _create_headless_app()
    app.output_dir = str(tmp_path)
    app.file_queue = [str(ep1)]

    app.start_batch()

    mock_dialog.assert_not_called()
    assert app.overwrite_mode[str(ep1)] is True
    mock_thread.assert_called_once()


@patch("app.threading.Thread")
@patch("app.ConflictDialog")
def test_start_batch_collision_autonumber_sets_overwrite_false(mock_dialog, mock_thread, tmp_path):
    """When output file exists and user clicks 'Auto-Number (_2, _3)', overwrite_mode is set to False."""
    mock_dialog.return_value = MagicMock(result="autonumber")

    ep1 = tmp_path / "ep1.mp4"
    ep1.write_text("video")
    existing_out = tmp_path / "ep1_mp3_320k_16lufs_mono_trimmed.mp3"
    existing_out.write_text("previous export")

    app = _create_headless_app()
    app.output_dir = str(tmp_path)
    app.file_queue = [str(ep1)]

    app.start_batch()

    mock_dialog.assert_called_once()
    assert app.overwrite_mode[str(ep1)] is False
    mock_thread.assert_called_once()


@patch("app.threading.Thread")
@patch("app.ConflictDialog")
def test_start_batch_collision_overwrite_sets_overwrite_true(mock_dialog, mock_thread, tmp_path):
    """When output file exists and user clicks 'Overwrite Existing', overwrite_mode is set to True."""
    mock_dialog.return_value = MagicMock(result="overwrite")

    ep1 = tmp_path / "ep1.mp4"
    ep1.write_text("video")
    existing_out = tmp_path / "ep1_mp3_320k_16lufs_mono_trimmed.mp3"
    existing_out.write_text("previous export")

    app = _create_headless_app()
    app.output_dir = str(tmp_path)
    app.file_queue = [str(ep1)]

    app.start_batch()

    mock_dialog.assert_called_once()
    assert app.overwrite_mode[str(ep1)] is True
    mock_thread.assert_called_once()


@patch("app.threading.Thread")
@patch("app.ConflictDialog")
def test_start_batch_collision_cancel_aborts_processing(mock_dialog, mock_thread, tmp_path):
    """When output file exists and user clicks 'Cancel', batch aborts without spawning worker thread."""
    mock_dialog.return_value = MagicMock(result="cancel")

    ep1 = tmp_path / "ep1.mp4"
    ep1.write_text("video")
    existing_out = tmp_path / "ep1_mp3_320k_16lufs_mono_trimmed.mp3"
    existing_out.write_text("previous export")

    app = _create_headless_app()
    app.output_dir = str(tmp_path)
    app.file_queue = [str(ep1)]

    app.start_batch()

    mock_dialog.assert_called_once()
    mock_thread.assert_not_called()
    assert app.is_processing is False
    assert "cancelled" in app.status_label.configure.call_args.kwargs["text"].lower()


@patch("app.process_media_file")
def test_process_worker_passes_rounded_fade_durations(mock_process):
    """Verify fade slider values are rounded to 0.1s and passed to process_media_file."""
    mock_process.return_value = (True, r"C:\Exports\ep1_mp3_320k_16lufs_mono_trimmed_fi1.2s_fo2.6s.mp3")

    app = _create_headless_app()
    ep1 = r"C:\Videos\ep1.mp4"
    app.file_queue = [ep1]
    app.overwrite_mode = {ep1: True}
    app.fade_in_var = MagicMock(get=MagicMock(return_value=1.24))
    app.fade_out_var = MagicMock(get=MagicMock(return_value=2.56))

    app._process_worker()

    mock_process.assert_called_once()
    kwargs = mock_process.call_args.kwargs
    assert kwargs["fade_in_sec"] == 1.2
    assert kwargs["fade_out_sec"] == 2.6

def test_clear_files_resets_all_tracking():
    """Verify clear_files wipes file_queue, completed_files, and overwrite_mode."""
    app = _create_headless_app()
    ep1 = r"C:\Videos\ep1.mp4"
    app.file_queue = [ep1]
    app.completed_files = {ep1: "[Done in 2.5s]"}
    app.overwrite_mode = {ep1: False}

    app.clear_files()

    assert app.file_queue == []
    assert app.completed_files == {}
    assert app.overwrite_mode == {}
    app.progress_bar.set.assert_called_with(0)

def test_cancel_batch_sets_event_and_terminates_active_process():
    """Verify cancel_batch signals cancel_event, disables button, and terminates running FFmpeg."""
    app = _create_headless_app()
    app.is_processing = True

    mock_proc = MagicMock()
    mock_proc.poll.return_value = None  # Simulate process still running
    app.active_process = mock_proc

    app.cancel_batch()

    assert app.cancel_event.is_set() is True
    mock_proc.terminate.assert_called_once()
    app.start_btn.configure.assert_called_with(state="disabled", text="Cancelling...")


@patch("app.process_media_file")
def test_process_worker_stops_mid_batch_on_cancel_and_keeps_finished_files(mock_process):
    """Verify cancelling during file 2 stops before file 3 and leaves file 1 marked complete."""
    app = _create_headless_app()
    ep1 = r"C:\Videos\ep1.mp4"
    ep2 = r"C:\Videos\ep2.mp4"
    ep3 = r"C:\Videos\ep3.mp4"
    app.file_queue = [ep1, ep2, ep3]
    app.overwrite_mode = {ep1: True, ep2: True, ep3: True}

    def side_effect(**kwargs):
        if kwargs["input_path"] == ep1:
            return (True, r"C:\Exports\ep1_mp3_320k_16lufs_mono_trimmed.mp3")
        if kwargs["input_path"] == ep2:
            # Simulate user clicking Cancel while ep2 is encoding
            app.cancel_event.set()
            return (False, "Cancelled")
        pytest.fail("ep3 should never start after cancellation")

    mock_process.side_effect = side_effect

    app._process_worker()

    assert mock_process.call_count == 2
    assert ep1 in app.completed_files
    assert ep2 not in app.completed_files
    assert ep3 not in app.completed_files
    assert app.is_processing is False
    assert app.active_process is None
    app.start_btn.configure.assert_called_with(
        state="normal",
        text="Start Batch Process",
        fg_color=app.default_btn_color,
        hover_color=app.default_btn_hover,
        command=app.start_batch,
    )

def test_show_help_dialog_macos():
    """Verify show_help_dialog invokes macOS 'open' command when running on darwin."""
    with (
        patch.object(sys, "platform", "darwin"),
        patch("app.os.path.exists", return_value=True),
        patch("app.subprocess.run") as mock_run,
        patch("app.messagebox.showerror") as mock_error,
    ):
        PodcastPrepApp.show_help_dialog(MagicMock())

        mock_error.assert_not_called()
        mock_run.assert_called_once()
        args, kwargs = mock_run.call_args
        assert args[0][0] == "open"
        assert args[0][1].endswith("User_Guide.pdf")
        assert kwargs.get("check") is False



