import io
import os
import sys
import pytest
import threading
from unittest.mock import MagicMock, patch
from processor import (
    build_expected_output_path,
    build_settings_tag,
    get_ffmpeg_path,
    get_source_bitrate_kbps,
    get_unique_output_path,
    process_media_file,
    strip_existing_settings_tag,
)


# ---------------------------------------------------------------------------
# 1. FFmpeg Path Discovery Tests
# ---------------------------------------------------------------------------
def test_get_ffmpeg_path_prefers_local_binary():
    with patch("os.path.exists", return_value=True):
        path = get_ffmpeg_path()
        expected_bin = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"
        assert path.endswith(expected_bin)


def test_get_ffmpeg_path_falls_back_to_system_path():
    expected = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"
    with patch("os.path.exists", return_value=False):
        assert get_ffmpeg_path() == expected

def test_get_ffmpeg_path_macos_fallback():
    with patch.object(sys, "platform", "darwin"), patch("os.path.exists", return_value=False):
        assert get_ffmpeg_path() == "ffmpeg"


# ---------------------------------------------------------------------------
# 2. Source Bitrate Detection Tests
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "ffmpeg_stderr, expected_bitrate",
    [
        ("Stream #0:1: Audio: aac (LC), 48000 Hz, stereo, fltp, 96 kb/s", "128k"),
        ("Stream #0:1: Audio: aac (LC), 48000 Hz, stereo, fltp, 128 kb/s", "128k"),
        ("Stream #0:1: Audio: aac (LC), 48000 Hz, stereo, fltp, 192 kb/s", "192k"),
        ("Stream #0:1: Audio: mp3, 44100 Hz, stereo, fltp, 256 kb/s", "256k"),
        ("Stream #0:1: Audio: mp3, 44100 Hz, stereo, fltp, 320 kb/s", "320k"),
        ("Stream #0:0: Audio: pcm_s16le, 44100 Hz, 2 channels, 1411 kb/s", "320k"),
        ("Stream #0:0: Audio: flac, 44100 Hz, stereo, s16", "192k"),
    ],
)
@patch("processor.subprocess.run")
def test_get_source_bitrate_kbps(mock_run, ffmpeg_stderr, expected_bitrate):
    mock_run.return_value = MagicMock(stderr=ffmpeg_stderr)
    result = get_source_bitrate_kbps("ffmpeg.exe", "sample.mp4")
    assert result == expected_bitrate


# ---------------------------------------------------------------------------
# 3. Settings Tag, Tag Stripping, Expected Path & Non-Clobbering Tests
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "fmt, lufs, trim, mono, fade_in, fade_out, bitrate, expected_tag",
    [
        ("MP3 (320 kbps)", "Podcast (-16 LUFS)", True, True, 0.0, 0.0, "320k", "_mp3_320k_16lufs_mono_trimmed"),
        ("WAV (Lossless)", "YouTube / Video (-14 LUFS)", False, False, 0.0, 0.0, "", "_wav_14lufs_stereo"),
        ("FLAC (Lossless)", "Audiobook / Broadcast (-23 LUFS)", True, False, 0.0, 0.0, "", "_flac_23lufs_stereo_trimmed"),
        ("MP3 (192 kbps)", "No Normalization", False, True, 0.0, 0.0, "192k", "_mp3_192k_nolufs_mono"),
        ("WAV (Lossless)", "Podcast (-16 LUFS)", True, True, 1.5, 0.0, "", "_wav_16lufs_mono_trimmed_fi1.5s"),
        ("FLAC (Lossless)", "YouTube / Video (-14 LUFS)", False, False, 0.0, 2.3, "", "_flac_14lufs_stereo_fo2.3s"),
        ("MP3 (320 kbps)", "Podcast (-16 LUFS)", True, True, 0.5, 3.0, "320k", "_mp3_320k_16lufs_mono_trimmed_fi0.5s_fo3.0s"),
    ],
)
def test_build_settings_tag(fmt, lufs, trim, mono, fade_in, fade_out, bitrate, expected_tag):
    assert (
        build_settings_tag(
            output_format=fmt,
            lufs_preset=lufs,
            trim_silence=trim,
            downmix_mono=mono,
            fade_in_sec=fade_in,
            fade_out_sec=fade_out,
            resolved_bitrate=bitrate,
        )
        == expected_tag
    )


