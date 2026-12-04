#!/usr/bin/env python3
"""Golden Slot local phone panel: local ADB discovery and scrcpy launcher."""
from __future__ import annotations
import getpass
import os
import re
import sqlite3
import subprocess
import time
from threading import Event, Thread
import tkinter as tk
from tkinter import ttk, messagebox
from pathlib import Path

DB_PATH = Path(os.environ.get("GOLDEN_PHONE_DB", "/var/lib/golden-phone-panel/phones.sqlite3"))
BUEPP = "/opt/golden-phone-panel/buepp.py"
ADMIN_USER = os.environ.get("GOLDEN_PHONE_ADMIN", "pccuentas")
GROUPS = ("Princi", "VIP", "BetX")
OPERATORS = ("operador1", "operador2", "operador3")
ADB_SOCKET = "tcp:localhost:5037"
SERIAL_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")


def run(cmd, timeout=12):
    env = os.environ.copy()
    env["ADB_SERVER_SOCKET"] = ADB_SOCKET
    return subprocess.run(cmd, text=True, capture_output=True, timeout=timeout, env=env, check=False)


def db_connect(readonly=False):
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    if readonly:
        con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, timeout=5)
    else:
        con = sqlite3.connect(DB_PATH, timeout=5)
        con.execute("PRAGMA journal_mode=DELETE")
        con.execute("""CREATE TABLE IF NOT EXISTS phones (
          serial TEXT PRIMARY KEY, alias TEXT NOT NULL DEFAULT '', group_name TEXT NOT NULL DEFAULT '',
          apps TEXT NOT NULL DEFAULT '', operators TEXT NOT NULL DEFAULT '', wifi_addr TEXT, note TEXT NOT NULL DEFAULT '',
          updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        con.commit()
        cols = {r[1] for r in con.execute("PRAGMA table_info(phones)")}
        if "wifi_addr" not in cols:
            con.execute("ALTER TABLE phones ADD COLUMN wifi_addr TEXT")
            con.commit()
        if "auto_app" not in cols:
            con.execute("ALTER TABLE phones ADD COLUMN auto_app TEXT NOT NULL DEFAULT ''")
            con.commit()
    con.row_factory = sqlite3.Row
    return con


class PhonePanel:
    def __init__(self, root):
        self.root = root
        self.username = getpass.getuser()
        self.is_admin = self.username == ADMIN_USER
        self.devices = {}
        self.saved = {}
        self.scrcpy_procs = {}
        self.projection_events = {}
        self.projection_threads = {}
        self.projection_states = {}
        self.selected_serial = None
        self.group_filter = tk.StringVar(value="Todos")
        self.projection_filter = tk.StringVar(value="Todos")
        self.closing = False
        root.title("Celulares")
        root.geometry("1180x730")
        root.minsize(950, 560)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self._style()
        self._build()
        self.refresh()
        self.root.after(4000, self._poll)

    def _style(self):
        s = ttk.Style()
        try: s.theme_use("clam")
        except tk.TclError: pass
        s.configure("Treeview", rowheight=28, font=("Sans", 10))
        s.configure("Treeview.Heading", font=("Sans", 10, "bold"))
        s.configure("Title.TLabel", font=("Sans", 18, "bold"))
        s.configure("Hint.TLabel", foreground="#475569", wraplength=980)
        s.configure("Action.TButton", padding=8)

    def _build(self):
        outer = ttk.Frame(self.root, padding=14); outer.pack(fill="both", expand=True)
        ttk.Label(outer, text="Celulares", style="Title.TLabel").pack(anchor="w")
        role = "Administrador · acceso a todos" if self.is_admin else f"Sesión: {self.username} · solo teléfonos asignados"
        ttk.Label(outer, text=role).pack(anchor="w", pady=(2, 8))
        ttk.Label(outer, text="USB alimenta; ADB Wi‑Fi proyecta si teléfono y HostServer comparten la LAN. La proyección reintenta mientras este panel siga abierto.", style="Hint.TLabel").pack(anchor="w", pady=(0, 10))

        top = ttk.Frame(outer); top.pack(fill="x", pady=(0, 8))
        ttk.Button(top, text="↻  Actualizar ahora", command=self.refresh).pack(side="left")
        self.status = ttk.Label(top, text="Listo"); self.status.pack(side="left", padx=12)
        filters = ttk.Frame(outer); filters.pack(fill="x", pady=(0, 7))
        ttk.Label(filters, text="Grupo:").pack(side="left")
        group_box = ttk.Combobox(filters, textvariable=self.group_filter, values=("Todos", *GROUPS, "Sin asignar"), state="readonly", width=14)
        group_box.pack(side="left", padx=(5, 16)); group_box.bind("<<ComboboxSelected>>", lambda _e: self._render())
        ttk.Label(filters, text="Proyección:").pack(side="left")
        projection_box = ttk.Combobox(filters, textvariable=self.projection_filter, values=("Todos", "Proyectando", "Sin proyección"), state="readonly", width=16)
        projection_box.pack(side="left", padx=5); projection_box.bind("<<ComboboxSelected>>", lambda _e: self._render())
        cols = ("alias", "group", "serial", "model", "state", "projection", "operators")
        self.tree = ttk.Treeview(outer, columns=cols, show="headings", selectmode="browse", height=9)
        heads = {"alias":"Nombre", "group":"Grupo", "serial":"Serial", "model":"Modelo", "state":"Estado", "projection":"Proyección", "operators":"Operadores"}
        widths = {"alias":165, "group":85, "serial":165, "model":135, "state":120, "projection":115, "operators":220}
        for c in cols:
            self.tree.heading(c, text=heads[c]); self.tree.column(c, width=widths[c], anchor="w")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self._select)

        sep = ttk.Separator(outer); sep.pack(fill="x", pady=10)
        form = ttk.Frame(outer); form.pack(fill="x")
        self.sel_label = ttk.Label(form, text="Seleccioná un celular de la lista")
        self.sel_label.grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 8))
        ttk.Label(form, text="Nombre / titular").grid(row=1, column=0, sticky="w")
        self.alias_var = tk.StringVar()
        self.alias_entry = ttk.Entry(form, textvariable=self.alias_var, width=32)
        self.alias_entry.grid(row=2, column=0, sticky="ew", padx=(0, 12))
        ttk.Label(form, text="Grupo").grid(row=1, column=1, sticky="w")
        self.group_var = tk.StringVar()
        self.group_box = ttk.Combobox(form, textvariable=self.group_var, values=GROUPS, state="readonly", width=15)
        self.group_box.grid(row=2, column=1, sticky="ew", padx=(0, 12))
        self.group_box.bind("<<ComboboxSelected>>", self._group_default)
        ttk.Label(form, text="Apps / cuentas (etiquetas manuales)").grid(row=1, column=2, sticky="w")
        self.apps_var = tk.StringVar()
        self.apps_entry = ttk.Entry(form, textvariable=self.apps_var)
        self.apps_entry.grid(row=2, column=2, sticky="ew", padx=(0, 12))
        ttk.Label(form, text="Abre al proyectar").grid(row=1, column=4, sticky="w")
        self.auto_var = tk.StringVar(value="Video (scrcpy)")
        self.auto_box = ttk.Combobox(form, textvariable=self.auto_var, values=("Video (scrcpy)", "Buepp"), state="readonly", width=16)
        self.auto_box.grid(row=2, column=4, sticky="ew", padx=(12, 0))
        ttk.Label(form, text="Asignar a").grid(row=1, column=3, sticky="w")
        ops = ttk.Frame(form); ops.grid(row=2, column=3, sticky="w")
        self.op_vars = {}
        for name in OPERATORS:
            v = tk.BooleanVar(value=False); self.op_vars[name] = v
            ttk.Checkbutton(ops, text=name, variable=v).pack(side="left", padx=(0, 5))
        form.columnconfigure(2, weight=1)
        self.save_btn = ttk.Button(form, text="Guardar asignación", style="Action.TButton", command=self.save)
        self.save_btn.grid(row=3, column=0, sticky="w", pady=10)
        self.delete_btn = ttk.Button(form, text="Eliminar del registro", command=self.delete_device)
        self.delete_btn.grid(row=3, column=1, sticky="w", pady=10)
        actions = ttk.Frame(form); actions.grid(row=3, column=2, columnspan=2, sticky="e", pady=10)
        self.start_btn = ttk.Button(actions, text="Proyectar / controlar", style="Action.TButton", command=self.project)
        self.start_btn.pack(side="left", padx=(0, 8))
        self.stop_btn = ttk.Button(actions, text="Cerrar mi proyección", command=self.stop_projection)
        self.stop_btn.pack(side="left")
        self.wifi_btn = ttk.Button(actions, text="Preparar Wi-Fi", command=self.prepare_wifi)
        self.wifi_btn.pack(side="left", padx=(8, 0))
        self.usb_btn = ttk.Button(actions, text="Volver a USB", command=self.return_to_usb)
        self.usb_btn.pack(side="left", padx=(8, 0))
        self.access_note = ttk.Label(outer, text="Cada teléfono se identifica por su serial USB; las credenciales de Buepp se guardan aparte, en la carpeta del panel.", style="Hint.TLabel")
        self.access_note.pack(anchor="w", pady=(4, 0))
        if not self.is_admin:
            self.sel_label.configure(text="Elegí un teléfono asignado para recibir su proyección")
            self.start_btn.configure(text="Recibir / controlar proyección")
            self.stop_btn.configure(text="Cerrar mi proyección")
            self.wifi_btn.pack_forget()
            self.usb_btn.pack_forget()
            self.delete_btn.grid_remove()
            for w in form.winfo_children():
                if w not in (self.sel_label, actions): w.grid_remove()
            actions.grid_configure(row=1, column=0, columnspan=4, sticky="w")
            self.access_note.configure(text="Vista de operador: solo teléfonos asignados a tu usuario. Las altas y asignaciones se realizan desde PC Cuentas.")

    def _group_default(self, _event=None):
        if not self.is_admin: return
        g = self.group_var.get()
        defaults = {"Princi": ("operador1", "operador2"), "VIP": ("operador3",), "BetX": ("operador3",)}
        chosen = defaults.get(g, ())
        for name, var in self.op_vars.items(): var.set(name in chosen)

    def _read_saved(self):
        con = db_connect(readonly=not self.is_admin)
        try: rows = con.execute("SELECT * FROM phones").fetchall()
        finally: con.close()
        self.saved = {r["serial"]: dict(r) for r in rows}

    def _read_devices(self):
        p = run(["adb", "devices", "-l"], timeout=10)
        if p.returncode != 0: raise RuntimeError((p.stderr or p.stdout or "adb failed").strip())
        found = {}
        for line in p.stdout.splitlines()[1:]:
            bits = line.split()
            if len(bits) < 2 or not SERIAL_RE.fullmatch(bits[0]): continue
            endpoint, state = bits[0], bits[1]
            model = next((x.split(":", 1)[1].replace("_", " ") for x in bits[2:] if x.startswith("model:")), "")
            is_wifi = ":" in endpoint
            physical = endpoint
            if is_wifi and state == "device":
                ident = run(["adb", "-s", endpoint, "shell", "getprop", "ro.serialno"], timeout=5)
                candidate = (ident.stdout or "").strip()
                if ident.returncode == 0 and SERIAL_RE.fullmatch(candidate) and ":" not in candidate:
                    physical = candidate
            item = found.setdefault(physical, {"serial": physical, "state": state, "model": model, "usb_serial": None, "wifi_serial": None, "wifi_addr": None})
            if model and not item.get("model"): item["model"] = model
            if is_wifi:
                if state == "device":
                    item["wifi_serial"] = endpoint
                    item["wifi_addr"] = endpoint
            else:
                item["usb_serial"] = endpoint
            if state == "device": item["state"] = "device"
            elif item["state"] != "device": item["state"] = state
        return found
    def refresh(self):
        try:
            self._read_saved(); self.devices = self._read_devices()
            self.status.configure(text=f"{len(self.devices)} conectado(s) · actualización automática cada 4 s")
            self._render()
        except Exception as e:
            self.status.configure(text="No se pudo consultar ADB")
            messagebox.showerror("ADB", f"No pude consultar el servidor ADB local.\n\n{e}\n\nConfirmá que ADB esté activo en PC Cuentas.")

    def _is_projecting(self, serial):
        event = self.projection_events.get(serial)
        return bool(event and not event.is_set())

    def _render(self):
        visible = {}
        all_serials = set(self.saved) | set(self.devices)
        for serial in sorted(all_serials):
            meta = self.saved.get(serial, {})
            allowed = [x for x in (meta.get("operators", "") or "").split(",") if x]
            if not self.is_admin and self.username not in allowed: continue
            group_name = meta.get("group_name", "")
            projecting = self._is_projecting(serial)
            selected_group = self.group_filter.get()
            if selected_group == "Sin asignar" and group_name: continue
            if selected_group not in ("Todos", "Sin asignar") and group_name != selected_group: continue
            wanted_projection = self.projection_filter.get()
            if wanted_projection == "Proyectando" and not projecting: continue
            if wanted_projection == "Sin proyección" and projecting: continue
            d = self.devices.get(serial, {})
            state = d.get("state", "desconectado")
            if state == "unauthorized": state = "requiere aprobar"
            elif state == "device":
                route = "USB + WiFi" if d.get("usb_serial") and d.get("wifi_serial") else ("WiFi" if d.get("wifi_serial") else "USB")
                state = f"conectado · {route}"
            projection = self.projection_states.get(serial, "Conectando") if projecting else self.projection_states.get(serial, "No")
            visible[serial] = (meta.get("alias") or ("Nuevo teléfono" if serial in self.devices else "Sin nombre"), group_name, serial, d.get("model", ""), state, projection, ", ".join(allowed))
        for serial in self.tree.get_children():
            if serial not in visible: self.tree.delete(serial)
        for serial, vals in visible.items():
            if self.tree.exists(serial): self.tree.item(serial, values=vals)
            else: self.tree.insert("", "end", iid=serial, values=vals)
        if self.selected_serial and self.selected_serial not in visible:
            self.selected_serial = None

    def _select(self, _event=None):
        sel = self.tree.selection()
        if not sel: return
        serial = sel[0]; self.selected_serial = serial
        meta = self.saved.get(serial, {})
        d = self.devices.get(serial, {})
        route = "USB + Wi‑Fi" if d.get("wifi_serial") and d.get("usb_serial") else ("Wi‑Fi" if d.get("wifi_serial") else ("USB" if d.get("usb_serial") else "desconectado"))
        self.sel_label.configure(text=f"Serial: {serial}  ·  Modelo: {d.get('model') or 'no disponible'}  ·  Vía: {route}")
        self.alias_var.set(meta.get("alias", "")); self.group_var.set(meta.get("group_name", "")); self.apps_var.set(meta.get("apps", ""))
        self.auto_var.set("Buepp" if meta.get("auto_app") == "buepp" else "Video (scrcpy)")
        assigned = (meta.get("operators", "") or "").split(",")
        for n, v in self.op_vars.items(): v.set(n in assigned)
    def save(self):
        if not self.is_admin: return
        serial = self.selected_serial
        if not serial: messagebox.showinfo("Elegí un celular", "Seleccioná un dispositivo primero."); return
        if not SERIAL_RE.fullmatch(serial): messagebox.showerror("Serial inválido", "El serial no es válido."); return
        group_name = self.group_var.get().strip()
        if group_name not in GROUPS: messagebox.showerror("Falta grupo", "Elegí Princi, VIP o BetX."); return
        alias = self.alias_var.get().strip()
        if not alias: messagebox.showerror("Falta nombre", "Escribí el nombre o titular de referencia."); return
        assigned = ",".join(n for n,v in self.op_vars.items() if v.get())
        auto = "buepp" if self.auto_var.get() == "Buepp" else ""
        con = db_connect()
        try:
            con.execute("""INSERT INTO phones(serial,alias,group_name,apps,operators,note,auto_app,updated_at)
              VALUES(?,?,?,?,?,'',?,CURRENT_TIMESTAMP) ON CONFLICT(serial) DO UPDATE SET
              alias=excluded.alias,group_name=excluded.group_name,apps=excluded.apps,
              operators=excluded.operators,auto_app=excluded.auto_app,updated_at=CURRENT_TIMESTAMP""",
              (serial, alias, group_name, self.apps_var.get().strip(), assigned, auto))
            con.commit()
            try: os.chmod(DB_PATH, 0o640)
            except OSError: pass
        finally: con.close()
        self.refresh()
        if self.tree.exists(serial): self.tree.selection_set(serial); self.tree.focus(serial)
        messagebox.showinfo("Guardado", f"{alias} quedó asignado a {group_name}.\nOperadores: {assigned or 'ninguno'}")

    def _authorized_selected(self):
        sel = self.tree.selection()
        if not sel: messagebox.showinfo("Elegí un celular", "Seleccioná un dispositivo primero."); return None
        serial = sel[0]
        d = self.devices.get(serial)
        if not d: messagebox.showwarning("Desconectado", "Conectá el teléfono por USB o asegurate de que el Wi‑Fi ADB esté activo."); return None
        if d["state"] == "unauthorized":
            messagebox.showwarning("Autorizar teléfono", "Desbloqueá el celular y aceptá el aviso de depuración ADB. Esta autorización se hace una vez en el teléfono.")
            return None
        if d["state"] != "device": messagebox.showwarning("Estado ADB", f"ADB informa: {d['state']}"); return None
        if not self.is_admin:
            allowed = (self.saved.get(serial, {}).get("operators", "") or "").split(",")
            if self.username not in allowed: messagebox.showerror("Sin asignación", "Este teléfono no está asignado a tu usuario."); return None
        return serial
    def project(self):
        serial = self._authorized_selected()
        if not serial: return
        thread = self.projection_threads.get(serial)
        if thread and thread.is_alive():
            messagebox.showinfo("Proyección en curso", "Esta sesión ya tiene la proyección activa o la está cerrando. Celulares la reintenta si se corta el Wi‑Fi o ADB; usá ‘Cerrar mi proyección’ para detenerla.")
            return
        event = Event()
        thread = Thread(target=self._projection_worker, args=(serial, event), daemon=True, name=f"scrcpy-{serial}")
        self.projection_events[serial] = event
        self.projection_threads[serial] = thread
        self.projection_states[serial] = "Conectando"
        self.status.configure(text=f"Iniciando proyección con reconexión automática: {serial}")
        self._render()
        thread.start()

    def _transport_for(self, serial):
        d = self._read_devices().get(serial)
        if not d or d.get("state") != "device": return None
        return d.get("wifi_serial") or d.get("usb_serial") or serial

    def _projection_worker(self, serial, stop_event):
        alias = self.saved.get(serial, {}).get("alias") or serial
        env = os.environ.copy(); env["ADB_SERVER_SOCKET"] = ADB_SOCKET
        proc = None
        try:
            while not stop_event.is_set():
                try: transport = self._transport_for(serial)
                except Exception: transport = None
                if not transport:
                    self.projection_states[serial] = "Reconectando"
                    stop_event.wait(3)
                    continue
                if stop_event.is_set(): break
                if self.saved.get(serial, {}).get("auto_app") == "buepp":
                    cmd = ["python3", BUEPP, "--serial", transport, "--clave", serial, "--auto"]
                    etiqueta = "Buepp"
                else:
                    cmd = ["scrcpy", "--serial", transport, "--window-title", f"Celulares · {alias}"]
                    etiqueta = "Wi‑Fi" if ":" in transport else "USB"
                try:
                    proc = subprocess.Popen(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
                except FileNotFoundError:
                    self.projection_states[serial] = "Error: falta el lanzador"
                    stop_event.set()
                    break
                except Exception as e:
                    self.projection_states[serial] = f"Error: {e}"
                    stop_event.set()
                    break
                self.scrcpy_procs[serial] = proc
                self.projection_states[serial] = f"Activa · {etiqueta}"
                while not stop_event.is_set() and proc.poll() is None:
                    if stop_event.wait(3): break
                    try: state = run(["adb", "-s", transport, "get-state"], timeout=6)
                    except Exception: state = None
                    if not state or state.returncode != 0 or (state.stdout or "").strip() != "device":
                        self.projection_states[serial] = "Reconectando"
                        try: proc.terminate()
                        except OSError: pass
                        break
                if proc.poll() is None:
                    try: proc.terminate(); proc.wait(timeout=3)
                    except Exception:
                        try: proc.kill()
                        except OSError: pass
                if self.scrcpy_procs.get(serial) is proc: self.scrcpy_procs.pop(serial, None)
                if not stop_event.is_set():
                    self.projection_states[serial] = "Reconectando"
                    stop_event.wait(2)
        finally:
            proc = self.scrcpy_procs.get(serial)
            if proc and proc.poll() is None:
                try: proc.terminate(); proc.wait(timeout=3)
                except Exception:
                    try: proc.kill()
                    except OSError: pass
            if self.scrcpy_procs.get(serial) is proc: self.scrcpy_procs.pop(serial, None)
            stop_event.set()
            if self.projection_events.get(serial) is stop_event:
                self.projection_events.pop(serial, None)
                self.projection_threads.pop(serial, None)
                if self.projection_states.get(serial) not in ("Error: falta scrcpy",) and not str(self.projection_states.get(serial, "")).startswith("Error:"):
                    self.projection_states[serial] = "No"

    def delete_device(self):
        if not self.is_admin: return
        sel = self.tree.selection()
        if not sel: messagebox.showinfo("Elegí un celular", "Seleccioná un teléfono registrado para eliminarlo del listado."); return
        serial = sel[0]
        meta = self.saved.get(serial)
        if not meta:
            messagebox.showinfo("No está registrado", "Ese dispositivo todavía no tiene una asignación guardada. Desconectalo o guardá primero su ficha.")
            return
        alias = meta.get("alias") or serial
        if not messagebox.askyesno("Eliminar del registro", f"Se quitarán del registro los datos de {alias}, su grupo, etiquetas y asignaciones. No se borrarán los datos del teléfono. Si sigue conectado, volverá a aparecer como teléfono nuevo.\n\nLas sesiones de operadores cerrarán su proyección al actualizar y perder la asignación. ¿Eliminar?"):
            return
        self._stop_projection(serial, render=False)
        d = self.devices.get(serial, {})
        endpoint = d.get("wifi_serial") or meta.get("wifi_addr")
        if endpoint:
            run(["adb", "-s", endpoint, "usb"], timeout=8)
            run(["adb", "disconnect", endpoint], timeout=5)
        elif d.get("usb_serial"):
            run(["adb", "-s", d["usb_serial"], "usb"], timeout=8)
        con = db_connect()
        try:
            con.execute("DELETE FROM phones WHERE serial=?", (serial,)); con.commit()
        except sqlite3.Error as e:
            messagebox.showerror("No se pudo eliminar", str(e)); return
        finally: con.close()
        self.selected_serial = None
        self.refresh()
        messagebox.showinfo("Eliminado", f"{alias} ya no está registrado. Si sigue conectado, puede aparecer como teléfono nuevo.")

    def _wifi_ipv4(self, usb_serial):
        p = run(["adb", "-s", usb_serial, "shell", "ip", "-o", "-4", "addr", "show"], timeout=6)
        if p.returncode != 0: return None
        for line in p.stdout.splitlines():
            parts = line.split()
            if len(parts) < 4: continue
            iface = parts[1].split("@")[0]
            if not (iface.startswith("wlan") or iface.startswith("wifi") or iface.startswith("swlan")): continue
            m = re.search(r"\binet\s+(\d+(?:\.\d+){3})/", line)
            if m and not m.group(1).startswith(("127.", "169.254.")): return m.group(1)
        return None

    def prepare_wifi(self):
        if not self.is_admin: return
        serial = self.selected_serial
        if not serial: messagebox.showinfo("Elegí un celular", "Seleccioná un dispositivo primero."); return
        d = self.devices.get(serial, {})
        usb_serial = d.get("usb_serial")
        if not usb_serial or d.get("state") != "device":
            messagebox.showwarning("Se necesita USB", "Para preparar el Wi‑Fi, conectá primero este teléfono por USB y aprobá la depuración ADB.")
            return
        if serial not in self.saved:
            messagebox.showwarning("Primero guardá el teléfono", "Completá nombre, grupo y operadores en PC Cuentas y guardá la asignación antes de activar Wi‑Fi.")
            return
        confirm = messagebox.askyesno("Activar proyección Wi‑Fi", "El teléfono debe estar conectado al Wi‑Fi privado de la misma red local que HostServer. El USB seguirá conectado para alimentarlo. Encender Wi‑Fi no ingresa la clave del router: el celular debe tener esa red guardada y conectarse por sí solo, o hay que conectarlo antes desde Ajustes.\n\nSe habilitará ADB por Wi‑Fi en el puerto 5555. Mientras quede activo, otros equipos de esa red podrían intentar comunicarse con el ADB; usalo solo en una red privada de confianza y pulsá ‘Volver a USB’ al terminar.\n\n¿Continuar?")
        if not confirm: return
        self.status.configure(text="Encendiendo Wi‑Fi del teléfono…")
        self.root.update_idletasks()
        p = run(["adb", "-s", usb_serial, "shell", "svc", "wifi", "enable"], timeout=10)
        if p.returncode != 0:
            messagebox.showerror("No se pudo encender Wi‑Fi", (p.stderr or p.stdout or "El teléfono rechazó el comando.").strip())
            return
        ip = None
        for _ in range(25):
            ip = self._wifi_ipv4(usb_serial)
            if ip: break
            self.root.update_idletasks(); time.sleep(1)
        if not ip:
            messagebox.showwarning("Falta conectar al router", "Se encendió el Wi‑Fi, pero el teléfono no tiene una dirección Wi‑Fi. Conectalo una vez al Wi‑Fi del router desde Ajustes y volvé a pulsar Preparar Wi‑Fi. El USB sigue conectado.")
            self.refresh(); return
        endpoint = f"{ip}:5555"
        p = run(["adb", "-s", usb_serial, "tcpip", "5555"], timeout=12)
        if p.returncode != 0:
            messagebox.showerror("No se pudo activar ADB Wi‑Fi", (p.stderr or p.stdout or "ADB no aceptó tcpip 5555.").strip())
            return
        time.sleep(2)
        p = run(["adb", "connect", endpoint], timeout=12)
        out = (p.stdout or "") + (p.stderr or "")
        if p.returncode != 0 or ("unable to connect" in out.lower()) or ("failed" in out.lower()):
            # Restore USB debugging mode on failure, so ADB TCP is not left enabled.
            run(["adb", "-s", usb_serial, "usb"], timeout=10)
            messagebox.showerror("No conecta por Wi‑Fi", f"No se pudo llegar a {endpoint}. Confirmá que HostServer y el celular estén en la misma red local y que el router no tenga aislamiento entre dispositivos. Dejé ADB en modo USB.\n\n{out.strip()}")
            return
        ident = run(["adb", "-s", endpoint, "shell", "getprop", "ro.serialno"], timeout=8)
        actual = (ident.stdout or "").strip()
        if ident.returncode != 0 or actual != serial:
            run(["adb", "-s", endpoint, "usb"], timeout=10)
            run(["adb", "disconnect", endpoint], timeout=5)
            run(["adb", "-s", usb_serial, "usb"], timeout=10)
            messagebox.showerror("Identidad no coincide", "El dispositivo Wi‑Fi no coincide con el teléfono seleccionado; desconecté esa ruta y restauré el modo USB.")
            return
        con = db_connect()
        try:
            con.execute("UPDATE phones SET wifi_addr=? WHERE serial=?", (endpoint, serial)); con.commit()
        finally: con.close()
        self.refresh()
        messagebox.showinfo("Wi‑Fi listo", f"{self.saved.get(serial, {}).get('alias') or serial} ya está conectado por Wi‑Fi ({endpoint}). El cable puede quedar conectado a la zapatilla para alimentarlo. Al proyectar, Celulares preferirá Wi‑Fi.")

    def return_to_usb(self):
        if not self.is_admin: return
        serial = self.selected_serial
        if not serial: messagebox.showinfo("Elegí un celular", "Seleccioná un dispositivo primero."); return
        d = self.devices.get(serial, {})
        endpoint = d.get("wifi_serial") or self.saved.get(serial, {}).get("wifi_addr")
        if not endpoint: messagebox.showinfo("Ya está en USB", "No hay una conexión ADB Wi‑Fi guardada para este teléfono."); return
        if not messagebox.askyesno("Volver a USB", "Esto cerrará ADB por Wi‑Fi y dejará el teléfono usando la conexión USB. ¿Continuar?"): return
        p = run(["adb", "-s", endpoint, "usb"], timeout=10)
        out = (p.stdout or "") + (p.stderr or "")
        run(["adb", "disconnect", endpoint], timeout=5)
        con = db_connect()
        try: con.execute("UPDATE phones SET wifi_addr=NULL WHERE serial=?", (serial,)); con.commit()
        finally: con.close()
        time.sleep(2); self.refresh()
        self.status.configure(text="ADB vuelve a USB; el cable continúa cargando el teléfono")
        if p.returncode != 0: messagebox.showwarning("Volver a USB", out.strip() or "Se desconectó la ruta Wi‑Fi; revisá que el cable siga conectado.")
    def stop_projection(self):
        sel = self.tree.selection()
        if not sel: messagebox.showinfo("Elegí un celular", "Seleccioná un dispositivo primero."); return
        serial = sel[0]
        if self._is_projecting(serial):
            self._stop_projection(serial)
        else:
            messagebox.showinfo("Sin proyección local", "No tengo registrada una ventana iniciada desde esta sesión. Cerrá su ventana normalmente.")

    def _stop_projection(self, serial, render=True):
        event = self.projection_events.get(serial)
        if event: event.set()
        proc = self.scrcpy_procs.get(serial)
        if proc and proc.poll() is None:
            try: proc.terminate()
            except OSError: pass
        self.projection_states[serial] = "No"
        if render:
            self.status.configure(text=f"Proyección detenida en esta sesión: {serial}")
            self._render()

    def _enforce_projection_access(self):
        if self.is_admin: return
        for serial, event in list(self.projection_events.items()):
            allowed = (self.saved.get(serial, {}).get("operators", "") or "").split(",")
            if self.username not in allowed:
                self._stop_projection(serial, render=False)

    def close(self):
        self.closing = True
        for serial in list(self.projection_events): self._stop_projection(serial, render=False)
        self.root.destroy()

    def _poll(self):
        if self.closing: return
        try:
            self._read_saved(); self.devices = self._read_devices(); self._render()
            self._enforce_projection_access()
            self.status.configure(text=f"{len(self.devices)} conectado(s) · revisado automáticamente")
        except Exception as e: self.status.configure(text=f"ADB no disponible: {e}")
        if not self.closing: self.root.after(4000, self._poll)


def main():
    root = tk.Tk(); PhonePanel(root); root.mainloop()

if __name__ == "__main__": main()
