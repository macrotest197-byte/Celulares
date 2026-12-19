#!/usr/bin/env bash
set -euo pipefail
PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"

# Install on Debian 13. Run from the extracted folder as root:
#   bash install-debian.sh
if [[ $EUID -ne 0 ]]; then echo 'Ejecutá como root: su - y luego bash install-debian.sh'; exit 1; fi
if [[ ! -f /etc/debian_version ]]; then echo 'Este instalador está preparado para Debian.'; exit 1; fi
SRC="$(cd -- "$(dirname -- "$0")" && pwd)"
ADMIN_USER="${GOLDEN_PHONE_ADMIN:-pccuentas}"
PANEL_GROUP=golden-phone-panel
OPS=(operador1 operador2 operador3 operador4)
EXTRA=(encargado)
TODOS=("$ADMIN_USER" "${OPS[@]}" "${EXTRA[@]}")
id "$ADMIN_USER" >/dev/null 2>&1 || { echo "No existe el usuario administrador $ADMIN_USER"; exit 1; }

apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install -y python3-tk adb scrcpy android-sdk-platform-tools-common rsync
getent group "$PANEL_GROUP" >/dev/null || groupadd --system "$PANEL_GROUP"
getent group plugdev >/dev/null || groupadd plugdev
for u in "${TODOS[@]}"; do
  if id "$u" >/dev/null 2>&1; then
    usermod -aG "$PANEL_GROUP" "$u"
    usermod -aG plugdev "$u"
  fi
done
id encargado >/dev/null 2>&1 && usermod -aG sudo encargado

install -d -m 0755 /opt/golden-phone-panel
install -m 0644 "$SRC/golden_phone_panel.py" /opt/golden-phone-panel/golden_phone_panel.py
install -m 0644 "$SRC/buepp.py" /opt/golden-phone-panel/buepp.py
install -m 0644 "$SRC/guardian.py" /opt/golden-phone-panel/guardian.py
install -d -o "$ADMIN_USER" -g "$PANEL_GROUP" -m 0750 /var/lib/golden-phone-panel
chmod 2770 /var/lib/golden-phone-panel
if [[ ! -f /var/lib/golden-phone-panel/phones.sqlite3 ]]; then
  install -o "$ADMIN_USER" -g "$PANEL_GROUP" -m 0660 /dev/null /var/lib/golden-phone-panel/phones.sqlite3
fi
if [[ ! -f /var/lib/golden-phone-panel/buepp_creds.json ]]; then
  install -o "$ADMIN_USER" -g "$PANEL_GROUP" -m 0660 /dev/null /var/lib/golden-phone-panel/buepp_creds.json
  echo '{}' > /var/lib/golden-phone-panel/buepp_creds.json
fi
if [[ ! -f /var/lib/golden-phone-panel/bloqueos.json ]]; then
  install -o "$ADMIN_USER" -g "$PANEL_GROUP" -m 0660 /dev/null /var/lib/golden-phone-panel/bloqueos.json
  echo '{}' > /var/lib/golden-phone-panel/bloqueos.json
fi
python3 - <<'PY'
import sqlite3
p="/var/lib/golden-phone-panel/phones.sqlite3"
c=sqlite3.connect(p)
c.execute("""CREATE TABLE IF NOT EXISTS phones (
 serial TEXT PRIMARY KEY, alias TEXT NOT NULL DEFAULT '', group_name TEXT NOT NULL DEFAULT '',
 apps TEXT NOT NULL DEFAULT '', operators TEXT NOT NULL DEFAULT '', wifi_addr TEXT, note TEXT NOT NULL DEFAULT '',
 updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
cols={r[1] for r in c.execute("PRAGMA table_info(phones)")}
if "wifi_addr" not in cols: c.execute("ALTER TABLE phones ADD COLUMN wifi_addr TEXT")
if "auto_app" not in cols: c.execute("ALTER TABLE phones ADD COLUMN auto_app TEXT NOT NULL DEFAULT ''")
c.commit(); c.close()
PY
chown "$ADMIN_USER:$PANEL_GROUP" /var/lib/golden-phone-panel/phones.sqlite3
chmod 0660 /var/lib/golden-phone-panel/phones.sqlite3
chown "$ADMIN_USER:$PANEL_GROUP" /var/lib/golden-phone-panel/buepp_creds.json
chmod 0660 /var/lib/golden-phone-panel/buepp_creds.json
chown "$ADMIN_USER:$PANEL_GROUP" /var/lib/golden-phone-panel/bloqueos.json
chmod 0660 /var/lib/golden-phone-panel/bloqueos.json

# The app runs as the logged-in user so scrcpy appears in that XFCE/RDP session.
for u in "${TODOS[@]}"; do
  if ! id "$u" >/dev/null 2>&1; then echo "Aviso: no existe $u; se omitió su acceso directo."; continue; fi
  home="$(getent passwd "$u" | cut -d: -f6)"
  primary_group="$(id -gn "$u")"
  install -d -o "$u" -g "$primary_group" -m 0755 "$home/.local/share/applications"
  rm -f "$home/.local/share/applications/golden-phone-panel.desktop"
  pref=""
  [[ "$u" == "encargado" ]] && pref="/usr/bin/env GOLDEN_PHONE_ADMIN=encargado "
  cat > "$home/.local/share/applications/celulares.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Celulares
Comment=Detectar, asignar y proyectar teléfonos Android
Exec=${pref}/usr/bin/python3 /opt/golden-phone-panel/golden_phone_panel.py
Icon=phone
Terminal=false
Categories=Network;Utility;
EOF
  chown "$u:$primary_group" "$home/.local/share/applications/celulares.desktop"
  chmod 0644 "$home/.local/share/applications/celulares.desktop"
  cat > "$home/.local/share/applications/buepp.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Buepp
Comment=Cuenta y movimientos por reconstrucción de pantalla
Exec=${pref}/usr/bin/python3 /opt/golden-phone-panel/buepp.py
Icon=phone
Terminal=false
Categories=Utility;
EOF
  chown "$u:$primary_group" "$home/.local/share/applications/buepp.desktop"
  chmod 0644 "$home/.local/share/applications/buepp.desktop"
  cat > "$home/.local/share/applications/guardian.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Guardian
Comment=Ver y abrir pantallas de bloqueo
Exec=${pref}/usr/bin/python3 /opt/golden-phone-panel/guardian.py
Icon=lock
Terminal=false
Categories=Utility;
EOF
  chown "$u:$primary_group" "$home/.local/share/applications/guardian.desktop"
  chmod 0644 "$home/.local/share/applications/guardian.desktop"
done

cat <<EOF

Instalación lista.
Abrí “Celulares” desde Aplicaciones en cada escritorio.
Administrador configurado: $ADMIN_USER
ADB se consulta por tcp:localhost:5037; no se abre ningún puerto nuevo.
En el primer uso, desbloqueá cada teléfono y aceptá su aviso RSA de depuración USB.
La proyección se abre en la sesión gráfica del usuario que pulsó el botón.
En las fichas de Buepp elegí “Buepp” en “Abre al proyectar”.
Los operadores deben cerrar sesión y volver a entrar para leer las credenciales.
EOF