@pytest.mark.parametrize(
    "tagged_name, clean_base",
    [
        ("Teaser_mp3_320k_16lufs_mono_trimmed", "Teaser"),
        ("Teaser_mp3_192k_16lufs_mono_trimmed_2", "Teaser"),
        ("Interview_wav_14lufs_stereo", "Interview"),
        ("Episode_flac_23lufs_stereo_trimmed_3", "Episode"),
        ("Teaser_wav_16lufs_mono_trimmed_fi1.5s", "Teaser"),
        ("Interview_flac_14lufs_stereo_fo2.0s", "Interview"),
        ("Episode_mp3_192k_16lufs_mono_trimmed_fi0.5s_fo3.2s", "Episode"),
        ("Episode_mp3_320k_23lufs_mono_fi1.0s_fo1.0s_2", "Episode"),
        ("Raw_Recording_nolufs_part1", "Raw_Recording_nolufs_part1"),  # Unrelated name stays intact
    ],
)
def test_strip_existing_settings_tag(tagged_name, clean_base):
    """Verify existing settings tags (including fades and _2/_3) strip cleanly back to original title."""
    assert strip_existing_settings_tag(tagged_name) == clean_base


def _mock_popen_proc(returncode: int = 0, stderr: str = "", stdout: str = "") -> MagicMock:
    """Create a mock subprocess.Popen instance supporting streaming stdout/stderr and wait()."""
    proc = MagicMock(returncode=returncode)
    proc.stdout = io.StringIO(stdout)
    proc.stderr = io.StringIO(stderr)
    proc.wait = MagicMock(return_value=returncode)
    return proc


@patch("processor.subprocess.run")
def test_build_expected_output_path_strips_existing_tag_before_rebuilding(mock_run):
    """Verify feeding an already-processed file resolves back to single clean output path."""
    mock_run.return_value = MagicMock(
        returncode=1,
        stderr="Stream #0:1: Audio: aac, 48000 Hz, stereo, fltp, 192 kb/s",
    )

    expected = build_expected_output_path(
        input_path=os.path.join(
            "Videos", "Teaser_mp3_192k_16lufs_mono_trimmed_fi1.0s_fo2.0s.mp3"
        ),
        output_dir="Exports",
        output_format="MP3 (Match Source Bitrate)",
        lufs_preset="Podcast (-16 LUFS)",
        trim_silence=True,
        downmix_mono=True,
        fade_in_sec=0.5,
        fade_out_sec=1.5,
    )

    assert expected == os.path.join(
        "Exports", "Teaser_mp3_192k_16lufs_mono_trimmed_fi0.5s_fo1.5s.mp3"
    )


def test_get_unique_output_path_overwrite_vs_keep_both(tmp_path):
    """Verify overwrite=True keeps original name while overwrite=False increments _2, _3."""
    existing_1 = tmp_path / "teaser_wav_14lufs_mono.wav"
    existing_2 = tmp_path / "teaser_wav_14lufs_mono_2.wav"
    existing_1.write_text("run 1")
    existing_2.write_text("run 2")

    assert get_unique_output_path(str(existing_1), overwrite=True) == str(existing_1)

    unique = get_unique_output_path(str(existing_1), overwrite=False)
    assert unique == str(tmp_path / "teaser_wav_14lufs_mono_3.wav")


# ---------------------------------------------------------------------------
# 4. Command Assembly & Filter Chain Tests
# ---------------------------------------------------------------------------
@patch("processor.subprocess.Popen")
def test_process_media_file_podcast_defaults(mock_popen):
    """Verify default podcast preset: -16 LUFS, silence trim, mono downmix, 320k MP3."""
    mock_popen.return_value = _mock_popen_proc(returncode=0, stderr="")

    ok, out_path = process_media_file(
        input_path=os.path.join("Videos", "episode1.mp4"),
        output_dir="",
        output_format="MP3 (320 kbps)",
        lufs_preset="Podcast (-16 LUFS)",
        trim_silence=True,
        downmix_mono=True,
    )

    assert ok is True
    assert out_path == os.path.join(
        "Videos", "episode1_mp3_320k_16lufs_mono_trimmed.mp3"
    )

    called_cmd = mock_popen.call_args[0][0]
    assert "-vn" in called_cmd
    assert "-ac" in called_cmd and "1" in called_cmd
    assert "-b:a" in called_cmd and "320k" in called_cmd

    af_index = called_cmd.index("-af")
    filter_chain = called_cmd[af_index + 1]
    assert "silenceremove=" in filter_chain
    assert "areverse" in filter_chain
    assert "loudnorm=I=-16:TP=-1.5:LRA=11" in filter_chain


