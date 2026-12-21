"""Shared colours and controls for the library and clip editor."""

import tkinter as tk


BG, WHITE, INK, MUTED = "#f1f5f8", "#ffffff", "#14253b", "#52657a"
LINE, SOFT, TEAL, DARK = "#d9e2ea", "#eaf0f5", "#007968", "#005f53"
MINT, RED, PALE = "#73ebc4", "#af353f", "#dbf5ee"


def font(px=14, bold=False):
    return ("Segoe UI Semibold" if bold else "Segoe UI", -px)


def label(parent, text="", px=14, color=INK, bold=False, **kw):
    return tk.Label(parent, text=text, font=font(px, bold), fg=color, bg=parent["bg"],
                    anchor="w", bd=0, padx=0, pady=0, **kw)


def button(parent, title, action, kind="light", padx=14, pady=8):
    normal, hover, text = {
        "teal": (TEAL, DARK, WHITE), "light": (SOFT, "#deeaef", INK),
        "navy": (INK, "#283b55", WHITE), "red": (RED, "#952c37", WHITE),
    }[kind]
    b = tk.Button(parent, text=title, command=action, font=font(14, True), relief="flat",
                  borderwidth=0, highlightthickness=0, padx=padx, pady=pady, cursor="hand2",
                  bg=normal, fg=text, activebackground=hover, activeforeground=text,
                  disabledforeground="#97abba" if kind == "light" else "#bad6d3")
    b.bind("<Enter>", lambda e: b.configure(bg=hover) if b["state"] == "normal" else None)
    b.bind("<Leave>", lambda e: b.configure(bg=normal) if b["state"] == "normal" else None)
    return b


def panel(parent, bg=WHITE, **kw):
    return tk.Frame(parent, bg=bg, highlightthickness=1, highlightbackground=LINE, **kw)


def field(parent, variable, mono=False):
    return tk.Entry(parent, textvariable=variable, bg=WHITE, fg=INK, insertbackground=TEAL,
                    relief="flat", highlightbackground="#bccbd6", highlightcolor=TEAL,
                    selectbackground=TEAL, selectforeground=WHITE, highlightthickness=1,
                    font=("Consolas", -19) if mono else font(), width=12, bd=6)


def middle(text, count):
    if len(text) <= count:
        return text
    return text[:count // 2] + "…" + text[-(count // 2 - 1):]
