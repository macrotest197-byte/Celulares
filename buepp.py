#!/usr/bin/env python3
import getpass, json, os, re, shlex, subprocess, sys, time
import xml.etree.ElementTree as ET
import tkinter as tk
from tkinter import ttk
from threading import Thread

PKG, EMAIL, PASS, OJO, BTN = "com.buepp", (360,458), (360,637), (631,639), (360,1307)
FLECHA, OJO_CARD, CHEVRON = (197, 118), (332, 266), (562, 322)
CREDS = "/var/lib/golden-phone-panel/buepp_creds.json"
ADMIN = os.environ.get("GOLDEN_PHONE_ADMIN", "pccuentas")
USUARIO = getpass.getuser()
ES_ADMIN = USUARIO == ADMIN
MONTO = re.compile(r"^[-+]?\s?\$?\s?\d[\d.,]*[.,]\d{2}$")
FECHA = re.compile(r"^\d{2}/\d{2}$")
TIPOS = r"(TRANSFERENCIA|EXTRACCI[OÓ]N|DEP[OÓ]SITO|COMPRA|PAGO|D[EÉ]BITO|CR[EÉ]DITO|RETIRO)"
NOISE = {"ÚLTIMOS MOVIMIENTOS","ULTIMOS MOVIMIENTOS","VER TODOS","SALDO"}
ACCIONES = {"Transferir","Actividad"}

def adb(s, *a, t=15):
    return subprocess.run(["adb","-s",s,*a], text=True, capture_output=True, timeout=t)

def tap(s, xy): adb(s,"shell","input","tap",str(xy[0]),str(xy[1]))
def escribir(s, txt): adb(s,"shell","input","text",shlex.quote(txt.replace(" ","%s")))
def txt(root): return ET.tostring(root, encoding="unicode") if root is not None else ""

def endpoint_de(serial):
    try:
        out = subprocess.run(["adb","devices"], text=True, capture_output=True, timeout=10).stdout
    except subprocess.TimeoutExpired:
        return serial
    for linea in out.splitlines()[1:]:
        bits = linea.split()
        if len(bits) < 2 or bits[1] != "device": continue
        ep = bits[0]
        if ep == serial: return ep
        if ":" in ep:
            p = adb(ep, "shell", "getprop", "ro.serialno", t=5)
            if (p.stdout or "").strip() == serial: return ep
    return serial

def volcar(s):
    for _ in range(3):
        try:
            p = adb(s,"shell","uiautomator","dump","--compressed","/sdcard/ui.xml")
        except subprocess.TimeoutExpired:
            continue
        if "dumped" in (p.stdout+p.stderr).lower():
            q = adb(s,"exec-out","cat","/sdcard/ui.xml")
            if q.returncode == 0 and q.stdout.strip():
                try: return ET.fromstring(q.stdout)
                except ET.ParseError: return None
        time.sleep(0.3)
    return None

def esperar_hasta(s, pred, timeout=8):
    fin = time.time() + timeout
    while time.time() < fin:
        root = volcar(s)
        if root is not None and pred(root): return root
        time.sleep(0.25)
    return None

def esperar(s, *textos, timeout=8):
    return esperar_hasta(s, lambda r: any(x in txt(r) for x in textos), timeout)

def ocultar_teclado(s):
    p = adb(s,"shell","dumpsys","input_method")
    if "mInputShown=true" in p.stdout:
        adb(s,"shell","input","keyevent","4"); time.sleep(0.4)

def boton_activo(root):
    for padre in root.iter():
        for hijo in padre:
            if hijo.get("text") == "Iniciar sesión":
                return padre.get("enabled") == "true"
    return False

