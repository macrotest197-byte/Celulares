#!/usr/bin/env python3
import datetime, os, re, shlex, subprocess, time
import xml.etree.ElementTree as ET
import tkinter as tk
from tkinter import ttk
from threading import Thread

PKG, EMAIL, PASS, OJO, BTN = "com.buepp", (360,458), (360,637), (631,639), (360,1307)
FLECHA, OJO_CARD = (197, 118), (332, 266)
MONTO = re.compile(r"^[-+]?\s?\$?\s?\d[\d.,]*[.,]\d{2}$")
FECHA = re.compile(r"^\d{2}/\d{2}$")
TIPOS = {"TRANSFERENCIA","EXTRACCION","EXTRACCIÓN","DEPOSITO","DEPÓSITO","COMPRA",
         "PAGO","DEBITO","DÉBITO","CREDITO","CRÉDITO","SERVICIO","IMPUESTO","RETIRO"}
NOISE = {"ÚLTIMOS MOVIMIENTOS","ULTIMOS MOVIMIENTOS","VER TODOS","SALDO"}
ACCIONES = {"Ingresar","Transferir","Servicios","Transporte","Celular","Tarjetas",
            "Inversiones","Préstamos","Extracción","Ver más","Cuentas","Actividad","Inicio","Promociones"}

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

def txt(root): return ET.tostring(root, encoding="unicode") if root is not None else ""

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
    if estado != "device": return "ADB no ve el equipo (%s)." % (estado or "sin respuesta")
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
    if root is not None and not boton_activo(root): return "el boton sigue deshabilitado"
    tap(s, BTN); time.sleep(6)
    root = volcar(s)
    if "Iniciar sesión" in txt(root): return "seguimos en el login (clave incorrecta?)"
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

def es_nombre(t):
    letras = sum(c.isalpha() for c in t)
    return letras >= 3 and letras/max(len(t),1) > 0.5

def es_codigo(t):
    limpio = re.sub(r"[-\s]", "", t)
    return len(limpio) >= 6 and sum(c.isdigit() for c in limpio)/len(limpio) > 0.6

def en_detalle(s): return "Detalle de cuenta" in txt(volcar(s))

