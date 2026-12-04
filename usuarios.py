"""Administración de usuarios de la app (se corre en el servidor o en local).
    python3 usuarios.py alta <email>     crea el usuario y muestra una contraseña temporal (una sola vez)
    python3 usuarios.py reset <email>    nueva contraseña temporal; reactiva y desbloquea
    python3 usuarios.py baja <email>     desactiva (no borra: la auditoría conserva su historia)
    python3 usuarios.py lista"""
import getpass
import sys

import auth
import db

USO = __doc__
con = db.conectar()
quien = "admin:" + getpass.getuser()
cmd, args = (sys.argv[1] if len(sys.argv) > 1 else ""), sys.argv[2:]

try:
    if cmd == "alta" and len(args) == 1:
        print(f"Usuario creado. Contraseña temporal (se muestra una sola vez): {auth.crear_usuario(con, args[0], quien)}")
    elif cmd == "reset" and len(args) == 1:
        print(f"Contraseña temporal (se muestra una sola vez): {auth.resetear(con, args[0], quien)}")
    elif cmd == "baja" and len(args) == 1:
        auth.desactivar(con, args[0], quien)
        print("Usuario desactivado.")
    elif cmd == "lista":
        for u in con.filas("SELECT email, activo, creado_por, creado_el FROM usuarios ORDER BY email"):
            print(u)
    else:
        print(USO)
except auth.ErrorAuth as e:
    sys.exit(f"Error: {e}")