def login(s, usuario, clave):
    estado = (adb(s, "get-state", t=6).stdout or "").strip()
    if estado != "device": return "ADB no ve el equipo (%s)." % (estado or "sin respuesta")
    root = volcar(s)
    if root is None: return "sin volcado"
    if root.get("package") != PKG:
        adb(s,"shell","monkey","-p",PKG,"-c","android.intent.category.LAUNCHER","1")
        root = esperar(s, "Iniciar sesión", "Hola", timeout=8)
    if root is None: return "no abrió la app"
    if "Iniciar sesión" not in txt(root): return "login OK"
    tap(s, EMAIL); time.sleep(0.25); escribir(s, usuario); time.sleep(0.3)
    tap(s, PASS);  time.sleep(0.25); escribir(s, clave);  time.sleep(0.3)
    ocultar_teclado(s)
    root = esperar_hasta(s, boton_activo, timeout=4) or volcar(s)
    if root is not None and not boton_activo(root): return "el boton sigue deshabilitado"
    tap(s, BTN)
    root = esperar_hasta(s, lambda r: "Iniciar sesión" not in txt(r), timeout=12)
    return "login OK" if root is not None else "no pasó del login (clave incorrecta?)"

def nodos(root):
    out = []
    for n in root.iter("node"):
        t = (n.get("text") or "").strip()
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", n.get("bounds",""))
        if t and m:
            x1,y1,x2,y2 = map(int, m.groups())
            out.append((y1, x1, x2, y2, t))
    return sorted(out)

