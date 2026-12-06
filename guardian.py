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
    tmp = CLAVES + ".tmp"
    with open(tmp, "w") as f:
        json.dump(d, f, indent=1)
    os.chmod(tmp, 0o660)
    try:
        shutil.chown(tmp, group="golden-phone-panel")
    except Exception:
        pass
    os.replace(tmp, CLAVES)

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
        cb = ttk.Combobox(arriba, textvariable=self.filtro, width=14, state="readonly",
                          values=("todos", "bloqueados", "patrón", "PIN", "libres"))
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
                        ("serial", "Serial", 150), ("tipo", "Bloqueo", 90),
                        ("estado", "Estado", 130), ("detalle", "Detalle", 240)):
            self.arbol.heading(c, text=t)
            self.arbol.column(c, width=w, anchor="w")
        self.arbol.tag_configure("bloqueado", foreground=COLOR["bloqueado"])
        self.arbol.tag_configure("tapado", foreground=COLOR["tapado"])
        self.arbol.tag_configure("apagado", foreground=COLOR["apagado"])
        self.arbol.tag_configure("libre", foreground=COLOR["libre"])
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
        ttk.Button(f1, text="Deslizar arriba", command=lambda: self.correr(deslizar)).pack(side="left", padx=4)
        ttk.Button(f1, text="Leer pantalla", command=self.leer).pack(side="left", padx=4)
        ttk.Button(der, text="Descartar bloqueo (wm)", command=self.descartar).pack(fill="x", pady=(6, 0))

        nb = ttk.Notebook(der)
        nb.pack(fill="both", expand=True, pady=8)

        tp = ttk.Frame(nb, padding=8)
        nb.add(tp, text="PIN / clave")
        self.pin = tk.StringVar()
        e = ttk.Entry(tp, textvariable=self.pin, show="•", width=18, font=("Mono", 16))
        e.pack(fill="x")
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

        ttk.Button(der, text="Desbloquear con lo guardado",
                   command=self.desbloquear_guardado).pack(fill="x", pady=4)

        self.out = tk.Text(self, height=9, wrap="none", font=("Mono", 9),
                           bg="#0f172a", fg="#e5e7eb", relief="flat", padx=8, pady=6)
        self.out.pack(fill="x", padx=10, pady=(0, 10))
        self._dibujar()

    def log(self, t):
        self.out.insert("end", "%s  %s\n" % (time.strftime("%H:%M:%S"), t))
        self.out.see("end")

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
        self.lbl.configure(text=self.datos.get(self.serial, {}).get("alias") or self.serial)
        self.lbl2.configure(text="%s · %s" % (self.datos.get(self.serial, {}).get("tipo", "?"),
                                              self.datos.get(self.serial, {}).get("tdet", "")))
        self.cargar_clave()

    def pintar(self):
        f = self.filtro.get()
        sel = self.arbol.selection()
        self.arbol.delete(*self.arbol.get_children())
        for s, d in sorted(self.datos.items(), key=lambda x: x[1]["alias"] or x[0]):
            if f == "bloqueados" and d["estado"] not in ("bloqueado", "tapado", "apagado"):
                continue
            if f == "patrón" and d["tipo"] != "patron":
                continue
            if f == "PIN" and d["tipo"] not in ("pin", "clave"):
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
            tipo, tdet, campo, patron = "?", "", None, None
            if e == "bloqueado" and time.time() - self.ultimo_dump.get(serial, 0) > REFRESCO_DUMP:
                self.ultimo_dump[serial] = time.time()
                tipo, tdet, campo, patron = tipo_bloqueo(volcar(ep))
            elif e == "tapado":
                tipo, tdet = "-", "app encima"
            a, g = fich.get(serial, ("", ""))
            nuevos[serial] = {"ep": ep, "estado": e, "det": det, "tipo": tipo,
                              "tdet": tdet, "campo": campo, "patron": patron,
                              "alias": a, "grupo": g}
        self.datos = nuevos
        self.after(0, self.pintar)

    def leer_todo(self):
        def t():
            for s, d in list(self.datos.items()):
                if d["estado"] != "bloqueado":
                    continue
                tipo, tdet, campo, patron = tipo_bloqueo(volcar(d["ep"]))
                self.datos[s].update(tipo=tipo, tdet=tdet, campo=campo, patron=patron)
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

    # -- patrón en pantalla
    def _idx(self, x, y):
        for i in range(9):
            cx, cy = 40 + 80 * (i % 3), 40 + 80 * (i // 3)
            if (x - cx) ** 2 + (y - cy) ** 2 <= 26 ** 2:
                return i
        return None

    def _tocar(self, ev):
        i = self._idx(ev.x, ev.y)
        if i is not None and i not in self.trazo:
            self.trazo.append(i)
            self._dibujar()

    def _arrastrar(self, ev):
        self._tocar(ev)

    def limpiar_trazo(self):
        self.trazo = []
        self._dibujar()

    def _dibujar(self):
        c = self.lienzo
        c.delete("all")
        for i in range(9):
            cx, cy = 40 + 80 * (i % 3), 40 + 80 * (i // 3)
            on = i in self.trazo
            c.create_oval(cx - 15, cy - 15, cx + 15, cy + 15,
                          fill="#1d4ed8" if on else "#1e293b",
                          outline="#3b82f6" if on else "#334155", width=2)
            c.create_text(cx, cy, text=str(i + 1), fill="#fff" if on else "#64748b")
        for a, b in zip(self.trazo, self.trazo[1:]):
            c.create_line(40 + 80 * (a % 3), 40 + 80 * (a // 3),
                          40 + 80 * (b % 3), 40 + 80 * (b // 3), fill="#60a5fa", width=3)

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
        guardar_clave(s, tipo, valor)
        self.log("guardado %s para %s" % (tipo, s))

    def cargar_clave(self):
        d = leer_claves().get(self.serial) or {}
        self.pin.set(d.get("valor", "") if d.get("tipo") == "pin" else "")
        if d.get("tipo") == "patron":
            self.trazo = [int(c) for c in d.get("valor", "") if c.isdigit()]
        else:
            self.trazo = []
        self._dibujar()
        if d:
            self.log("hay %s guardado para %s" % (d.get("tipo"), self.serial))

    def desbloquear_guardado(self):
        s = self.serial
        d = leer_claves().get(s)
        if not s or not d:
            return self.log("no hay secreto guardado para este equipo")
        if d["tipo"] == "pin":
            self.pin.set(d["valor"])
            self.enviar_pin(True)
        else:
            self.trazo = [int(c) for c in d["valor"] if c.isdigit()]
            self._dibujar()
            self.enviar_patron()

if __name__ == "__main__":
    serial = ""
    auto = "--auto" in sys.argv
    if "--serial" in sys.argv:
        serial = sys.argv[sys.argv.index("--serial") + 1]
    Guardian(serial, auto).mainloop()
