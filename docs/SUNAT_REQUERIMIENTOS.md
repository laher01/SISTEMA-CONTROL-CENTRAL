# Fiscalización SUNAT: preparación supervisada

Extiende el módulo de Observaciones SUNAT (#479) sin reemplazar la recepción OCR
ni la auditoría documental de registros (#478). No se realizan escrituras, cambios
en expedientes ni consultas externas.

## Operación

1. Cargar PDF de esquela/requerimiento (texto nativo; hasta 20 MB, 100 páginas
   y un millón de caracteres extraídos). Se conserva el resumen Anexo 01.2.
2. Verificar las solicitudes detectadas contra el texto y su página original.
   Las condiciones, negaciones, alternativas y tipos ambiguos quedan en revisión
   manual. No se deducen obligaciones de una mención documental o de la normativa.
3. Verificar el RUC del contribuyente (detectado solo de etiqueta explícita o
   aportado por el operador). Si hay RUC contradictorios no se contrasta.
4. Seleccionar las solicitudes aplicables a las facturas del Anexo 01.2 y
   confirmar el alcance. La huella SHA-256 del PDF debe coincidir al releerlo.
5. El contraste usa la identidad exacta del emisor, receptor, serie,
   correlativo normalizado y fecha. Restricción por tenant, documentos activos
   relacionados, expedientes no eliminados, aprobación y ámbito gerencial.
   Secretaría respeta los permisos de Registros y Documentos.
6. Abrir los originales usando la descarga autorizada existente, y seleccionar
   únicamente los archivos verificados. Descargar una lista de preparación de
   texto con nombres, IDs, referencia y solicitud. No descarga en bloque ni
   envía nada a SUNAT.

## Límites

El reconocimiento inicial es determinista y conservador: filas de factura del
Anexo 01.2 con la estructura previamente ensayada, hasta 250 referencias y 100
solicitudes; no presume completitud. Las filas de otros formatos, notas de
crédito, texto partido, anexos distintos, PDF escaneados, condiciones y
requerimientos no reconocidos requieren revisión manual. El contraste no
verifica el contenido de los archivos candidatos ni su validez fiscal; no se
afirma que esté satisfecho un requerimiento. Los datos del PDF no se envían a
proveedores de IA. NEXUS, OCR y reglas económicas permanecen independientes.

## Validación

Pruebas con PDF nativo sintético, sin datos tributarios reales. Verificar lectura
histórica, confirmaciones, aislamiento, documentos eliminados y pendientes,
ámbito gerencial, permisos de Secretaría y cambios de PDF. La validación con una
esquela real autorizada y sus anexos sigue pendiente.

### Formato tabular del Anexo 02 y tablas rotadas

El lector reconstruye los ítems numerados conservando su texto y condiciones.
Reconoce filas del Anexo 01.2 extraídas antes de su encabezado cuando este
identifica explícitamente el detalle de comprobantes. Las fechas cortas se
resuelven con evidencia inequívoca de orden y año; las ambiguas requieren revisión.
Cuando el Anexo 02 limita el alcance a diez comprobantes por proveedor, se
seleccionan hasta diez solo si la lectura está completa y coinciden las
selecciones por base y total; empates o discrepancias bloquean el contraste.
La confirmación de cada condición es humana. Cuadros, contratos, estados de
cuenta y libros permanecen en revisión manual. No acredita cumplimiento.

Prueba privada con PDF real de seis páginas: ocho referencias y siete ítems
identificados. Se conserva la advertencia de diferencia aritmética original.
Los datos identificativos y el PDF real no se incorporan al repositorio.
Las pruebas versionadas emplean exclusivamente documentos sintéticos.
