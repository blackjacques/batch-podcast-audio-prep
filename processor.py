import os
import re
import subprocess
import threading
import sys

# --- Shared Naming Constants ---
FORMAT_TAGS = {
    "MP3": "mp3",
    "WAV (Lossless)": "wav",
    "FLAC (Lossless)": "flac",
}

LUFS_TAGS = {
    "Podcast (-16 LUFS)": ("-16", "16lufs"),
    "YouTube / Video (-14 LUFS)": ("-14", "14lufs"),
    "Audiobook / Broadcast (-23 LUFS)": ("-23", "23lufs"),
    "No Normalization": (None, "nolufs"),
}

CHANNEL_TAGS = {True: "mono", False: "stereo"}
TRIMMED_TAG = "trimmed"

FADE_IN_TAG_PREFIX = "fi"
FADE_OUT_TAG_PREFIX = "fo"

LONG_FILE_THRESHOLD_SEC = 45 * 60  # 45 minutes (~1.5-2 GB max RAM for areverse)
TAIL_SLICE_SEC = 300.0             # Last 5 minutes (~50 MB RAM max for areverse)

def strip_existing_settings_tag(stem: str) -> str:
    """Remove any previously appended settings suffix from a filename stem cleanly."""
    parts = stem.split("_")
    idx = len(parts) - 1

    # 1. Optional collision counter (_2, _3)
    if idx >= 1 and parts[idx].isdigit():
        idx -= 1
    # 2. Optional fade-out (_fo2.0s)
    if idx >= 1 and re.fullmatch(r"fo\d+(?:\.\d+)?s", parts[idx], re.IGNORECASE):
        idx -= 1
    # 3. Optional fade-in (_fi1.5s)
    if idx >= 1 and re.fullmatch(r"fi\d+(?:\.\d+)?s", parts[idx], re.IGNORECASE):
        idx -= 1
    # 4. Optional silence tag (_trimmed or _trimall1.0s)
    if idx >= 1 and (
        parts[idx].lower() == "trimmed"
        or re.fullmatch(r"trimall\d+(?:\.\d+)?s", parts[idx], re.IGNORECASE)
    ):
        idx -= 1
    # 5. Required channel tag (_mono or _stereo)
    if idx >= 1 and parts[idx].lower() in ("mono", "stereo"):
        idx -= 1
    else:
        return stem
    # 6. Required loudness tag (_16lufs or _nolufs)
    if idx >= 1 and re.fullmatch(r"(?:\d+lufs|nolufs)", parts[idx], re.IGNORECASE):
        idx -= 1
    else:
        return stem
    # 7. Required format tag (_wav, _flac, or _mp3 / _mp3_320k)
    if (
        idx >= 1
        and re.fullmatch(r"\d+k", parts[idx], re.IGNORECASE)
        and parts[idx - 1].lower() == FORMAT_TAGS["MP3"]
    ):
        idx -= 2
    elif idx >= 1 and parts[idx].lower() in FORMAT_TAGS.values():
        idx -= 1
    else:
        return stem

    return "_".join(parts[: idx + 1]) if idx >= 0 else stem

def get_ffmpeg_path() -> str:
    """Resolve the bundled ffmpeg binary path for both PyInstaller and dev runs."""
    ffmpeg_name = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"

    if hasattr(sys, "_MEIPASS"):
        bundled = os.path.join(sys._MEIPASS, ffmpeg_name)
        if os.path.exists(bundled):
            return bundled

    local_bin = os.path.join(os.path.dirname(os.path.abspath(__file__)), ffmpeg_name)
    if os.path.exists(local_bin):
        return local_bin

    return ffmpeg_name

def _get_hidden_startupinfo():
    if os.name == "nt":
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        return startupinfo
    return None


def get_source_bitrate_kbps(ffmpeg_bin: str, input_path: str) -> str:
    """Inspect source audio stream bitrate via ffmpeg and map to a clean MP3 bitrate."""
    try:
        result = subprocess.run(
            [ffmpeg_bin, "-i", input_path],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            startupinfo=_get_hidden_startupinfo(),
        )
        match = re.search(r"Audio:.*?(\d+)\s*kb/s", result.stderr)
        if match:
            kbps = int(match.group(1))
            if kbps <= 128:
                return "128k"
            elif kbps <= 192:
                return "192k"
            elif kbps <= 256:
                return "256k"
            else:
                return "320k"
    except Exception:
        pass

    return "192k"