def tocar_texto(s, *candidatos, root=None):
    root = root if root is not None else volcar(s)
    if root is None: return False
    for n in root.iter("node"):
        t = ((n.get("text") or "") + "|" + (n.get("content-desc") or "")).lower()
        if any(c.lower() in t for c in candidatos):
            m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", n.get("bounds",""))
            if m:
                x1,y1,x2,y2 = map(int, m.groups())
                tap(s, ((x1+x2)//2, (y1+y2)//2)); return True
    return False

def limpiar_nombre(t):
    t = re.sub(r"\d{5,}[\d-]*\S*", " ", t)
    t = re.sub(TIPOS, " ", t, flags=re.I)
    return re.sub(r"\s+", " ", t).strip()

def es_nombre(t):
    letras = sum(c.isalpha() for c in t)
    return letras >= 3 and letras/max(len(t),1) > 0.5

def es_codigo(t):
    limpio = re.sub(r"[-\s]", "", t)
    return len(limpio) >= 6 and sum(c.isdigit() for c in limpio)/len(limpio) > 0.6

def abrir_detalle(s, root=None):
    root = root if root is not None else volcar(s)
    if root is None: return False
    cands = []
    for n in root.iter("node"):
        if n.get("clickable") != "true": continue
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", n.get("bounds",""))
        if not m: continue
        x1,y1,x2,y2 = map(int, m.groups())
        if 220 < y1 < 400 and x1 > 500: cands.append(((x1+x2)//2, (y1+y2)//2))
    cands.append(CHEVRON)
    for c in cands:
        tap(s, c)
        if esperar(s, "Detalle de cuenta", timeout=4) is not None: return True
    obj = next(((x1,y1,x2,y2) for y1,x1,x2,y2,t in nodos(root) if "CA $" in t or "CA$" in t), None)
    if obj:
        tap(s, ((obj[0]+obj[2])//2, (obj[1]+obj[3])//2))
        return esperar(s, "Detalle de cuenta", timeout=4) is not None
    return False

def atras_app(s, root=None):
    root = root if root is not None else volcar(s)
    if root is not None:
        cands = []
        for n in root.iter("node"):
            if n.get("clickable") != "true": continue
            m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", n.get("bounds",""))
            if not m: continue
            x1,y1,x2,y2 = map(int, m.groups())
            if y1 < 190 and x2 < 320:
                d = ((n.get("content-desc") or "") + (n.get("text") or "")).lower()
                cands.append((0 if any(k in d for k in ("atr","back","volver","regres")) else 1, (x1+x2)//2, (y1+y2)//2))
        if cands:
            _, cx, cy = sorted(cands)[0]
            tap(s, (cx, cy)); return True
    tap(s, FLECHA); return False

def parse_home(root):
    ns = nodos(root)
    saludo = next(((y,x1) for y,x1,_,_,t in ns if t == "Hola"), None)
    nombre = ""
    if saludo:
        y0, x0 = saludo
        cand = [(y,t) for y,x1,_,_,t in ns if 0 < y-y0 < 90 and abs(x1-x0) < 220 and es_nombre(t)]
        if cand: nombre = sorted(cand)[0][1]
    cuenta = next((t for _,_,_,_,t in ns if "CA $" in t), None)
    saldo = None
    if cuenta:
        yc = next(y for y,_,_,_,t in ns if t == cuenta)
        cand = [(y,t) for y,x1,_,_,t in ns if yc-150 < y < yc and MONTO.match(t) and x1 < 430]
        if cand: saldo = sorted(cand)[-1][1]
    if not saldo:
        cand = [(y,t) for y,x1,_,_,t in ns if y < 520 and MONTO.match(t) and x1 < 430]
        if cand: saldo = sorted(cand)[0][1]
    acciones = [(x1,y1,x2,y2,t) for y1,x1,x2,y2,t in ns if t in ACCIONES]
    return nombre, saldo, cuenta, acciones

def destapar(s, root=None):
    root = root if root is not None else volcar(s)
    if root is None: return
    for n in root.iter("node"):
        if n.get("clickable") != "true": continue
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", n.get("bounds",""))
        if not m: continue
        x1,y1,x2,y2 = map(int, m.groups())
        if 235 < y1 < 330 and 280 < x1 < 430:
            tap(s, ((x1+x2)//2, (y1+y2)//2)); return
    tap(s, OJO_CARD)

def parse(root, ymin=420):
    ns = nodos(root)
    saldo = next((t for y,_,_,_,t in ns if y < 400 and MONTO.match(t)), None)
    cuenta = next((t for _,_,_,_,t in ns if "CA $" in t), None)
    filas, vistos = [], set()
    for y,x1,x2,y2,t in ns:
        if y < ymin or not MONTO.match(t) or x1 < 400: continue
        banda = [(yy,xx,tt) for yy,xx,_,_,tt in ns if abs(yy-y) < 150]
        nombres = [tt for yy,xx,tt in banda if xx < 400 and tt.upper() not in NOISE
                   and not es_codigo(tt) and es_nombre(tt)]
        nombre = limpiar_nombre(" ".join(nombres))
        fecha = next((tt for _,_,tt in banda if FECHA.match(tt)), "")
        k = (t, fecha, nombre)
        if k in vistos: continue
        vistos.add(k)
        filas.append({"nombre": nombre, "monto": t.strip(), "fecha": fecha})
    return saldo, cuenta, filas

def recolectar(s, filas, vistos, root=None, paginas=25):
    for _ in range(paginas):
        if root is None: break
        if "Estos son" in txt(root): break
        adb(s,"shell","input","swipe","360","1400","360","420","220")
        time.sleep(0.55)
        root = volcar(s)
        if root is None: break
        _, _, nuevas = parse(root, ymin=180)
        for f in nuevas:
            k = (f["monto"], f["fecha"], f["nombre"])
            if k in vistos: continue
            vistos.add(k); filas.append(f)
    return filas

def entrar(s):
    root = volcar(s)
    if root is None: return "sin volcado", None, None, []
    t = txt(root)
    if "Iniciar sesión" in t: return "está en el login", None, None, []
    if "Detalle de cuenta" in t and "CBU" not in t:
        atras_app(s, root); root = esperar(s, "Ver todos", timeout=6)
    elif "CA $" in t or "CA$" in t:
        if not abrir_detalle(s, root): return "no pude abrir el detalle", None, None, []
        root = esperar(s, "Ver todos", timeout=6)
    else:
        tocar_texto(s, "Inicio", root=root); root = esperar(s, "Hola", "CA $", timeout=6)
        if root is None or not abrir_detalle(s, root): return "no pude abrir el detalle", None, None, []
        root = esperar(s, "Ver todos", timeout=6)
    if root is None: return "no llegué al detalle", None, None, []
tocar_texto(s, "Ver todos", root=root)
    root = esperar_hasta(s, lambda r: "MOVIMIENTOS" in txt(r) and "CBU" not in txt(r), timeout=8) or volcar(s)
    if root is None: return "sin volcado", None, None, []
    saldo, cuenta, filas = parse(root)
    vistas = set((f["monto"], f["fecha"], f["nombre"]) for f in filas)
    filas = recolectar(s, filas, vistas)
    return "ok", saldo, cuenta, filas
tocar_texto(s, "Ver todos", root=root)
    root = esperar_hasta(s, lambda r: "MOVIMIENTOS" in txt(r) and "CBU" not in txt(r), timeout=5) or volcar(s)
    if root is None: return "sin volcado", None, None, []
    saldo, cuenta, filas = parse(root)
    vistas = set((f["monto"], f["fecha"], f["nombre"]) for f in filas)
    filas = recolectar(s, filas, vistas, root)
    return "ok", saldo, cuenta, filas

class App(tk.Tk):
    def __init__(self, serial="", auto=False, clave_fija=""):
        super().__init__(); self.title("Buepp"); self.geometry("680x780")
        self.ocupado = False; self.vistos = set(); self.serial = serial
        self.clave_fija = clave_fija
        self.crudo = tk.BooleanVar(master=self, value=False)

        self.form = ttk.Frame(self, padding=10)
        if ES_ADMIN:
            self.form.pack(fill="x")
            ttk.Label(self.form, text="Guardado").grid(row=0, column=0, sticky="w")
            self.sel = ttk.Combobox(self.form, state="readonly", width=30)
            self.sel.grid(row=0, column=1, sticky="w")
            self.sel.bind("<<ComboboxSelected>>", self.elegir)
            ttk.Label(self.form, text="Serial").grid(row=1, column=0, sticky="w")
            self.s = ttk.Entry(self.form, width=22); self.s.grid(row=1, column=1, sticky="w")
            ttk.Label(self.form, text="Usuario").grid(row=2, column=0, sticky="w")
            self.u = ttk.Entry(self.form, width=40); self.u.grid(row=2, column=1, sticky="w")
            ttk.Label(self.form, text="Clave").grid(row=3, column=0, sticky="w")
            self.p = ttk.Entry(self.form, width=40, show="*"); self.p.grid(row=3, column=1, sticky="w")
            b = ttk.Frame(self.form); b.grid(row=4, column=1, sticky="w", pady=6)
            ttk.Button(b, text="Guardar datos", command=self.guardar_creds).pack(side="left")
            ttk.Checkbutton(b, text="Crudo", variable=self.crudo).pack(side="left", padx=8)
            self.recargar_sel()
        else:
            self.s = tk.Entry(self); self.u = tk.Entry(self); self.p = tk.Entry(self)

        b2 = ttk.Frame(self, padding=10); b2.pack(fill="x")
        ttk.Button(b2, text="Abrir cuenta", command=self.abrir).pack(side="left")
        ttk.Button(b2, text="Ver movimientos", command=self.ver_mov).pack(side="left", padx=4)
        ttk.Button(b2, text="Volver", command=self.volver).pack(side="left", padx=4)

        self.acciones = ttk.Frame(self, padding=(10, 0)); self.acciones.pack(fill="x")
        self.out = tk.Text(self, wrap="word", height=26, bg="#ffffff", fg="#111827",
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
        self._acciones = []
        if serial:
            self.s.insert(0, serial)
            self.cargar()
            if auto: self.after(600, self.abrir)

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

    def leer_creds(self):
        try: return json.load(open(CREDS))
        except Exception: return {}

    def recargar_sel(self): self.sel["values"] = sorted(self.leer_creds().keys())

    def clave(self, v=None):
        if self.clave_fija: return self.clave_fija
        v = (v if v is not None else self.s.get()).strip()
        if ":" in v:
            p = adb(v, "shell", "getprop", "ro.serialno", t=6)
            c = (p.stdout or "").strip()
            if re.fullmatch(r"[A-Za-z0-9._-]{6,24}", c): return c
        return v

    def elegir(self, _e=None):
        c = self.leer_creds().get(self.sel.get())
        if not c: return
        self.s.delete(0,"end"); self.s.insert(0, self.sel.get())
        self.u.delete(0,"end"); self.u.insert(0, c.get("user",""))
        self.p.delete(0,"end"); self.p.insert(0, c.get("pass",""))

    def cargar(self):
        c = self.leer_creds().get(self.clave())
        if c:
            self.u.delete(0,"end"); self.u.insert(0, c.get("user",""))
            self.p.delete(0,"end"); self.p.insert(0, c.get("pass",""))

    def guardar_creds(self):
        serial = self.clave()
        if not serial: return self.log("falta el serial")
        d = self.leer_creds()
        d[serial] = {"user": self.u.get(), "pass": self.p.get()}
        json.dump(d, open(CREDS,"w"), indent=1); os.chmod(CREDS, 0o640)
        self.recargar_sel(); self.log("datos guardados para " + serial)

    def chips(self, acciones, s):
        for w in self.acciones.winfo_children(): w.destroy()
        self._acciones = acciones
        for x1,y1,x2,y2,t in acciones:
            if not ES_ADMIN and t == "Transferir": continue
            c = ((x1+x2)//2, (y1+y2)//2)
            ttk.Button(self.acciones, text=t, command=lambda c=c: tap(s, c)).pack(side="left", padx=2, pady=2)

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
            self.out.insert("end", ("● " if nuevo else "") + "Movimiento\n", "tipo")
            self.out.insert("end", f["nombre"] + "\t", "linea")
            self.out.insert("end", f["monto"] + "\n", "verde" if f["monto"].startswith("+") else "rojo")
            self.out.insert("end", "\t" + f["fecha"] + "\n\n", "fecha")
        self.out.see("end")

    def abrir(self):
        s = endpoint_de(self.s.get().strip()); clave = self.clave()
        u, p = self.u.get(), self.p.get(); self.limpiar()
        def tarea():
            if not u or not p: return self.log("sin credenciales guardadas para " + clave)
            root = volcar(s)
            if root is None: return self.log("sin volcado")
            if "Iniciar sesión" in txt(root):
                r = login(s,u,p)
                if r != "login OK": return self.log(r)
                root = volcar(s)
            if root is None or "Hola" not in txt(root):
                tocar_texto(s, "Inicio", root=root)
                root = esperar(s, "Hola", timeout=6)
            if root is None: return self.log("no estoy en el inicio")
            nombre, saldo, cuenta, acciones = parse_home(root)
            if not saldo and "•" in txt(root):
                destapar(s, root); root = esperar(s, "CA $", timeout=4) or volcar(s)
                if root is not None: nombre, saldo, cuenta, acciones = parse_home(root)
            self.after(0, self._pintar_home, nombre, saldo, cuenta)
            self.after(0, self.chips, acciones, s)
        self.correr(tarea)

    def ver_mov(self):
        s = endpoint_de(self.s.get().strip()); self.limpiar()
        def tarea():
            r, saldo, cuenta, filas = entrar(s)
            self.log(r)
            if r == "ok": self.after(0, self._pintar, saldo, cuenta, filas, True)
        self.correr(tarea)

    def volver(self):
        s = endpoint_de(self.s.get().strip())
        self.correr(lambda: atras_app(s))

if __name__ == "__main__":
    serial = clave = ""
    auto = "--auto" in sys.argv
    if "--serial" in sys.argv:
        serial = sys.argv[sys.argv.index("--serial") + 1]
    if "--clave" in sys.argv:
        clave = sys.argv[sys.argv.index("--clave") + 1]
    App(serial, auto, clave).mainloop()