@patch("processor.subprocess.Popen")
@patch("processor.subprocess.run")
def test_process_media_file_match_source_bitrate(mock_run, mock_popen):
    """Verify 'Match Source Bitrate' inspects source first, then encodes at matched rate."""
    mock_run.return_value = MagicMock(
        returncode=1,
        stderr="Stream #0:1: Audio: aac, 48000 Hz, stereo, fltp, 192 kb/s",
    )
    mock_popen.return_value = _mock_popen_proc(returncode=0, stderr="")

    ok, out_path = process_media_file(
        input_path=os.path.join("Videos", "interview.mkv"),
        output_dir="Exports",
        output_format="MP3 (Match Source Bitrate)",
        lufs_preset="YouTube / Video (-14 LUFS)",
        trim_silence=False,
        downmix_mono=False,
    )

    assert ok is True
    assert out_path == os.path.join(
        "Exports", "interview_mp3_192k_14lufs_stereo.mp3"
    )
    mock_run.assert_called_once()
    mock_popen.assert_called_once()

    encode_cmd = mock_popen.call_args[0][0]
    assert "-b:a" in encode_cmd and "192k" in encode_cmd
    assert "-ac" not in encode_cmd


@patch("processor.subprocess.Popen")
def test_process_media_file_lossless_wav_no_filters(mock_popen):
    """Verify WAV lossless export omits -af completely when filters are disabled."""
    mock_popen.return_value = _mock_popen_proc(returncode=0, stderr="")

    ok, out_path = process_media_file(
        input_path=r"C:\Audio\raw_track.flac",
        output_dir="",
        output_format="WAV (Lossless)",
        lufs_preset="No Normalization",
        trim_silence=False,
        downmix_mono=False,
    )

    assert ok is True
    assert out_path.endswith("raw_track_wav_nolufs_stereo.wav")

    called_cmd = mock_popen.call_args[0][0]
    assert "pcm_s16le" in called_cmd
    assert "-af" not in called_cmd


@pytest.mark.parametrize(
    "input_path, output_dir, expected_output",
    [
        (
            os.path.join("My Podcasts", "Season 1", "Rob's Episode #1 (Final).mp4"),
            "",
            os.path.join(
                "My Podcasts",
                "Season 1",
                "Rob's Episode #1 (Final)_mp3_320k_16lufs_mono_trimmed.mp3",
            ),
        ),
        (
            os.path.join("Videos", "🎙️ Live Q&A — Ep. 42!.mkv"),
            os.path.join("Exported Audio", "2026 Batch"),
            os.path.join(
                "Exported Audio",
                "2026 Batch",
                "🎙️ Live Q&A — Ep. 42!_mp3_320k_16lufs_mono_trimmed.mp3",
            ),
        ),
        (
            os.path.join("Vidéos", "Entrevue_Montréal_v1.2.final.mov"),
            "",
            os.path.join(
                "Vidéos",
                "Entrevue_Montréal_v1.2.final_mp3_320k_16lufs_mono_trimmed.mp3",
            ),
        ),
    ],
)
@patch("processor.subprocess.Popen")
def test_process_media_file_special_filenames_and_paths(
    mock_popen, input_path, output_dir, expected_output
):
    """Verify spaces, apostrophes, emojis, accents, and multi-dot names build safe paths."""
    mock_popen.return_value = _mock_popen_proc(returncode=0, stderr="")

    ok, out_path = process_media_file(
        input_path=input_path,
        output_dir=output_dir,
        output_format="MP3 (320 kbps)",
        lufs_preset="Podcast (-16 LUFS)",
        trim_silence=True,
        downmix_mono=True,
    )

    assert ok is True
    assert out_path == expected_output


