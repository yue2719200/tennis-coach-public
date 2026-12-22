"""Native folder picker used by the local studio settings page."""

from pathlib import Path
import sys
import tkinter as tk
from tkinter import filedialog


def main():
    if len(sys.argv) < 2:
        raise SystemExit("Usage: pick_folder.py <output_file> [dialog_title]")
    output = Path(sys.argv[1])
    title = sys.argv[2] if len(sys.argv) > 2 and sys.argv[2].strip() else "选择网球训练记录保存目录"
    root = tk.Tk()
    root.withdraw()
    try:
        root.attributes("-topmost", True)
    except tk.TclError:
        pass
    chosen = filedialog.askdirectory(title=title)
    root.destroy()
    output.write_text(chosen or "", encoding="utf-8")


if __name__ == "__main__":
    main()
