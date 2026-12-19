#!/usr/bin/env python3
# guardian.py - vigia de bloqueos: keyguard del telefono y claves de apps.
# Lee por accesibilidad (atraviesa FLAG_SECURE) y acciona con input.
import json, os, re, shlex, sqlite3, subprocess, sys, time
import xml.etree.ElementTree as ET
import tkinter as tk
from tkinter import ttk
from threading import Thread

BASE = "/var/lib/golden-phone-panel"
DB = BASE + "/phones.sqlite3"
CLAVES = BASE + "/bloqueos.json"
RUTA_DEV = "/sdcard/ui-%d.xml" % os.getpid()
SONDA = 3.0
REFRESCO_DUMP = 4.0

# apps con pantalla de clave propia. "pkg" es prefijo de paquete.
APPS = {
    "mp": {"pkg": "com.mercadopago", "nombre": "Mercado Pago",
           "marca": ("ingresá tu clave", "ingresa tu clave", "clave de seguridad",
                     "olvidé mi clave", "olvide mi clave", "tu clave", "clave de 6",
                     "clave de 4")},
    "brubank": {"pkg": "com.brubank", "nombre": "Brubank",
                "marca": ("ingresá tu pin", "ingresa tu pin", "tu pin", "pin de seguridad",
                          "código de seguridad", "codigo de seguridad", "olvidaste tu pin")},
    "astropay": {"pkg": "com.astropay", "nombre": "AstroPay",
                 "marca": ("ingresa tu pin", "ingresá tu pin", "tu pin", "pin de seguridad",
                           "contraseña", "password", "clave de acceso")},
}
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
    for _ in range(2):
        try:
            p = adb(s, "shell", "uiautomator", "dump", "--compressed", RUTA_DEV, t=15)
        except subprocess.TimeoutExpired:
            continue
        if "dumped" in (p.stdout + p.stderr).lower():
            q = adb_seg(s, "exec-out", "cat", RUTA_DEV)
            if q.returncode == 0 and (q.stdout or "").strip():
                try:
                    return ET.fromstring(q.stdout)
                except ET.ParseError:
                    return None
        time.sleep(0.25)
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

def tecla(s, *k):
    adb_seg(s, "shell", "input", "keyevent", *k)

def despertar(s):
    tecla(s, "224")

