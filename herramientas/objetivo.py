"""Ventana de prueba que imita la caja de prompt de Claude. Guarda su texto en un archivo."""
import sys
import tkinter as tk
from pathlib import Path

salida = Path(sys.argv[1])
root = tk.Tk()
root.title("Objetivo-PromptTuner")
root.geometry("900x600+200+150")
t = tk.Text(root, font=("Segoe UI", 12))
t.pack(fill="both", expand=True)
t.insert("1.0", "arreglame el bug del login que no anda, fijate")
t.focus_set()


def guardar():
    salida.write_text(t.get("1.0", "end-1c"), encoding="utf-8")
    root.after(150, guardar)


root.after(150, guardar)
root.after(60000, root.destroy)
root.mainloop()
