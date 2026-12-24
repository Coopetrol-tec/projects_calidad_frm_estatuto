"""Acceso al panel: contraseñas, enlaces de acceso por correo y usuarios del panel.

- claves.py: reglas de la contraseña y comparación con la guardada (funciones puras).
- usuarios.py: administradores iniciales (ADMIN_INICIALES) y verificación del ingreso.
- enlaces.py: enlaces de un solo uso para crear o restablecer la contraseña.
- repositorio.py: consultas de las tablas admin_users y admin_password_tokens.

La sesión que se abre al ingresar está en sesiones/panel.py. Las rutas siguen en app.py.
"""
