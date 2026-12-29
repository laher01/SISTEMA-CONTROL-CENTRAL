# NEXUS — Fase 2: aprendizaje documental incremental seguro

## Antecedentes y alcance

- PR #545: conserva intacta la corrección Bizlinks y la versión de caché OCR.
- PR #546: banco de 100 firmas de diseño distintas, 200 variantes (limpias/deterioradas).
  La fuente está destinada a evaluación; **no es un corpus de entrenamiento ni semilla fiscal**.
- PR #289: antecedente de casos/reglas OCR, no integrado. No trasladar reglas de valor
  constante ni su migración histórica: aprender la posición/regla, jamás el importe.
- PR #304/#314/#321: iniciativas NEXUS anteriores. Esta fase no duplica modelos de
  asistencia contextual ni reemplaza OCR; extiende la confirmación humana existente.

## Flujo implementado

1. Se conserva toda la extracción OCR/PDF, clasificación y caché técnica existente.
2. NEXUS reconoce una estructura mediante una huella versionada que incluye tipo,
   método, familia de formato, emisor nativo y orden de etiquetas permitidas.
   La huella no contiene texto, nombres, fechas, montos ni RUC en claro.
3. La confirmación existente, realizada por el administrador del tenant, aporta reglas
   declarativas cuando existe una sola posición inequívoca y su valor coincide con la
   confirmación humana. Debe confirmar RUC emisor, serie y correlativo nativos.
   La regla almacena etiqueta y posición (antes, después, fila anterior/siguiente o
   valor delimitado después de dos puntos en OCR plano). No se ejecuta código de documentos.
4. Primera coincidencia: CANDIDATO. Con tres documentos activos distintos (identidad
   fiscal, SHA y documento únicos): VALIDADO. El mismo comprobante vuelto a cargar,
   incluso con otro SHA, no suma evidencia. Las sugerencias del propio perfil no sirven
   como evidencia de activación. Una discrepancia humana bloquea el perfil; una corrección
   de identidad de una muestra también bloquea su perfil. No hay reactivación tácita.
5. Reutilización: con el mismo tenant, emisor, huella y regla, se vuelve a extraer el
   valor del nuevo archivo, únicamente si el campo no existe. Cada sugerencia tiene
   origen NEXUS_PERFIL_DOCUMENTAL, evidencia y requiere_confirmacion. La regla no
   sustituye lecturas existentes, ni una cifra cero.
6. La automatización fiscal de FACT/RHE exige confirmación humana si hay sugerencias
   NEXUS aunque el umbral configurable de confianza sea menor. El usuario conserva
   la confirmación y creación asistida ya existentes. Las referencias GRE y la lógica
   de pagos, conciliación y comisiones no se cambian. La caché OCR no guarda sugerencias.
7. La retirada MISD de una muestra reduce las evidencias vigentes, sin nuevas FK a
   documentos; un perfil deja de aplicarse si quedan menos de tres. En reprocesamiento
   se descartan sugerencias guardadas y se consultan las reglas vigentes.

## Datos y migración

Migración 0055, hija de 0054. Crea únicamente perfiles_documentales_nexus y
muestras_perfil_nexus. Las reglas y evidencias están aisladas por tenant; FK compuesta
impide asignar una muestra a un perfil de otro tenant. No se guardan los valores
fiscales confirmados nuevamente en el catálogo. Se conserva CorreccionIA original y
se auditan alta, validación y bloqueo. Downgrade retira solo las nuevas tablas;
**perdería el catálogo nuevo**, por lo que no debe ejecutarse en producción sin respaldo.

## Límites del piloto

- Importe total para FACT/RHE y fecha de emisión para FACT/RHE/GRE/RET,
  documentos de una página con tipo y emisor nativo reconocidos, etiquetas
  admitidas y sin conflicto de tipo. OCR plano exige delimitadores inequívocos.
- No aprende una identidad fiscal ausente, vouchers, boletas sin tipo fiscal propio,
  tickets, etiquetas arbitrarias ni documentos con OCR incompleto. No reclasifica
  documentos ni valida tributariamente un comprobante. No hace entrenamiento autónomo
  de redes neuronales. Un nuevo léxico o tipo fiscal requiere ampliar la cobertura
  con pruebas, no insertar código a partir de documentos.
- El administrador confirma manualmente los tres primeros ejemplos; los roles
  operativos mantienen su flujo previo. No todos los documentos nuevos cumplen
  estos criterios. El botón Reprocesar permite volver a revisar archivos pendientes.
- El bloqueo queda registrado y no tiene interfaz de desbloqueo en este piloto;
  se necesita revisión de evidencia y un mecanismo administrativo explícito en fase
  posterior. Ninguna regla se comparte entre tenants ni entre emisores.
- Banco público: repetición offline sobre las 200 transcripciones conservadas;
  resultado agregado idéntico al banco publicado. No afirmar métricas de SUNAT
  ni mejora de precisión general a partir del corpus internacional.

## Comprobación local

Python 3.13, SQLite aislada, pytest con pruebas seleccionadas (sin conftest de
aplicación completa): 84 pruebas + 13 subpruebas, incluidos OCR anterior,
banco, Bizlinks, aprendizaje incremental, duplicados, permisos, aislamiento,
bloqueo, MISD, OCR plano, guardia fiscal con umbral bajo y migración reversible.
La CI completa y PostgreSQL deben verificarse sobre el SHA final del PR.
Sin integrar, sin desplegar y sin tocar datos operativos.
