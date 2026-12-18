import os
import subprocess
import sys
import threading
import webbrowser
import customtkinter as ctk
import json
from tkinter import filedialog, messagebox
from tkinterdnd2 import DND_FILES, TkinterDnD
from processor import (
    _get_media_duration_sec,
    build_expected_output_path,
    get_ffmpeg_path,
    process_media_file,
)

# Configure global dark theme
ctk.set_appearance_mode("Dark")
ctk.set_default_color_theme("blue")

# Replace before PyInstaller build
SUPPORT_URL = "https://github.com/blackjacques/batch-podcast-audio-prep/issues"  

SUPPORTED_EXTS = (
    ".mp4", ".m4v", ".mkv", ".mov", ".avi", ".wmv", ".flv", ".webm",
    ".wav", ".mp3", ".flac", ".m4a", ".aac", ".ogg", ".wma",
)

def get_resource_path(filename: str) -> str:
    """Locate bundled resources (like app_icon.ico) in PyInstaller or local dev folder."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return os.path.join(sys._MEIPASS, filename)
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), filename)

def get_settings_path() -> str:
    """Return a writable OS-standard path for persistent user settings."""
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    elif sys.platform == "darwin":
        base = os.path.join(os.path.expanduser("~"), "Library", "Application Support")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")

    config_dir = os.path.join(base, "BatchVideoToPodcastAudioPrep")
    os.makedirs(config_dir, exist_ok=True)
    return os.path.join(config_dir, "settings.json")

def _format_elapsed(seconds: float) -> str:
    """Format elapsed duration concisely as seconds (<60s) or decimal minutes (>=60s)."""
    if seconds >= 60.0:
        return f"{seconds / 60.0:.2f}m"
    return f"{seconds:.1f}s"

class ConflictDialog(ctk.CTkToplevel):
    """Modal dialog with explicit Overwrite / Auto-Number / Cancel buttons."""

    def __init__(self, parent, colliding_names: list[str]):
        super().__init__(parent)
        self.title("Output File Already Exists")
        self.resizable(False, False)
        self.result = "cancel"
        self.transient(parent)
        parent._center_dialog(self, 520, 250)
        self.grab_set()

        ctk.CTkLabel(
            self,
            text=f"{len(colliding_names)} output file(s) already exist with these exact settings:",
            font=ctk.CTkFont(size=14, weight="bold"),
            wraplength=500,
            anchor="w",
            justify="left",
        ).pack(padx=20, pady=(18, 10), fill="x")

        list_box = ctk.CTkTextbox(self, height=120, font=ctk.CTkFont(size=12))
        list_box.pack(padx=20, pady=(0, 16), fill="both", expand=True)
        for name in colliding_names:
            list_box.insert("end", f"• {name}\n")
        list_box.configure(state="disabled")

        btn_row = ctk.CTkFrame(self, fg_color="transparent")
        btn_row.pack(padx=20, pady=(0, 18), fill="x", side="bottom")

        ctk.CTkButton(
            btn_row,
            text="Overwrite Existing",
            fg_color="#b83227",
            hover_color="#8f241c",
            command=lambda: self._choose("overwrite"),
        ).pack(side="left", expand=True, padx=(0, 6))

        ctk.CTkButton(
            btn_row,
            text="Auto-Number (_2, _3)",
            command=lambda: self._choose("autonumber"),
        ).pack(side="left", expand=True, padx=6)

        ctk.CTkButton(
            btn_row,
            text="Cancel",
            fg_color="transparent",
            border_width=1,
            command=lambda: self._choose("cancel"),
        ).pack(side="left", expand=True, padx=(6, 0))

        self.protocol("WM_DELETE_WINDOW", lambda: self._choose("cancel"))
        self.wait_window()

    def _choose(self, action: str):
        self.result = action
        self.destroy()

class PodcastPrepApp(ctk.CTk, TkinterDnD.DnDWrapper):
    def __init__(self):
        super().__init__()
        self.TkdndVersion = TkinterDnD._require(self)

        self.title("Batch Video-to-Podcast Audio Prep")
        self.geometry("820x740")
        self.minsize(760, 690)

        if sys.platform == "win32":
            icon_path = get_resource_path("app_icon.ico")
            if os.path.exists(icon_path):
                self.iconbitmap(icon_path)
                self.after(250, lambda: self.iconbitmap(icon_path))
        elif sys.platform == "darwin":
            icns_path = get_resource_path("app_icon.icns")
            if os.path.exists(icns_path):
                from PIL import Image, ImageTk
                self._mac_icon = ImageTk.PhotoImage(Image.open(icns_path))
                self.iconphoto(True, self._mac_icon)

        self.file_queue = []
        self.completed_files = set()
        self.failed_files = set()

        # Maps filepath -> True (overwrite) or False (auto-number _2, _3)
        self.overwrite_mode = {}
        self.output_dir = ""
        self.is_processing = False
        self.cancel_event = threading.Event()
        self.active_process = None

        self._build_ui()
        self._load_settings()

        self.default_btn_color = self.start_btn.cget("fg_color")
        self.default_btn_hover = self.start_btn.cget("hover_color")
        
        self.bind("<F1>", lambda _event: self.show_help_dialog())

        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _set_controls_state(self, state: str):
        """Enable or disable queue and settings controls during active batch runs."""
        for widget in (
            self.add_files_btn,
            self.add_folder_btn,
            self.clear_btn,
            self.format_menu,
            self.lufs_menu,
            self.silence_mode_menu,
            self.fade_in_slider,
            self.fade_out_slider,
            self.mono_cb,
            self.out_dir_btn,
            self.reset_out_btn,
        ):
            widget.configure(state=state)

        if state == "disabled":
            self.max_pause_menu.configure(state="disabled")
        else:
            is_all_spaces = self.silence_mode_var.get() == "All Spaces"
            self.max_pause_menu.configure(state="normal" if is_all_spaces else "disabled")

    def _on_close(self):
        """Confirm before closing if a batch is actively running, save settings, and terminate FFmpeg."""
        if self.is_processing:
            if not messagebox.askyesno(
                "Batch In Progress",
                "Audio processing is still running. Cancel the batch and exit?",
            ):
                return
            self.cancel_event.set()
            if self.active_process is not None:
                try:
                    self.active_process.terminate()
                except OSError:
                    pass
        self._save_settings()
        self.destroy()

    def _build_ui(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # --- Header ---
        header_frame = ctk.CTkFrame(self, fg_color="transparent")
        header_frame.grid(row=0, column=0, padx=20, pady=(18, 10), sticky="ew")
        header_frame.grid_columnconfigure(0, weight=1)

        title_col = ctk.CTkFrame(header_frame, fg_color="transparent")
        title_col.grid(row=0, column=0, sticky="w")

        title_lbl = ctk.CTkLabel(
            title_col,
            text="Batch Video-to-Podcast Audio Prep",
            font=ctk.CTkFont(size=22, weight="bold"),
        )
        title_lbl.pack(anchor="w")

        sub_lbl = ctk.CTkLabel(
            title_col,
            text="Extract, normalize loudness (LUFS), and trim silence locally in bulk.",
            font=ctk.CTkFont(size=13),
            text_color="gray70",
        )
        sub_lbl.pack(anchor="w")

        header_actions = ctk.CTkFrame(header_frame, fg_color="transparent")
        header_actions.grid(row=0, column=1, sticky="ne")

        ctk.CTkButton(
            header_actions,
            text="? Help",
            width=75,
            height=28,
            fg_color="transparent",
            border_width=1,
            command=self.show_help_dialog,
        ).pack(side="left", padx=(0, 6))

        ctk.CTkButton(
            header_actions,
            text="About",
            width=65,
            height=28,
            fg_color="transparent",
            border_width=1,
            command=self.show_about_dialog,
        ).pack(side="left")

        # --- File Queue Section ---
        queue_frame = ctk.CTkFrame(self)
        queue_frame.grid(row=1, column=0, padx=20, pady=5, sticky="nsew")
        queue_frame.grid_columnconfigure(0, weight=1)
        queue_frame.grid_rowconfigure(1, weight=1)

        btn_bar = ctk.CTkFrame(queue_frame, fg_color="transparent")
        btn_bar.grid(row=0, column=0, padx=12, pady=10, sticky="ew")

        self.add_files_btn = ctk.CTkButton(btn_bar, text="+ Add Files", width=110, command=self.add_files)
        self.add_files_btn.pack(side="left", padx=(0, 8))

        self.add_folder_btn = ctk.CTkButton(btn_bar, text="+ Add Folder", width=110, command=self.add_folder)
        self.add_folder_btn.pack(side="left", padx=(0, 8))

        self.include_subfolders_var = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(
            btn_bar,
            text="Include Subfolders",
            variable=self.include_subfolders_var,
            width=24,
            checkbox_width=18,
            checkbox_height=18,
            font=ctk.CTkFont(size=12),
        ).pack(side="left", padx=(0, 8))

        self.clear_btn = ctk.CTkButton(
            btn_bar,
            text="Clear List",
            width=90,
            fg_color="transparent",
            border_width=1,
            command=self.clear_files,
        )
        self.clear_btn.pack(side="right")

        self.queue_textbox = ctk.CTkTextbox(queue_frame, font=ctk.CTkFont(size=12))
        self.queue_textbox.grid(row=1, column=0, padx=12, pady=(0, 12), sticky="nsew")

        # Register native Windows drag-and-drop on the queue box
        self.queue_textbox.drop_target_register(DND_FILES)
        self.queue_textbox.dnd_bind("<<Drop>>", self._on_drop_files)

        self._refresh_queue_display()

        # --- Processing Settings Panel ---
        settings_frame = ctk.CTkFrame(self)
        settings_frame.grid(row=2, column=0, padx=20, pady=10, sticky="ew")
        settings_frame.grid_columnconfigure((0, 1, 2), weight=1)

        # Row 0, Column 0: Output Format
        format_frame = ctk.CTkFrame(settings_frame, fg_color="transparent")
        format_frame.grid(row=0, column=0, padx=15, pady=(12, 6), sticky="new")

        ctk.CTkLabel(format_frame, text="Output Format", font=ctk.CTkFont(weight="bold")).pack(
            anchor="w", pady=(0, 6)
        )
        self.format_var = ctk.StringVar(value="MP3 (Match Source Bitrate)")
        self.format_menu = ctk.CTkOptionMenu(
            format_frame,
            variable=self.format_var,
            values=[
                "MP3 (Match Source Bitrate)",
                "MP3 (320 kbps)",
                "MP3 (192 kbps)",
                "WAV (Lossless)",
                "FLAC (Lossless)",
            ],
        )
        self.format_menu.pack(anchor="w", fill="x")

        # Row 0, Column 1: Loudness Target
        loudness_frame = ctk.CTkFrame(settings_frame, fg_color="transparent")
        loudness_frame.grid(row=0, column=1, padx=15, pady=(12, 6), sticky="new")

        ctk.CTkLabel(loudness_frame, text="Loudness Target", font=ctk.CTkFont(weight="bold")).pack(
            anchor="w", pady=(0, 6)
        )
        self.lufs_var = ctk.StringVar(value="Podcast (-16 LUFS)")
        self.lufs_menu = ctk.CTkOptionMenu(
            loudness_frame,
            variable=self.lufs_var,
            values=[
                "Podcast (-16 LUFS)",
                "YouTube / Video (-14 LUFS)",
                "Audiobook / Broadcast (-23 LUFS)",
                "No Normalization",
            ],
        )
        self.lufs_menu.pack(anchor="w", fill="x")

        # Row 0, Column 2: Silence Removal & Conditional Max Pause
        silence_frame = ctk.CTkFrame(settings_frame, fg_color="transparent")
        silence_frame.grid(row=0, column=2, padx=15, pady=(12, 6), sticky="new")

        ctk.CTkLabel(silence_frame, text="Silence Removal", font=ctk.CTkFont(weight="bold")).pack(
            anchor="w", pady=(0, 6)
        )
        self.silence_mode_var = ctk.StringVar(value="Leading & Trailing")
        self.silence_mode_menu = ctk.CTkOptionMenu(
            silence_frame,
            variable=self.silence_mode_var,
            values=["Leading & Trailing", "All Spaces", "Off"],
        )
        self.silence_mode_menu.pack(anchor="w", fill="x")

        pause_row = ctk.CTkFrame(silence_frame, fg_color="transparent")
        pause_row.pack(anchor="w", fill="x", pady=(6, 0))

        self.max_pause_label = ctk.CTkLabel(
            pause_row, text="Max Pause:", font=ctk.CTkFont(size=12), text_color="gray60"
        )
        self.max_pause_label.pack(side="left", padx=(0, 6))

        self.max_pause_var = ctk.StringVar(value="1.0s")
        self.max_pause_menu = ctk.CTkOptionMenu(
            pause_row,
            variable=self.max_pause_var,
            values=["0.5s", "1.0s", "1.5s", "2.0s"],
            width=85,
            height=24,
            state="disabled",
        )
        self.max_pause_menu.pack(side="left")

        # Row 1, Column 0: Fade-In Slider
        fade_in_frame = ctk.CTkFrame(settings_frame, fg_color="transparent")
        fade_in_frame.grid(row=1, column=0, padx=15, pady=(6, 12), sticky="new")

        self.fade_in_var = ctk.DoubleVar(value=0.0)
        self.fade_in_label = ctk.CTkLabel(fade_in_frame, text="Fade In: 0.0s")
        self.fade_in_label.pack(anchor="w", pady=(0, 4))

        self.fade_in_slider = ctk.CTkSlider(
            fade_in_frame,
            from_=0.0,
            to=10.0,
            number_of_steps=100,
            variable=self.fade_in_var,
            command=lambda val: self.fade_in_label.configure(text=f"Fade In: {round(val, 1):.1f}s"),
        )
        self.fade_in_slider.pack(anchor="w", fill="x")

        # Row 1, Column 1: Fade-Out Slider
        fade_out_frame = ctk.CTkFrame(settings_frame, fg_color="transparent")
        fade_out_frame.grid(row=1, column=1, padx=15, pady=(6, 12), sticky="new")

        self.fade_out_var = ctk.DoubleVar(value=0.0)
        self.fade_out_label = ctk.CTkLabel(fade_out_frame, text="Fade Out: 0.0s")
        self.fade_out_label.pack(anchor="w", pady=(0, 4))

        self.fade_out_slider = ctk.CTkSlider(
            fade_out_frame,
            from_=0.0,
            to=10.0,
            number_of_steps=100,
            variable=self.fade_out_var,
            command=lambda val: self.fade_out_label.configure(text=f"Fade Out: {round(val, 1):.1f}s"),
        )
        self.fade_out_slider.pack(anchor="w", fill="x")

        # Row 1, Column 2: Downmix to Mono Checkbox
        self.mono_var = ctk.BooleanVar(value=True)
        self.mono_cb = ctk.CTkCheckBox(
            settings_frame,
            text="Downmix to Mono (Spoken Word)",
            variable=self.mono_var,
        )
        self.mono_cb.grid(row=1, column=2, padx=15, pady=(6, 12), sticky="w")

        # Row 2: Output Folder Row
        out_frame = ctk.CTkFrame(settings_frame, fg_color="transparent")
        out_frame.grid(row=2, column=0, columnspan=3, padx=15, pady=(4, 12), sticky="ew")
        out_frame.grid_columnconfigure(1, weight=1)

        self.out_dir_btn = ctk.CTkButton(
            out_frame, text="Output Folder...", width=130, command=self.select_output_dir
        )
        self.out_dir_btn.grid(row=0, column=0, padx=(0, 10))

        self.out_label = ctk.CTkLabel(
            out_frame, text="Same as source folder (appends processing settings)", text_color="gray70"
        )
        self.out_label.grid(row=0, column=1, sticky="w")

        self.reset_out_btn = ctk.CTkButton(
            out_frame,
            text="Reset",
            width=65,
            fg_color="transparent",
            border_width=1,
            command=self.reset_output_dir,
        )
        self.reset_out_btn.grid(row=0, column=2, padx=(10, 0), sticky="e")

        # --- Footer & Progress (HandBrake-style 2-line status + compact scrollable activity log) ---
        footer_frame = ctk.CTkFrame(self, fg_color="transparent")
        footer_frame.grid(row=3, column=0, padx=20, pady=(5, 18), sticky="ew")
        footer_frame.grid_columnconfigure(0, weight=1)

        # Line 1: Active Job / Headline (bold)
        self.status_job_label = ctk.CTkLabel(
            footer_frame,
            text="Ready",
            font=ctk.CTkFont(size=13, weight="bold"),
            anchor="w",
            justify="left",
            wraplength=560,
        )
        self.status_job_label.grid(row=0, column=0, padx=(0, 15), sticky="ew")

        # Line 2: Live Detail / Progress / Error (turns red on errors)
        self.status_detail_label = ctk.CTkLabel(
            footer_frame,
            text="Add files or drag & drop to begin.",
            font=ctk.CTkFont(size=12),
            text_color="gray75",
            anchor="w",
            justify="left",
            wraplength=560,
        )
        self.status_detail_label.grid(row=1, column=0, pady=(1, 4), padx=(0, 15), sticky="ew")
        # Alias for backwards compatibility with any caller referencing status_label
        self.status_label = self.status_job_label

        # Compact scrollable activity history (shows completed tasks, warnings, and red errors)
        self.activity_log = ctk.CTkTextbox(
            footer_frame,
            height=62,
            font=ctk.CTkFont(size=11),
            wrap="word",
        )
        self.activity_log.grid(row=2, column=0, pady=(0, 6), padx=(0, 15), sticky="ew")
        self.activity_log.tag_config("error", foreground="#E74C3C")
        self.activity_log.tag_config("info", foreground="#F39C12")
        self.activity_log.tag_config("success", foreground="#2ECC71")
        self.activity_log.configure(state="disabled")

        self.progress_bar = ctk.CTkProgressBar(footer_frame)
        self.progress_bar.grid(row=3, column=0, padx=(0, 15), sticky="ew")
        self.progress_bar.set(0)

        self.start_btn = ctk.CTkButton(
            footer_frame,
            text="Start Batch Process",
            height=50,
            width=180,
            corner_radius=8,
            font=ctk.CTkFont(size=14, weight="bold"),
            command=self.start_batch,
        )
        self.start_btn.grid(row=0, column=1, rowspan=4, sticky="e")

        footer_frame.bind(
            "<Configure>",
            lambda e: (
                self.status_job_label.configure(wraplength=max(240, e.width - 210)),
                self.status_detail_label.configure(wraplength=max(240, e.width - 210)),
            ),
        )
        
        for var in (
            self.format_var,
            self.lufs_var,
            self.max_pause_var,
            self.fade_in_var,
            self.fade_out_var,
            self.mono_var,
        ):
            var.trace_add("write", self._on_settings_changed)

        self.silence_mode_var.trace_add("write", self._on_silence_mode_changed)

    def _load_settings(self):
        """Restore saved folders and encoding preferences from disk."""
        home_dir = os.path.expanduser("~")
        self.last_source_dir = home_dir
        self.last_output_dir = home_dir

        try:
            with open(get_settings_path(), "r", encoding="utf-8") as f:
                data = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            return

        src = data.get("last_source_dir", "")
        if src and os.path.isdir(src):
            self.last_source_dir = src

        if "include_subfolders" in data:
            self.include_subfolders_var.set(bool(data["include_subfolders"]))

        out_last = data.get("last_output_dir", "")
        if out_last and os.path.isdir(out_last):
            self.last_output_dir = out_last

        saved_out = data.get("output_dir", "")
        if saved_out and os.path.isdir(saved_out):
            self.output_dir = saved_out
            self.out_label.configure(text=saved_out, text_color="white")

        if "format" in data:
            self.format_var.set(data["format"])
        if "lufs" in data:
            self.lufs_var.set(data["lufs"])

        if "silence_mode" in data and data["silence_mode"] in (
            "Leading & Trailing",
            "All Spaces",
            "Off",
        ):
            self.silence_mode_var.set(data["silence_mode"])
        elif "trim_silence" in data:
            self.silence_mode_var.set("Leading & Trailing" if data["trim_silence"] else "Off")

        if "max_pause" in data and data["max_pause"] in ("0.5s", "1.0s", "1.5s", "2.0s"):
            self.max_pause_var.set(data["max_pause"])

        self._on_silence_mode_changed()

        if "downmix_mono" in data:
            self.mono_var.set(bool(data["downmix_mono"]))
        if "fade_in" in data:
            val = float(data["fade_in"])
            self.fade_in_var.set(val)
            self.fade_in_label.configure(text=f"Fade In: {round(val, 1):.1f}s")
        if "fade_out" in data:
            val = float(data["fade_out"])
            self.fade_out_var.set(val)
            self.fade_out_label.configure(text=f"Fade Out: {round(val, 1):.1f}s")

    def _save_settings(self):
        """Persist current folders and encoding preferences to disk."""
        data = {
            "last_source_dir": getattr(self, "last_source_dir", ""),
            "include_subfolders": self.include_subfolders_var.get(),
            "last_output_dir": getattr(self, "last_output_dir", ""),
            "output_dir": getattr(self, "output_dir", ""),
            "format": self.format_var.get(),
            "lufs": self.lufs_var.get(),
            "silence_mode": self.silence_mode_var.get(),
            "max_pause": self.max_pause_var.get(),
            "downmix_mono": self.mono_var.get(),
            "fade_in": round(self.fade_in_var.get(), 1),
            "fade_out": round(self.fade_out_var.get(), 1),
        }
        try:
            with open(get_settings_path(), "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
        except OSError:
            pass

    def _on_settings_changed(self, *_args):
        """Reset completed and failed files back to the queue whenever any processing parameter changes."""
        completed = getattr(self, "completed_files", set())
        failed = getattr(self, "failed_files", set())
        if getattr(self, "is_processing", False) or (not completed and not failed):
            return

        count = len(completed) + len(failed)
        completed.clear()
        failed.clear()
        if hasattr(self, "overwrite_mode"):
            self.overwrite_mode.clear()
        self.progress_bar.set(0)
        self._refresh_queue_display()
        self._set_status(
            f"Settings changed — reset {count} file(s) to queue for reprocessing."
        )

    def _on_silence_mode_changed(self, *_args):
        """Enable Max Pause selector only when 'All Spaces' is chosen, and reset completed items."""
        is_all_spaces = self.silence_mode_var.get() == "All Spaces"
        self.max_pause_menu.configure(state="normal" if is_all_spaces else "disabled")
        self.max_pause_label.configure(text_color="white" if is_all_spaces else "gray60")
        self._on_settings_changed()

    def show_help_dialog(self):
        """Open the bundled User_Guide.pdf using the OS default PDF viewer."""
        pdf_path = get_resource_path("User_Guide.pdf")
        if not os.path.exists(pdf_path):
            messagebox.showerror("Help Not Found", f"Could not locate {pdf_path}")
            return

        try:
            if sys.platform == "win32":
                os.startfile(pdf_path)
            elif sys.platform == "darwin":
                subprocess.run(["open", pdf_path], check=False)
            else:
                subprocess.run(["xdg-open", pdf_path], check=False)
        except Exception as exc:
            messagebox.showerror("Error Opening Help", f"Could not open User Guide:\n{exc}")

    def show_about_dialog(self):
        """Display version, description, and clickable support/feedback link."""
        win = ctk.CTkToplevel(self)
        win.title("About Batch Video-to-Podcast Audio Prep")
        win.resizable(False, False)
        win.transient(self)
        self._center_dialog(win, 520, 250)
        win.grab_set()

        if sys.platform == "win32":
            icon_path = get_resource_path("app_icon.ico")
            if os.path.exists(icon_path):
                self.iconbitmap(icon_path)
                self.after(250, lambda: self.iconbitmap(icon_path))

        ctk.CTkLabel(
            win,
            text="Batch Video-to-Podcast Audio Prep",
            font=ctk.CTkFont(size=17, weight="bold"),
        ).pack(pady=(22, 4))

        ctk.CTkLabel(
            win,
            text="Version 1.1.0",
            font=ctk.CTkFont(size=13),
            text_color="gray70",
        ).pack(pady=(0, 12))

        ctk.CTkLabel(
            win,
            text="Fast, local batch audio extraction, LUFS normalization,\nsilence trimming, and fades powered by FFmpeg.",
            font=ctk.CTkFont(size=12),
            justify="center",
        ).pack(padx=20, pady=(0, 14))

        link_lbl = ctk.CTkLabel(
            win,
            text="Report a Bug / Request a Feature",
            font=ctk.CTkFont(size=12, underline=True),
            text_color="#4DA6FF",
            cursor="hand2",
        )
        link_lbl.pack(pady=(0, 18))
        link_lbl.bind("<Button-1>", lambda _e: webbrowser.open(SUPPORT_URL))

        ctk.CTkButton(win, text="OK", width=100, command=win.destroy).pack()

    def _center_dialog(self, dialog: ctk.CTkToplevel, width: int, height: int):
        """Center a modal CTkToplevel dialog over the main application window."""
        self.update_idletasks()
        parent_x = self.winfo_rootx()
        parent_y = self.winfo_rooty()
        parent_w = self.winfo_width()
        parent_h = self.winfo_height()

        x = max(0, parent_x + (parent_w - width) // 2)
        y = max(0, parent_y + (parent_h - height) // 2)
        dialog.geometry(f"{width}x{height}+{x}+{y}")

    # --- Queue Management, Drag-and-Drop & Re-Queue Handling ---
    def _ingest_paths(self, raw_paths: list[str], empty_warning: str):
        """Filter, normalize, and deduplicate incoming media paths before adding to the queue."""
        if not raw_paths:
            messagebox.showinfo("No Media Found", empty_warning)
            return

        existing_norm = {os.path.normcase(os.path.normpath(p)) for p in self.file_queue}
        failed_set = getattr(self, "failed_files", set())
        added_count = 0
        reset_count = 0
        duplicate_count = 0
        skipped_paths = []

        for raw in raw_paths:
            if not raw.lower().endswith(SUPPORTED_EXTS):
                skipped_paths.append(raw)
                continue

            norm_path = os.path.normpath(raw)
            key = os.path.normcase(norm_path)

            if key in existing_norm:
                # If already queued and previously completed or failed, reset its flag silently
                for queued_path in self.file_queue:
                    if os.path.normcase(os.path.normpath(queued_path)) == key:
                        if queued_path in self.completed_files or queued_path in failed_set:
                            self.completed_files.discard(queued_path)
                            failed_set.discard(queued_path)
                            reset_count += 1
                        else:
                            duplicate_count += 1
                        break
            else:
                self.file_queue.append(norm_path)
                existing_norm.add(key)
                added_count += 1

        self._refresh_queue_display()

        if added_count + reset_count > 0:
            self.progress_bar.set(0)
            parts = []
            if added_count > 0:
                parts.append(f"Added {added_count} new file(s)")
            if reset_count > 0:
                parts.append(f"reset {reset_count} existing file(s)")
            msg = ", ".join(parts) + " to queue."
            if duplicate_count > 0:
                msg += f" ({duplicate_count} duplicate skipped)"
            self._set_status(msg)
        elif duplicate_count > 0 and not skipped_paths:
            self._set_status(f"Skipped {duplicate_count} file(s) already in the queue.")
            messagebox.showinfo(
                "Already in Queue",
                f"{duplicate_count} selected file(s) are already in the queue.",
            )

        if skipped_paths:
            preview = "\n".join(f"• {os.path.basename(p)}" for p in skipped_paths[:8])
            if len(skipped_paths) > 8:
                preview += f"\n...and {len(skipped_paths) - 8} more"
            messagebox.showwarning(
                "Unsupported Files Skipped",
                f"{len(skipped_paths)} unsupported file(s) were skipped:\n\n"
                f"{preview}\n\n"
                f"Supported formats: {', '.join(SUPPORTED_EXTS)}",
            )

    def _collect_folder_media(self, folder: str, include_subfolders: bool = True) -> list[str]:
        """Collect supported media files from a folder (recursively or top-level only)."""
        found = []
        if include_subfolders:
            for root, _dirs, files in os.walk(folder):
                for name in sorted(files):
                    if not name.startswith("._") and name.lower().endswith(SUPPORTED_EXTS):
                        found.append(os.path.join(root, name))
        else:
            for name in sorted(os.listdir(folder)):
                full_path = os.path.join(folder, name)
                if (
                    os.path.isfile(full_path)
                    and not name.startswith("._")
                    and name.lower().endswith(SUPPORTED_EXTS)
                ):
                    found.append(full_path)
        return found

    def _on_drop_files(self, event):
        if self.is_processing:
            return

        include_sub = self.include_subfolders_var.get()
        candidates = []
        for item in self.tk.splitlist(event.data):
            if os.path.isdir(item):
                candidates.extend(self._collect_folder_media(item, include_subfolders=include_sub))
            elif os.path.isfile(item):
                candidates.append(item)

        self._ingest_paths(
            candidates,
            "None of the dropped items were supported video or audio files.\n\n"
            f"Supported formats: {', '.join(SUPPORTED_EXTS)}",
        )

    def add_files(self):
        if self.is_processing: return

        media_patterns = " ".join(f"*{ext}" for ext in SUPPORTED_EXTS)
        initial_dir = getattr(self, "last_source_dir", "") or os.path.expanduser("~")
        if not os.path.isdir(initial_dir):
            initial_dir = os.path.expanduser("~")

        paths = filedialog.askopenfilenames(
            title="Select Video or Audio Files",
            initialdir=initial_dir,
            filetypes=[
                ("Media Files", media_patterns),
                ("All Files", "*.*"),
            ],
        )
        if paths:
            self.last_source_dir = os.path.dirname(paths[0])
            self._ingest_paths(
                list(paths),
                "No supported video or audio files were selected.",
            )

    def add_folder(self):
        if self.is_processing: return

        initial_dir = getattr(self, "last_source_dir", "") or os.path.expanduser("~")
        if not os.path.isdir(initial_dir):
            initial_dir = os.path.expanduser("~")

        folder = filedialog.askdirectory(
            title="Select Folder",
            initialdir=initial_dir,
        )
        if folder:
            self.last_source_dir = folder
            include_sub = self.include_subfolders_var.get()
            found = self._collect_folder_media(folder, include_subfolders=include_sub)
            scope_note = "or its subfolders" if include_sub else "(Include Subfolders is unchecked)"
            self._ingest_paths(
                found,
                f"No supported video or audio files were found in that folder {scope_note}.\n\n"
                f"Supported formats: {', '.join(SUPPORTED_EXTS)}",
            )

    def clear_files(self):
        if not self.is_processing:
            self.file_queue.clear()
            self.completed_files.clear()
            self.failed_files.clear()
            self._refresh_queue_display()
            self.progress_bar.set(0)
            self.status_label.configure(text="Ready")
            self.overwrite_mode.clear()

    def select_output_dir(self):
        initial_dir = (
            getattr(self, "output_dir", "")
            or getattr(self, "last_output_dir", "")
            or os.path.expanduser("~")
        )
        if not os.path.isdir(initial_dir):
            initial_dir = os.path.expanduser("~")

        folder = filedialog.askdirectory(
            title="Select Output Folder",
            initialdir=initial_dir,
        )
        if folder:
            self.last_output_dir = folder
            if os.path.normpath(folder) != os.path.normpath(self.output_dir):
                self.output_dir = folder
                self.out_label.configure(text=folder, text_color="white")
                self._on_settings_changed()

    def reset_output_dir(self):
        """Clear any custom output folder and revert to saving alongside source files."""
        if not self.output_dir:
            return
        self.output_dir = ""
        self.out_label.configure(
            text="Same as source folder (appends processing settings)",
            text_color="gray70",
        )
        self._on_settings_changed()

    def _refresh_queue_display(self):
        self.queue_textbox.configure(state="normal")
        self.queue_textbox.delete("1.0", "end")
        if not self.file_queue:
            self.queue_textbox.insert(
                "end",
                "Drag & drop video/audio files or folders here,\nor click '+ Add Files' / '+ Add Folder' to begin.",
            )
        else:
            for idx, path in enumerate(self.file_queue, start=1):
                self.queue_textbox.insert("end", f"{idx}. {os.path.basename(path)}   [{path}]\n")
        self.queue_textbox.configure(state="disabled")

    # --- Batch Execution (Background Thread) ---
    def _prompt_conflict_resolution(self, colliding_names: list[str]) -> str:
        """Show custom modal dialog and return 'overwrite', 'autonumber', or 'cancel'."""
        dialog = ConflictDialog(self, colliding_names)
        return dialog.result

    def start_batch(self):
        if not self.file_queue or self.is_processing:
            return

        pending_paths = [
            p for p in self.file_queue
            if p not in self.completed_files and p not in self.failed_files
        ]
        if not pending_paths:
            self._on_batch_complete(0, 0, [], 0.0)
            return

        # Only check for collisions on files without a saved overwrite decision for this batch
        undecided_paths = [p for p in pending_paths if p not in self.overwrite_mode]
        silence_mode = self.silence_mode_var.get()
        max_pause_sec = float(self.max_pause_var.get().rstrip("s"))

        colliding_names = []
        for path in undecided_paths:
            expected_out = build_expected_output_path(
                input_path=path,
                output_dir=self.output_dir,
                output_format=self.format_var.get(),
                lufs_preset=self.lufs_var.get(),
                downmix_mono=self.mono_var.get(),
                fade_in_sec=round(self.fade_in_var.get(), 1),
                fade_out_sec=round(self.fade_out_var.get(), 1),
                silence_mode=silence_mode,
                max_pause_sec=max_pause_sec,
            )
            if os.path.exists(expected_out):
                colliding_names.append(os.path.basename(expected_out))

        overwrite_choice = True
        if colliding_names:
            action = self._prompt_conflict_resolution(colliding_names)
            if action == "cancel":
                self._set_status("Batch cancelled — existing files were not modified.")
                return
            overwrite_choice = action == "overwrite"

        for path in undecided_paths:
            self.overwrite_mode[path] = overwrite_choice

        self.is_processing = True
        self.cancel_event.clear()
        self.active_process = None
        self._set_controls_state("disabled")
        self.start_btn.configure(
            state="normal",
            text="Cancel Batch",
            fg_color="#C0392B",
            hover_color="#962D22",
            command=self.cancel_batch,
        )
        self.progress_bar.set(0)

        thread = threading.Thread(target=self._process_worker, daemon=True)
        thread.start()

    def cancel_batch(self):
        """Signal the worker thread to stop and immediately terminate any active FFmpeg process."""
        if not self.is_processing:
            return

        self.cancel_event.set()
        self.start_btn.configure(state="disabled", text="Cancelling...")
        self._set_status("Cancelling batch and cleaning up partial file...")

        proc = self.active_process
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass

    def _process_worker(self):
        import time

        pending = [
            (idx, path)
            for idx, path in enumerate(self.file_queue, start=1)
            if path not in self.completed_files and path not in self.failed_files
        ]
        if not pending:
            self.after(0, self._on_batch_complete, 0, 0, [], 0.0)
            return

        total = len(pending)
        success_count = 0
        errors = []
        batch_start = time.time()

        selected_format = self.format_var.get()
        selected_lufs = self.lufs_var.get()
        downmix_mono = self.mono_var.get()
        fade_in_sec = round(self.fade_in_var.get(), 1)
        fade_out_sec = round(self.fade_out_var.get(), 1)
        selected_silence_mode = self.silence_mode_var.get()
        selected_max_pause = float(self.max_pause_var.get().rstrip("s"))

        ffmpeg_bin = get_ffmpeg_path()
        file_weights = []
        for _, path in pending:
            dur = _get_media_duration_sec(ffmpeg_bin, path)
            file_weights.append(dur if (dur is not None and dur > 0) else 60.0)
        total_weight = sum(file_weights) or float(total)
        completed_weight = 0.0

        def _register_proc(proc):
            self.active_process = proc

        for step, (queue_idx, filepath) in enumerate(pending, start=1):
            if self.cancel_event.is_set():
                break

            filename = os.path.basename(filepath)
            file_start = time.time()
            current_weight = file_weights[step - 1]
            job_headline = f"Processing ({step}/{total}): {filename}"
            status_note = ["Normalizing & encoding..."]

            self.after(0, self._update_queue_item_status, queue_idx)
            self.after(0, self._set_status, job_headline, "0% — Analyzing & buffering audio...")

            def _on_file_status(msg: str, headline=job_headline, note_ref=status_note):
                note_ref[0] = msg
                self.after(0, self._set_status, headline, msg)
                self.after(0, self._append_activity_log, f"ℹ {msg}", "info")

            def _on_file_progress(
                pct: int,
                base_w=completed_weight,
                cur_w=current_weight,
                headline=job_headline,
                note_ref=status_note,
            ):
                if self.cancel_event.is_set():
                    return
                detail = (
                    "0% — Analyzing & buffering audio..."
                    if pct == 0
                    else f"{pct}% — {note_ref[0]}"
                )
                self.after(0, self._set_status, headline, detail)
                overall = min(0.999, (base_w + cur_w * (pct / 100.0)) / total_weight)
                self.after(0, self.progress_bar.set, overall)

            ok, info = process_media_file(
                input_path=filepath,
                output_dir=self.output_dir,
                output_format=selected_format,
                lufs_preset=selected_lufs,
                downmix_mono=downmix_mono,
                fade_in_sec=fade_in_sec,
                fade_out_sec=fade_out_sec,
                overwrite=self.overwrite_mode.get(filepath, True),
                cancel_event=self.cancel_event,
                on_process_start=_register_proc,
                on_status=_on_file_status,
                on_progress=_on_file_progress,
                silence_mode=selected_silence_mode,
                max_pause_sec=selected_max_pause,
            )

            self.active_process = None

            if self.cancel_event.is_set() or info == "Cancelled":
                self.after(0, self._append_activity_log, f"⏹ Cancelled: {filename}", "info")
                break

            elapsed = round(time.time() - file_start, 1)
            elapsed_str = _format_elapsed(elapsed)
            completed_weight += current_weight

            if ok:
                success_count += 1
                out_name = os.path.basename(info)
                self.completed_files.add(filepath)
                self.after(
                    0,
                    self._set_status,
                    f"Completed ({step}/{total}): {filename}",
                    f"100% — Saved ({elapsed_str})",
                )
                self.after(
                    0,
                    self._append_activity_log,
                    f"✓ {filename} → {out_name} ({elapsed_str})",
                    "success",
                )
                self.after(0, self.progress_bar.set, completed_weight / total_weight)
                if step < total and not self.cancel_event.is_set():
                    time.sleep(0.85)
            else:
                errors.append(f"{filename}: {info}")
                self.failed_files.add(filepath)
                self.after(
                    0,
                    self._set_status,
                    f"Error on ({step}/{total}): {filename}",
                    info,
                    True,
                )
                self.after(
                    0,
                    self._append_activity_log,
                    f"✕ {filename} — Error: {info}",
                    "error",
                )

                # If more files remain in the batch, pause and ask whether to stop or continue
                if step < total:
                    decision_ready = threading.Event()
                    should_continue = [False]

                    def _ask_user(fn=filename, err=info):
                        should_continue[0] = self._prompt_continue_on_error(fn, err)
                        decision_ready.set()

                    self.after(0, _ask_user)
                    decision_ready.wait()

                    if not should_continue[0]:
                        self.cancel_event.set()
                        self.after(
                            0,
                            self._append_activity_log,
                            "⏹ Batch stopped by user after error.",
                            "info",
                        )
                        break

            self.after(0, self.progress_bar.set, completed_weight / total_weight)

        total_elapsed = round(time.time() - batch_start, 1)
        self.after(
            0,
            self._on_batch_complete,
            success_count,
            total,
            errors,
            total_elapsed,
            self.cancel_event.is_set(),
        )

    def _on_batch_complete(
        self,
        success_count: int,
        total: int,
        errors: list[str],
        total_elapsed: float = 0.0,
        cancelled: bool = False,
    ):
        self.is_processing = False
        self.active_process = None
        self.start_btn.configure(
            state="normal",
            text="Start Batch Process",
            fg_color=self.default_btn_color,
            hover_color=self.default_btn_hover,
            command=self.start_batch,
        )
        self._set_controls_state("normal")

        if cancelled:
            self._set_status(
                f"Batch cancelled ({success_count}/{total} completed).",
                "Partial output file removed. Ready for next batch.",
            )
        elif total == 0:
            self._set_status(
                "Nothing to process",
                "All queued files are already processed. Change a setting to re-run, or click Clear List.",
            )
        elif not errors:
            self._set_status(
                f"Done in {_format_elapsed(total_elapsed)}!",
                f"Processed {success_count}/{total} file(s). Ready for next batch.",
            )
        else:
            self._set_status(
                f"Finished in {_format_elapsed(total_elapsed)} with {len(errors)} error(s).",
                f"{success_count}/{total} succeeded — see red error entries in activity log.",
                is_error=True,
            )

    def _set_status(self, job_text: str, detail_text: str = "", is_error: bool = False):
        """Update the two-line HandBrake-style status bar (with red font on errors)."""
        self.status_job_label.configure(
            text=job_text,
            text_color="#E74C3C" if is_error else "white",
        )
        if hasattr(self, "status_detail_label"):
            self.status_detail_label.configure(
                text=detail_text,
                text_color="#E74C3C" if is_error else "gray75",
            )

    def _append_activity_log(self, message: str, tag: str | None = None):
        """Append a line to the compact scrollable activity history at the bottom."""
        if not hasattr(self, "activity_log"):
            return
        self.activity_log.configure(state="normal")
        if tag:
            self.activity_log.insert("end", message + "\n", tag)
        else:
            self.activity_log.insert("end", message + "\n")
        self.activity_log.see("end")
        self.activity_log.configure(state="disabled")

    def _prompt_continue_on_error(self, filename: str, error_msg: str) -> bool:
        """Ask the user whether to continue processing remaining files after a failure."""
        return messagebox.askyesno(
            "File Processing Failed",
            f"An error occurred while processing:\n{filename}\n\n"
            f"Details: {error_msg}\n\n"
            "Do you want to continue processing the remaining files in the queue?",
        )

    def _update_queue_item_status(self, active_index: int, active_tag: str = ""):
        """Keep the currently processing row visible without adding status tags to the queue."""
        self.queue_textbox.see(f"{active_index}.0")


if __name__ == "__main__":
    app = PodcastPrepApp()
    app.mainloop()
