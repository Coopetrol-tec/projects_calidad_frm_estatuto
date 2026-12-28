# Requisitos y criterios de aceptación

Qué debe hacer la aplicación, cómo se comprueba y qué prueba automática lo verifica. Un cambio
que altere un requisito actualiza esta tabla en el mismo PR.

- **Estado del documento**: borrador técnico (versión 1.5.0). Debe aprobarlo el dueño del
  producto; hasta entonces, los criterios describen el comportamiento vigente.
- **Pruebas**: `tests/` (SQLite), `tests_pg/` (PostgreSQL) y `tests_e2e/` (navegador, con revisión
  de accesibilidad). El CI las ejecuta en cada cambio (ver [FLUJO_CI_CD.md](FLUJO_CI_CD.md)).
- "Asociado" se lee "empleado" en la instancia de empleados (RF-22).

## Requisitos funcionales

### Asociado

| RF | Requisito | Criterio de aceptación | Pruebas |
|---|---|---|---|
| RF-01 | Validar la condición de asociado con documento y fecha de expedición | Documento solo con dígitos, máximo 10; fecha válida. Con datos de la base vigente se entra al formulario | `test_validacion_documento`, `test_formulario_tiene_pattern`, `test_asociado_valida_sus_datos_registra_una_propuesta_y_finaliza` (E2E) |
| RF-02 | Autorización de tratamiento de datos antes de continuar | Sin la casilla marcada no se crea la sesión y se informa el motivo; con ella se guarda la fecha de la autorización en cada propuesta | `test_rf02_sin_autorizacion_de_datos_no_ingresa` |
| RF-03 | No revelar quién es asociado | Un documento inexistente y una fecha errada producen la misma respuesta | `test_rf03_documento_inexistente_y_fecha_errada_responden_igual` |
| RF-04 | Consultar el Estatuto y elegir el apartado con un clic | Al hacer clic sobre un texto editable se abre el formulario con la referencia; sobre uno no editable se muestra el aviso | `test_asociado_valida_sus_datos_registra_una_propuesta_y_finaliza` (E2E), `test_enlace_saltar_al_contenido_y_busquedas_con_etiqueta` |
| RF-05 | Registrar la propuesta (tipo, texto, justificación, modalidad y grupo) | Los campos obligatorios se validan; la propuesta queda pendiente y con número | `test_finalizar_envia_un_correo_consolidado`, `test_cuota_diaria_de_propuestas`, E2E del asociado |
| RF-06 | Impedir propuestas sobre textos no editables | La restricción no se elude con mayúsculas, espacios ni variantes del número | `test_variantes_de_un_articulo_bloqueado_no_lo_eluden`, `test_articulo_bloqueado_se_rechaza_aunque_cambien_mayusculas`, `test_restriccion_bloquea_la_propuesta_y_al_retirarla_se_admite` |
| RF-07 | Aceptar solo referencias del Estatuto vigente | Una referencia inexistente o manipulada se rechaza; se guarda el texto del Estatuto, no el que envía el navegador | `test_rechaza_referencias_que_no_existen`, `test_rechaza_referencia_manipulada`, `test_guarda_la_referencia_del_estatuto_y_no_la_del_navegador`, `test_acepta_la_referencia_mas_larga_del_estatuto` |
| RF-08 | Finalizar con un único correo de confirmación, sin bloquear si el correo falla | Un solo correo con todas las propuestas de la sesión; si el servidor de correo falla, se finaliza igual y se reintenta después | `test_finalizar_envia_un_correo_consolidado`, `test_doble_clic_no_duplica`, `test_smtp_caido_no_bloquea_y_registra_error`, `test_una_fallida_se_reintenta_hasta_el_maximo`, `test_una_pendiente_abandonada_se_envia` |
| RF-09 | Cada asociado ve solo sus confirmaciones | La confirmación de otra persona responde como inexistente | `test_rf09_cada_asociado_ve_solo_sus_confirmaciones` |

### Panel: Administrador y Comisión