# ---------------------------------------------------------------------------
# 5. Error Handling Tests
# ---------------------------------------------------------------------------
@patch("processor.subprocess.Popen")
def test_process_media_file_handles_ffmpeg_failure(mock_popen):
    """Verify corrupted input files return (False, error_message) without crashing."""
    mock_popen.return_value = _mock_popen_proc(
        returncode=1,
        stderr="Header missing\nInvalid data found when processing input",
    )

    ok, err_msg = process_media_file(
        input_path=r"C:\Videos\corrupt.mp4",
        output_dir="",
        output_format="MP3 (192 kbps)",
        lufs_preset="Podcast (-16 LUFS)",
        trim_silence=True,
        downmix_mono=True,
    )

    assert ok is False
    assert "Invalid data found when processing input" in err_msg


class TestFadeAudioFilters:
    def _run_with_mocked_ffmpeg(self, monkeypatch, tmp_path, fade_in_sec, fade_out_sec, trim_silence=True):
        captured_cmd = []

        def fake_popen(cmd, **_kwargs):
            captured_cmd.extend(cmd)
            return _mock_popen_proc(returncode=0, stderr="")

        monkeypatch.setattr("processor.get_ffmpeg_path", lambda: "ffmpeg")
        monkeypatch.setattr(
            "processor._resolve_format_and_codec",
            lambda *_args, **_kwargs: (".mp3", "192k", ["-b:a", "192k"]),
        )
        monkeypatch.setattr("processor.subprocess.Popen", fake_popen)

        src = tmp_path / "sample.mp4"
        src.write_bytes(b"fake")

        ok, out_path = process_media_file(
            input_path=str(src),
            output_dir=str(tmp_path),
            output_format="MP3 (Match Source Bitrate)",
            lufs_preset="Podcast (-16 LUFS)",
            trim_silence=trim_silence,
            downmix_mono=True,
            fade_in_sec=fade_in_sec,
            fade_out_sec=fade_out_sec,
        )
        assert ok is True
        af_value = captured_cmd[captured_cmd.index("-af") + 1]
        return af_value, os.path.basename(out_path)

    def test_no_fades_omits_afade_filters(self, monkeypatch, tmp_path):
        af_value, out_name = self._run_with_mocked_ffmpeg(monkeypatch, tmp_path, 0.0, 0.0)
        assert "afade" not in af_value
        assert out_name == "sample_mp3_192k_16lufs_mono_trimmed.mp3"

    def test_fade_in_and_out_order_after_trim_and_loudnorm(self, monkeypatch, tmp_path):
        af_value, out_name = self._run_with_mocked_ffmpeg(monkeypatch, tmp_path, 1.2, 2.5)
        assert out_name == "sample_mp3_192k_16lufs_mono_trimmed_fi1.2s_fo2.5s.mp3"

        # Verify order: silenceremove -> loudnorm -> fade-in -> fade-out
        trim_idx = af_value.index("silenceremove")
        norm_idx = af_value.index("loudnorm")
        fi_idx = af_value.index("afade=t=in:st=0:d=1.2")
        fo_idx = af_value.index("areverse,afade=t=in:st=0:d=2.5,areverse")
        assert trim_idx < norm_idx < fi_idx < fo_idx

