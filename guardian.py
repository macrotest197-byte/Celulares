#!/usr/bin/env python3
# guardian.py - vigia de pantallas de bloqueo.
# Lee la pantalla de bloqueo por accesibilidad (atraviesa FLAG_SECURE) y
# permite teclear el PIN o dibujar el patron para desbloquear.
import json, os, re, shlex, sqlite3, subprocess, sys, time
import xml.etree.ElementTree as ET
import tkinter as tk
from tkinter import ttk
from threading import Thread

BASE = "/var/lib/golden-phone-panel"
DB = BASE + "/phones.sqlite3"
CLAVES = BASE + "/bloqueos.json"
RUTA_DEV = "/sdcard/ui-%d.xml" % os.getpid()
SONDA = 3.0          # segundos entre barridos
REFRESCO_DUMP = 4.0  # no volver a volcar el mismo equipo antes de esto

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
    intentos = re.search(r"(\d+)\s*(intentos|attempts|tries)", t)
    extra = ""
    if intentos:
        extra = " · %s intentos" % intentos.group(1)
    if "incorrect" in t or "incorrect" in t or "intenta de nuevo" in t or "try again" in t:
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

# ---------------------------------------------------------------- acciones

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

# ---------------------------------------------------------------- secretos

def leer_claves():
    try:
        return json.load(open(CLAVES))
    except Exception:
        return {}

def guardar_clave(serial, tipo, valor):
    d = leer_claves()
    d[serial] = {"tipo": tipo, "valor": valor, "ts": int(time.time())}
    os.makedirs(BASE, exist_ok=True)
    with open(CLAVES, "w") as f:
        json.dump(d, f, indent=1)
    os.chmod(CLAVES, 0o640)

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
         "bloqueado": "#b91c1c", "sin-adb": "#374151"}

class Guardian(tk.Tk):
    def __init__(self, serial="", auto=False):
        super().__init__()
        self.title("Guardián · pantallas de bloqueo")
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
                          values=("todos", "bloqueados", "patrón", "PIN", "libres"))
        cb.pack(side="left", padx=8)
        cb.bind("<<ComboboxSelected>>", lambda e: self.pintar())
        ttk.Button(arriba, text="Des
