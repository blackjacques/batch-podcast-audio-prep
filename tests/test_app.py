import threading
import os
import sys
import pytest
from unittest.mock import MagicMock, patch
from app import PodcastPrepApp
from app import SUPPORTED_EXTS

def _create_headless_app() -> PodcastPrepApp:
    """Instantiate PodcastPrepApp without opening a Tkinter GUI window."""
    app = PodcastPrepApp.__new__(PodcastPrepApp)
    app.file_queue = []
    app.completed_files = set()
    app.failed_files = set()
    app.overwrite_mode = {}
    app.output_dir = ""
    app.is_processing = False
    app.cancel_event = threading.Event()
    app.active_process = None
    app.default_btn_color = "#1f6aa5"
    app.default_btn_hover = "#144870"
    app.include_subfolders_var = MagicMock(get=MagicMock(return_value=True))
    
    # Mock Tkinter widget variables and UI controls
    app.add_files_btn = MagicMock()
    app.add_folder_btn = MagicMock()
    app.clear_btn = MagicMock()

    app.format_menu = MagicMock()
    app.lufs_menu = MagicMock()
    app.silence_mode_menu = MagicMock()
    app.max_pause_menu = MagicMock()
    app.fade_in_slider = MagicMock()
    app.fade_out_slider = MagicMock()
    app.mono_cb = MagicMock()
    app.out_dir_btn = MagicMock()
    app.reset_out_btn = MagicMock()

    app.format_var = MagicMock(get=MagicMock(return_value="MP3 (320 kbps)"))
    app.lufs_var = MagicMock(get=MagicMock(return_value="Podcast (-16 LUFS)"))
    app.silence_mode_var = MagicMock()
    app.silence_mode_var.get.return_value = "Leading & Trailing"
    app.max_pause_var = MagicMock()
    app.max_pause_var.get.return_value = "1.0s"

    app.mono_var = MagicMock(get=MagicMock(return_value=True))
    app.fade_in_var = MagicMock(get=MagicMock(return_value=0.0))
    app.fade_out_var = MagicMock(get=MagicMock(return_value=0.0))

    app.progress_bar = MagicMock()
    app.status_job_label = MagicMock()
    app.status_detail_label = MagicMock()
    app.status_label = app.status_job_label
    app.activity_log = MagicMock()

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
        """Re-adding an already-completed file resets its completed status silently so settings can be changed."""
        app = _create_headless_app()
        ep1 = r"C:\Videos\ep1.mp4"
        app.file_queue = [ep1]
        app.completed_files = {ep1}

        app._ingest_paths([ep1], "No media found")

@patch("app.messagebox.showinfo")
def test_ingest_paths_silently_resets_completed_files_without_popup(mock_info):
    """Re-adding an already-completed file resets its completed status silently so settings can be changed."""
    app = _create_headless_app()
    ep1 = os.path.join("Videos", "ep1.mp4")
    app.file_queue = [ep1]
    app.completed_files = {ep1}

    app._ingest_paths([ep1], "No media found")

    assert ep1 not in app.completed_files
    assert app.file_queue == [ep1]
    mock_info.assert_not_called()
    app.status_job_label.configure.assert_called_with(
        text="reset 1 existing file(s) to queue.",
        text_color="white",
    )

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
    """Verify clear_files wipes file_queue, completed_files, failed_files, and overwrite_mode."""
    app = _create_headless_app()
    ep1 = os.path.join("Videos", "ep1.mp4")
    ep2 = os.path.join("Videos", "corrupt.mp4")
    app.file_queue = [ep1, ep2]
    app.completed_files = {ep1}
    app.failed_files = {ep2}
    app.overwrite_mode = {ep1: False}

    app.clear_files()

    assert app.file_queue == []
    assert app.completed_files == set()
    assert app.failed_files == set()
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

@pytest.mark.parametrize("ext", SUPPORTED_EXTS)
def test_collect_folder_media_accepts_all_supported_extensions(tmp_path, ext):
    """Verify _collect_folder_media finds every extension in SUPPORTED_EXTS (case-insensitive) and ignores macOS ._ files."""
    lower_file = tmp_path / f"sample{ext}"
    upper_file = tmp_path / f"SAMPLE_UPPER{ext.upper()}"
    apple_double = tmp_path / f"._sample{ext}"
    unsupported = tmp_path / "notes.txt"

    lower_file.write_bytes(b"")
    upper_file.write_bytes(b"")
    apple_double.write_bytes(b"")
    unsupported.write_text("ignore me", encoding="utf-8")

    found = PodcastPrepApp._collect_folder_media(MagicMock(), str(tmp_path))

    assert str(lower_file) in found
    assert str(upper_file) in found
    assert str(apple_double) not in found
    assert str(unsupported) not in found