class TestCancellationAndCleanup:
    def test_process_media_file_deletes_partial_output_when_cancelled(self, monkeypatch, tmp_path):
        """Verify an interrupted FFmpeg encode deletes its half-written output file."""
        cancel_event = threading.Event()
        registered_procs = []

        src = tmp_path / "episode.mp4"
        src.write_bytes(b"fake video bytes")

        monkeypatch.setattr("processor.get_ffmpeg_path", lambda: "ffmpeg")
        monkeypatch.setattr(
            "processor._resolve_format_and_codec",
            lambda *_args, **_kwargs: (".mp3", "192k", ["-b:a", "192k"]),
        )

        def fake_popen(cmd, **_kwargs):
            # Simulate FFmpeg creating a partial output file before being cancelled
            out_file = cmd[-1]
            with open(out_file, "wb") as f:
                f.write(b"partial incomplete mp3 data")

            mock_proc = MagicMock()
            mock_proc.returncode = -15  # SIGTERM
            mock_proc.stdout = io.StringIO("")
            mock_proc.stderr = io.StringIO("Terminated")

            def fake_wait(*_args, **_kwargs):
                cancel_event.set()
                return -15

            mock_proc.wait = fake_wait
            return mock_proc

        monkeypatch.setattr("subprocess.Popen", fake_popen)

        ok, msg = process_media_file(
            input_path=str(src),
            output_dir=str(tmp_path),
            output_format="MP3 (Match Source Bitrate)",
            lufs_preset="Podcast (-16 LUFS)",
            trim_silence=True,
            downmix_mono=True,
            cancel_event=cancel_event,
            on_process_start=registered_procs.append,
        )

        expected_partial = tmp_path / "episode_mp3_192k_16lufs_mono_trimmed.mp3"
        assert ok is False
        assert msg == "Cancelled"
        assert len(registered_procs) == 1
        assert not expected_partial.exists()

def test_build_and_strip_settings_tag_all_spaces():
    """Verify 'All Spaces' appends _trimall<pause>s and strips cleanly on re-processing."""
    tag = build_settings_tag(
        output_format="MP3 (320 kbps)",
        lufs_preset="Podcast (-16 LUFS)",
        downmix_mono=True,
        silence_mode="All Spaces",
        max_pause_sec=1.5,
    )
    assert tag == "_mp3_320k_16lufs_mono_trimall1.5s"

    stripped = strip_existing_settings_tag(f"episode_04{tag}")
    assert stripped == "episode_04"


@patch("processor.subprocess.Popen")
@patch("processor._get_media_duration_sec", return_value=600.0)  # 10 min (<= 45 min)
def test_process_media_file_leading_trailing_short_file_uses_areverse(mock_dur, mock_popen):
    """Verify files <= 45 min use exact areverse leading/trailing silence removal."""
    mock_popen.return_value = _mock_popen_proc(returncode=0, stderr="")

    ok, _ = process_media_file(
        input_path=os.path.join("Videos", "short_ep.mp4"),
        output_dir="",
        output_format="MP3 (320 kbps)",
        lufs_preset="No Normalization",
        downmix_mono=False,
        silence_mode="Leading & Trailing",
    )

    assert ok is True
    cmd = mock_popen.call_args[0][0]
    af_arg = cmd[cmd.index("-af") + 1]
    assert "areverse" in af_arg
    assert "start_periods=1:start_duration=0.2:start_threshold=-50dB" in af_arg


@patch("processor.subprocess.Popen")
@patch("processor._get_media_duration_sec", return_value=3600.0)  # 60 min (> 45 min)
def test_process_media_file_leading_trailing_long_file_uses_tail_slice(mock_dur, mock_popen):
    """Verify files > 45 min use single-pass 5-min tail-slice -filter_complex with no status warning."""
    mock_popen.return_value = _mock_popen_proc(returncode=0, stderr="")
    status_cb = MagicMock()

    ok, _ = process_media_file(
        input_path=os.path.join("Videos", "long_movie.mp4"),
        output_dir="",
        output_format="MP3 (320 kbps)",
        lufs_preset="No Normalization",
        downmix_mono=False,
        on_status=status_cb,
        silence_mode="Leading & Trailing",
    )

    assert ok is True
    status_cb.assert_not_called()

    cmd = mock_popen.call_args[0][0]
    assert "-filter_complex" in cmd
    assert "-af" not in cmd
    fc = cmd[cmd.index("-filter_complex") + 1]
    assert "atrim=end=3300.000" in fc
    assert "atrim=start=3300.000" in fc
    assert "areverse,silenceremove=start_periods=1:start_duration=0.2:start_threshold=-50dB,areverse" in fc
    assert "concat=n=2:v=0:a=1" in fc

