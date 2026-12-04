#!/usr/bin/env python3
import datetime, os, re, shlex, subprocess, time
import xml.etree.ElementTree as ET
import tkinter as tk
from tkinter import ttk
from threading import Thread

PKG, EMAIL, PASS, OJO, BTN = "com.buepp", (360,458), (360,637), (631,639), (360,1307)
FLECHA = (40, 100)
AMT = re.compile(r"^[-+]?\s?\$?\s?\d{1,3}(?:[.,]\d{3})*[.,]\d{2}$")
BAL = re.compile(r"^\$\s?\d{1,3}(?:\.\d{3})*,\d{2}$")
FECHA = re.compile(r"^\d{2}/\d{2}$")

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

def nodos(root):
    out = []
    for n in root.iter("node"):
        t = (n.get("text") or "").strip()
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", n.get("bounds",""))
        if t and m:
            x1,y1,x2,y2 = map(int, m.groups())
            out.append((y1, x1, x2, y2, t))
    return sorted(out)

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

def tocar_tarjeta(s, root):
    obj = next(((x1,y1,x2,y2) for y1,x1,x2,y2,t in nodos(root) if BAL.match(t)), None)
    if not obj: return False
    cx, cy = (obj[0]+obj[2])//2, (obj[1]+obj[3])//2
    for n in root.iter("node"):
        if n.get("clickable") != "true": continue
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", n.get("bounds",""))
        if not m: continue
        x1,y1,x2,y2 = map(int, m.groups())
        if x1 <= cx <= x2 and y1 <= cy <= y2:
            tap(s, (x2-45, (y1+y2)//2)); return True
    return False

def atras_app(s):
    root = volcar(s)
    if root is not None:
        cands = []
        for n in root.iter("node"):
            if n.get("clickable") != "true": continue
            m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", n.get("bounds",""))
            if not m: continue
            x1,y1,x2,y2 = map(int, m.groups())
            if y1 < 210 and x2 < 230:
                d = ((n.get("content-desc") or "") + (n.get("text") or "")).lower()
                peso = 0 if any(k in d for k in ("atr","back","volver","regres","flecha")) else 1
                cands.append((peso, x1, y1, x2, y2))
        if cands:
            _, x1, y1, x2, y2 = sorted(cands)[0]
            tap(s, ((x1+x2)//2, (y1+y2)//2)); return True
    tap(s, FLECHA)
    return False

def parse(root):
    ns = nodos(root)
    saldo = next((t for _,_,_,_,t in ns if BAL.match(t)), None)
    filas = []
    for y,x1,x2,y2,t in ns:
        if y < 380 or not AMT.match(t): continue
        desc = " ".join(tt for yy,_,_,_,tt in ns if abs(yy-y) < 150 and _ < 420)
        fecha = next((tt for yy,_,_,_,tt in ns if abs(yy-y) < 150 and FECHA.match(tt)), "")
        filas.append((t, desc[:80], fecha))
    return saldo, filas

def entrar(s):
    root = volcar(s)
    if root is None: return "sin volcado", None, []
    if not tocar_tarjeta(s, root): return "no encontré la tarjeta de saldo", None, []
    time.sleep(2.2)
    root = volcar(s)
    if root is None: return "sin volcado", None, []
    if "Detalle de cuenta" not in ET.tostring(root, encoding="unicode"):
        return "no entré al detalle", None, []
    if not tocar_texto(s, "Ver todos"): return "no encontré 'Ver todos'", None, []
    time.sleep(2.2)
    root = volcar(s)
    if root is None: return "sin volcado", None, []
    saldo, filas = parse(root)
    return "ok", saldo, filas

def refrescar(s):
    atras_app(s); time.sleep(1.7)
    root = volcar(s)
    if root is None: return "sin volcado"
    txt = ET.tostring(root, encoding="unicode")
    if root.get("package") != PKG:
        adb(s,"shell","monkey","-p",PKG,"-c","android.intent.category.LAUNCHER","1"); time.sleep(4)
        r, _, _ = entrar(s)
        return "reentré: " + r
    if "Ver todos" not in txt:
        return "no volví a la pantalla de detalle"
    tocar_texto(s, "Ver todos"); time.sleep(2.0)
    root = volcar(s)
    if root is None: return "sin volcado"
    if "CBU" in ET.tostring(root, encoding="unicode"):
        return "sigo en el detalle, no abrió la lista"
    return "ok"

class App(tk.Tk):
    def __init__(self):
        super().__init__(); self.title("Buepp ciego"); self.geometry("620x720")
        self.ocupado = False; self.vigilando = False; self.vistos = set()
        f = ttk.Frame(self, padding=10); f.pack(fill="x")
        ttk.Label(f, text="Serial").grid(row=0, column=0, sticky="w")
        self.s = ttk.Entry(f, width=22); self.s.grid(row=0, column=1, sticky="w")
        ttk.Label(f, text="Usuario").grid(row=1, column=0, sticky="w")
        self.u = ttk.Entry(f, width=40); self.u.grid(row=1, column=1, sticky="w")
        ttk.Label(f, text="Clave").grid(row=2, column=0, sticky="w")
        self.p = ttk.Entry(f, width=40, show="*"); self.p.grid(row=2, column=1, sticky="w")
        b = ttk.Frame(self, padding=10); b.pack(fill="x")
        ttk.Button(b, text="Ingresar", command=self.ing).pack(side="left")
        ttk.Button(b, text="Ver movimientos", command=self.ver_mov).pack(side="left", padx=4)
        ttk.Button(b, text="Actualizar", command=self.act).pack(side="left", padx=4)
        self.vig = ttk.Button(b, text="Vigilar", command=self.vigilar); self.vig.pack(side="left", padx=4)
        ttk.Button(b, text="Volver", command=self.vol).pack(side="left", padx=4)
        ttk.Button(b, text="Guardar", command=self.guardar).pack(side="left", padx=4)
        self.out = tk.Text(self, wrap="word", height=26)
        self.out.pack(fill="both", expand=True, padx=10, pady=10)
        self.out.tag_configure("monto", foreground="#0a7")
        self.out.tag_configure("nuevo", foreground="#e11", font=("Sans", 9, "bold"))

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

    def volcar_filas(self, saldo, filas, marcar=False):
        if saldo: self.after(0, self._fila, "SALDO: " + saldo, "monto")
        for monto, desc, fecha in filas:
            clave = "%s|%s|%s" % (monto, desc, fecha)
            nuevo = marcar and clave not in self.vistos
            self.vistos.add(clave)
            self.after(0, self._fila, "%s  |  %s  |  %s%s" % (monto, desc, fecha, "  << NUEVO" if nuevo else ""),
                       "nuevo" if nuevo else "")

    def ing(self):
        s,u,p = self.s.get(), self.u.get(), self.p.get(); self.limpiar()
        self.correr(lambda: self.log(login(s,u,p)))

    def ver_mov(self):
        s,u,p = self.s.get(), self.u.get(), self.p.get(); self.limpiar()
        self.vistos = set()
        def tarea():
            r, saldo, filas = entrar(s)
            self.log(r)
            if r == "ok": self.volcar_filas(saldo, filas, marcar=True)
        self.correr(tarea)

    def act(self):
        s = self.s.get()
        def tarea():
            r = refrescar(s)
            if not r.startswith(("ok", "reentré: ok")):
                self.log(r); return
            root = volcar(s)
            if root is None: return
            saldo, filas = parse(root)
            self.volcar_filas(saldo, filas, marcar=True)
        self.correr(tarea)

    def vigilar(self):
        if self.vigilando:
            self.vigilando = False; self.vig.configure(text="Vigilar"); return
        self.vigilando = True; self.vig.configure(text="Detener")
        s = self.s.get()
        def bucle():
            while self.vigilando:
                try:
                    if refrescar(s).startswith("ok"):
                        root = volcar(s)
                        if root is not None:
                            saldo, filas = parse(root)
                            self.volcar_filas(saldo, filas, marcar=True)
                except Exception as e:
                    self.log("ERROR: %s" % e)
                for _ in range(20):
                    if not self.vigilando: break
                    time.sleep(1)
        Thread(target=bucle, daemon=True).start()

    def vol(self):
        s = self.s.get()
        self.correr(lambda: (atras_app(s), time.sleep(0.9), atras_app(s)))

    def guardar(self):
        ruta = "/home/pccuentas/movs"
        os.makedirs(ruta, exist_ok=True)
        nom = "%s/%s-%s.txt" % (ruta, self.s.get(), datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
        open(nom, "w").write(self.out.get("1.0", "end"))
        self.log("guardado en " + nom)

    def _fila(self, x, etq=""):
        self.out.insert("end", x + "\n", etq); self.out.see("end")

if __name__ == "__main__": App().mainloop()