def test_add_files_includes_all_supported_exts_and_all_files_filter():
    """Verify add_files passes every SUPPORTED_EXTS pattern plus an 'All Files' (*.*) filter."""
    dummy_app = MagicMock()
    dummy_app.is_processing = False
    with patch("app.filedialog.askopenfilenames", return_value=()) as mock_dialog:
        PodcastPrepApp.add_files(dummy_app)

        mock_dialog.assert_called_once()

    filetypes = mock_dialog.call_args.kwargs["filetypes"]
    labels = [label for label, _ in filetypes]
    assert "Media Files" in labels
    assert "All Files" in labels

    media_patterns = dict(filetypes)["Media Files"]
    for ext in SUPPORTED_EXTS:
        assert f"*{ext}" in media_patterns
    assert dict(filetypes)["All Files"] == "*.*"

def test_ingest_paths_filters_unsupported_and_shows_warning():
    """Verify _ingest_paths queues supported files and warns when unsupported files are skipped."""
    dummy_app = MagicMock()
    dummy_app.file_queue = []
    dummy_app.completed_files = {}

    candidates = [
        os.path.join("media", "episode1.mp4"),
        os.path.join("media", "notes.txt"),
        os.path.join("media", "cover.pdf"),
    ]

    with (
        patch("app.messagebox.showwarning") as mock_warn,
        patch("app.messagebox.showinfo") as mock_info,
    ):
        PodcastPrepApp._ingest_paths(dummy_app, candidates, "No media found.")

        assert dummy_app.file_queue == [os.path.join("media", "episode1.mp4")]
        mock_info.assert_not_called()
        mock_warn.assert_called_once()
        title, body = mock_warn.call_args[0]
        assert title == "Unsupported Files Skipped"
        assert "notes.txt" in body
        assert "cover.pdf" in body

def test_on_settings_changed_resets_completed_files():
    """Verify changing settings clears completed_files so users can reprocess without re-adding."""
    dummy_app = MagicMock()
    dummy_app.is_processing = False
    dummy_app.completed_files = {
        os.path.join("media", "ep1.mp4"): os.path.join("media", "ep1_out.mp3"),
        os.path.join("media", "ep2.mp4"): os.path.join("media", "ep2_out.mp3"),
    }

    PodcastPrepApp._on_settings_changed(dummy_app)

    assert dummy_app.completed_files == {}
    dummy_app.progress_bar.set.assert_called_once_with(0)
    dummy_app._refresh_queue_display.assert_called_once()
    dummy_app._set_status.assert_called_once()

def test_select_output_dir_only_resets_when_folder_changes():
    """Verify selecting the same output folder does not reset completed_files."""
    dummy_app = MagicMock()
    existing_dir = os.path.join("media", "exports")
    new_dir = os.path.join("media", "exports_v2")
    dummy_app.output_dir = existing_dir

    with patch("app.filedialog.askdirectory", return_value=existing_dir):
        PodcastPrepApp.select_output_dir(dummy_app)
        dummy_app._on_settings_changed.assert_not_called()

    with patch("app.filedialog.askdirectory", return_value=new_dir):
        PodcastPrepApp.select_output_dir(dummy_app)
        assert dummy_app.output_dir == new_dir
        dummy_app._on_settings_changed.assert_called_once()

def test_reset_output_dir_clears_custom_folder():
    """Verify reset_output_dir restores default source-folder output and re-queues completed files."""
    dummy_app = MagicMock()
    dummy_app.output_dir = ""

    # Clicking Reset when already empty should be a no-op
    PodcastPrepApp.reset_output_dir(dummy_app)
    dummy_app._on_settings_changed.assert_not_called()

    # Clicking Reset with a custom folder active should clear it and reset completed items
    dummy_app.output_dir = os.path.join("media", "exports")
    PodcastPrepApp.reset_output_dir(dummy_app)

    assert dummy_app.output_dir == ""
    dummy_app.out_label.configure.assert_called_once_with(
        text="Same as source folder (appends processing settings)",
        text_color="gray70",
    )
    dummy_app._on_settings_changed.assert_called_once()

