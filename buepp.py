#!/usr/bin/env python3
import datetime, re, shlex, subprocess, time
import xml.etree.ElementTree as ET
import tkinter as tk
from tkinter import ttk
from threading import Thread

PKG, EMAIL, PASS, OJO, BTN = "com.buepp", (360,458), (360,637), (631,639), (360,1307)
AMT = re.compile(r"[-+]?\s?\$?\s?\d{1,3}(?:\.\d{3})*,\d{2}")
RUIDO = {"Hola", "Notificaciones", "Inicio", "Promociones", "Cuentas", "Ver más", "Todas las"}

def adb(s, *a, t=20):
    return subprocess.run(["adb","-s",s,*a], text=True, capture_output=True, timeout=t)

def tap(s, xy): adb(s,"shell","input","tap",str(xy[0]),str(xy[1]))
def escribir(s, txt): adb(s,"shell","input","text",shlex.quote(txt.replace(" ","%s")))

def volcar(s):
    for _ in range(4):
        try:
            p = adb(s,"shell","uiautomator","dump","--compressed","/sdcard/ui.xml")
        except subprocess.TimeoutExpired:
            continue
        if "dumped" in (p.stdout+p.stderr).lower():
            adb(s,"pull","/sdcard/ui.xml","/tmp/ui.xml")
            try: return ET.parse("/tmp/ui.xml").getroot()
            except ET.ParseError: return None
        time.sleep(0.5)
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
    estado = (adb(s, "get-state", t=8).stdout or "").strip()
    if estado != "device":
        return "ADB no ve el equipo (%s). Desbloquealo y aceptá el aviso RSA." % (estado or "sin respuesta")
    root = volcar(s)
    if root is None: return "sin volcado"
    if root.get("package") != PKG:
        adb(s,"shell","monkey","-p",PKG,"-c","android.intent.category.LAUNCHER","1")
        time.sleep(5); root = volcar(s)
    if root is None: return "sin volcado tras abrir"
    tap(s, EMAIL); time.sleep(0.5); escribir(s, usuario); time.sleep(0.6)
    tap(s, PASS);  time.sleep(0.5); escribir(s, clave);  time.sleep(0.6)
    ocultar_teclado(s)
    root = volcar(s)
    if root is not None and not boton_activo(root):
        return "el boton sigue deshabilitado: los campos no se llenaron"
    tap(s, BTN); time.sleep(6)
    root = volcar(s)
    if root is None: return "sin volcado final"
    if "Iniciar sesión" in ET.tostring(root, encoding="unicode"):
        return "seguimos en el login (clave incorrecta?)"
    return "login OK"

def textos(root):
    filas = []
    for n in root.iter("node"):
        t = (n.get("text") or n.get("content-desc") or "").strip()
        m = re.match(r"\[(\d+),(\d+)\]", n.get("bounds",""))
        if t and m: filas.append((int(m.group(2)), t))
    return [t for _, t in sorted(filas)]

def leer(s):
    root = volcar(s)
    return ["(sin volcado)"] if root is None else textos(root)

