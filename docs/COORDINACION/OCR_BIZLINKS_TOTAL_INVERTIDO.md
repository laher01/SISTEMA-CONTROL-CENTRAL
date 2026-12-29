# OCR-BIZLINKS-TOTAL-INVERTIDO — Perfil acumulativo

## Alcance

Añadir una variante fiscal Bizlinks de factura PDF nativa. Se reconoce por
marca de proveedor, encabezado de factura electrónica, referencia Fxxx y
una fila única con importe decimal antes de la etiqueta IMPORTE TOTAL.
Solo se acepta moneda explícita en soles sin indicio de otras monedas.
No se deduce el importe del nombre de archivo, IGV ni subtotal.

## Evolución del catálogo de formatos

El extractor especializado existente en `facturas_estaciones.py` conserva
las reglas JADAL, JABSA y San José. La nueva variante se consulta como
perfil adicional, con evidencia de coincidencia estricta. La detección
genérica y los demás perfiles siguen vigentes. El servicio de aprendizaje
documental ya aplica perfiles de nombres por tenant; no se modifica ni
se amplía automáticamente a campos económicos.

Para incorporar futuros formatos de factura, boleta, guía, RHE, ticket o
voucher: registrar su firma de estructura, tipo de documento, campos,
precedencia, evidencia, confianza y pruebas positivas/negativas. Añadir
reglas especializadas sin sustituir formatos existentes. Ejecutar la
regresión completa y cambiar la versión de caché cuando cambie extracción.
Ante firmas ambiguas, mantener revisión humana. No generar vinculaciones
de pagos basadas únicamente en coincidencia de importe; conservar controles
de identidad, permisos, duplicados y tenant. No guardar documentos fiscales
reales en GitHub; usar muestras sintéticas.

## Validación y recuperación

Tres PDF originales revisados localmente; los tres importes coincidieron
con la representación visual. Las pruebas publicables son sintéticas.
No eliminar documentos pendientes: el cambio de versión invalida la
extracción previa y permite reprocesar el archivo desde su registro
existente. El nuevo despliegue requiere CI, respaldo y restauración
aislada comprobada por el workflow vigente.