| RF | Requisito | Criterio de aceptación | Pruebas |
|---|---|---|---|
| RF-10 | Cargar o reemplazar la base de asociados (CSV/XLSX) | Modos "reemplazar" y "agregar"; el correo es opcional; un modo inválido no toca la base | `test_carga_base_con_correo`, `test_modo_agregar_sin_columna_conserva_correo`, `test_modo_de_carga_invalido_no_toca_la_base`, E2E del Administrador |
| RF-11 | Reemplazar el PDF del Estatuto y regenerar las zonas | Un archivo inválido, fuera de los límites (300 páginas, 53 cm por lado, 120 s) o que falla al procesarse no reemplaza el vigente; con propuestas existentes se exige confirmación; cada PDF queda como versión y cada propuesta conserva la suya | `test_un_archivo_invalido_no_reemplaza_el_estatuto`, `test_un_pdf_fuera_de_limites_no_reemplaza_el_estatuto`, `test_si_el_procesamiento_falla_el_estatuto_queda_como_estaba`, `test_si_excede_el_tiempo_no_cambia_el_estatuto_vigente`, `test_cargar_el_estatuto_lo_procesa_y_registra_la_version`, `test_con_propuestas_el_reemplazo_exige_confirmacion`, `test_las_propuestas_conservan_la_version_sobre_la_que_se_hicieron`, `test_el_pdf_de_una_version_se_descarga_desde_el_panel` |
| RF-12 | Marcar y habilitar textos no editables | Solo el Administrador; una restricción sin referencia válida no se guarda; se avisa cuáles no existen en un Estatuto nuevo | `test_restriccion_bloquea_la_propuesta_y_al_retirarla_se_admite`, `test_restriccion_invalida_no_se_guarda`, `test_la_comision_no_gestiona_restricciones`, `test_avisa_los_textos_no_editables_que_no_estan_en_el_estatuto_nuevo` |
| RF-13 | Configurar enlaces institucionales, título y máximo de propuestas por persona y día | Valores válidos se guardan; inválidos se rechazan (el máximo, entre 1 y 1000); el máximo nuevo aplica de inmediato y el cambio queda en la auditoría con el valor anterior y el nuevo; la Comisión no puede cambiarlos | `test_configuracion_valida_se_guarda`, `test_configuracion_invalida_se_rechaza`, `test_comision_no_modifica_configuracion`, `test_el_panel_muestra_y_guarda_el_maximo_diario`, `test_maximo_diario_invalido_no_se_guarda`, `test_cuota_diaria_de_propuestas` |
| RF-14 | Consultar, buscar y filtrar propuestas | Filtro por estado; búsqueda por texto y por número; listado paginado que conserva los filtros | `test_listado_filtra_por_estado_y_busca_por_numero`, `test_el_listado_de_propuestas_se_pagina_y_conserva_los_filtros`, E2E de la Comisión |
| RF-15 | Exportar el consolidado a Excel | Incluye estado, unificaciones, historial y versión del Estatuto; sin inyección de fórmulas | `test_excel_incluye_estado_unificacion_e_historial`, E2E del Administrador |
| RF-16 | Ingreso al panel con correo y contraseña individuales | Mensaje genérico ante error; usuario inactivo no entra; bloqueo tras 5 fallos; contraseñas comunes rechazadas | `test_admin_ingresa_al_dashboard_y_comision_a_propuestas`, `test_ingreso_fallido_da_un_mensaje_generico`, `test_usuario_inactivo_no_ingresa`, `test_bloqueo_por_correo_tras_cinco_fallos`, `test_rechaza_contraseñas_comunes` |
| RF-17 | Primer ingreso y recuperación con enlace de un solo uso (1 h) | El enlace usa `PUBLIC_URL`; vence; al usar uno se anulan los demás; un correo desconocido recibe la misma respuesta | `test_recuperar_envia_enlace_con_public_url_y_permite_crear_contraseña`, `test_recuperar_con_correo_desconocido_responde_igual_y_no_envia`, `test_enlace_vencido_no_sirve`, `test_pedir_otro_enlace_no_anula_el_vigente_y_usar_uno_anula_todos` |
| RF-18 | Perfiles Administrador y Comisión | La Comisión solo usa Propuestas (consulta y decide) | `test_comision_solo_entra_a_propuestas`, `test_comision_consulta_y_decide`, E2E de la Comisión |
| RF-19 | Gestión de usuarios del panel | Crear, cambiar perfil, activar o desactivar, reenviar enlace; nadie se desactiva a sí mismo | `test_admin_crea_usuario_y_se_envia_el_enlace`, `test_admin_no_puede_desactivarse_ni_quitarse_el_perfil`, `test_admin_cambia_perfil_y_desactiva_a_otro`, `test_reenviar_enlace`, E2E del Administrador |
| RF-20 | Decidir cada propuesta con observación e historial | Acepta, Rechaza o Unifica con observación obligatoria; la unificación se valida y se puede revertir; Enter en un campo no decide | `test_observaciones_son_obligatorias`, `test_acepta_registra_estado_e_historial`, `test_unifica_valida_el_destino`, `test_unifica_enlaza_ambas_propuestas_y_se_puede_revertir`, `test_enter_en_un_campo_no_registra_una_decision` |
| RF-21 | Administradores iniciales y acceso de emergencia | `ADMIN_INICIALES` crea usuarios sin contraseña y no pisa cambios del panel; el comando de emergencia exige una contraseña válida | `test_parse_admin_iniciales`, `test_admin_iniciales_se_crean_sin_contraseña`, `test_sembrar_no_pisa_cambios_hechos_en_el_panel`, `test_comando_de_emergencia_restablece_un_administrador` |
| RF-22 | Dos instancias (asociados y empleados) | Cada una con sus textos y datos | `test_textos_por_defecto_dicen_asociado`, `test_instancia_de_empleados_dice_empleado` |
| RF-23 | Corregir referencias guardadas cuando cambia el procesamiento del Estatuto | Propuestas y restricciones se actualizan; si la base falla, no se reemplaza la estructura | `test_mapeo_de_referencias_v3_a_v4`, `test_regenerar_corrige_propuestas_y_restricciones`, `test_si_falla_la_base_no_se_reemplaza_el_json` |

