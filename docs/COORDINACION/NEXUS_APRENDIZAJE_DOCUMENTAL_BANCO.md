# NEXUS-APRENDIZAJE-001 — Banco de formatos y aprendizaje documental

Responsabilidad: módulo 11 NEXUS IA, coordinado con módulo 10 OCR/PDF.
Base: main 717ffa004ebe8a5f5c03e8ffe2ebd39e7de68d0f, PR #545 ya desplegado.
Rama: feat/nexus-banco-aprendizaje-documental-20261228.

## Alcance de este PR

Banco de evaluación aislado, catálogo de 100 firmas estructurales públicas de
prueba, métricas reproducibles y pruebas del evaluador. Sin activación de
plantillas fiscales, modificaciones de rutas, BD, fórmulas, OCR de producción,
autenticación o despliegue. No pretende sustituir el motor OCR ni alterar
expedientes. Los PDF fiscales reales permanecen fuera del repositorio.

Reutilizar y revisar antes de implementar el flujo transaccional:
- PR #289: propuesta de casos/reglas OCR en borrador (migración 0041 antigua,
  no aplicarla sobre main actual sin reconciliar el grafo).
- PR #304/#321: observación documental y contexto de solo lectura, no duplicar.
- PR #314: frontera OCR/NEXUS.
- docs/futuro/nexus/10_CONTINUOUS_LEARNING_SYSTEM.md: arquitectura de aprendizaje
  continuo ya diseñada.
- app/services/aprendizaje_documental.py: perfiles de razón social por RUC,
  tipo de parte, formato y tenant; no confundir con plantillas de geometría.

## Datos y reproducibilidad

Hyperbots Inc., *Synthetic Varied-Template Documents* (2026), CC BY 4.0:
https://huggingface.co/datasets/hyperbots-inc/synthetic-varied-templates .
Revisión 8a7c1e4923baefcfc4f75d1882ee91bccb554906, SHA-256 de metadata.jsonl
d9dbacc492c4897e1fd2bc4ace3b7eab10f361a4d4b4d443fb64c9b2c9fff0db.
El manifiesto adjunto deriva solo identificadores, firmas, disposición y tipo
de esta fuente; conservar atribución. 100 estructuras distintas internamente,
10 tipos de documento, 200 ejemplos emparejados (limpio y deteriorado).
No se ha comprobado equivalencia geométrica con todos los formatos históricos
de FACT CENTRAL: no denominarlos 100 nuevos proveedores peruanos.

Los autores recomiendan reservar esta colección para evaluación, no para
aprendizaje. El texto anotado es de referencia, no una salida OCR medida.
Las pruebas no contienen documentos personales ni utilizan servicios de la VPS.

Descargar localmente (fuera del repositorio) el archivo versionado:
https://huggingface.co/datasets/hyperbots-inc/synthetic-varied-templates/resolve/8a7c1e4923baefcfc4f75d1882ee91bccb554906/data/test/metadata.jsonl

Desde backend:
```bash
PYTHONPATH=. python scripts/evaluar_nexus_plantillas.py /ruta/metadata.jsonl
PYTHONPATH=. python scripts/evaluar_nexus_plantillas.py /ruta/metadata.jsonl --ocr-dir /ruta/ocr
```

El directorio OCR opcional contiene archivos de texto por identificador de
muestra, obtenidos independientemente desde las imágenes; reporta la cantidad
efectiva de documentos. La prueba no modifica, concilia ni contabiliza.
No descarga datos en el CI, y las pruebas del script usan casos sintéticos.

### Línea base de texto anotado (main posterior a PR #545)

| Variante | Documentos | Total esperado | Total correcto / incorrecto / ausente | Fecha correcta / incorrecta / ausente |
|---|---:|---:|---:|---:|
| Limpia | 100 | 90 | 9 / 36 / 45 | 21 / 6 / 73 |
| Deteriorada | 100 | 90 | 10 / 36 / 44 | 21 / 6 / 73 |

Resultados exclusivamente de texto inglés internacional. No extrapolar la
exactitud a documentos SUNAT, ni afirmar que el OCR visual se evaluó con el
texto de referencia. La autoridad fiscal no proviene de estas muestras.

