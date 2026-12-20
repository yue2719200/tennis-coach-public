"""Native folder picker used by the local studio settings page."""

from pathlib import Path
import sys
import tkinter as tk
from tkinter import filedialog


def main():
    output = Path(sys.argv[1])
    root = tk.Tk()
    root.withdraw()
    try:
        root.attributes("-topmost", True)
    except tk.TclError:
        pass
    chosen = filedialog.askdirectory(title="选择网球训练记录保存目录")
    root.destroy()
    output.write_text(chosen or "", encoding="utf-8")


if __name__ == "__main__":
    main()
