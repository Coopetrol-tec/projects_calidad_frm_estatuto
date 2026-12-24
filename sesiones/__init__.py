"""Sesiones del asociado y del panel, protección CSRF y límites de intentos fallidos.

- tokens.py: token CSRF de los formularios y huella de los tokens que se guardan en la base.
- asociado.py: sesión del asociado, guardada en la base (la cookie solo lleva un identificador).
- panel.py: perfiles, usuario del panel en sesión y control de acceso por perfil.
- limites.py: límites de intentos fallidos, compartidos por todos los procesos.

Usan Flask (session, g, redirecciones) y bd.py, pero no importan app.py.
"""