def build_settings_tag(
    output_format: str,
    lufs_preset: str,
    trim_silence: bool = True,
    downmix_mono: bool = True,
    fade_in_sec: float = 0.0,
    fade_out_sec: float = 0.0,
    resolved_bitrate: str | None = None,
    silence_mode: str | None = None,
    max_pause_sec: float = 1.0,
) -> str:
    """Build a descriptive filename suffix reflecting the active encoding settings."""
    if silence_mode is None:
        effective_silence_mode = "Leading & Trailing" if trim_silence else "Off"
    else:
        effective_silence_mode = silence_mode

    if "320" in output_format:
        fmt_tag = "mp3_320k"
    elif "192" in output_format:
        fmt_tag = "mp3_192k"
    elif "Match Source" in output_format:
        fmt_tag = f"mp3_{resolved_bitrate}" if resolved_bitrate else "mp3"
    elif "WAV" in output_format:
        fmt_tag = "wav"
    elif "FLAC" in output_format:
        fmt_tag = "flac"
    else:
        fmt_tag = "audio"
    if resolved_bitrate and "Match Source" in output_format:
        fmt_tag = f"mp3_{resolved_bitrate}"

    _, lufs_tag = LUFS_TAGS.get(lufs_preset, (None, "nolufs"))
    channel_tag = "mono" if downmix_mono else "stereo"

    parts = [f"_{fmt_tag}", lufs_tag, channel_tag]

    if effective_silence_mode == "Leading & Trailing":
        parts.append("trimmed")
    elif effective_silence_mode == "All Spaces":
        parts.append(f"trimall{max_pause_sec:.1f}s")

    if fade_in_sec > 0:
        parts.append(f"fi{fade_in_sec:.1f}s")
    if fade_out_sec > 0:
        parts.append(f"fo{fade_out_sec:.1f}s")

    return "_".join(parts)


def get_unique_output_path(base_output_path: str, overwrite: bool = True) -> str:
    """Return base_output_path if overwrite=True, otherwise append _2, _3, etc. to avoid clobbering."""
    if overwrite or not os.path.exists(base_output_path):
        return base_output_path

    root, ext = os.path.splitext(base_output_path)
    counter = 2
    while True:
        candidate = f"{root}_{counter}{ext}"
        if not os.path.exists(candidate):
            return candidate
        counter += 1


def _resolve_format_and_codec(
    ffmpeg_bin: str, input_path: str, output_format: str
) -> tuple[str, str, list[str]]:
    """Return (extension, resolved_bitrate, ffmpeg_codec_args)."""
    if output_format == "MP3 (Match Source Bitrate)":
        rate = get_source_bitrate_kbps(ffmpeg_bin, input_path)
        return ".mp3", rate, ["-c:a", "libmp3lame", "-b:a", rate]
    elif output_format == "MP3 (320 kbps)":
        return ".mp3", "320k", ["-c:a", "libmp3lame", "-b:a", "320k"]
    elif output_format == "MP3 (192 kbps)":
        return ".mp3", "192k", ["-c:a", "libmp3lame", "-b:a", "192k"]
    elif output_format == "WAV (Lossless)":
        return ".wav", "", ["-c:a", "pcm_s16le"]
    else:
        return ".flac", "", ["-c:a", "flac"]

def _get_media_duration_sec(ffmpeg_bin: str, input_path: str) -> float | None:
    """Return total media duration in seconds by inspecting FFmpeg stderr header."""
    try:
        res = subprocess.run(
            [ffmpeg_bin, "-i", input_path],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            startupinfo=_get_hidden_startupinfo(),
        )
        match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", res.stderr or "")
        if match:
            hours, mins, secs = float(match.group(1)), float(match.group(2)), float(match.group(3))
            return hours * 3600 + mins * 60 + secs
    except Exception:
        pass
    return None

def build_expected_output_path(
    input_path: str,
    output_dir: str,
    output_format: str,
    lufs_preset: str,
    trim_silence: bool = True,
    downmix_mono: bool = True,
    fade_in_sec: float = 0.0,
    fade_out_sec: float = 0.0,
    silence_mode: str | None = None,
    max_pause_sec: float = 1.0,
) -> str:
    ffmpeg_bin = get_ffmpeg_path()
    ext, resolved_bitrate, _ = _resolve_format_and_codec(
        ffmpeg_bin, input_path, output_format
    )
    raw_base = os.path.splitext(os.path.basename(input_path))[0]
    base_name = strip_existing_settings_tag(raw_base)
    target_folder = output_dir if output_dir else os.path.dirname(input_path)
    settings_tag = build_settings_tag(
        output_format=output_format,
        lufs_preset=lufs_preset,
        trim_silence=trim_silence,
        downmix_mono=downmix_mono,
        fade_in_sec=fade_in_sec,
        fade_out_sec=fade_out_sec,
        resolved_bitrate=resolved_bitrate,
        silence_mode=silence_mode,
        max_pause_sec=max_pause_sec,
    )
    return os.path.join(target_folder, f"{base_name}{settings_tag}{ext}")