## Requisitos no funcionales

| RNF | Requisito | Criterio de aceptación | Verificación |
|---|---|---|---|
| RNF-01 | Accesibilidad WCAG 2.1 nivel AA | Ninguna pantalla de los tres recorridos tiene hallazgos graves o críticos de axe-core | `tests_e2e` (job "Extremo a extremo y accesibilidad") |
| RNF-02 | Trazabilidad de las acciones del panel | Cada ingreso, carga, decisión y cambio de usuario queda con usuario, fecha e IP; la pista no se puede modificar ni borrar | `test_las_acciones_del_panel_quedan_con_usuario_y_fecha`, `test_el_ingreso_y_la_decision_quedan_registrados`, `test_la_pista_de_auditoria_es_de_solo_insercion` |
| RNF-03 | Integridad de los datos en la base | Estados, perfiles y relaciones inválidos los rechaza la propia base | `test_la_base_rechaza_datos_fuera_de_dominio_o_sin_referencia`, `test_la_base_de_la_aplicacion_esta_en_la_ultima_version_con_sus_restricciones` |
| RNF-04 | Actualizaciones sin pérdida de datos | Las migraciones se aplican una vez, en una transacción; si una falla, la base queda como estaba | `test_base_1_4_0_con_datos_antiguos_se_actualiza_sin_perder_filas`, `test_si_una_migracion_falla_la_base_queda_como_estaba`, `test_dos_procesos_que_arrancan_a_la_vez_aplican_las_migraciones_una_sola_vez` |
| RNF-05 | Protección contra intentos repetidos y abuso | Límites de intentos persistentes y compartidos entre procesos; cuota diaria de propuestas por cédula (ajustable, nunca sin límite); cuerpos grandes rechazados | `test_cinco_fallos_bloquean_la_cedula_en_cualquier_worker`, `test_cuota_diaria_vigente`, `test_la_espera_crece_con_cada_bloqueo_hasta_el_maximo`, `test_cuerpo_grande_en_ruta_publica_recibe_413` |
| RNF-06 | Sesión del asociado sin datos personales en la cookie | La cookie solo lleva un identificador; la sesión vence por inactividad y al salir se revoca. Mientras la persona usa la página (escribe, hace clic, se desplaza) la sesión no vence; tras 30 minutos sin uso la página la cierra sola, con aviso 2 minutos antes | `test_la_cookie_no_lleva_datos_del_asociado`, `test_la_sesion_vence_por_inactividad`, `test_salir_revoca_la_sesion_aunque_se_conserve_la_cookie`, `test_la_actividad_en_la_pagina_mantiene_la_sesion`, `tests_e2e/test_sesion.py` |
| RNF-07 | Rendimiento del panel | El listado se pagina (100 por página) y la estructura del Estatuto se lee una vez por cambio | `test_el_listado_de_propuestas_se_pagina_y_conserva_los_filtros`, `test_la_estructura_se_lee_una_vez_por_cambio_del_archivo` |
| RNF-08 | Ejecución con privilegios mínimos | Los contenedores corren sin privilegios de administrador y con límites de memoria y CPU | Job "Imagen de Windows sin privilegios" (`tests/probar-imagen-windows.ps1`) |
| RNF-09 | Recuperación ante fallas | Respaldo diario cifrado y restauración comprobada dentro del RTO | [PLAN_RECUPERACION.md](PLAN_RECUPERACION.md) y su acta de simulacro |
| RNF-10 | Calidad del código | Pruebas, cobertura ≥ 75 %, bandit, ruff, mypy y pip-audit sin hallazgos | Job "Pruebas" del CI |
