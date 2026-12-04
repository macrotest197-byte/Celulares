#!/usr/bin/env python3
import re, shlex, subprocess, time
import xml.etree.ElementTree as ET
import tkinter as tk
from tkinter import ttk, messagebox

PKG, EMAIL, PASS, OJO, BTN = "com.buepp", (360,458), (360,637), (631,639), (360,1307)

def adb(s, *a, t=20):
    return subprocess.run(["adb","-s",s,*a], text=True, capture_output=True, timeout=t)

def tap(s, xy): adb(s,"shell","input","tap",str(xy[0]),str(xy[1]))
def escribir(s, txt): adb(s,"shell","input","text",shlex.quote(txt.replace(" ","%s")))

def volcar(s):
    for _ in range(6):
        p = adb(s,"shell","uiautomator","dump","--compressed","/sdcard/ui.xml")
        if "dumped" in (p.stdout+p.stderr).lower():
            adb(s,"pull","/sdcard/ui.xml","/tmp/ui.xml")
            try: return ET.parse("/tmp/ui.xml").getroot()
            except ET.ParseError: return None
        time.sleep(0.8)
    return None

def ocultar_teclado(s):
    p = adb(s,"shell","dumpsys","input_method")
    if "mInputShown=true" in p.stdout:
        adb(s,"shell","input","keyevent","4"); time.sleep(0.9)

def boton_activo(root):
    for padre in root.iter():
        for hijo in padre:
            if hijo.get("text") == "Iniciar sesión":
                return padre.get("enabled") == "true"
    return False

def login(s, usuario, clave):
    root = volcar(s)
    if root is None: return "sin volcado"
    if root.get("package") != PKG:
        adb(s,"shell","monkey","-p",PKG,"-c","android.intent.category.LAUNCHER","1")
        time.sleep(5); root = volcar(s)
    if root is None or not boton_activo(root) and "Iniciar sesión" not in ET.tostring(root, encoding="unicode"):
        return "no detecto la pantalla de login"
    tap(s, EMAIL); time.sleep(0.5); escribir(s, usuario); time.sleep(0.7)
    tap(s, PASS);  time.sleep(0.5); escribir(s, clave);  time.sleep(0.7)
    ocultar_teclado(s)
    root = volcar(s)
    if root is not None and not boton_activo(root):
        return "el botón sigue deshabilitado: revisá que los campos se hayan llenado"
    tap(s, BTN); time.sleep(6)
    root = volcar(s)
    if root is None: return "sin volcado final"
    if "Iniciar sesión" in ET.tostring(root, encoding="unicode"): return "seguimos en el login (¿clave incorrecta?)"
    return "login OK"

def leer(s):
    root = volcar(s)
    if root is None: return ["(sin volcado)"]
    filas = []
    for n in root.iter("node"):
        t = n.get("text") or n.get("content-desc")
        m = re.match(r"\[(\d+),(\d+)\]", n.get("bounds",""))
        if t and m: filas.append((int(m.group(2)), t))
    return [t for _, t in sorted(filas)]

class App(tk.Tk):
    def __init__(self):
        super().__init__(); self.title("Buepp ciego"); self.geometry("520x640")
        f = ttk.Frame(self, padding=10); f.pack(fill="x")
        ttk.Label(f, text="Serial").grid(row=0, column=0, sticky="w")
        self.s = ttk.Entry(f, width=22); self.s.grid(row=0, column=1, sticky="w")
        ttk.Label(f, text="Usuario").grid(row=1, column=0, sticky="w")
        self.u = ttk.Entry(f, width=40); self.u.grid(row=1, column=1, sticky="w")
        ttk.Label(f, text="Clave").grid(row=2, column=0, sticky="w")
        self.p = ttk.Entry(f, width=40, show="*"); self.p.grid(row=2, column=1, sticky="w")
        b = ttk.Frame(self, padding=10); b.pack(fill="x")
        ttk.Button(b, text="Ingresar", command=self.ing).pack(side="left")
        ttk.Button(b, text="Ver clave", command=self.ver).pack(side="left", padx=6)
        ttk.Button(b, text="Leer pantalla", command=self.lei).pack(side="left", padx=6)
        ttk.Button(b, text="Scroll", command=lambda: adb(self.s.get(),"shell","input","swipe","360","1250","360","450","300")).pack(side="left")
        self.out = tk.Text(self, wrap="word", height=22)
        self.out.pack(fill="both", expand=True, padx=10, pady=10)
        self.out.tag_configure("monto", foreground="#0a7")

    def log(self, t): self.out.insert("end", t + "\n"); self.out.see("end")

    def ing(self):
        self.out.delete("1.0","end")
        self.log(login(self.s.get(), self.u.get(), self.p.get()))
        self.lei()

    def ver(self):
        tap(self.s.get(), OJO); time.sleep(0.8)
        for t in leer(self.s.get()): self.log(t)

    def lei(self):
        self.out.delete("1.0","end")
        for t in leer(self.s.get()):
            etq = "monto" if re.search(r"\d[\d.,]{2,}", t) else ""
            self.out.insert("end", t + "\n", etq)

if __name__ == "__main__": App().mainloop()
