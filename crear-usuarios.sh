#!/usr/bin/env bash
# crear-usuarios.sh - clona operadores desde operador1 y crea un encargado
# con los mismos permisos que pccuentas. Idempotente: se puede repetir.
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo 'Ejecutá como root'; exit 1; }

ORIGEN_OP=operador1
ADMIN=pccuentas
DATOS=/var/lib/golden-phone-panel
PANEL=/opt/golden-phone-panel

clonar() {          # $1 = cuenta modelo, $2 = cuenta nueva
  local o=$1 d=$2 ho hd g
  id "$d" >/dev/null 2>&1 || useradd -m -s /bin/bash "$d"
  g=$(id -Gn "$o" | tr ' ' '\n' | grep -vx "$(id -gn "$o")" | paste -sd,) || true
  [[ -n "$g" ]] && usermod -aG "$g" "$d"
  ho=$(getent passwd "$o" | cut -d: -f6)
  hd=$(getent passwd "$d" | cut -d: -f6)
  for it in .config .local .bashrc .profile; do
    [[ -e "$ho/$it" ]] || continue
    rsync -a --exclude='.cache' --exclude='.mozilla' --exclude='.config/google-chrome' \
          --exclude='.Xauthority' --exclude='.ICEauthority' --exclude='.ssh' \
          "$ho/$it" "$hd"/
  done
  chown -R "$d:$d" "$hd"
  chmod 0750 "$hd"
}

for u in operador2 operador3 operador4; do clonar "$ORIGEN_OP" "$u"; done
clonar "$ADMIN" encargado
usermod -aG sudo encargado

# El encargado tiene que poder escribir la base igual que pccuentas.
chmod 2770 "$DATOS"
chmod 0660 "$DATOS/phones.sqlite3"
chmod 0660 "$DATOS/bloqueos.json"
chmod 0660 "$DATOS/buepp_creds.json"

# Accesos directos del encargado, con la variable que lo habilita como admin.
h=$(getent passwd encargado | cut -d: -f6)
ap="$h/.local/share/applications"
install -d -o encargado -g encargado -m 0755 "$ap"
for par in "Celulares:golden_phone_panel.py:Detectar, asignar y proyectar teléfonos" \
           "Buepp:buepp.py:Cuenta y movimientos" \
           "Guardian:guardian.py:Ver y abrir bloqueos"; do
  n=${par%%:*}; r=${par#*:}; c=${r#*:}; r=${r%%:*}
  printf '[Desktop Entry]\nType=Application\nName=%s\nComment=%s\nExec=/usr/bin/env GOLDEN_PHONE_ADMIN=encargado /usr/bin/python3 %s/%s\nIcon=phone\nTerminal=false\nCategories=Utility;\n' \
    "$n" "$c" "$PANEL" "$r" > "$ap/$(echo "$n" | tr 'A-Z' 'a-z').desktop"
  chown encargado:encargado "$ap/$(echo "$n" | tr 'A-Z' 'a-z').desktop"
  chmod 0644 "$ap/$(echo "$n" | tr 'A-Z' 'a-z').desktop"
done

for u in operador2 operador3 operador4 encargado; do passwd "$u"; done
echo 'Listo. Los usuarios deben cerrar y volver a entrar para tomar los grupos.'