@patch("processor.subprocess.Popen")
@patch("processor._get_media_duration_sec", return_value=3600.0)  # 60 min (> 45 min)
def test_process_media_file_long_file_tail_slice_with_fade_out(_mock_dur, mock_popen):
    """Verify >45 min files apply fade-out inside the reversed [tail] branch after trailing trim."""
    mock_popen.return_value = _mock_popen_proc(returncode=0, stderr="")

    ok, out_path = process_media_file(
        input_path=os.path.join("Videos", "long_podcast.mp4"),
        output_dir="",
        output_format="MP3 (320 kbps)",
        lufs_preset="Podcast (-16 LUFS)",
        downmix_mono=True,
        silence_mode="Leading & Trailing",
        fade_in_sec=1.0,
        fade_out_sec=2.0,
    )

    assert ok is True
    assert out_path.endswith("_mp3_320k_16lufs_mono_trimmed_fi1.0s_fo2.0s.mp3")

    cmd = mock_popen.call_args[0][0]
    fc = cmd[cmd.index("-filter_complex") + 1]
    assert (
        "areverse,silenceremove=start_periods=1:start_duration=0.2:start_threshold=-50dB,"
        "afade=t=in:st=0:d=2.0,areverse[tail]"
    ) in fc
    assert "loudnorm=I=-16:TP=-1.5:LRA=11,afade=t=in:st=0:d=1.0" in fc

@patch("processor.subprocess.Popen")
def test_process_media_file_all_spaces_custom_pause(mock_popen):
    """Verify 'All Spaces' uses streaming pause truncation with the chosen max_pause_sec."""
    mock_popen.return_value = _mock_popen_proc(returncode=0, stderr="")

    ok, out_path = process_media_file(
        input_path=os.path.join("Videos", "interview.mp4"),
        output_dir="",
        output_format="MP3 (320 kbps)",
        lufs_preset="No Normalization",
        downmix_mono=False,
        silence_mode="All Spaces",
        max_pause_sec=0.5,
    )

    assert ok is True
    assert out_path.endswith("_mp3_320k_nolufs_stereo_trimall0.5s.mp3")
    cmd = mock_popen.call_args[0][0]
    af_arg = cmd[cmd.index("-af") + 1]
    assert "areverse" not in af_arg
    assert "stop_periods=-1:stop_duration=0.5:stop_threshold=-50dB" in af_arg


@patch("processor.subprocess.Popen")
def test_process_media_file_silence_mode_off(mock_popen):
    """Verify 'Off' omits silenceremove completely."""
    mock_popen.return_value = _mock_popen_proc(returncode=0, stderr="")

    ok, out_path = process_media_file(
        input_path=os.path.join("Videos", "raw.mp4"),
        output_dir="",
        output_format="MP3 (320 kbps)",
        lufs_preset="No Normalization",
        downmix_mono=False,
        silence_mode="Off",
    )

    assert ok is True
    assert out_path.endswith("_mp3_320k_nolufs_stereo.mp3")
    cmd = mock_popen.call_args[0][0]
    assert "-af" not in cmd


def test_process_media_file_deletes_zero_byte_output_on_failure(monkeypatch, tmp_path):
    """Verify any 0-byte (or partial) output file is deleted when FFmpeg exits non-zero."""
    src = tmp_path / "corrupt.mp4"
    src.write_bytes(b"not a valid media stream")

    monkeypatch.setattr("processor.get_ffmpeg_path", lambda: "ffmpeg")
    monkeypatch.setattr(
        "processor._resolve_format_and_codec",
        lambda *_args, **_kwargs: (".mp3", "320k", ["-b:a", "320k"]),
    )

    def fake_popen(cmd, **_kwargs):
        out_file = cmd[-1]
        # Simulate FFmpeg creating an empty 0-byte file before failing
        with open(out_file, "wb"):
            pass
        return _mock_popen_proc(returncode=1, stderr="Invalid data found when processing input")

    monkeypatch.setattr("subprocess.Popen", fake_popen)

    ok, msg = process_media_file(
        input_path=str(src),
        output_dir=str(tmp_path),
        output_format="MP3 (320 kbps)",
        lufs_preset="Podcast (-16 LUFS)",
        silence_mode="Off",
    )

    expected_out = tmp_path / "corrupt_mp3_320k_16lufs_mono.mp3"
    assert ok is False
    assert "Invalid data found" in msg
    assert not expected_out.exists()
