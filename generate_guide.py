from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import (
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

def build_user_guide(output_filename: str = "User_Guide.pdf"):
    doc = SimpleDocTemplate(
        output_filename,
        pagesize=letter,
        leftMargin=0.65 * inch,
        rightMargin=0.65 * inch,
        topMargin=0.6 * inch,
        bottomMargin=0.6 * inch,
    )
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "GuideTitle",
        parent=styles["Heading1"],
        fontSize=20,
        textColor=colors.HexColor("#1B365D"),
        spaceAfter=4,
    )
    sub_style = ParagraphStyle(
        "GuideSub",
        parent=styles["Normal"],
        fontSize=10.5,
        textColor=colors.HexColor("#4A5568"),
        spaceAfter=14,
    )
    h2_style = ParagraphStyle(
        "SectionH2",
        parent=styles["Heading2"],
        fontSize=13,
        textColor=colors.HexColor("#1B365D"),
        spaceBefore=10,
        spaceAfter=6,
    )
    body_style = ParagraphStyle(
        "GuideBody",
        parent=styles["Normal"],
        fontSize=9.8,
        leading=13.5,
        textColor=colors.HexColor("#1A202C"),
        spaceAfter=6,
    )
    footer_style = ParagraphStyle(
        "FooterStyle",
        parent=styles["Normal"],
        fontSize=8.5,
        textColor=colors.HexColor("#718096"),
    )

    story = []

    # --- PAGE 1 ---
    story.append(Paragraph("Batch Video-to-Podcast Audio Prep — User Guide", title_style))
    story.append(
        Paragraph(
            "Version 1.1.0 | Offline Audio Extraction, LUFS Normalization, Silence Trimming & Fades",
            sub_style,
        )
    )

    story.append(Paragraph("1. Quick Start Workflow", h2_style))
    steps = [
        "<b>Add Media:</b> Click <b>+ Add Files</b>, click <b>+ Add Folder</b> (check <b>Include Subfolders</b> to scan nested folders), or drag and drop files and folders directly into the source queue. Duplicate paths are skipped automatically.",
        "<b>Choose Output & Loudness:</b> Pick your <b>Output Format</b> (MP3 Match Source Bitrate, MP3 320/192 kbps, WAV, or FLAC) and <b>Loudness Target</b> (-16 LUFS Podcast, -14 LUFS YouTube, -23 LUFS Broadcast, or No Normalization).",
        "<b>Configure Silence Removal & Fades:</b> Select <b>Leading & Trailing</b>, <b>All Spaces</b> (with adjustable Max Pause), or <b>Off</b>, and set optional <b>Fade In / Fade Out</b> durations (0.0s–10.0s).",
        "<b>Run Batch:</b> Click <b>Start Batch Process</b>. Queue controls lock during active processing so the batch runs cleanly; click <b>Cancel Batch</b> anytime to stop immediately and clean up partial files.",
    ]
    for s in steps:
        story.append(Paragraph(f"• {s}", body_style))

    story.append(Paragraph("2. Audio Settings & Smart Long-File Processing", h2_style))
    settings_data = [
        ["Setting", "Behavior & Recommended Use"],
        ["MP3 (Match Source)", "Inspects source audio bitrate via FFmpeg and matches 128k–320k to prevent bloat."],
        ["Loudness (EBU R128)", "Normalizes speech to -16 LUFS (standard podcasts) or -14 LUFS (YouTube/video)."],
        ["Leading & Trailing", "Strips dead air from start and end. Files >45 min use a 5-min tail slice (~50 MB RAM)."],
        ["All Spaces", "Shortens internal pauses longer than Max Pause (0.5s–2.0s) down to your threshold."],
        ["Fade In / Fade Out", "Applies smooth volume ramps after silence trimming so fades land on real audio."],
        ["Downmix to Mono", "Combines stereo channels into single-channel mono for smaller spoken-word files."],
    ]

    cell_style = ParagraphStyle(
        "TableCell",
        parent=styles["Normal"],
        fontSize=9.0,
        leading=12.0,
        textColor=colors.HexColor("#1A202C"),
    )
    header_cell_style = ParagraphStyle(
        "TableHeaderCell",
        parent=styles["Normal"],
        fontSize=9.2,
        leading=12.0,
        fontName="Helvetica-Bold",
        textColor=colors.white,
    )

    def wrap_table_rows(rows):
        wrapped = []
        for r_idx, row in enumerate(rows):
            style = header_cell_style if r_idx == 0 else cell_style
            wrapped.append([Paragraph(str(cell), style) for cell in row])
        return wrapped

    t1 = Table(wrap_table_rows(settings_data), colWidths=[1.65 * inch, 5.55 * inch])
    t1.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1B365D")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 9.2),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F7FAFC")]),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E0")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    story.append(t1)
    story.append(Spacer(1, 8))
    story.append(
        Paragraph(
            "<b>Self-Documenting Filenames:</b> Output files automatically append active settings tags "
            "(for example: <i>Episode01_mp3_128k_16lufs_mono_trimmed_fi1.5s_fo2.0s.mp3</i>). Re-exporting "
            "an already tagged file cleanly replaces old tags instead of stacking them.",
            body_style,
        )
    )

    story.append(PageBreak())

    # --- PAGE 2 ---
    story.append(Paragraph("3. Status Messages & Processing Stages", h2_style))
    story.append(
        Paragraph(
            "The two-line status bar and scrollable activity log display clear feedback at every stage:",
            body_style,
        )
    )

    status_data = [
        ["Message / Stage", "What It Means"],
        ["Added X new file(s) to queue.", "New supported files were added to your batch list."],
        ["reset Y existing file(s) to queue.", "Previously completed or failed files were re-added and reset to run again."],
        ["(Z duplicate skipped)", "Files already pending in the queue were skipped automatically."],
        ["0% — Analyzing & buffering audio...", "FFmpeg is inspecting headers, measuring EBU R128 loudness, or buffering the tail for silence removal before writing frames."],
        ["1%–99% — Normalizing & encoding...", "Active audio processing and encoding progress for the current file."],
        ["100% — Saved (X.Xs)", "Current file finished cleanly; the activity log records ✓ input → output."],
        ["Batch cancelled / ⏹ Cancelled", "Stopped immediately; any incomplete output file was deleted safely."],
        ["Error on (X/Y) / ✕ Error", "Corrupt or unreadable file; recorded in red and skipped on resume unless settings change."],
    ]
    t2 = Table(wrap_table_rows(status_data), colWidths=[2.35 * inch, 4.85 * inch])
    t2.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1B365D")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 9.0),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F7FAFC")]),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E0")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    story.append(t2)

    story.append(Paragraph("4. Pause, Resume & File Collision Memory", h2_style))
    resume_notes = [
        "<b>Resuming a Cancelled Batch:</b> Clicking <b>Cancel Batch</b> stops the active file, removes any partial output, and unlocks the queue buttons so you can add more files. Clicking <b>Start Batch Process</b> resumes only the remaining unprocessed files.",
        "<b>Remembered Overwrite Choices:</b> When existing output files are detected at batch start, you can choose <b>Overwrite Existing</b> or <b>Auto-Number (_2, _3)</b>. Your decision is remembered if you pause and resume the batch, and resets automatically if you change any setting or click <b>Clear List</b>.",
        "<b>Persistent Preferences & Shortcuts:</b> Your last used folders, output format, LUFS target, silence mode, and fade sliders are saved automatically between sessions. Press <b>F1</b> anytime to open this guide.",
    ]
    for r in resume_notes:
        story.append(Paragraph(f"• {r}", body_style))

    story.append(Spacer(1, 14))
    story.append(
        Paragraph(
            "© 2026 Rob Gravelle Software — Batch Video-to-Podcast Audio Prep v1.1.0",
            footer_style,
        )
    )

    doc.build(story)
    print(f"Generated {output_filename}")

if __name__ == "__main__":
    build_user_guide("User_Guide.pdf")