def tocar_texto(s, *candidatos):
    root = volcar(s)
    if root is None: return False
    for n in root.iter("node"):
        t = ((n.get("text") or "") + "|" + (n.get("content-desc") or "")).lower()
        if any(c.lower() in t for c in candidatos):
            m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", n.get("bounds",""))
            if m:
                x1,y1,x2,y2 = map(int, m.groups())
                tap(s, ((x1+x2)//2, (y1+y2)//2)); return True
    return False

def asegurar_home(s, u, p):
    root = volcar(s)
    if root is None: return "sin volcado"
    if "Iniciar sesión" in ET.tostring(root, encoding="unicode"):
        r = login(s, u, p)
        if r != "login OK": return r
    return "ok"

def saldo(s, u, p):
    r = asegurar_home(s, u, p)
    if r != "ok": return [r]
    out = []
    for t in leer(s):
        if AMT.search(t) or "N°" in t or "CA $" in t: out.append(t)
    return out or ["(no encontré importes en pantalla)"]

def movimientos(s, u, p, paginas=4):
    r = asegurar_home(s, u, p)
    if r != "ok": return [r]
    if not tocar_texto(s, "Actividad", "Cuentas", "CA $"):
        return ["no encontré cómo entrar a movimientos"]
    time.sleep(2.5)
    vistos, salida = set(), []
    for _ in range(paginas):
        for t in leer(s):
            if t in vistos or t in RUIDO: continue
            vistos.add(t); salida.append(t)
        adb(s,"shell","input","swipe","360","1250","360","450","350"); time.sleep(1.2)
    return salida or ["(lista vacía)"]

class App(tk.Tk):
    def __init__(self):
        super().__init__(); self.title("Buepp ciego"); self.geometry("560x680")
        self.ocupado = False
        f = ttk.Frame(self, padding=10); f.pack(fill="x")
        ttk.Label(f, text="Serial").grid(row=0, column=0, sticky="w")
        self.s = ttk.Entry(f, width=22); self.s.grid(row=0, column=1, sticky="w")
        ttk.Label(f, text="Usuario").grid(row=1, column=0, sticky="w")
        self.u = ttk.Entry(f, width=40); self.u.grid(row=1, column=1, sticky="w")
        ttk.Label(f, text="Clave").grid(row=2, column=0, sticky="w")
        self.p = ttk.Entry(f, width=40, show="*"); self.p.grid(row=2, column=1, sticky="w")
        b = ttk.Frame(self, padding=10); b.pack(fill="x")
        ttk.Button(b, text="Ingresar", command=self.ing).pack(side="left")
        ttk.Button(b, text="Saldo", command=self.sal).pack(side="left", padx=4)
        ttk.Button(b, text="Movimientos", command=self.mov).pack(side="left", padx=4)
        ttk.Button(b, text="Volver", command=self.vol).pack(side="left", padx=4)
        ttk.Button(b, text="Ver clave", command=self.ver).pack(side="left", padx=4)
        ttk.Button(b, text="Guardar", command=self.guardar).pack(side="left", padx=4)
        self.out = tk.Text(self, wrap="word", height=24)
        self.out.pack(fill="both", expand=True, padx=10, pady=10)
        self.out.tag_configure("monto", foreground="#0a7")

    def log(self, t): self.after(0, self._log, t)
    def _log(self, t):
        self.out.insert("end", t + "\n"); self.out.see("end")
    def limpiar(self): self.out.delete("1.0","end")

    def correr(self, fn):
        if self.ocupado:
            self.log("(ocupado, espera)"); return
        self.ocupado = True
        def trabajo():
            try: fn()
            except Exception as e: self.log("ERROR: %s" % e)
            finally: self.ocupado = False
        Thread(target=trabajo, daemon=True).start()

    def ing(self):
        s,u,p = self.s.get(), self.u.get(), self.p.get(); self.limpiar()
        self.correr(lambda: self.log(login(s,u,p)))

    def sal(self):
        s,u,p = self.s.get(), self.u.get(), self.p.get(); self.limpiar()
        self.correr(lambda: [self.after(0, self._fila, x) for x in saldo(s,u,p)])

    def mov(self):
        s,u,p = self.s.get(), self.u.get(), self.p.get(); self.limpiar()
        self.correr(lambda: [self.after(0, self._fila, x) for x in movimientos(s,u,p)])

    def vol(self):
        s = self.s.get()
        self.correr(lambda: adb(s,"shell","input","keyevent","4"))

    def ver(self):
        s = self.s.get()
        def tarea():
            tap(s, OJO); time.sleep(0.8)
            for x in leer(s): self.log(x)
        self.correr(tarea)

    def guardar(self):
        s = self.s.get()
        ruta = "/home/pccuentas/movs"
        try:
            import os; os.makedirs(ruta, exist_ok=True)
            nom = "%s/%s-%s.txt" % (ruta, s, datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
            open(nom, "w").write(self.out.get("1.0", "end"))
            self.log("guardado en " + nom)
        except Exception as e:
            self.log("no pude guardar: %s" % e)

    def _fila(self, x):
        etq = "monto" if AMT.search(x) else ""
        self.out.insert("end", x + "\n", etq); self.out.see("end")

if __name__ == "__main__": App().mainloop()
