import os
import re
import subprocess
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
    trim_silence: bool,
    downmix_mono: bool,
    fade_in_sec: float = 0.0,
    fade_out_sec: float = 0.0,
    resolved_bitrate: str = "",
) -> str:
    """Build a descriptive filename tag from selected settings (e.g., '_mp3_192k_16lufs_mono_trimmed')."""
    parts = []

    if output_format.startswith("MP3"):
        rate = resolved_bitrate or ("320k" if "320" in output_format else "192k")
        parts.append(f"{FORMAT_TAGS['MP3']}_{rate}")
    else:
        parts.append(FORMAT_TAGS[output_format])

    _, lufs_token = LUFS_TAGS.get(lufs_preset, (None, "nolufs"))
    parts.append(lufs_token)

    parts.append(CHANNEL_TAGS[downmix_mono])

    if trim_silence:
        parts.append(TRIMMED_TAG)

    if fade_in_sec > 0:
        parts.append(f"{FADE_IN_TAG_PREFIX}{fade_in_sec:.1f}s")

    if fade_out_sec > 0:
        parts.append(f"{FADE_OUT_TAG_PREFIX}{fade_out_sec:.1f}s")

    return "_" + "_".join(parts)


def strip_existing_settings_tag(base_name: str) -> str:
    """Remove any existing '_<settings>' suffix (and optional _2/_3) to prevent doubled filenames."""
    lufs_tokens = "|".join(re.escape(tag) for _, tag in LUFS_TAGS.values())
    channel_tokens = "|".join(re.escape(tag) for tag in CHANNEL_TAGS.values())
    fmt_pattern = rf"(?:{re.escape(FORMAT_TAGS['MP3'])}_\d+k|{re.escape(FORMAT_TAGS['WAV (Lossless)'])}|{re.escape(FORMAT_TAGS['FLAC (Lossless)'])})"
    fade_in_pattern = rf"(?:_{re.escape(FADE_IN_TAG_PREFIX)}\d+(?:\.\d+)?s)?"
    fade_out_pattern = rf"(?:_{re.escape(FADE_OUT_TAG_PREFIX)}\d+(?:\.\d+)?s)?"

    pattern = (
        rf"_{fmt_pattern}_(?:{lufs_tokens})_(?:{channel_tokens})"
        rf"(?:_{re.escape(TRIMMED_TAG)})?{fade_in_pattern}{fade_out_pattern}(?:_\d+)?$"
    )
    return re.sub(pattern, "", base_name)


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


def build_expected_output_path(
    input_path: str,
    output_dir: str,
    output_format: str,
    lufs_preset: str,
    trim_silence: bool,
    downmix_mono: bool,
    fade_in_sec: float = 0.0,
    fade_out_sec: float = 0.0,
) -> str:
    """Compute the exact target output path (before _2/_3 numbering) for collision checks."""
    ffmpeg_bin = get_ffmpeg_path()
    ext, resolved_bitrate, _ = _resolve_format_and_codec(ffmpeg_bin, input_path, output_format)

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
    )
    return os.path.join(target_folder, f"{base_name}{settings_tag}{ext}")


def process_media_file(
    input_path: str,
    output_dir: str,
    output_format: str,
    lufs_preset: str,
    trim_silence: bool,
    downmix_mono: bool,
    fade_in_sec: float = 0.0,
    fade_out_sec: float = 0.0,
    overwrite: bool = True,
    cancel_event=None,
    on_process_start=None,
) -> tuple[bool, str]:
    """
    Process a single audio/video file using FFmpeg.
    Returns (success: bool, message_or_output_path: str).
    """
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
        trim_silence=trim_silence,
        downmix_mono=downmix_mono,
        fade_in_sec=fade_in_sec,
        fade_out_sec=fade_out_sec,
        resolved_bitrate=resolved_bitrate,
    )
    output_path = get_unique_output_path(
        os.path.join(target_folder, f"{base_name}{settings_tag}{ext}"),
        overwrite=overwrite,
    )

    # Build audio filter chain
    filters = []

    if trim_silence:
        trim_rule = "silenceremove=start_periods=1:start_duration=0.2:start_threshold=-50dB"
        filters.append(f"{trim_rule},areverse,{trim_rule},areverse")

    target_i, _ = LUFS_TAGS.get(lufs_preset, (None, "nolufs"))
    if target_i is not None:
        filters.append(f"loudnorm=I={target_i}:TP=-1.5:LRA=11")

    if fade_in_sec > 0:
        filters.append(f"afade=t=in:st=0:d={fade_in_sec:.1f}")

    if fade_out_sec > 0:
        filters.append(f"areverse,afade=t=in:st=0:d={fade_out_sec:.1f},areverse")

    cmd = [ffmpeg_bin, "-y", "-i", input_path, "-vn"]

    if filters:
        cmd.extend(["-af", ",".join(filters)])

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

        _, stderr_out = proc.communicate()

        if cancel_event is not None and cancel_event.is_set():
            if os.path.exists(output_path):
                try:
                    os.remove(output_path)
                except OSError:
                    pass
            return False, "Cancelled"

        if proc.returncode != 0:
            error_tail = stderr_out.strip().splitlines()[-1] if stderr_out else "Unknown FFmpeg error"
            return False, error_tail
        return True, output_path
    except Exception as exc:
        if cancel_event is not None and cancel_event.is_set():
            if os.path.exists(output_path):
                try:
                    os.remove(output_path)
                except OSError:
                    pass
            return False, "Cancelled"
        return False, str(exc)