def abrir_detalle(s):
    root = volcar(s)
    if root is None: return False
    obj = next(((x1,y1,x2,y2) for y1,x1,x2,y2,t in nodos(root) if "CA $" in t or "CA$" in t), None)
    if not obj: return False
    x1,y1,x2,y2 = obj
    tap(s, ((x1+x2)//2, (y1+y2)//2)); time.sleep(2.2)
    if en_detalle(s): return True
    tap(s, (650, (y1+y2)//2 - 12)); time.sleep(2.2)
    return en_detalle(s)

def atras_app(s):
    root = volcar(s)
    if root is not None:
        cands = []
        for n in root.iter("node"):
            if n.get("clickable") != "true": continue
            m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", n.get("bounds",""))
            if not m: continue
            x1,y1,x2,y2 = map(int, m.groups())
            if y1 < 190 and x2 < 320:
                d = ((n.get("content-desc") or "") + (n.get("text") or "")).lower()
                cands.append((0 if any(k in d for k in ("atr","back","volver","regres")) else 1, x1,y1,x2,y2))
        if cands:
            _, x1,y1,x2,y2 = sorted(cands)[0]
            tap(s, ((x1+x2)//2, (y1+y2)//2)); return True
    tap(s, FLECHA); return False

def parse_home(root):
    ns = nodos(root)
    saludo = next(((y,x1) for y,x1,_,_,t in ns if t == "Hola"), None)
    nombre = ""
    if saludo:
        y0, x0 = saludo
        cand = [(y, t) for y,x1,_,_,t in ns if 0 < y-y0 < 90 and abs(x1-x0) < 220 and es_nombre(t)]
        if cand: nombre = sorted(cand)[0][1]
    saldo = next((t for y,x1,_,_,t in ns if 240 < y < 520 and MONTO.match(t) and x1 < 420), None)
    cuenta = next((t for _,_,_,_,t in ns if "CA $" in t), None)
    acciones = [(x1,y1,x2,y2,t) for y1,x1,x2,y2,t in ns if t in ACCIONES]
    return nombre, saldo, cuenta, acciones

def destapar(s):
    root = volcar(s)
    if root is None: return
    for n in root.iter("node"):
        if n.get("clickable") != "true": continue
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", n.get("bounds",""))
        if not m: continue
        x1,y1,x2,y2 = map(int, m.groups())
        if 235 < y1 < 330 and 280 < x1 < 430:
            tap(s, ((x1+x2)//2, (y1+y2)//2)); return
    tap(s, OJO_CARD)

def parse(root):
    ns = nodos(root)
    saldo = next((t for y,_,_,_,t in ns if y < 400 and MONTO.match(t)), None)
    cuenta = next((t for _,_,_,_,t in ns if "CA $" in t), None)
    filas, vistos = [], set()
    for y,x1,x2,y2,t in ns:
        if y < 420 or not MONTO.match(t) or x1 < 400: continue
        banda = [(yy,xx,tt) for yy,xx,_,_,tt in ns if abs(yy-y) < 150]
        tipo = next((tt.upper() for _,_,tt in banda if tt.upper() in TIPOS), "MOVIMIENTO")
        nombres = [tt for yy,xx,tt in banda if xx < 400 and tt.upper() not in TIPOS
                   and tt.upper() not in NOISE and not es_codigo(tt) and es_nombre(tt)]
        fecha = next((tt for _,_,tt in banda if FECHA.match(tt)), "")
        k = (t, fecha, " ".join(nombres))
        if k in vistos: continue
        vistos.add(k)
        filas.append({"tipo": tipo, "nombre": " ".join(nombres), "monto": t.strip(), "fecha": fecha})
    return saldo, cuenta, filas

def entrar(s):
    root = volcar(s)
    if root is None: return "sin volcado", None, None, []
    if "Iniciar sesión" in txt(root): return "está en el login", None, None, []
    if "CA $" not in txt(root) and "CA$" not in txt(root):
        tocar_texto(s, "Inicio"); time.sleep(2)
    if not abrir_detalle(s): return "no pude abrir el detalle", None, None, []
    if not tocar_texto(s, "Ver todos"): return "no encontré 'Ver todos'", None, None, []
    time.sleep(2.2)
    root = volcar(s)
    if root is None: return "sin volcado", None, None, []
    saldo, cuenta, filas = parse(root)
    return "ok", saldo, cuenta, filas

def refrescar(s):
    atras_app(s); time.sleep(1.7)
    root = volcar(s)
    if root is None: return "sin volcado"
    if root.get("package") != PKG or "Ver todos" not in txt(root):
        adb(s,"shell","monkey","-p",PKG,"-c","android.intent.category.LAUNCHER","1"); time.sleep(4)
        r, _, _, _ = entrar(s); return "reentré: " + r
    tocar_texto(s, "Ver todos"); time.sleep(2.2)
    root = volcar(s)
    if root is None: return "sin volcado"
    if "CBU" in txt(root): return "no abrió la lista"
    return "ok"

class App(tk.Tk):
    def __init__(self):
        super().__init__(); self.title("Buepp ciego"); self.geometry("680x780")
        self.ocupado = False; self.vigilando = False; self.vistos = set()
        self.crudo = tk.BooleanVar(master=self, value=False)
        f = ttk.Frame(self, padding=10); f.pack(fill="x")
        ttk.Label(f, text="Serial").grid(row=0, column=0, sticky="w")
        self.s = ttk.Entry(f, width=22); self.s.grid(row=0, column=1, sticky="w")
        ttk.Label(f, text="Usuario").grid(row=1, column=0, sticky="w")
        self.u = ttk.Entry(f, width=40); self.u.grid(row=1, column=1, sticky="w")
        ttk.Label(f, text="Clave").grid(row=2, column=0, sticky="w")
        self.p = ttk.Entry(f, width=40, show="*"); self.p.grid(row=2, column=1, sticky="w")
        b = ttk.Frame(self, padding=10); b.pack(fill="x")
        ttk.Button(b, text="Ingresar", command=self.ing).pack(side="left")
        ttk.Button(b, text="Inicio", command=self.inicio).pack(side="left", padx=4)
        ttk.Button(b, text="Ver movimientos", command=self.ver_mov).pack(side="left", padx=4)
        ttk.Button(b, text="Actualizar", command=self.act).pack(side="left", padx=4)
        self.vig = ttk.Button(b, text="Vigilar", command=self.vigilar); self.vig.pack(side="left", padx=4)
        ttk.Button(b, text="Guardar", command=self.guardar).pack(side="left", padx=4)
        ttk.Checkbutton(b, text="Crudo", variable=self.crudo).pack(side="left", padx=6)

        self.acciones = ttk.Frame(self, padding=(10, 0)); self.acciones.pack(fill="x")
        self.out = tk.Text(self, wrap="word", height=28, bg="#ffffff", fg="#111827",
                           relief="flat", padx=14, pady=10)
        self.out.pack(fill="both", expand=True, padx=10, pady=10)
        self.out.tag_configure("linea", font=("Sans", 10), tabs=("620", "right"))
        self.out.tag_configure("nombre", font=("Sans", 17, "bold"))
        self.out.tag_configure("cuenta", font=("Sans", 10, "bold"), foreground="#4c1d95")
        self.out.tag_configure("saldo", font=("Sans", 22, "bold"))
        self.out.tag_configure("sec", font=("Sans", 8, "bold"), foreground="#6b7280")
        self.out.tag_configure("tipo", font=("Sans", 8, "bold"), foreground="#374151")
        self.out.tag_configure("verde", foreground="#15803d", font=("Sans", 11, "bold"))
        self.out.tag_configure("rojo", foreground="#b91c1c", font=("Sans", 11, "bold"))
        self.out.tag_configure("fecha", foreground="#6b7280", font=("Sans", 8), tabs=("620", "right"))
        self.out.tag_configure("crudo", font=("Mono", 9))

    def log(self, t): self.after(0, self._log, t)
    def _log(self, t):
        self.out.insert("end", t + "\n"); self.out.see("end")
    def limpiar(self): self.out.delete("1.0","end")

    def correr(self, fn):
        if self.ocupado: self.log("(ocupado, espera)"); return
        self.ocupado = True
        def trabajo():
            try: fn()
            except Exception as e: self.log("ERROR: %s" % e)
            finally: self.ocupado = False
        Thread(target=trabajo, daemon=True).start()

    def chips(self, acciones, s):
        for w in self.acciones.winfo_children(): w.destroy()
        for x1,y1,x2,y2,t in acciones[:14]:
            c = ((x1+x2)//2, (y1+y2)//2)
            ttk.Button(self.acciones, text=t, width=len(t)+2,
                       command=lambda c=c: tap(s, c)).pack(side="left", padx=2, pady=2)

    def _pintar_home(self, nombre, saldo, cuenta):
        self.out.delete("1.0","end")
        self.out.insert("end", "Hola\n", "sec")
        self.out.insert("end", (nombre or "(sin nombre)") + "\n\n", "nombre")
        if saldo:  self.out.insert("end", saldo + "\n", "saldo")
        if cuenta: self.out.insert("end", cuenta + "\n", "cuenta")

    def _pintar(self, saldo, cuenta, filas, marcar):
        self.out.delete("1.0","end")
        if cuenta: self.out.insert("end", cuenta + "\n", "cuenta")
        if saldo:  self.out.insert("end", saldo + "\n", "saldo")
        self.out.insert("end", "\nÚLTIMOS MOVIMIENTOS\n\n", "sec")
        for f in filas:
            clave = "%s|%s|%s" % (f["monto"], f["fecha"], f["nombre"])
            nuevo = marcar and clave not in self.vistos
            self.vistos.add(clave)
            self.out.insert("end", ("● " if nuevo else "") + f["tipo"] + "\n", "tipo")
            self.out.insert("end", f["nombre"] + "\t", "linea")
            self.out.insert("end", f["monto"] + "\n", "verde" if f["monto"].startswith("+") else "rojo")
            self.out.insert("end", "\t" + f["fecha"] + "\n\n", "fecha")
        self.out.see("end")

    def mostrar(self, saldo, cuenta, filas, marcar=False):
        if self.crudo.get():
            root = volcar(self.s.get())
            for y,_,_,_,t in (nodos(root) if root is not None else []):
                self.after(0, self._raw, t)
            return
        self.after(0, self._pintar, saldo, cuenta, filas, marcar)

    def _raw(self, t):
        self.out.insert("end", t + "\n", "crudo"); self.out.see("end")

    def ing(self):
        s,u,p = self.s.get(), self.u.get(), self.p.get(); self.limpiar()
        self.correr(lambda: self.log(login(s,u,p)))

    def inicio(self):
        s,u,p = self.s.get(), self.u.get(), self.p.get(); self.limpiar()
        def tarea():
            root = volcar(s)
            if root is None: return self.log("sin volcado")
            if "Iniciar sesión" in txt(root):
                r = login(s,u,p)
                if r != "login OK": return self.log(r)
            root = volcar(s)
            if root is None or "Hola" not in txt(root):
                tocar_texto(s, "Inicio"); time.sleep(2.2)
                root = volcar(s)
            if root is None or "Hola" not in txt(root): return self.log("no estoy en el inicio")
            nombre, saldo, cuenta, acciones = parse_home(root)
            if not saldo and "•" in txt(root):
                destapar(s); time.sleep(1.5)
                root = volcar(s)
                if root is not None: nombre, saldo, cuenta, acciones = parse_home(root)
            self.after(0, self._pintar_home, nombre, saldo, cuenta)
            self.after(0, self.chips, acciones, s)
        self.correr(tarea)

    def ver_mov(self):
        s,u,p = self.s.get(), self.u.get(), self.p.get(); self.limpiar(); self.vistos = set()
        def tarea():
            r, saldo, cuenta, filas = entrar(s)
            self.log(r)
            if r == "ok": self.mostrar(saldo, cuenta, filas, marcar=True)
        self.correr(tarea)

    def act(self):
        s = self.s.get()
        def tarea():
            r = refrescar(s)
            self.log(r)
            if "ok" not in r: return
            root = volcar(s)
            if root is None: return
            saldo, cuenta, filas = parse(root)
            self.mostrar(saldo, cuenta, filas, marcar=True)
        self.correr(tarea)

    def vigilar(self):
        if self.vigilando:
            self.vigilando = False; self.vig.configure(text="Vigilar"); return
        self.vigilando = True; self.vig.configure(text="Detener")
        s = self.s.get()
        def bucle():
            while self.vigilando:
                try:
                    if refrescar(s) == "ok":
                        root = volcar(s)
                        if root is not None:
                            saldo, cuenta, filas = parse(root)
                            self.mostrar(saldo, cuenta, filas, marcar=True)
                except Exception as e:
                    self.log("ERROR: %s" % e)
                for _ in range(20):
                    if not self.vigilando: break
                    time.sleep(1)
        Thread(target=bucle, daemon=True).start()

    def guardar(self):
        ruta = "/home/pccuentas/movs"; os.makedirs(ruta, exist_ok=True)
        nom = "%s/%s-%s.txt" % (ruta, self.s.get(), datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
        open(nom, "w").write(self.out.get("1.0", "end"))
        self.log("guardado en " + nom)

if __name__ == "__main__": App().mainloop()
