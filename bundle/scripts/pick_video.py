"""Native multi-video file picker used by the local studio dashboard."""

import json
from pathlib import Path
import sys
import tkinter as tk
from tkinter import filedialog


def main():
    if len(sys.argv) < 2:
        raise SystemExit("Usage: pick_video.py <output_file> [dialog_title]")
    output = Path(sys.argv[1])
    title = sys.argv[2] if len(sys.argv) > 2 and sys.argv[2].strip() else "选择网球训练视频（可多选，免复制等待）"
    root = tk.Tk()
    root.withdraw()
    try:
        root.attributes("-topmost", True)
    except tk.TclError:
        pass
    chosen = filedialog.askopenfilenames(
        title=title,
        filetypes=[
            ("训练视频", "*.mp4 *.mov *.avi *.mkv *.m4v *.webm"),
            ("所有文件", "*.*"),
        ],
    )
    root.destroy()
    paths = [str(p) for p in (chosen or ())]
    output.write_text(json.dumps(paths, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