def test_save_and_load_settings_round_trip(tmp_path):
    """Verify _save_settings and _load_settings persist folders, silence_mode, max_pause, and presets."""
    settings_file = tmp_path / "settings.json"
    src_dir = tmp_path / "source_videos"
    out_dir = tmp_path / "exported_audio"
    src_dir.mkdir()
    out_dir.mkdir()

    # Build a lightweight fake app state for saving
    saver = MagicMock()
    saver.last_source_dir = str(src_dir)
    saver.include_subfolders_var.get.return_value = False
    saver.last_output_dir = str(out_dir)
    saver.output_dir = str(out_dir)
    saver.format_var.get.return_value = "FLAC (Lossless)"
    saver.lufs_var.get.return_value = "Audiobook / Broadcast (-23 LUFS)"
    saver.silence_mode_var.get.return_value = "All Spaces"
    saver.max_pause_var.get.return_value = "1.5s"
    saver.mono_var.get.return_value = False
    saver.fade_in_var.get.return_value = 1.2
    saver.fade_out_var.get.return_value = 2.5

    with patch("app.get_settings_path", return_value=str(settings_file)):
        PodcastPrepApp._save_settings(saver)
        assert settings_file.exists()

        # Load into a fresh mock app and verify every setting is restored
        loader = MagicMock()
        loader.output_dir = ""
        PodcastPrepApp._load_settings(loader)

        assert loader.last_source_dir == str(src_dir)
        loader.include_subfolders_var.set.assert_called_with(False)
        assert loader.last_output_dir == str(out_dir)
        assert loader.output_dir == str(out_dir)
        loader.out_label.configure.assert_called_with(text=str(out_dir), text_color="white")
        loader.format_var.set.assert_called_with("FLAC (Lossless)")
        loader.lufs_var.set.assert_called_with("Audiobook / Broadcast (-23 LUFS)")
        loader.silence_mode_var.set.assert_called_with("All Spaces")
        loader.max_pause_var.set.assert_called_with("1.5s")
        loader._on_silence_mode_changed.assert_called_once()
        loader.mono_var.set.assert_called_with(False)
        loader.fade_in_var.set.assert_called_with(1.2)
        loader.fade_out_var.set.assert_called_with(2.5)

@pytest.mark.parametrize(
    "seconds, expected",
    [
        (0.0, "0.0s"),
        (45.9, "45.9s"),
        (59.9, "59.9s"),
        (60.0, "1.00m"),
        (445.9, "7.43m"),
    ],
)
def test_format_elapsed(seconds, expected):
    """Verify _format_elapsed formats under 60s as seconds and >=60s as decimal minutes."""
    from app import _format_elapsed

    assert _format_elapsed(seconds) == expected

@patch("app.get_ffmpeg_path", return_value="ffmpeg")
@patch("app._get_media_duration_sec")
@patch("app.process_media_file")
def test_process_worker_duration_weighted_progress_and_per_file_pct(
    mock_process, mock_duration, _mock_ffmpeg
):
    """Verify progress bar weights files by duration and updates per-file [Processing XX%] status."""
    short_file = os.path.join("media", "teaser.mp4")
    long_file = os.path.join("media", "episode.mp4")

    # 100s short file (25% weight) + 300s long file (75% weight) = 400s total
    mock_duration.side_effect = lambda _bin, path: 100.0 if path == short_file else 300.0

    def fake_process(**kwargs):
        if kwargs["input_path"] == long_file and kwargs.get("on_progress"):
            # At 50% through the 300s file, overall progress should be (100 + 150) / 400 = 0.625
            kwargs["on_progress"](50)
        return True, kwargs["input_path"] + "_out.mp3"

    mock_process.side_effect = fake_process

    app = _create_headless_app()
    app.file_queue = [short_file, long_file]
    app._update_queue_item_status = MagicMock()
    app._set_status = MagicMock()
    app._on_batch_complete = MagicMock()

    app._process_worker()

    # Check per-file percentage update fired in the bottom status bar
    app._set_status.assert_any_call(
        "Processing (2/2): episode.mp4",
        "50% — Normalizing & encoding...",
    )

    # Check duration-weighted progress bar calls: 0.25 after short file, 0.625 mid-long file, 1.0 at end
    progress_values = [call.args[0] for call in app.progress_bar.set.call_args_list]
    assert pytest.approx(0.25, rel=1e-3) in progress_values
    assert pytest.approx(0.625, rel=1e-3) in progress_values
    assert pytest.approx(1.0, rel=1e-3) == progress_values[-1]