LONG_FILE_THRESHOLD_SEC = 2700  # 45 minutes
TAIL_SLICE_SEC = 300.0          # Last 5 minutes (~50 MB RAM max for areverse)


def build_audio_filter_chain(
    lufs_preset: str,
    silence_mode: str = "Leading & Trailing",
    max_pause_sec: float = 1.0,
    fade_in_sec: float = 0.0,
    fade_out_sec: float = 0.0,
    duration_sec: float | None = None,
) -> tuple[str | None, bool]:
    """
    Build the FFmpeg audio filter graph.

    Returns (filter_string_or_None, uses_filter_complex).
    For files > 45 minutes in 'Leading & Trailing' mode, slices only the final 5 minutes
    for reverse-silence trimming (and reverse fade-out) so RAM stays ~50 MB while trimming
    up to 5 minutes of dead air and fading cleanly on the trimmed ending.
    """
    is_long_file = duration_sec is not None and duration_sec > LONG_FILE_THRESHOLD_SEC
    use_tail_slice = (
        silence_mode == "Leading & Trailing"
        and is_long_file
        and duration_sec is not None
    )

    trim_rule = "silenceremove=start_periods=1:start_duration=0.2:start_threshold=-50dB"
    post_filters: list[str] = []

    # 1. Loudness normalization (EBU R128)
    target_i, _ = LUFS_TAGS.get(lufs_preset, (None, "nolufs"))
    if target_i is not None:
        post_filters.append(f"loudnorm=I={target_i}:TP=-1.5:LRA=11")

    # 2. Smooth fade-in (always applied at st=0 after leading trim)
    if fade_in_sec > 0:
        post_filters.append(f"afade=t=in:st=0:d={fade_in_sec:.1f}")

    # 3. Smooth fade-out (handled inside [tail] when use_tail_slice is active)
    if fade_out_sec > 0 and not use_tail_slice:
        if not is_long_file:
            post_filters.append(
                f"areverse,afade=t=in:st=0:d={fade_out_sec:.1f},areverse"
            )
        elif duration_sec is not None and duration_sec > fade_out_sec:
            fade_start = max(0.0, duration_sec - fade_out_sec)
            post_filters.append(
                f"afade=t=out:st={fade_start:.2f}:d={fade_out_sec:.1f}"
            )

    if use_tail_slice:
        tail_start = max(0.0, duration_sec - TAIL_SLICE_SEC)
        tail_fade = f",afade=t=in:st=0:d={fade_out_sec:.1f}" if fade_out_sec > 0 else ""
        tail_chain = (
            f"[0:a]{trim_rule},asplit=2[b][t];"
            f"[b]atrim=end={tail_start:.3f},asetpts=PTS-STARTPTS[body];"
            f"[t]atrim=start={tail_start:.3f},asetpts=PTS-STARTPTS,"
            f"areverse,{trim_rule}{tail_fade},areverse[tail];"
            f"[body][tail]concat=n=2:v=0:a=1"
        )
        if post_filters:
            tail_chain += "," + ",".join(post_filters)
        return tail_chain, True

    # Standard single-chain (-af) path
    filters: list[str] = []
    if silence_mode == "Leading & Trailing":
        filters.append(f"{trim_rule},areverse,{trim_rule},areverse")
    elif silence_mode == "All Spaces":
        filters.append(
            f"{trim_rule}:"
            f"stop_periods=-1:stop_duration={max_pause_sec:.1f}:stop_threshold=-50dB"
        )

    filters.extend(post_filters)
    return (",".join(filters) if filters else None), False

