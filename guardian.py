#!/usr/bin/env python3
# guardian.py - vigia de bloqueos: keyguard del telefono y claves de apps.
# Lee por accesibilidad (atraviesa FLAG_SECURE) y acciona con input.
import itertools, json, os, re, shlex, sqlite3, subprocess, sys, time
import xml.etree.ElementTree as ET
import tkinter as tk
from tkinter import ttk
from threading import Thread
from concurrent.futures import ThreadPoolExecutor

BASE = "/var/lib/golden-phone-panel"
DB = BASE + "/phones.sqlite3"
CLAVES = BASE + "/bloqueos.json"
SONDA = 8.0
REFRESCO_DUMP = 8.0
_CONT = itertools.count()

APPS = {
    "mp": {"pkg": "com.mercadopago", "nombre": "Mercado Pago",
           "geo": (0.22, 0.55, 0.78, 0.77),
           "marca": ("ingresá tu clave", "ingresa tu clave", "clave de seguridad",
                     "olvidé mi clave", "olvide mi clave", "tu clave", "clave de 6",
                     "clave de 4", "dibujá tu patrón", "dibuja tu patron",
                     "dibuje su patrón", "dibuje su patron",
                     "desbloqueá con pin", "desbloquea con pin",
                     "pin o patrón", "pin o patron")},
    "brubank": {"pkg": "com.brubank", "nombre": "Brubank",
                "marca": ("ingresá tu pin", "ingresa tu pin", "tu pin", "pin de seguridad",
                          "código de seguridad", "codigo de seguridad", "olvidaste tu pin",
                          "cerrar sesión", "cerrar sesion", "borrar")},
    "astropay": {"pkg": "com.astropay", "nombre": "AstroPay",
                 "marca": ("ingresa tu pin", "ingresá tu pin", "tu pin", "pin de seguridad",
                           "contraseña", "password", "clave de acceso",
                           "cerrar sesión", "cerrar sesion")},
}
FUERTES = ("desbloqueá con pin", "desbloquea con pin", "pin o patrón", "pin o patron",
           "ingresá tu clave", "ingresa tu clave", "ingresá tu pin", "ingresa tu pin",
           "dibujá tu patrón", "dibuja tu patron", "dibuje su patrón", "dibuje su patron",
           "clave de seguridad", "pin de seguridad", "código de seguridad",
           "codigo de seguridad", "cerrar sesión", "cerrar sesion")
CLAVE_USAR = ("usar clave", "usar pin", "otra opción", "otra opcion",
              "ingresar clave", "ingresar pin", "usar contraseña")
CLAVE_CONFIRMAR = ("confirmar", "aceptar", "continuar", "ingresar", "listo", "check")

# ---------------------------------------------------------------- adb

def adb(s, *a, t=12):
    cmd = ["adb"] + (["-s", s] if s else []) + list(a)
    return subprocess.run(cmd, text=True, capture_output=True, timeout=t)

def adb_seg(s, *a, t=12):
    try:
        return adb(s, *a, t=t)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess([], 1, "", "timeout")
    except FileNotFoundError:
        return subprocess.CompletedProcess([], 127, "", "falta adb")

def txt(root):
    return ET.tostring(root, encoding="unicode") if root is not None else ""

def ruta_tmp():
    return "/data/local/tmp/ui-%d-%d.xml" % (os.getpid(), next(_CONT))

def endpoint_de(serial):
    try:
        out = adb(None, "devices", t=10).stdout
    except subprocess.TimeoutExpired:
        return serial
    for linea in out.splitlines()[1:]:
        bits = linea.split()
        if len(bits) < 2 or bits[1] != "device":
            continue
        ep = bits[0]
        if ep == serial:
            return ep
        if ":" in ep:
            p = adb_seg(ep, "shell", "getprop", "ro.serialno", t=5)
            if (p.stdout or "").strip() == serial:
                return ep
    return serial

def volcar(s):
    """Volcado con ruta propia por llamada; borra el archivo al leerlo."""
    for _ in range(2):
        ruta = ruta_tmp()
        try:
            p = adb(s, "shell", "uiautomator", "dump", ruta, t=8)
        except subprocess.TimeoutExpired:
            continue
        if "dumped" in (p.stdout + p.stderr).lower():
            q = adb_seg(s, "exec-out", "cat", ruta)
            if q.returncode == 0 and (q.stdout or "").strip():
                adb_seg(s, "shell", "rm", "-f", ruta, t=6)
                try:
                    return ET.fromstring(q.stdout)
                except ET.ParseError:
                    return None
        time.sleep(0.3)
    return None

def pantalla(s):
    m = re.search(r"(\d+)x(\d+)", (adb_seg(s, "shell", "wm", "size").stdout or ""))
    return (int(m.group(1)), int(m.group(2))) if m else (1080, 2400)

def alto(root):
    for n in root.iter("node"):
        m = re.match(r"\[\d+,\d+\]\[\d+,(\d+)\]", n.get("bounds", ""))
        if m:
            return int(m.group(1))
    return 2400

def tap(s, xy):
    adb_seg(s, "shell", "input", "tap", str(xy[0]), str(xy[1]))

def toca_lote(s, pts, espera=0.05):
    if not pts:
        return
    partes = []
    for p in pts:
        partes.append("input tap %d %d" % (p[0], p[1]))
        if espera:
            partes.append("sleep %.3f" % espera)
    adb_seg(s, "shell", " ; ".join(partes), t=40)

def tecla(s, *k):
    adb_seg(s, "shell", "input", "keyevent", *k)

def despertar(s):
    tecla(s, "224")