### Línea base visual con OCR local independiente

Se descargaron y verificaron los 200 JPEG de la revisión fijada, y se
transcribieron mediante Tesseract local (idioma eng, psm 6, sin el
preprocesamiento/configuración de producción). Dos imágenes requirieron
reintento después de finalizar la descarga; ninguna quedó sin evaluar.
Se comparó contra las anotaciones normalizadas, sin suministrar valores
esperados al extractor.

| Variante | Documentos | Total esperado | Total correcto / incorrecto / ausente | Fecha correcta / incorrecta / ausente |
|---|---:|---:|---:|---:|
| Limpia | 100 | 90 | 11 / 34 / 45 | 21 / 6 / 73 |
| Deteriorada | 100 | 90 | 6 / 26 / 58 | 13 / 4 / 83 |

El informe agregado completo se conserva en
NEXUS_BANCO_PLANTILLAS_RESULTADOS.json. Las imágenes y textos OCR de las
muestras no se agregan al repositorio.

### Fuentes complementarias para ampliar los ensayos

- FATURA, Limam, Dhiaf y Kessentini, 2023: 50 estructuras y 10.000 documentos,
  CC BY 4.0, https://doi.org/10.5281/zenodo.10371464 . Pendiente de importar
  sus particiones de entrenamiento/evaluación y deduplicar las estructuras.
- SUNAT CPE: https://cpe.sunat.gob.pe/tipos_de_comprobantes/factura .
  Usar definiciones y XML UBL válidos como evidencia semántica, no convertir
  documentos internacionales en comprobantes peruanos.
- Ejemplos públicos de representación impresa: Greenter
  https://greenter.dev/files/greenter-factura-preview.pdf ; manual SOLSE/Odoo
  https://solse.pe/web/content/4962/manual-odoo-20-facturacion-electronica-solse.pdf ;
  diseños A4/A5/ticket de NubeFact. Investigar licencias y usar datos de prueba,
  no copiar documentos privados ni referencias bancarias.

## Siguiente etapa del Continuous Learning System (no implementada aquí)

1. Extraer texto y coordenadas mediante OCR/PDF existente; preferir XML
   autenticado/validado cuando esté disponible y no inventar tipos de documento.
2. Fingerprint normalizado de tipo, etiquetas, geometría relativa, orden
   de bloques y formato de moneda/fecha. Ignorar valores, nombres, RUC,
   números, códigos y color como identidad de una estructura.
3. Buscar perfiles activos con puntuación de similitud e identificación de
   campos. Si hay ambigüedad o falta evidencia, registrar caso NEXUS privado.
4. Proponer un perfil declarativo (sin código arbitrario ni regex no acotada)
   a partir de ejemplos confirmados y correcciones autorizadas. Nunca
   autoaprender instrucciones de texto incrustadas en un documento.
5. Gate de calidad: validar con muestras independientes de la plantilla,
   negativas y formatos conocidos; comprobar correspondencia con XML
   y controles vigentes cuando existan. No usar la misma muestra como
   única evidencia, ni inferir importes o identidades de forma especulativa.
6. Publicar una versión de perfil de alcance tenant solo si supera criterios
   deterministas, autorización de política y validaciones independientes. En
   evidencia insuficiente solicitar validación específica, sin actualizar
   código ni detener el resto del lote. Auditoría, revisión y desactivación
   inmediata por perfil. Perfiles globales requieren datos de prueba no privados
   y autorización de plataforma.
7. Reprocesar bajo el mismo tenant, documento e identificadores, preservando
   cache versionada, duplicados, permisos, trazabilidad y las fórmulas
   económicas existentes. Nunca aprobar pagos por coincidencia de monto.

Criterio de cierre del módulo: nuevas estructuras verificadas se incorporan a
un catálogo persistente de perfiles, se reutilizan sin nuevo PR por cada caso
y se mantienen en cuarentena las no verificadas. No permitir aprendizaje
autónomo que modifique código, reglas tributarias, seguridad, o tenant.