def deslizar(s, arriba=True):
    w, h = pantalla(s)
    if arriba:
        adb_seg(s, "shell", "input", "swipe", str(w // 2), str(int(h * 0.82)),
                str(w // 2), str(int(h * 0.28)), "180")
    else:
        adb_seg(s, "shell", "input", "swipe", str(w // 2), str(int(h * 0.28)),
                str(w // 2), str(int(h * 0.82)), "180")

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

def estado(s):
    """(clase, detalle). clase: libre | apagado | tapado | bloqueado | sin-adb"""
    p = adb_seg(s, "shell", "dumpsys power | grep -m1 mWakefulness=", t=10)
    if p.returncode != 0 and not p.stdout:
        if (adb_seg(s, "get-state", t=6).stdout or "").strip() != "device":
            return "sin-adb", "ADB no lo ve"
    m = re.search(r"mWakefulness=(\w+)", p.stdout or "")
    if m and m.group(1) in ("Asleep", "Dozing"):
        return "apagado", "pantalla apagada"
    o = adb_seg(s, "shell",
                "dumpsys window policy | grep -Ei 'showing=|occluded=|mShowingLockscreen|mDreamingLockscreen'",
                t=12).stdout or ""
    bloqueado = bool(re.search(r"(showing|mShowingLockscreen|mDreamingLockscreen)=(true|1)", o))
    oculto = bool(re.search(r"occluded=(true|1)", o))
    if not bloqueado:
        return "libre", "sin bloqueo"
    if oculto:
        return "tapado", "app encima del bloqueo"
    return "bloqueado", "bloqueo activo"

def tipo_bloqueo(root):
    """(tipo, detalle, nodo_campo, bounds_patron)"""
    if root is None:
        return "?", "no pude leer la pantalla", None, None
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
    lado = int(min(w, h) * 0.6)
    return ((w - lado) // 2, int(h * 0.28), (w - lado) // 2 + lado, int(h * 0.28) + lado)

def enviar_patron(s, idx, bounds=None, modo="evento"):
    if len(idx) < 2:
        return "el patrón necesita al menos 2 puntos"
    x1, y1, x2, y2 = geo_patron(s, bounds)
    c = (x2 - x1) / 3.0
    pts = [(int(x1 + c * (i % 3 + 0.5)), int(y1 + c * (i // 3 + 0.5))) for i in idx]
    if modo == "swipe":
        for a, b in zip(pts, pts[1:]):
            adb_seg(s, "shell", "input", "swipe", str(a[0]), str(a[1]),
                    str(b[0]), str(b[1]), "120")
            time.sleep(0.04)
    else:
        partes = ["input motionevent DOWN %d %d" % pts[0]]
        for p in pts[1:]:
            partes.append("sleep 0.05; input motionevent MOVE %d %d" % p)
        partes.append("sleep 0.05; input motionevent UP %d %d" % pts[-1])
        adb_seg(s, "shell", " ; ".join(partes), t=25)
    return "patrón enviado (%s)" % ",".join(str(i + 1) for i in idx)

def enviar_pin(s, pin, enter=True):
    despertar(s)
    time.sleep(0.4)
    root = volcar(s)
    t = txt(root).lower()
    if not any(k in t for k in ("pin_entry", "password_entry", "keypad_", "edittext")):
        deslizar(s)
        time.sleep(0.6)
        root = volcar(s)
    campo = None
    for n in nodos(root):
        if "pin_entry" in n["rid"].lower() or "password_entry" in n["rid"].lower() \
           or n["cls"] == "android.widget.EditText":
            campo = n
            break
    if campo:
        tap(s, centro(campo))
        time.sleep(0.3)
    adb_seg(s, "shell", "input", "text", shlex.quote(pin))
    if enter:
        time.sleep(0.5)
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
    piso = alto(root) * 0.3
    for n in nodos(root):
        et = (n["txt"] or n["desc"]).strip()
        if len(et) == 1 and et.isdigit() and et not in d and n["y1"] > piso:
            d[et] = centro(n)
    return d

def es_bloqueo_app(root, paquete):
    app = app_por_paquete(paquete)
    if not app:
        return None
    t = txt(root).lower()
    if any(k in t for k in APPS[app]["marca"]):
        return app
    if len(botones_digito(root)) >= 6 and any(k in t for k in ("clave", "pin", "contraseña", "password")):
        return app
    return None

def usar_clave(s, root):
    for n in nodos(root):
        d = (n["txt"] + " " + n["desc"]).lower()
        if any(k in d for k in CLAVE_USAR):
            tap(s, centro(n))
            time.sleep(0.7)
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
    if not app_de(root, foco(s)):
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
    hecho = False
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
    return "clave de %s enviada (%d)" % (nombre_app(app), len(valor))

def abrir_app(s, app):
    a = APPS.get(app)
    if not a:
        return "app desconocida"
    adb_seg(s, "shell", "monkey", "-p", a["pkg"], "-c", "android.intent.category.LAUNCHER", "1")
    return "%s lanzado" % a["nombre"]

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
        self.geometry("1180x740")
        self.serial = ""
        self.trazo = []
        self.datos = {}
        self.ultimo_dump = {}
        self.auto = auto
        self.modo = tk.StringVar(value="evento")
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
        ttk.Button(arriba, text="Leer todo", command=self.leer_todo).pack(side="right")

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
        ttk.Entry(tp, textvariable=self.pin, show="•", width=18, font=("Mono", 16)).pack(fill="x")
        tec = ttk.Frame(tp)
        tec.pack(pady=6)
        for i, n in enumerate(("1", "2", "3", "4", "5", "6", "7", "8", "9", "0")):
            ttk.Button(tec, text=n, width=4,
                       command=lambda n=n: self.pin.set(self.pin.get() + n)
                       ).grid(row=i // 3, column=i % 3, padx=2, pady=2)
        f2 = ttk.Frame(tp)
        f2.pack(fill="x", pady=4)
        ttk.Button(f2, text="Escribir y Enter", command=self.enviar_pin).pack(side="left")
        ttk.Button(f2, text="Solo escribir", command=lambda: self.enviar_pin(False)).pack(side="left", padx=4)
        ttk.Button(f2, text="Borrar 1", command=lambda: self.correr(borrar_digitos, 1)).pack(side="left")
        ttk.Button(tp, text="Guardar PIN de este equipo", command=lambda: self.guardar("pin")).pack(fill="x")

        tt = ttk.Frame(nb, padding=8)
        nb.add(tt, text="Patrón")
        self.lienzo = tk.Canvas(tt, width=240, height=240, bg="#111827",
                                highlightthickness=0, cursor="hand2")
        self.lienzo.pack()
        self.lienzo.bind("<Button-1>", self._tocar)
        self.lienzo.bind("<B1-Motion>", self._arrastrar)
        f3 = ttk.Frame(tt)
        f3.pack(fill="x", pady=4)
        ttk.Button(f3, text="Enviar patrón", command=self.enviar_patron).pack(side="left")
        ttk.Button(f3, text="Limpiar", command=self.limpiar_trazo).pack(side="left", padx=4)
        ttk.Button(tt, text="Guardar patrón de este equipo", command=lambda: self.guardar("patron")).pack(fill="x")
        for m, t in (("evento", "Gesto continuo (recomendado)"), ("swipe", "Tramos separados")):
            ttk.Radiobutton(tt, text=t, value=m, variable=self.modo).pack(anchor="w")

        ta = ttk.Frame(nb, padding=8)
        nb.add(ta, text="Clave de app")
        self.app_sel = tk.StringVar(value=APPS["mp"]["nombre"])
        self.sel_app = ttk.Combobox(ta, textvariable=self.app_sel, state="readonly",
                                    width=24, values=[a["nombre"] for a in APPS.values()])
        self.sel_app.pack(fill="x")
        self.clave_app = tk.StringVar()
        ttk.Entry(ta, textvariable=self.clave_app, show="•", width=18,
                  font=("Mono", 16)).pack(fill="x", pady=4)
        teca = ttk.Frame(ta)
        teca.pack(pady=6)
        for i, n in enumerate(("1", "2", "3", "4", "5", "6", "7", "8", "9", "0")):
            ttk.Button(teca, text=n, width=4,
                       command=lambda n=n: self.clave_app.set(self.clave_app.get() + n)
                       ).grid(row=i // 3, column=i % 3, padx=2, pady=2)
        f4 = ttk.Frame(ta)
        f4.pack(fill="x", pady=4)
        ttk.Button(f4, text="Enviar clave", command=self.enviar_app).pack(side="left")
        ttk.Button(f4, text="Limpiar", command=lambda: self.clave_app.set("")).pack(side="left", padx=4)
        ttk.Button(ta, text="Guardar clave de esta app", command=lambda: self.guardar(self.app_key())).pack(fill="x")
        ttk.Button(ta, text="Abrir app en el equipo", command=self.abrir_app).pack(fill="x", pady=4)

        ttk.Button(der, text="Desbloquear con lo guardado",
                   command=self.desbloquear_guardado).pack(fill="x", pady=4)

        self.out = tk.Text(self, height=9, wrap="none", font=("Mono", 9),
                           bg="#0f172a", fg="#e5e7eb", relief="flat", padx=8, pady=6)
        self.out.pack(fill="x", padx=10, pady=(0, 10))
        self._dibujar()

    def log(self, t):
        self.out.insert("end", "%s  %s\n" % (time.strftime("%H:%M:%S"), t))
        self.out.see("end")

    def app_key(self):
        for k, a in APPS.items():
            if a["nombre"] == self.app_sel.get():
                return k
        return "mp"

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
        self.serial = sel[0]
        d = self.datos.get(self.serial, {})
        self.lbl.configure(text=d.get("alias") or self.serial)
        self.lbl2.configure(text="%s · %s" % (d.get("tipo", "?"), d.get("tdet", "")))
        if d.get("app") in APPS:
            self.app_sel.set(APPS[d["app"]]["nombre"])
        self.cargar_clave()

    def pintar(self):
        f = self.filtro.get()
        sel = self.arbol.selection()
        self.arbol.delete(*self.arbol.get_children())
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
            self.arbol.insert("", "end", iid=s, tags=(d["estado"],),
                              values=(d["alias"], d["grupo"], s, d["tipo"],
                                      d["estado"], d["tdet"] or d["det"]))
        for s in sel:
            if self.arbol.exists(s):
                self.arbol.selection_set(s)
        if self.serial in self.datos:
            d = self.datos[self.serial]
            self.lbl2.configure(text="%s · %s" % (d["tipo"], d["tdet"] or d["det"]))

    def _bucle(self):
        while True:
            try:
                self._barrido()
            except Exception:
                pass
            time.sleep(SONDA)

    def _barrido(self):
        fich = fichas()
        out = adb_seg(None, "devices", "-l", t=10).stdout or ""
        nuevos = {}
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
            e, det = estado(ep)
            tipo, tdet, campo, patron, app = "?", "", None, None, None
            if e == "libre" and time.time() - self.ultimo_dump.get(serial, 0) > REFRESCO_DUMP:
                self.ultimo_dump[serial] = time.time()
                pkg = foco(ep)
                if app_por_paquete(pkg):
                    r = volcar(ep)
                    k = es_bloqueo_app(r, pkg)
                    if k:
                        e, det = "app-bloqueo", APPS[k]["nombre"]
                        tipo, tdet, app = k, "clave " + APPS[k]["nombre"], k
            if e == "bloqueado" and time.time() - self.ultimo_dump.get(serial, 0) > REFRESCO_DUMP:
                self.ultimo_dump[serial] = time.time()
                tipo, tdet, campo, patron = tipo_bloqueo(volcar(ep))
            elif e == "tapado":
                tipo, tdet = "-", "app encima"
            a, g = fich.get(serial, ("", ""))
            nuevos[serial] = {"ep": ep, "estado": e, "det": det, "tipo": tipo,
                              "tdet": tdet, "campo": campo, "patron": patron,
                              "app": app, "alias": a, "grupo": g}
        self.datos = nuevos
        self.after(0, self.pintar)

    def leer_todo(self):
        def t():
            for s, d in list(self.datos.items()):
                if d["estado"] == "bloqueado":
                    tipo, tdet, campo, patron = tipo_bloqueo(volcar(d["ep"]))
                    self.datos[s].update(tipo=tipo, tdet=tdet, campo=campo, patron=patron)
                elif d["estado"] == "libre":
                    pkg = foco(d["ep"])
                    k = es_bloqueo_app(volcar(d["ep"]), pkg)
                    if k:
                        self.datos[s].update(estado="app-bloqueo", det=APPS[k]["nombre"],
                                             tipo=k, tdet="clave " + APPS[k]["nombre"], app=k)
            self.after(0, self.pintar)
            self.after(0, self.log, "barrido manual terminado")
        Thread(target=t, daemon=True).start()

    def leer(self):
        s = self.serial
        if not s:
            return self.log("elegí un equipo primero")
        def t():
            root = volcar(endpoint_de(s))
            self.after(0, self.log, "--- lectura de %s ---" % s)
            for l in leer_texto(root).splitlines():
                self.after(0, self.log, l)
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
        def t():
            try:
                self.after(0, self.log, enviar_pin(endpoint_de(s), v, enter))
            except Exception as e:
                self.after(0, self.log, "ERROR: %s" % e)
        Thread(target=t, daemon=True).start()

    def enviar_app(self):
        s, v, k = self.serial, self.clave_app.get(), self.app_key()
        if not s:
            return self.log("elegí un equipo primero")
        if not v:
            return self.log("clave vacía")
        def t():
            try:
                self.after(0, self.log, enviar_clave_app(endpoint_de(s), k, v))
            except Exception as e:
                self.after(0, self.log, "ERROR: %s" % e)
        Thread(target=t, daemon=True).start()

    def abrir_app(self):
        s, k = self.serial, self.app_key()
        if not s:
            return self.log("elegí un equipo primero")
        self.correr(abrir_app, k)

    def _idx(self, x, y):
        for i in range(9):
            cx, cy = 40
