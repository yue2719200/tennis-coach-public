"""Interactive uninstall dialog used by the desktop and Windows Apps entry."""

import sys
import tkinter as tk
from tkinter import messagebox

import uninstall_support


def main():
    home = uninstall_support.default_data_home()
    records = uninstall_support.configured_records_dir(home)
    root = tk.Tk()
    root.title("卸载网球教练")
    root.minsize(560, 420)
    root.resizable(False, False)
    root.configure(bg="#0d1915")
    root.option_add("*Font", ("Microsoft YaHei UI", 10))

    card = tk.Frame(root, bg="#13251f", highlightbackground="#29443a", highlightthickness=1)
    card.pack(fill="both", expand=True, padx=18, pady=18)
    tk.Label(card, text="卸载 Tennis Coach", bg="#13251f", fg="#d7ff64", font=("Microsoft YaHei UI", 17, "bold")).pack(anchor="w", padx=22, pady=(20, 4))
    tk.Label(
        card,
        text="将关闭工作台，移除程序文件、桌面快捷方式和 Windows 卸载登记。",
        bg="#13251f",
        fg="#b8cec3",
        wraplength=500,
        justify="left",
    ).pack(anchor="w", padx=22, pady=(0, 14))
    tk.Label(card, text="当前训练记录目录：", bg="#13251f", fg="#8fa99d").pack(anchor="w", padx=22)
    tk.Label(card, text=str(records), bg="#0b1612", fg="#eaf6ee", wraplength=500, justify="left", padx=10, pady=7).pack(fill="x", padx=22, pady=(4, 14))

    delete_var = tk.BooleanVar(value="--purge" in sys.argv)
    check = tk.Checkbutton(
        card,
        text="同时永久删除当前库已识别的训练目录、草稿和配置（不可恢复）",
        variable=delete_var,
        bg="#13251f",
        fg="#ffb09a",
        activebackground="#13251f",
        activeforeground="#ffd0c2",
        selectcolor="#0b1612",
        highlightthickness=0,
    )
    check.pack(anchor="w", padx=20, pady=(0, 12))
    tk.Label(
        card,
        text="未勾选时只删除程序，保留训练记录和 config.json；勾选后仅清理网球教练生成的会话目录。",
        bg="#13251f",
        fg="#789288",
        wraplength=500,
        justify="left",
    ).pack(anchor="w", padx=22, pady=(0, 14))

    actions = tk.Frame(card, bg="#13251f")
    actions.pack(fill="x", padx=22, pady=(0, 18))

    def cancel():
        root.destroy()

    def confirm():
        delete_records = bool(delete_var.get())
        if delete_records and not messagebox.askyesno(
            "确认彻底卸载",
            "当前库已识别的训练文件夹及里面的文件、草稿和配置将永久删除。\n\n确定继续吗？",
            parent=root, default="no",
            icon="warning",
        ):
            return
        try:
            uninstall_support.schedule_uninstall(delete_records=delete_records)
        except Exception as exc:
            messagebox.showerror("卸载失败", str(exc), parent=root)
            return
        root.destroy()

    tk.Button(actions, text="取消", command=cancel, bg="#1a3129", fg="#d6e9df", activebackground="#244239", relief="flat", padx=18, pady=8).pack(side="right")
    tk.Button(actions, text="卸载网球教练", command=confirm, bg="#ff9977", fg="#2c130d", activebackground="#ffb59d", relief="flat", padx=18, pady=8, font=("Microsoft YaHei UI", 10, "bold")).pack(side="right", padx=(0, 10))
    root.mainloop()


if __name__ == "__main__":
    main()