def test_collect_folder_media_respects_include_subfolders(tmp_path):
    """Verify _collect_folder_media scans recursively when True and top-level only when False."""
    top_ep = tmp_path / "ep1.mp4"
    top_ep.write_text("video")
    sub = tmp_path / "exports"
    sub.mkdir()
    nested_mp3 = sub / "ep1_mp3_320k_16lufs_mono.mp3"
    nested_mp3.write_text("audio")

    dummy_app = MagicMock()

    recursive = PodcastPrepApp._collect_folder_media(dummy_app, str(tmp_path), include_subfolders=True)
    assert recursive == [str(top_ep), str(nested_mp3)]

    top_only = PodcastPrepApp._collect_folder_media(dummy_app, str(tmp_path), include_subfolders=False)
    assert top_only == [str(top_ep)]

@patch("app.get_ffmpeg_path", return_value="ffmpeg")
@patch("app._get_media_duration_sec", return_value=30.0)
@patch("app.process_media_file")
def test_failed_files_are_recorded_and_skipped_on_resume(
    mock_process, _mock_dur, _mock_ffmpeg
):
    """Verify a corrupt file fails once, is added to failed_files, and is skipped if batch resumes."""
    corrupt_file = os.path.join("media", "corrupt.mp4")
    good_file = os.path.join("media", "good.mp4")

    mock_process.side_effect = [
        (False, "Invalid data found when processing input"),
        (True, good_file + "_out.mp3"),
    ]

    app = _create_headless_app()
    app.file_queue = [corrupt_file, good_file]
    app._prompt_continue_on_error = MagicMock(return_value=True)
    app._on_batch_complete = MagicMock()

    # First run: corrupt_file fails, good_file succeeds
    app._process_worker()
    assert corrupt_file in app.failed_files
    assert good_file in app.completed_files
    assert mock_process.call_count == 2

    # Second run (resume without changing settings): neither file is re-run
    mock_process.reset_mock()
    app._process_worker()
    mock_process.assert_not_called()

def test_failed_files_reset_on_setting_change_and_manual_readd():
    """Verify failed_files clear when encoding settings change or when re-added to the queue."""
    app = _create_headless_app()
    corrupt_file = os.path.join("media", "corrupt.mp4")
    app.file_queue = [corrupt_file]
    app.failed_files = {corrupt_file}

    # Changing a setting resets failed_files
    app._on_settings_changed()
    assert len(app.failed_files) == 0

    # Re-adding a failed file also resets it
    app.failed_files = {corrupt_file}
    app._ingest_paths([corrupt_file], "No media found")
    assert corrupt_file not in app.failed_files

@patch("app.threading.Thread")
@patch("app.os.path.exists", return_value=True)
@patch("app.build_expected_output_path", side_effect=lambda **kw: kw["input_path"] + "_out.mp3")
def test_start_batch_remembers_overwrite_choice_on_resume_until_settings_change(
    _mock_expected, _mock_exists, mock_thread
):
    """Verify collision dialog shows once on start, skips on resume, and resets when settings change."""
    ep1 = os.path.join("media", "ep1.mp4")
    ep2 = os.path.join("media", "ep2.mp4")

    app = _create_headless_app()
    app.file_queue = [ep1, ep2]
    app.overwrite_mode = {}
    app.failed_files = set()
    app._prompt_conflict_resolution = MagicMock(return_value="overwrite")

    # 1. Initial start: both files collide -> prompts once and saves decision
    app.start_batch()
    app._prompt_conflict_resolution.assert_called_once()
    assert app.overwrite_mode == {ep1: True, ep2: True}
    assert mock_thread.call_count == 1

    # Simulate user cancelling after ep1 completed, leaving ep2 pending
    app.is_processing = False
    app.completed_files = {ep1}

    # 2. Resume start: ep2 already has a saved overwrite decision -> does NOT re-prompt
    app._prompt_conflict_resolution.reset_mock()
    app.start_batch()
    app._prompt_conflict_resolution.assert_not_called()
    assert mock_thread.call_count == 2

    # 3. Changing settings clears saved overwrite_mode -> prompts again on next run
    app.is_processing = False
    app._on_settings_changed()
    assert app.overwrite_mode == {}

    app.start_batch()
    app._prompt_conflict_resolution.assert_called_once()