def process_media_file(
    input_path: str,
    output_dir: str,
    output_format: str,
    lufs_preset: str,
    trim_silence: bool = True,
    downmix_mono: bool = True,
    fade_in_sec: float = 0.0,
    fade_out_sec: float = 0.0,
    overwrite: bool = True,
    cancel_event=None,
    on_process_start=None,
    on_status=None,
    on_progress=None,
    silence_mode: str | None = None,
    max_pause_sec: float = 1.0,
) -> tuple[bool, str]:
    """
    Process a single audio/video file using FFmpeg.
    Returns (success: bool, message_or_output_path: str).
    """
    # Resolve effective silence mode (supports legacy trim_silence bool as well as new modes)
    if silence_mode is None:
        effective_silence_mode = "Leading & Trailing" if trim_silence else "Off"
    else:
        effective_silence_mode = silence_mode

    ffmpeg_bin = get_ffmpeg_path()
    ext, resolved_bitrate, codec_args = _resolve_format_and_codec(
        ffmpeg_bin, input_path, output_format
    )

    raw_base = os.path.splitext(os.path.basename(input_path))[0]
    base_name = strip_existing_settings_tag(raw_base)
    target_folder = output_dir if output_dir else os.path.dirname(input_path)

    settings_tag = build_settings_tag(
        output_format=output_format,
        lufs_preset=lufs_preset,
        trim_silence=(effective_silence_mode != "Off"),
        downmix_mono=downmix_mono,
        fade_in_sec=fade_in_sec,
        fade_out_sec=fade_out_sec,
        resolved_bitrate=resolved_bitrate,
        silence_mode=effective_silence_mode,
        max_pause_sec=max_pause_sec,
    )
    output_path = get_unique_output_path(
        os.path.join(target_folder, f"{base_name}{settings_tag}{ext}"),
        overwrite=overwrite,
    )

    # Probe duration when needed (long-file tail-slice trim, streaming fade-out, or progress %)
    needs_duration = (
        (effective_silence_mode == "Leading & Trailing")
        or (fade_out_sec > 0)
        or (on_progress is not None)
    )
    duration_sec = _get_media_duration_sec(ffmpeg_bin, input_path) if needs_duration else None

    # Build audio filter chain (uses single-pass 5-minute tail slice for >45 min files)
    filter_chain, uses_filter_complex = build_audio_filter_chain(
        lufs_preset=lufs_preset,
        silence_mode=effective_silence_mode,
        max_pause_sec=max_pause_sec,
        fade_in_sec=fade_in_sec,
        fade_out_sec=fade_out_sec,
        duration_sec=duration_sec,
    )

    cmd = [ffmpeg_bin, "-y", "-nostats", "-progress", "pipe:1", "-i", input_path, "-vn"]

    if filter_chain:
        cmd.extend(["-filter_complex" if uses_filter_complex else "-af", filter_chain])

    if downmix_mono:
        cmd.extend(["-ac", "1"])

    cmd.extend(["-ar", "44100"])
    cmd.extend(codec_args)
    cmd.append(output_path)

    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            startupinfo=_get_hidden_startupinfo(),
        )
        if on_process_start is not None:
            on_process_start(proc)

        stderr_chunks = []

        def _drain_stderr():
            if proc.stderr is not None:
                chunk = proc.stderr.read()
                if isinstance(chunk, str):
                    stderr_chunks.append(chunk)

        stderr_thread = threading.Thread(target=_drain_stderr, daemon=True)
        stderr_thread.start()

        last_pct = -1
        if proc.stdout is not None:
            for line in proc.stdout:
                if cancel_event is not None and cancel_event.is_set():
                    break
                line = line.strip()
                if line.startswith("out_time_us=") and duration_sec and duration_sec > 0:
                    try:
                        us = int(line.split("=", 1)[1])
                        pct = max(0, min(99, int((us / 1_000_000.0) / duration_sec * 100)))
                        if pct != last_pct:
                            last_pct = pct
                            if on_progress is not None:
                                on_progress(pct)
                    except ValueError:
                        pass

        proc.wait()
        stderr_thread.join(timeout=2.0)
        stderr_out = "".join(stderr_chunks)

        if cancel_event is not None and cancel_event.is_set():
            _remove_incomplete_output(output_path)
            return False, "Cancelled"

        if proc.returncode != 0:
            _remove_incomplete_output(output_path)
            lines = [
                line.strip()
                for line in (stderr_out or "").splitlines()
                if line.strip() and "Press [q] to stop" not in line
            ]
            error_tail = lines[-1] if lines else "Unknown FFmpeg error"
            return False, error_tail
        return True, output_path
    except Exception as exc:
        _remove_incomplete_output(output_path)
        if cancel_event is not None and cancel_event.is_set():
            return False, "Cancelled"
        return False, str(exc)

def _remove_incomplete_output(output_path: str) -> None:
    """Delete any zero-byte or partial output file left behind after a failed/cancelled encode."""
    if output_path and os.path.exists(output_path):
        try:
            os.remove(output_path)
        except OSError:
            pass
