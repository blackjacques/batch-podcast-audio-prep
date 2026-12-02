import os
import subprocess
import sys
import threading
import webbrowser
import customtkinter as ctk
from tkinter import filedialog, messagebox
from tkinterdnd2 import DND_FILES, TkinterDnD
from processor import build_expected_output_path, process_media_file

# Configure global dark theme
ctk.set_appearance_mode("Dark")
ctk.set_default_color_theme("blue")

# Replace before PyInstaller build
SUPPORT_URL = "https://github.com/blackjacques/batch-podcast-audio-prep/issues"  

SUPPORTED_EXTS = (".mp4", ".mkv", ".mov", ".avi", ".wav", ".mp3", ".flac", ".m4a")

def get_resource_path(filename: str) -> str:
    """Locate bundled resources (like app_icon.ico) in PyInstaller or local dev folder."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return os.path.join(sys._MEIPASS, filename)
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), filename)

class ConflictDialog(ctk.CTkToplevel):
    """Modal dialog with explicit Overwrite / Auto-Number / Cancel buttons."""

    def __init__(self, parent, colliding_names: list[str]):
        super().__init__(parent)
        self.title("Output File Already Exists")
        self.geometry("540x290")
        self.resizable(False, False)
        self.result = "cancel"

        self.transient(parent)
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
        self.geometry("820x620")
        self.minsize(760, 580)

        if sys.platform == "win32":
            icon_path = get_resource_path("app_icon.ico")
            if os.path.exists(icon_path):
                self.iconbitmap(icon_path)
                self.after(250, lambda: self.iconbitmap(icon_path))


        self.file_queue = []
        self.completed_files = {}
        # Maps filepath -> True (overwrite) or False (auto-number _2, _3)
        self.overwrite_mode = {}
        self.output_dir = ""
        self.is_processing = False
        self.cancel_event = threading.Event()
        self.active_process = None

        self._build_ui()

        self.default_btn_color = self.start_btn.cget("fg_color")
        self.default_btn_hover = self.start_btn.cget("hover_color")
        
        self.bind("<F1>", lambda _event: self.show_help_dialog())

        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _on_close(self):
        """Confirm before closing if a batch is actively running, and terminate FFmpeg."""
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

        ctk.CTkButton(btn_bar, text="+ Add Files", width=110, command=self.add_files).pack(
            side="left", padx=(0, 8)
        )
        ctk.CTkButton(btn_bar, text="+ Add Folder", width=110, command=self.add_folder).pack(
            side="left", padx=(0, 8)
        )
        ctk.CTkButton(
            btn_bar,
            text="Clear List",
            width=90,
            fg_color="transparent",
            border_width=1,
            command=self.clear_files,
        ).pack(side="right")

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
        ctk.CTkOptionMenu(
            format_frame,
            variable=self.format_var,
            values=[
                "MP3 (Match Source Bitrate)",
                "MP3 (320 kbps)",
                "MP3 (192 kbps)",
                "WAV (Lossless)",
                "FLAC (Lossless)",
            ],
        ).pack(anchor="w", fill="x")

        # Row 0, Column 1: Loudness Target
        loudness_frame = ctk.CTkFrame(settings_frame, fg_color="transparent")
        loudness_frame.grid(row=0, column=1, padx=15, pady=(12, 6), sticky="new")

        ctk.CTkLabel(loudness_frame, text="Loudness Target", font=ctk.CTkFont(weight="bold")).pack(
            anchor="w", pady=(0, 6)
        )
        self.lufs_var = ctk.StringVar(value="Podcast (-16 LUFS)")
        ctk.CTkOptionMenu(
            loudness_frame,
            variable=self.lufs_var,
            values=[
                "Podcast (-16 LUFS)",
                "YouTube / Video (-14 LUFS)",
                "Audiobook / Broadcast (-23 LUFS)",
                "No Normalization",
            ],
        ).pack(anchor="w", fill="x")

        # Row 0, Column 2: Trim Silence Checkbox
        self.trim_silence_var = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(
            settings_frame,
            text="Trim Leading/Trailing Silence",
            variable=self.trim_silence_var,
        ).grid(row=0, column=2, padx=15, pady=(12, 6), sticky="sw")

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
        ctk.CTkCheckBox(
            settings_frame,
            text="Downmix to Mono (Spoken Word)",
            variable=self.mono_var,
        ).grid(row=1, column=2, padx=15, pady=(6, 12), sticky="w")

        # Row 2: Output Folder Row
        out_frame = ctk.CTkFrame(settings_frame, fg_color="transparent")
        out_frame.grid(row=2, column=0, columnspan=3, padx=15, pady=(4, 12), sticky="ew")
        out_frame.grid_columnconfigure(1, weight=1)

        ctk.CTkButton(
            out_frame, text="Output Folder...", width=130, command=self.select_output_dir
        ).grid(row=0, column=0, padx=(0, 10))

        self.out_label = ctk.CTkLabel(
            out_frame, text="Same as source folder (appends processing settings)", text_color="gray70"
        )
        self.out_label.grid(row=0, column=1, sticky="w")

        # --- Footer & Progress ---
        footer_frame = ctk.CTkFrame(self, fg_color="transparent")
        footer_frame.grid(row=3, column=0, padx=20, pady=(5, 20), sticky="ew")
        footer_frame.grid_columnconfigure(0, weight=1)

        self.status_label = ctk.CTkLabel(footer_frame, text="Ready", anchor="w")
        self.status_label.grid(row=0, column=0, sticky="w")

        self.progress_bar = ctk.CTkProgressBar(footer_frame)
        self.progress_bar.grid(row=1, column=0, pady=(4, 0), padx=(0, 15), sticky="ew")
        self.progress_bar.set(0)

        self.start_btn = ctk.CTkButton(
            footer_frame,
            text="Start Batch Process",
            height=40,
            width=180,
            font=ctk.CTkFont(size=14, weight="bold"),
            command=self.start_batch,
        )
        self.start_btn.grid(row=0, column=1, rowspan=2, sticky="e")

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
        win.geometry("420x265")
        win.resizable(False, False)
        win.transient(self)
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
            text="Version 1.0.0",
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

    # --- Queue Management, Drag-and-Drop & Re-Queue Handling ---
    def _ingest_paths(self, candidate_paths: list[str], empty_error_msg: str):
        """Add new files, or silently reset already-listed files back to [Queued]."""
        new_count = 0
        requeued_count = 0

        for path in candidate_paths:
            if path not in self.file_queue:
                self.file_queue.append(path)
                new_count += 1
            elif path in self.completed_files:
                self.completed_files.pop(path, None)
                requeued_count += 1

        self._refresh_queue_display()

        if new_count + requeued_count > 0:
            self.progress_bar.set(0)
            self._set_status(
                f"Added {new_count} new file(s), reset {requeued_count} existing file(s) to queue."
            )
        elif not candidate_paths:
            messagebox.showinfo("No Supported Media Found", empty_error_msg)

    def _collect_folder_media(self, folder_path: str) -> list[str]:
        """Recursively find all supported media files in a folder."""
        found = []
        for root, _, files in os.walk(folder_path):
            for file in files:
                if file.lower().endswith(SUPPORTED_EXTS):
                    found.append(os.path.join(root, file))
        return found

    def _on_drop_files(self, event):
        if self.is_processing:
            return

        candidates = []
        for item in self.tk.splitlist(event.data):
            if os.path.isdir(item):
                candidates.extend(self._collect_folder_media(item))
            elif os.path.isfile(item) and item.lower().endswith(SUPPORTED_EXTS):
                candidates.append(item)

        self._ingest_paths(
            candidates,
            "None of the dropped items were supported video or audio files.\n\n"
            f"Supported formats: {', '.join(SUPPORTED_EXTS)}",
        )    

    def add_files(self):
        files = filedialog.askopenfilenames(
            title="Select Video or Audio Files",
            filetypes=[("Media Files", "*.mp4 *.mkv *.mov *.avi *.wav *.mp3 *.flac *.m4a")],
        )
        if files:
            self._ingest_paths(
                list(files),
                "None of the selected files are supported media formats.",
            )

    def add_folder(self):
        folder = filedialog.askdirectory(title="Select Folder")
        if folder:
            found = self._collect_folder_media(folder)
            self._ingest_paths(
                found,
                "No supported video or audio files were found in that folder.\n\n"
                f"Supported formats: {', '.join(SUPPORTED_EXTS)}",
            )

    def clear_files(self):
        if not self.is_processing:
            self.file_queue.clear()
            self.completed_files.clear()
            self._refresh_queue_display()
            self.progress_bar.set(0)
            self.status_label.configure(text="Ready")
            self.overwrite_mode.clear()

    def select_output_dir(self):
        folder = filedialog.askdirectory(title="Select Output Folder")
        if folder:
            self.output_dir = folder
            self.out_label.configure(text=folder, text_color="white")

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
                tag = self.completed_files.get(path, "[Queued]")
                self.queue_textbox.insert("end", f"{idx}. {tag} {os.path.basename(path)}   [{path}]\n")
        self.queue_textbox.configure(state="disabled")

    # --- Batch Execution (Background Thread) ---
    def _prompt_conflict_resolution(self, colliding_names: list[str]) -> str:
        """Show custom modal dialog and return 'overwrite', 'autonumber', or 'cancel'."""
        dialog = ConflictDialog(self, colliding_names)
        return dialog.result

    def start_batch(self):
        if not self.file_queue or self.is_processing:
            return

        pending_paths = [p for p in self.file_queue if p not in self.completed_files]
        if not pending_paths:
            self._on_batch_complete(0, 0, [], 0.0)
            return

        # Check if any pending output file already exists on disk with current settings
        colliding_names = []
        for path in pending_paths:
            expected_out = build_expected_output_path(
                input_path=path,
                output_dir=self.output_dir,
                output_format=self.format_var.get(),
                lufs_preset=self.lufs_var.get(),
                trim_silence=self.trim_silence_var.get(),
                downmix_mono=self.mono_var.get(),
                fade_in_sec=round(self.fade_in_var.get(), 1),
                fade_out_sec=round(self.fade_out_var.get(), 1),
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

        for path in pending_paths:
            self.overwrite_mode[path] = overwrite_choice

        self.is_processing = True
        self.cancel_event.clear()
        self.active_process = None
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
            if path not in self.completed_files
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
        trim_silence = self.trim_silence_var.get()
        downmix_mono = self.mono_var.get()
        fade_in_sec = round(self.fade_in_var.get(), 1)
        fade_out_sec = round(self.fade_out_var.get(), 1)

        def _register_proc(proc):
            self.active_process = proc

        for step, (queue_idx, filepath) in enumerate(pending, start=1):
            if self.cancel_event.is_set():
                break

            filename = os.path.basename(filepath)
            file_start = time.time()

            self.after(0, self._update_queue_item_status, queue_idx, "[Processing...]")
            self.after(
                0,
                self._set_status,
                f"Processing ({step}/{total}): {filename} — Normalizing & encoding...",
            )

            ok, info = process_media_file(
                input_path=filepath,
                output_dir=self.output_dir,
                output_format=selected_format,
                lufs_preset=selected_lufs,
                trim_silence=trim_silence,
                downmix_mono=downmix_mono,
                fade_in_sec=fade_in_sec,
                fade_out_sec=fade_out_sec,
                overwrite=self.overwrite_mode.get(filepath, True),
                cancel_event=self.cancel_event,
                on_process_start=_register_proc,
            )

            self.active_process = None

            if self.cancel_event.is_set() or info == "Cancelled":
                self.after(0, self._update_queue_item_status, queue_idx, "[Cancelled]")
                break

            elapsed = round(time.time() - file_start, 1)

            if ok:
                success_count += 1
                done_tag = f"[Done in {elapsed}s]"
                self.completed_files[filepath] = done_tag
                self.after(0, self._update_queue_item_status, queue_idx, done_tag)
                self.after(0, self._set_status, f"Completed ({step}/{total}): {filename} ({elapsed}s)")
            else:
                errors.append(f"{filename}: {info}")
                self.after(0, self._update_queue_item_status, queue_idx, "[Failed]")
                self.after(0, self._set_status, f"Error on ({step}/{total}): {filename}")

            self.after(0, self.progress_bar.set, step / total)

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

        if cancelled:
            self._set_status(
                f"Batch cancelled ({success_count}/{total} completed). Partial file removed."
            )
        elif total == 0:
            self._set_status("All queued files are already processed. Add new files or click Clear List.")
        elif not errors:
            self._set_status(
                f"Done in {total_elapsed}s! Processed {success_count}/{total} file(s). Ready for next batch."
            )
        else:
            self._set_status(
                f"Finished in {total_elapsed}s with {len(errors)} error(s). {success_count}/{total} succeeded."
            )
            self.queue_textbox.configure(state="normal")
            self.queue_textbox.insert("end", "\n--- ERRORS ---\n" + "\n".join(errors) + "\n")
            self.queue_textbox.configure(state="disabled")

    def _set_status(self, text: str):
        """Safely update status label from background thread and force immediate redraw."""
        self.status_label.configure(text=text)
        self.status_label.update_idletasks()

    def _update_queue_item_status(self, active_index: int, active_tag: str):
        self.queue_textbox.configure(state="normal")
        self.queue_textbox.delete("1.0", "end")
        for idx, path in enumerate(self.file_queue, start=1):
            if idx == active_index:
                tag = active_tag
            else:
                tag = self.completed_files.get(path, "[Queued]")
            self.queue_textbox.insert("end", f"{idx}. {tag} {os.path.basename(path)}   [{path}]\n")
        self.queue_textbox.see(f"{active_index}.0")
        self.queue_textbox.configure(state="disabled")
        self.queue_textbox.update_idletasks()

if __name__ == "__main__":
    app = PodcastPrepApp()
    app.mainloop()