@patch("app.filedialog.askdirectory")
@patch("app.filedialog.askopenfilenames")
@patch("app.threading.Thread")
@patch("app.os.path.exists", return_value=False)
def test_queue_and_settings_controls_lock_during_batch_and_unlock_after(
    _mock_exists, _mock_thread, mock_ask_files, mock_ask_dir
):
    """Verify queue and settings controls disable while processing and restore properly afterward."""
    ep1 = os.path.join("media", "ep1.mp4")

    app = _create_headless_app()
    app.file_queue = [ep1]
    app.silence_mode_var.get.return_value = "All Spaces"

    # 1. Starting a batch disables queue and settings controls
    app.start_batch()
    assert app.is_processing is True
    for ctrl in (
        app.add_files_btn,
        app.add_folder_btn,
        app.clear_btn,
        app.format_menu,
        app.lufs_menu,
        app.silence_mode_menu,
        app.max_pause_menu,
        app.fade_in_slider,
        app.fade_out_slider,
        app.mono_cb,
        app.out_dir_btn,
        app.reset_out_btn,
    ):
        ctrl.configure.assert_called_with(state="disabled")

    # 2. Calling add_files, add_folder, or clear_files while processing is a safe no-op
    app.add_files()
    app.add_folder()
    app.clear_files()
    mock_ask_files.assert_not_called()
    mock_ask_dir.assert_not_called()
    assert app.file_queue == [ep1]

    # 3. Cancelling / completing re-enables controls and keeps max_pause_menu enabled for 'All Spaces'
    app._on_batch_complete(0, 1, [], 1.0, cancelled=True)
    assert app.is_processing is False
    for ctrl in (
        app.add_files_btn,
        app.add_folder_btn,
        app.clear_btn,
        app.format_menu,
        app.lufs_menu,
        app.silence_mode_menu,
        app.max_pause_menu,
        app.fade_in_slider,
        app.fade_out_slider,
        app.mono_cb,
        app.out_dir_btn,
        app.reset_out_btn,
    ):
        ctrl.configure.assert_called_with(state="normal")

@patch("app.messagebox.showinfo")
def test_ingest_paths_duplicates_only_shows_already_in_queue_popup(mock_info):
    """Adding or dropping only pending duplicate files shows the 'Already in Queue' info popup."""
    app = _create_headless_app()
    ep1 = os.path.join("media", "ep1.mp4")
    ep2 = os.path.join("media", "ep2.mp4")
    app.file_queue = [ep1, ep2]

    app._ingest_paths([ep1, ep2], "No media found.")

    assert app.file_queue == [ep1, ep2]
    mock_info.assert_called_once_with(
        "Already in Queue",
        "2 selected file(s) are already in the queue.",
    )
    app.status_job_label.configure.assert_called_with(
        text="Skipped 2 file(s) already in the queue.",
        text_color="white",
    )


@patch("app.messagebox.showinfo")
def test_ingest_paths_status_wording_for_new_and_mixed_duplicates(mock_info):
    """Verify clean status wording when adding new files alone vs. mixed with duplicates."""
    app = _create_headless_app()
    ep1 = os.path.join("media", "ep1.mp4")
    ep2 = os.path.join("media", "ep2.mp4")

    # 1. Pure new file -> omits 'reset 0 existing file(s)'
    app._ingest_paths([ep1], "No media found.")
    mock_info.assert_not_called()
    app.status_job_label.configure.assert_called_with(
        text="Added 1 new file(s) to queue.",
        text_color="white",
    )

    # 2. Mix of 1 duplicate + 1 new -> adds new file and notes duplicate without popup
    app._ingest_paths([ep1, ep2], "No media found.")
    mock_info.assert_not_called()
    assert app.file_queue == [ep1, ep2]
    app.status_job_label.configure.assert_called_with(
        text="Added 1 new file(s) to queue. (1 duplicate skipped)",
        text_color="white",
    )
