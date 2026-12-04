# Celulares (panel local)

Panel de escritorio para Debian que detecta teléfonos ADB, guarda titular/grupo/asignación y abre `scrcpy` en el escritorio del operador que inicia la proyección.

## Funciones

- Detecta dispositivos conectados por USB y ADB por Wi‑Fi; actualiza la lista cada 4 segundos.
- Filtra la lista por grupo y por proyección activa, y permite combinar ambos filtros.
- `pccuentas` registra titular, grupo (`Princi`, `VIP`, `BetX`), etiquetas de apps y operadores.
- `pccuentas` puede quitar la ficha/asignación de un teléfono del registro; el teléfono físico no se borra y, si sigue conectado, reaparece como nuevo.
- Los operadores ven teléfonos asignados a su usuario y pueden recibir/controlar su proyección.
- Una proyección iniciada desde Celulares reintenta recuperar el teléfono por Wi‑Fi o USB si pierde la conexión, mientras la aplicación siga abierta en esa sesión.
- En PC Cuentas, **Preparar Wi‑Fi** habilita el modo ADB por la red local; **Volver a USB** lo cierra.
- Guarda metadatos localmente en SQLite. No requiere Firebase ni guarda contraseñas de apps.

## Requisitos para Wi‑Fi con cable conectado para alimentación

El cable queda conectado al hub y scrcpy usa ADB por Wi‑Fi. No es Wi‑Fi Direct ni hotspot: el teléfono debe estar conectado al Wi‑Fi del router, y HostServer debe poder comunicarse con esa misma red local. Si HostServer solo tiene Internet por tethering USB del Moto, puede que no alcance los teléfonos conectados al router. Conectá HostServer a la LAN del router por Ethernet o por una interfaz Wi‑Fi.

El panel puede encender la radio Wi‑Fi del teléfono, pero no conoce ni ingresa la contraseña. Cada teléfono debe tener guardada la red y asociarse al router; si no lo hace automáticamente, conectalo una vez desde Ajustes.

## Instalación en HostServer (Debian 13)

1. Copiá la carpeta `phone-control-local` al servidor.
2. Abrí Terminal, entrá como root con `su -` y andá a la carpeta copiada.
3. Ejecutá `bash install-debian.sh` y aceptá los paquetes `python3-tk`, `adb` y `scrcpy` si Debian los solicita.
4. Abrí **Aplicaciones → Celulares** en cada escritorio XFCE/RDP.
5. En PC Cuentas, actualizá la lista. Seleccioná el teléfono, completá titular, grupo, apps y operadores; pulsá **Guardar asignación**.

## Uso por USB

Conectá el teléfono por USB, desbloquealo y aceptá el aviso RSA de Depuración USB. Es una autorización inicial manual de Android. El operador asignado abre **Celulares**, elige el teléfono y pulsa **Recibir / controlar proyección**.

## Preparar proyección por Wi‑Fi

1. Conectá el teléfono por USB, desbloquealo y asegurate de que ADB lo muestre como autorizado (`device`).
2. Registralo y guardá su asignación en PC Cuentas.
3. Asegurate de que el teléfono esté conectado al Wi‑Fi privado de la misma LAN que HostServer.
4. En PC Cuentas, elegí el teléfono y pulsá **Preparar Wi‑Fi**. La aplicación lo pasa a ADB TCP en el puerto 5555, se conecta y verifica el serial antes de guardar la ruta.
5. El USB puede permanecer conectado para alimentar el celular. Los operadores asignados podrán proyectarlo; Celulares prefiere la ruta Wi‑Fi si está disponible.
6. Para desactivar ADB TCP, elegí el teléfono en PC Cuentas y pulsá **Volver a USB**. Si el teléfono se reinicia o se pierde la ruta Wi‑Fi, repetí **Preparar Wi‑Fi**.

**Seguridad:** mientras ADB TCP/5555 esté activo, otros equipos de esa red local podrían intentar acceder a ADB. Usá solo una red privada de confianza, nunca una red pública o de invitados, y pulsá **Volver a USB** al terminar. No publiques el puerto 5555 en Internet. La aplicación no abre puertos del router ni del firewall.

## Hub USB

El hub de la imagen no muestra una fuente de alimentación externa. Un hub alimentado solo por el puerto USB del servidor no garantiza carga estable para 4–6 teléfonos. Para ese uso, elegí un hub de datos con adaptador de corriente externo y especificación suficiente de potencia/corriente por puerto. Los interruptores individuales del hub pueden cortar también datos; si apagás un puerto, ese teléfono se desconecta de USB y puede dejar de cargar.

## Límites

- Los nombres y etiquetas de apps son manuales. El panel no intenta leer sesiones ni datos privados de apps bancarias o de mensajería.
- La proyección se abre en el escritorio de quien pulsa el botón. Dos personas controlando el mismo teléfono pueden interferir entre sí.
- La reconexión automática depende de que Celulares permanezca abierto en cada sesión que proyecta. Si se cierra el panel, se cierra la sesión RDP o se reinicia el servidor, hay que volver a iniciar la proyección. Esto mejora la recuperación ante cortes, pero no garantiza servicio ininterrumpido 24/7.
- El filtrado del panel es una comodidad, no aislamiento de seguridad: el ADB compartido local también puede invocarse desde una terminal.
- El instalador no modifica reglas udev, firewall ni servicios existentes; instala paquetes, el programa y accesos directos.

## Desinstalación

Como root, eliminar `/opt/golden-phone-panel`, los accesos directos `celulares.desktop` de cada usuario y `/var/lib/golden-phone-panel`. Esta última carpeta guarda el registro de teléfonos; respaldala antes si querés conservarlo.