def deslizar(s, arriba=True):
    w, h = pantalla(s)
    if arriba:
        adb_seg(s, "shell", "input", "swipe", str(w // 2), str(int(h * 0.82)),
                str(w // 2), str(int(h * 0.28)), "160")
    else:
        adb_seg(s, "shell", "input", "swipe", str(w // 2), str(int(h * 0.28)),
                str(w // 2), str(int(h * 0.82)), "160")

# ---------------------------------------------------------------- lectura

def nodos(root):
    out = []
    if root is None:
        return out
    for n in root.iter("node"):
        m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", n.get("bounds", ""))
        if not m:
            continue
        x1, y1, x2, y2 = map(int, m.groups())
        out.append({"x1": x1, "y1": y1, "x2": x2, "y2": y2,
                    "cls": n.get("class", ""), "rid": n.get("resource-id", ""),
                    "txt": (n.get("text") or "").strip(),
                    "desc": (n.get("content-desc") or "").strip(),
                    "pwd": n.get("password", "")})
    return out

def centro(n):
    return ((n["x1"] + n["x2"]) // 2, (n["y1"] + n["y2"]) // 2)

def foco(s):
    o = adb_seg(s, "shell", "dumpsys window | grep -m1 mCurrentFocus").stdout or ""
    m = re.search(r"([a-zA-Z0-9_.]+)/", o)
    return m.group(1) if m else ""

def app_por_paquete(paquete):
    for k, a in APPS.items():
        if (paquete or "").startswith(a["pkg"]):
            return k
    return None

def paquete_raiz(root):
    if root is None:
        return ""
    if root.get("package"):
        return root.get("package")
    for n in root.iter("node"):
        if n.get("package"):
            return n.get("package")
    return ""

def nombre_app(k):
    a = APPS.get(k)
    return a["nombre"] if a else (k or "app")

def estado(s):
    o = adb_seg(s, "shell",
                "dumpsys power | grep -m1 mWakefulness= ; "
                "dumpsys window policy | grep -Ei 'showing=|occluded=|mShowingLockscreen|mDreamingLockscreen'",
                t=14)
    if o.returncode != 0 and not o.stdout:
        if (adb_seg(s, "get-state", t=6).stdout or "").strip() != "device":
            return "sin-adb", "ADB no lo ve"
    salida = o.stdout or ""
    m = re.search(r"mWakefulness=(\w+)", salida)
    if m and m.group(1) in ("Asleep", "Dozing"):
        return "apagado", "pantalla apagada"
    bloqueado = bool(re.search(r"(showing|mShowingLockscreen|mDreamingLockscreen)=(true|1)", salida))
    oculto = bool(re.search(r"occluded=(true|1)", salida))
    if not bloqueado:
        return "libre", "sin bloqueo"
    if oculto:
        return "tapado", "app encima del bloqueo"
    return "bloqueado", "bloqueo activo"

def tipo_bloqueo(root):
    if root is None:
        return "?", "sin lectura", None, None
    t = txt(root).lower()
    extra = ""
    intentos = re.search(r"(\d+)\s*(intentos|attempts|tries)", t)
    if intentos:
        extra = " · %s intentos" % intentos.group(1)
    if "incorrect" in t or "intenta de nuevo" in t or "try again" in t:
        extra += " · falló"
    campo = None
    for n in nodos(root):
        if any(k in n["rid"].lower() for k in ("pin_entry", "password_entry")) or \
           (n["cls"] == "android.widget.EditText" and n["pwd"] == "true"):
            campo = n
            break
    patron = None
    for n in nodos(root):
        r = n["rid"].lower()
        if "lockpattern" in r or ("pattern" in r and n["x2"] > n["x1"]):
            patron = (n["x1"], n["y1"], n["x2"], n["y2"])
            break
    if patron:
        return "patron", "patrón" + extra, campo, patron
    if campo and campo["pwd"] == "true" and "pin" not in campo["rid"].lower():
        return "clave", "contraseña" + extra, campo, None
    if campo or "keypad_0" in t or "keypad_1" in t or "pin" in t:
        return "pin", "PIN" + extra, campo, None
    if "emergency" in t or "emergencia" in t:
        return "?", "teclado sin campo" + extra, None, None
    return "?", "solo deslizar" + extra, None, None

def leer_texto(root):
    lineas = []
    for n in nodos(root):
        etiqueta = n["txt"] or n["desc"]
        if not etiqueta and "EditText" not in n["cls"]:
            continue
        marca = "[%d,%d %dx%d]" % (n["x1"], n["y1"], n["x2"] - n["x1"], n["y2"] - n["y1"])
        rid = (" " + n["rid"].split("/")[-1]) if n["rid"] else ""
        lineas.append("%s %s%s  %s" % (marca, n["cls"].split(".")[-1], rid, etiqueta))
    return "\n".join(lineas) or "(árbol vacío)"

# ---------------------------------------------------------------- patron

def geo_patron(s, bounds):
    if bounds:
        return bounds
    w, h = pantalla(s)
    return (int(w * 0.17), int(h * 0.24), int(w * 0.83), int(h * 0.50))

def enviar_patron(s, idx, bounds=None, modo="evento"):
    if len(idx) < 2:
        return "el patrón necesita al menos 2 puntos"
    x1, y1, x2, y2 = geo_patron(s, bounds)
    c = (x2 - x1) / 3.0
    pts = [(int(x1 + c * (i % 3 + 0.5)), int(y1 + c * (i // 3 + 0.5))) for i in idx]
    if modo == "swipe":
        partes = []
        for a, b in zip(pts, pts[1:]):
            partes.append("input swipe %d %d %d %d 110" % (a[0], a[1], b[0], b[1]))
            partes.append("sleep 0.04")
        adb_seg(s, "shell", " ; ".join(partes), t=30)
    else:
        partes = ["input motionevent DOWN %d %d" % pts[0]]
        for p in pts[1:]:
            partes.append("sleep 0.05; input motionevent MOVE %d %d" % p)
        partes.append("sleep 0.05; input motionevent UP %d %d" % pts[-1])
        adb_seg(s, "shell", " ; ".join(partes), t=25)
    return "patrón enviado (%s)" % ",".join(str(i + 1) for i in idx)

def enviar_pin(s, pin, enter=True, campo=None):
    if campo is None:
        despertar(s)
        time.sleep(0.15)
        root = volcar(s)
        t = txt(root).lower()
        if not any(k in t for k in ("pin_entry", "password_entry", "keypad_", "edittext")):
            deslizar(s)
            time.sleep(0.45)
            root = volcar(s)
        for n in nodos(root):
            if "pin_entry" in n["rid"].lower() or "password_entry" in n["rid"].lower() \
               or n["cls"] == "android.widget.EditText":
                campo = n
                break
    if campo:
        tap(s, centro(campo))
        time.sleep(0.1)
    adb_seg(s, "shell", "input", "text", shlex.quote(pin))
    if enter:
        time.sleep(0.35)
        ok = None
        for n in nodos(volcar(s)):
            d = (n["desc"] + " " + n["txt"]).lower()
            if any(k in d for k in ("enter", "intro", "listo", "aceptar", "check", "desbloquear", "ok")):
                ok = n
                break
        if ok:
            tap(s, centro(ok))
        else:
            tecla(s, "66")
    return "PIN enviado"

def borrar_digitos(s, n=1):
    tecla(s, *(["67"] * n))
    return "borrados %d" % n

# ---------------------------------------------------------------- apps

def botones_digito(root):
    d = {}
    if root is None:
        return d
    piso = alto(root) * 0.25
    for n in nodos(root):
        et = (n["txt"] or n["desc"]).strip()
        if len(et) == 1 and et.isdigit() and et not in d and n["y1"] > piso:
            d[et] = centro(n)
    return d

def rejilla_de(root):
    if root is None:
        return None
    piso = alto(root) * 0.2
    cands = []
    for n in nodos(root):
        w, h = n["x2"] - n["x1"], n["y2"] - n["y1"]
        if n["y1"] < piso or not (18 <= w <= 260 and 18 <= h <= 260):
            continue
        if abs(w - h) > max(w, h) * 0.4:
            continue
        if (n["txt"] or "").strip().isdigit() and len(n["txt"].strip()) == 1:
            continue
        cands.append(n)
    if len(cands) < 9:
        return None
    cands.sort(key=lambda n: (n["y1"], n["x1"]))
    filas, actual = [], []
    for n in cands:
        if not actual or abs(n["y1"] - actual[0]["y1"]) < 45:
            actual.append(n)
        else:
            filas.append(sorted(actual, key=lambda x: x["x1"]))
            actual = [n]
    if actual:
        filas.append(sorted(actual, key=lambda x: x["x1"]))
    filas = [f for f in filas if len(f) >= 3][:3]
    if len(filas) < 3:
        return None
    nueve = [f[0] for f in filas] + [f[1] for f in filas] + [f[2] for f in filas]
    xs = [n["x1"] for n in nueve]
    ys = [n["y1"] for n in nueve]
    if max(xs) - min(xs) < 60 or max(ys) - min(ys) < 60:
        return None
    return (min(xs), min(ys), max(n["x2"] for n in nueve), max(n["y2"] for n in nueve))

def es_bloqueo_app(root, paquete=None):
    if root is None:
        return None
    app = app_por_paquete(paquete_raiz(root)) or app_por_paquete(paquete)
    if not app:
        return None
    t = txt(root).lower()
    if any(k in t for k in APPS[app]["marca"]):
        return app
    if any(k in t for k in FUERTES):
        return app
    if len(botones_digito(root)) >= 6:
        return app
    if rejilla_de(root):
        return app
    return None

def usar_clave(s, root):
    for n in nodos(root):
        d = (n["txt"] + " " + n["desc"]).lower()
        if any(k in d for k in CLAVE_USAR):
            tap(s, centro(n))
            time.sleep(0.5)
            return True
    return False

def confirmar(s, root):
    for n in nodos(root):
        d = (n["txt"] + " " + n["desc"]).lower()
        if any(k in d for k in CLAVE_CONFIRMAR):
            tap(s, centro(n))
            return True
    return False

def enviar_clave_app(s, app, valor, tipo="pin", rejilla=None, espera=0.05):
    if not app:
        return "elegí la app"
    root = volcar(s)
    if root is None:
        return "sin volcado de pantalla; reintentá"
    if not (app_por_paquete(paquete_raiz(root)) or app_por_paquete(foco(s))):
        return "la pantalla no es de %s" % nombre_app(app)
    if tipo == "patron":
        b = rejilla_de(root) or (tuple(rejilla) if rejilla else None)
        if not b:
            return "faltan los valores de la grilla; usá Estimar"
        idx = [int(c) for c in valor if c.isdigit()]
        r = enviar_patron(s, idx, b, "evento")
        time.sleep(0.7)
        if es_bloqueo_app(volcar(s), foco(s)):
            r += " | reintento por tramos"
            enviar_patron(s, idx, b, "swipe")
        return r
    if usar_clave(s, root):
        root = volcar(s)
    campo = None
    for n in nodos(root):
        r = n["rid"].lower()
        if n["cls"] == "android.widget.EditText" or any(
                k in r for k in ("pin_entry", "pin_input", "pin_field", "et_pin", "input_pin")):
            campo = n
            break
    d = botones_digito(root)
    if campo:
        tap(s, centro(campo))
        time.sleep(0.12)
    if len(d) >= 8:
        toca_lote(s, [d[c] for c in valor if c in d], espera)
    elif campo and campo["cls"] == "android.widget.EditText":
        adb_seg(s, "shell", "input", "text", shlex.quote(valor))
    else:
        w, h = pantalla(s)
        cols, filas = (0.18, 0.5, 0.82), (0.62, 0.72, 0.82, 0.92)
        mapa = {"1": (0, 0), "2": (1, 0), "3": (2, 0), "4": (0, 1), "5": (1, 1),
                "6": (2, 1), "7": (0, 2), "8": (1, 2), "9": (2, 2), "0": (1, 3)}
        toca_lote(s, [(int(cols[mapa[c][0]] * w), int(filas[mapa[c][1]] * h))
                      for c in valor if c in mapa], espera)
    time.sleep(0.45)
    r = volcar(s)
    if es_bloqueo_app(r, foco(s)):
        confirmar(s, r)
    return "clave de %s enviada (%d) campo=%s digitos=%d" % (
        nombre_app(app), len(valor), "si" if campo else "no", len(d))

def abrir_app(s, app):
    a = APPS.get(app)
    pkg = a["pkg"] if a else app
    adb_seg(s, "shell", "monkey", "-p", pkg, "-c", "android.intent.category.LAUNCHER", "1")
    return "%s lanzado" % nombre_app(app)

# ---------------------------------------------------------------- secretos

def leer_claves():
    try:
        return json.load(open(CLAVES))
    except Exception:
        return {}

def clave_de(serial):
    v = leer_claves().get(serial)
    if isinstance(v, dict):
        return v
    if isinstance(v, str):
        return {"pin": v}
    return {}

def guardar_clave(serial, tipo, valor):
    d = leer_claves()
    e = d.get(serial) if isinstance(d.get(serial), dict) else {}
    e[tipo] = valor
    e["ts"] = int(time.time())
    d[serial] = e
    try:
        with open(CLAVES, "w") as f:
            json.dump(d, f, indent=1)
        os.chmod(CLAVES, 0o660)
    except OSError as ex:
        raise RuntimeError("no pude escribir %s: %s" % (CLAVES, ex))

def fichas():
    d = {}
    try:
        con = sqlite3.connect("file:%s?mode=ro" % DB, uri=True, timeout=3)
        for r in con.execute("select serial, alias, group_name from phones"):
            d[r[0]] = ((r[1] or "").strip(), (r[2] or "").strip())
        con.close()
    except Exception:
        pass
    return d

# ---------------------------------------------------------------- UI

COLOR = {"libre": "#15803d", "apagado": "#6b7280", "tapado": "#b45309",
         "bloqueado": "#b91c1c", "sin-adb": "#374151", "app-bloqueo": "#7c3aed"}

class Guardian(tk.Tk):
    def __init__(self, serial="", auto=False):
        super().__init__()
        self.title("Guardián · bloqueos")
        self.geometry("1180x780")
        self.serial = ""
        self.trazo = []
        self.trazo_app = []
        self.datos = {}
        self.memo = {}
        self.ultimo_dump = {}
        self.congelado = tk.BooleanVar(value=False)
        self.firma = None
        self.limpio = False
        self.auto = auto
        self.modo = tk.StringVar(value="evento")
        self.tipo_app = tk.StringVar(value="pin")
        self.espera = tk.DoubleVar(value=0.05)
        self.rej = [tk.StringVar() for _ in range(4)]
        self._build()
        if serial:
            self.serial = serial
            self.cargar_clave()
            if auto:
                self.after(700, self.desbloquear_guardado)
        Thread(target=self._bucle, daemon=True).start()

    def _build(self):
        est = ttk.Style(self)
        try:
            est.theme_use("clam")
        except tk.TclError:
            pass
        arriba = ttk.Frame(self, padding=(10, 8))
        arriba.pack(fill="x")
        ttk.Label(arriba, text="Celulares detectados").pack(side="left")
        self.filtro = tk.StringVar(value="todos")
        cb = ttk.Combobox(arriba, textvariable=self.filtro, width=16, state="readonly",
                          values=("todos", "bloqueados", "patrón", "PIN", "apps", "libres"))
        cb.pack(side="left", padx=8)
        cb.bind("<<ComboboxSelected>>", lambda e: self.pintar())
        ttk.Button(arriba, text="Releer todo", command=self.leer_todo).pack(side="right")
        ttk.Checkbutton(arriba, text="Congelar lista", variable=self.congelado).pack(side="right", padx=8)

        cuerpo = ttk.Frame(self)
        cuerpo.pack(fill="both", expand=True, padx=10, pady=(0, 8))

        izq = ttk.Frame(cuerpo)
        izq.pack(side="left", fill="both", expand=True)
        cols = ("titular", "grupo", "serial", "tipo", "estado", "detalle")
        self.arbol = ttk.Treeview(izq, columns=cols, show="headings", height=18)
        for c, t, w in (("titular", "Titular", 130), ("grupo", "Grupo", 70),
                        ("serial", "Serial", 150), ("tipo", "Bloqueo", 100),
                        ("estado", "Estado", 120), ("detalle", "Detalle", 240)):
            self.arbol.heading(c, text=t)
            self.arbol.column(c, width=w, anchor="w")
        for k, v in COLOR.items():
            self.arbol.tag_configure(k, foreground=v)
        self.arbol.bind("<<TreeviewSelect>>", self._elegir)
        self.arbol.bind("<Double-1>", lambda e: self.leer())
        sb = ttk.Scrollbar(izq, orient="vertical", command=self.arbol.yview)
        self.arbol.configure(yscrollcommand=sb.set)
        self.arbol.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")

        der = ttk.Frame(cuerpo, padding=(10, 0))
        der.pack(side="left", fill="y")
        self.lbl = ttk.Label(der, text="Sin equipo seleccionado", font=("Sans", 11, "bold"))
        self.lbl.pack(anchor="w")
        self.lbl2 = ttk.Label(der, text="", foreground="#6b7280")
        self.lbl2.pack(anchor="w", pady=(0, 6))

        f1 = ttk.Frame(der)
        f1.pack(fill="x")
        ttk.Button(f1, text="Despertar", command=lambda: self.correr(despertar)).pack(side="left")
        ttk.Button(f1, text="Deslizar", command=lambda: self.correr(deslizar)).pack(side="left", padx=4)
        ttk.Button(f1, text="Leer pantalla", command=self.leer).pack(side="left", padx=4)
        ttk.Button(der, text="Descartar bloqueo (wm)", command=self.descartar).pack(fill="x", pady=(6, 0))

        nb = ttk.Notebook(der)
        nb.pack(fill="both", expand=True, pady=8)

        tp = ttk.Frame(nb, padding=8)
        nb.add(tp, text="PIN del equipo")
        self.pin = tk.StringVar()
        self.entry_pin = ttk.Entry(tp, textvariable=self.pin, show="•", width=18, font=("Mono", 16))
        self.entry_pin.pack(fill="x")
        self.entry_pin.bind("<Return>", lambda e: self.enviar_pin(True))
        tec = ttk.Frame(tp)
        tec.pack(pady=6)
        for i, n in enumerate(("1", "2", "3", "4", "5", "6", "7", "8", "9", "0")):
            ttk.Button(tec, text=n, width=4,
                       command=lambda n=n: self.pin.set(self.pin.get() + n)
                       ).grid(row=i // 3, column=i % 3, padx=2, pady=2)
        f2 = ttk.Frame(tp)
        f2.pack(fill="x", pady=4)
        ttk.Button(f2, text="Enviar (Enter)", command=lambda: self.enviar_pin(True)).pack(side="left")
        ttk.Button(f2, text="Solo escribir", command=lambda: self.enviar_pin(False)).pack(side="left", padx=4)
        ttk.Button(f2, text="Borrar 1", command=lambda: self.correr(borrar_digitos, 1)).pack(side="left")
        ttk.Button(tp, text="Guardar PIN de este equipo", command=lambda: self.guardar("pin")).pack(fill="x")

        tt = ttk.Frame(nb, padding=8)
        nb.add(tt, text="Patrón")
        self.lienzo = tk.Canvas(tt, width=240, height=240, bg="#111827",
                                highlightthickness=0, cursor="hand2")
        self.lienzo.pack()
        self.lienzo.bind("<Button-1>", lambda e: self._tocar(e, self.lienzo, self.trazo))
        self.lienzo.bind("<B1-Motion>", lambda e: self._tocar(e, self.lienzo, self.trazo))
        f3 = ttk.Frame(tt)
        f3.pack(fill="x", pady=4)
        ttk.Button(f3, text="Enviar patrón", command=self.enviar_patron).pack(side="left")
        ttk.Button(f3, text="Limpiar", command=lambda: self.limpiar(self.trazo)).pack(side="left", padx=4)
        ttk.Button(tt, text="Guardar patrón de este equipo", command=lambda: self.guardar("patron")).pack(fill="x")
        for m, t in (("evento", "Gesto continuo (recomendado)"), ("swipe", "Tramos separados")):
            ttk.Radiobutton(tt, text=t, value=m, variable=self.modo).pack(anchor="w")

        ta = ttk.Frame(nb, padding=8)
        nb.add(ta, text="Clave de app")
        self.app_sel = tk.StringVar(value=APPS["mp"]["nombre"])
        self.sel_app = ttk.Combobox(ta, textvariable=self.app_sel, state="normal",
                                    width=24, values=[a["nombre"] for a in APPS.values()])
        self.sel_app.pack(fill="x")
        self.sel_app.bind("<<ComboboxSelected>>", lambda e: self.cargar_clave())

        fr = ttk.Frame(ta)
        fr.pack(fill="x", pady=4)
        for v, t in (("pin", "PIN"), ("patron", "Patrón")):
            ttk.Radiobutton(fr, text=t, value=v, variable=self.tipo_app,
                            command=self._cambio_tipo).pack(side="left", padx=(0, 8))

        self.zona = ttk.Frame(ta)
        self.zona.pack(fill="x")
        self.fa_pin = ttk.Frame(self.zona)
        self.clave_app = tk.StringVar()
        self.entry_app = ttk.Entry(self.fa_pin, textvariable=self.clave_app, show="•",
                                   width=18, font=("Mono", 16))
        self.entry_app.pack(fill="x")
        self.entry_app.bind("<Return>", lambda e: self.enviar_app())
        teca = ttk.Frame(self.fa_pin)
        teca.pack(pady=6)
        for i, n in enumerate(("1", "2", "3", "4", "5", "6", "7", "8", "9", "0")):
            ttk.Button(teca, text=n, width=4,
                       command=lambda n=n: self.clave_app.set(self.clave_app.get() + n)
                       ).grid(row=i // 3, column=i % 3, padx=2, pady=2)

        self.fa_pat = ttk.Frame(self.zona)
        self.lienzo_app = tk.Canvas(self.fa_pat, width=200, height=200, bg="#111827",
                                    highlightthickness=0, cursor="hand2")
        self.lienzo_app.pack()
        self.lienzo_app.bind("<Button-1>", lambda e: self._tocar(e, self.lienzo_app, self.trazo_app))
        self.lienzo_app.bind("<B1-Motion>", lambda e: self._tocar(e, self.lienzo_app, self.trazo_app))
        cg = ttk.Frame(self.fa_pat)
        cg.pack(fill="x", pady=3)
        for i, et in enumerate(("x1", "y1", "x2", "y2")):
            ttk.Label(cg, text=et).pack(side="left")
            ttk.Entry(cg, textvariable=self.rej[i], width=5).pack(side="left", padx=(0, 3))
        fg = ttk.Frame(self.fa_pat)
        fg.pack(fill="x", pady=2)
        ttk.Button(fg, text="Estimar", command=self.estimar).pack(side="left")
        ttk.Button(fg, text="Probar trazo 1-9", command=self.probar_trazo).pack(side="left", padx=4)
        ttk.Button(self.fa_pat, text="Calibrar grilla con la pantalla actual",
                   command=self.calibrar).pack(fill="x")

        f4 = ttk.Frame(ta)
        f4.pack(fill="x", pady=4)
        ttk.Button(f4, text="Enviar clave", command=self.enviar_app).pack(side="left")
        ttk.Button(f4, text="Limpiar", command=self.limpiar_app).pack(side="left", padx=4)
        ttk.Label(f4, text="espera").pack(side="left", padx=(8, 2))
        ttk.Spinbox(f4, from_=0.0, to=0.4, increment=0.01, width=5,
                    textvariable=self.espera).pack(side="left")
        ttk.Button(ta, text="Guardar clave de esta app", command=self.guardar_app).pack(fill="x")
        ttk.Button(ta, text="Abrir app en el equipo", command=self.abrir_app).pack(fill="x", pady=4)

        ttk.Button(der, text="Desbloquear con lo guardado",
                   command=self.desbloquear_guardado).pack(fill="x", pady=4)

        self.out = tk.Text(self, height=8, wrap="none", font=("Mono", 9),
                           bg="#0f172a", fg="#e5e7eb", relief="flat", padx=8, pady=6)
        self.out.pack(fill="x", padx=10, pady=(0, 10))
        self._dibujar()
        self._cambio_tipo()

    def log(self, t):
        self.out.insert("end", "%s  %s\n" % (time.strftime("%H:%M:%S"), t))
        self.out.see("end")

    def app_key(self):
        for k, a in APPS.items():
            if a["nombre"] == self.app_sel.get():
                return k
        return self.app_sel.get().strip() or "mp"

    def _cambio_tipo(self):
        if self.tipo_app.get() == "pin":
            self.fa_pat.pack_forget()
            self.fa_pin.pack(fill="x")
        else:
            self.fa_pin.pack_forget()
            self.fa_pat.pack(fill="x")
        if self.tipo_app.get() == "patron" and not any(v.get() for v in self.rej):
            self.estimar()

    def correr(self, fn, *a):
        s = self.serial
        if not s:
            return self.log("elegí un equipo primero")
        def t():
            try:
                self.after(0, self.log, fn(endpoint_de(s), *a))
            except Exception as e:
                self.after(0, self.log, "ERROR: %s" % e)
        Thread(target=t, daemon=True).start()

    def _elegir(self, _e=None):
        sel = self.arbol.selection()
        if not sel:
            return
        nuevo = sel[0]
        d = self.datos.get(nuevo, {})
        self.lbl.configure(text=d.get("alias") or nuevo)
        self.lbl2.configure(text="%s · %s" % (d.get("tipo", "?"), d.get("tdet", "")))
        if nuevo == self.serial:
            return
        self.serial = nuevo
        if d.get("app"):
            self.app_sel.set(nombre_app(d["app"]))
        self.cargar_clave()

    def pintar(self):
        f = self.filtro.get()
        filas = []
        for s, d in sorted(self.datos.items(), key=lambda x: x[1]["alias"] or x[0]):
            if f == "bloqueados" and d["estado"] not in ("bloqueado", "tapado", "apagado", "app-bloqueo"):
                continue
            if f == "patrón" and d["tipo"] != "patron":
                continue
            if f == "PIN" and d["tipo"] not in ("pin", "clave"):
                continue
            if f == "apps" and d["estado"] != "app-bloqueo":
                continue
            if f == "libres" and d["estado"] != "libre":
                continue
            filas.append((s, d))
        firma = (f, tuple((s, d["estado"], d["tipo"], d["tdet"] or d["det"], d["alias"], d["grupo"])
                          for s, d in filas))
        if firma == self.firma:
            return
        self.firma = firma
        sel = self.arbol.selection()
        self.arbol.delete(*self.arbol.get_children())
        for s, d in filas:
            self.arbol.insert("", "end", iid=s, tags=(d["estado"],),
                              values=(d["alias"], d["grupo"], s, d["tipo"],
                                      d["estado"], d["tdet"] or d["det"]))
        for s in sel:
            if self.arbol.exists(s):
                self.arbol.selection_set(s)

    def _bucle(self):
        while True:
            try:
                if not self.congelado.get():
                    self._barrido()
            except Exception:
                pass
            time.sleep(SONDA)

    def _sondear(self, ep, serial, fich):
        e, det = estado(ep)
        prev = self.memo.get(serial, {})
        tipo, tdet, campo, patron, app = "?", "", None, None, None
        cambio = prev.get("estado") != e
        if cambio or time.time() - self.ultimo_dump.get(serial, 0) > REFRESCO_DUMP:
            self.ultimo_dump[serial] = time.time()
            if e == "bloqueado":
                root = volcar(ep)
                if root is not None:
                    tipo, tdet, campo, patron = tipo_bloqueo(root)
                else:
                    tipo, tdet = prev.get("tipo", "?"), "sin lectura"
            elif e == "libre":
                pkg = foco(ep)
                k = app_por_paquete(pkg)
                if k:
                    root = volcar(ep)
                    if root is None or es_bloqueo_app(root, pkg):
                        e, det = "app-bloqueo", nombre_app(k)
                        tipo, tdet, app = k, "clave " + nombre_app(k), k
            elif e == "tapado":
                tipo, tdet = "-", "app encima"
        else:
            tipo = prev.get("tipo", "?")
            tdet = prev.get("tdet", "")
            campo, patron, app = prev.get("campo"), prev.get("patron"), prev.get("app")
        a, g = fich.get(serial, ("", ""))
        d = {"ep": ep, "estado": e, "det": det, "tipo": tipo, "tdet": tdet,
             "campo": campo, "patron": patron, "app": app, "alias": a, "grupo": g}
        self.memo[serial] = d
        return serial, d

    def _barrido(self):
        fich = fichas()
        out = adb_seg(None, "devices", "-l", t=10).stdout or ""
        pares = []
        for linea in out.splitlines()[1:]:
            bits = linea.split()
            if len(bits) < 2 or bits[1] != "device":
                continue
            ep = bits[0]
            serial = ep
            if ":" in ep:
                r = (adb_seg(ep, "shell", "getprop", "ro.serialno", t=5).stdout or "").strip()
                if r:
                    serial = r
            pares.append((ep, serial))
        if not self.limpio:
            self.limpio = True
            for ep, _ in pares:
                adb_seg(ep, "shell", "rm", "-f", "/data/local/tmp/ui-*.xml", t=6)
        nuevos = {}
        if pares:
            with ThreadPoolExecutor(max_workers=min(6, len(pares))) as ex:
                for serial, d in ex.map(lambda p: self._sondear(p[0], p[1], fich), pares):
                    nuevos[serial] = d
        self.datos = nuevos
        self.after(0, self.pintar)

    def leer_todo(self):
        for s in list(self.datos):
            self.ultimo_dump[s] = 0
        self.log("releyendo todos los equipos")
        def t():
            try:
                self._barrido()
            except Exception as e:
                self.after(0, self.log, "ERROR: %s" % e)
        Thread(target=t, daemon=True).start()

    def leer(self):
        s = self.serial
        if not s:
            return self.log("elegí un equipo primero")
        def t():
            root = volcar(endpoint_de(s))
            self.after(0, self.log, "--- lectura de %s ---" % s)
            if root is None:
                return self.after(0, self.log, "sin volcado")
            for l in leer_texto(root).splitlines():
                self.after(0, self.log, l)
            self.after(0, self.log, "grilla detectada: %s" % (rejilla_de(root),))
        Thread(target=t, daemon=True).start()

    def calibrar(self):
        s = self.serial
        if not s:
            return self.log("elegí un equipo primero")
        def t():
            root = volcar(endpoint_de(s))
            if root is None:
                return self.after(0, self.log, "sin volcado: revisá que la pantalla esté encendida")
            r = rejilla_de(root)
            if not r:
                return self.after(0, self.log, "la pantalla no expone los puntos (%d nodos); usá Estimar" % len(nodos(root)))
            for i, v in enumerate(r):
                self.after(0, self.rej[i].set, str(v))
            self.after(0, self.log, "grilla calibrada: %s" % (r,))
        Thread(target=t, daemon=True).start()

    def estimar(self):
        s, k = self.serial, self.app_key()
        w, h = pantalla(endpoint_de(s)) if s else (1080, 2400)
        fx1, fy1, fx2, fy2 = APPS.get(k, {}).get("geo", (0.17, 0.24, 0.83, 0.50))
        vals = (int(w * fx1), int(h * fy1), int(w * fx2), int(h * fy2))
        for i, v in enumerate(vals):
            self.rej[i].set(str(v))
        self.log("geometría estimada %s; ajustá con Probar trazo" % (vals,))

    def probar_trazo(self):
        s = self.serial
        if not s:
            return self.log("elegí un equipo primero")
        rej = [v.get().strip() for v in self.rej]
        if not all(x.isdigit() for x in rej):
            return self.log("faltan los cuatro valores de la grilla")
        b = tuple(int(x) for x in rej)
        def t():
            try:
                self.after(0, self.log, enviar_patron(endpoint_de(s), list(range(9)), b, "evento"))
            except Exception as e:
                self.after(0, self.log, "ERROR: %s" % e)
        Thread(target=t, daemon=True).start()

    def descartar(self):
        s = self.serial
        if not s:
            return self.log("elegí un equipo primero")
        self.correr(lambda ep: (adb_seg(ep, "shell", "wm", "dismiss-keyguard"),
                                "dismiss-keyguard enviado")[1])

    def enviar_pin(self, enter=True):
        s, v = self.serial, self.pin.get()
        if not s:
            return self.log("elegí un equipo primero")
        if not v:
            return self.log("PIN vacío")
        d = self.datos.get(s) or {}
        campo = d.get("campo") if d.get("estado") == "bloqueado" and d.get("tipo") in ("pin", "clave") else None
        def t():
            try:
                self.after(0, self.log, enviar_pin(endpoint_de(s), v, enter, campo))
            except Exception as e:
                self.after(0, self.log, "ERROR: %s" % e)
        Thread(target=t, daemon=True).start()

    def enviar_app(self):
        s, k = self.serial, self.app_key()
        tipo = self.tipo_app.get()
        valor = self.clave_app.get() if tipo == "pin" else "".join(str(i) for i in self.trazo_app)
        rej = [v.get().strip() for v in self.rej]
        rej = [int(x) for x in rej] if all(x.isdigit() for x in rej) else None
        if not s:
            return self.log("elegí un equipo primero")
        if not valor:
            return self.log("clave vacía")
        def t():
            try:
                self.after(0, self.log, "enviando %s (%d)..." % (k, len(valor)))
                self.after(0, self.log,
                           enviar_clave_app(endpoint_de(s), k, valor, tipo, rej, self.espera.get()))
            except Exception as e:
                self.after(0, self.log, "ERROR: %s" % e)
        Thread(target=t, daemon=True).start()

    def abrir_app(self):
        s, k = self.serial, self.app_key()
        if not s:
            return self.log("elegí un equipo primero")
        self.correr(abrir_app, k)

    def _idx(self, x, y, lado):
        paso = (lado - 40) / 2.0
        for i in range(9):
            cx, cy = 20 + paso * (i % 3), 20 + paso * (i // 3)
            if (x - cx) ** 2 + (y - cy) ** 2 <= (paso * 0.33) ** 2:
                return i
        return None

    def _tocar(self, ev, lienzo, trazo):
        i = self._idx(ev.x, ev.y, int(lienzo["width"]))
        if i is not None and i not in trazo:
            trazo.append(i)
            self._dibujar()

    def limpiar(self, trazo):
        trazo.clear()
        self._dibujar()

    def limpiar_app(self):
        self.trazo_app.clear()
        self.clave_app.set("")
        self._dibujar()

    def _dibujar(self):
        for lienzo, trazo in ((self.lienzo, self.trazo), (self.lienzo_app, self.trazo_app)):
            c = lienzo
            c.delete("all")
            lado = int(c["width"])
            paso = (lado - 40) / 2.0
            r = paso * 0.19
            for i in range(9):
                cx, cy = 20 + paso * (i % 3), 20 + paso * (i // 3)
                on = i in trazo
                c.create_oval(cx - r, cy - r, cx + r, cy + r,
                              fill="#1d4ed8" if on else "#1e293b",
                              outline="#3b82f6" if on else "#334155", width=2)
                c.create_text(cx, cy, text=str(i + 1), fill="#fff" if on else "#64748b")
            for a, b in zip(trazo, trazo[1:]):
                c.create_line(20 + paso * (a % 3), 20 + paso * (a // 3),
                              20 + paso * (b % 3), 20 + paso * (b // 3),
                              fill="#60a5fa", width=3)

    def enviar_patron(self):
        s = self.serial
        if not s:
            return self.log("elegí un equipo primero")
        if len(self.trazo) < 2:
            return self.log("dibujá al menos 2 puntos")
        idx = list(self.trazo)
        modo = self.modo.get()
        b = (self.datos.get(s) or {}).get("patron")
        def t():
            try:
                self.after(0, self.log, enviar_patron(endpoint_de(s), idx, b, modo))
            except Exception as e:
                self.after(0, self.log, "ERROR: %s" % e)
        Thread(target=t, daemon=True).start()

    def guardar(self, tipo):
        s = self.serial
        if not s:
            return self.log("elegí un equipo primero")
        valor = self.pin.get() if tipo == "pin" else "".join(str(i) for i in self.trazo)
        if not valor:
            return self.log("no hay nada que guardar")
        try:
            guardar_clave(s, tipo, valor)
            self.log("guardado %s para %s" % (tipo, s))
        except Exception as e:
            self.log("ERROR: %s" % e)

    def guardar_app(self):
        s, k = self.serial, self.app_key()
        if not s:
            return self.log("elegí un equipo primero")
        tipo = self.tipo_app.get()
        valor = self.clave_app.get() if tipo == "pin" else "".join(str(i) for i in self.trazo_app)
        if not valor:
            return self.log("no hay nada que guardar")
        try:
            guardar_clave(s, k, valor)
            guardar_clave(s, k + "_tipo", tipo)
            if tipo == "patron":
                rej = [v.get().strip() for v in self.rej]
                if all(x.isdigit() for x in rej):
                    guardar_clave(s, k + "_rejilla", [int(x) for x in rej])
            self.log("guardado %s (%s) para %s" % (k, tipo, s))
        except Exception as e:
            self.log("ERROR: %s" % e)

    def cargar_clave(self):
        d = clave_de(self.serial)
        self.pin.set(d.get("pin", ""))
        k = self.app_key()
        tipo = d.get(k + "_tipo", "pin")
        self.tipo_app.set(tipo)
        self.clave_app.set(d.get(k, ""))
        rej = d.get(k + "_rejilla") or []
        for i in range(4):
            self.rej[i].set(str(rej[i]) if i < len(rej) else "")
        self.trazo_app = [int(c) for c in d.get(k, "")] if tipo == "patron" else []
        self.trazo = [int(c) for c in d.get("patron", "") if c.isdigit()]
        self._cambio_tipo()
        self._dibujar()
        if d:
            self.log("hay guardado para %s: %s" % (self.serial, ", ".join(x for x in d if x != "ts")))

    def desbloquear_guardado(self):
        s = self.serial
        d = clave_de(s)
        if not s or not d:
            return self.log("no hay secreto guardado para este equipo")
        est = (self.datos.get(s) or {}).get("estado")
        app = (self.datos.get(s) or {}).get("app")
        if est == "app-bloqueo" and app and d.get(app):
            self.app_sel.set(nombre_app(app))
            self.cargar_clave()
            self.enviar_app()
        elif d.get("pin"):
            self.pin.set(d["pin"])
            self.enviar_pin(True)
        elif d.get("patron"):
            self.trazo = [int(c) for c in d["patron"] if c.isdigit()]
            self._dibujar()
            self.enviar_patron()
        else:
            self.log("no hay secreto aplicable para este estado")

if __name__ == "__main__":
    serial = ""
    auto = "--auto" in sys.argv
    if "--serial" in sys.argv:
        serial = sys.argv[sys.argv.index("--serial") + 1]
    Guardian(serial, auto).mainloop()
