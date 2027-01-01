# NEXUS IA — auditoría y evolución H3 (R → C → T)

**Proyecto:** FACT CENTRAL · laher01/SISTEMA-CONTROL-CENTRAL.
**Base de trabajo:** main d83f0dc7be58a938be4e146eda7932da62b61718
(PR #546). No integrar ni desplegar en esta fase.

## Hallazgos

- La entrada «PODEMOS HABLAR» no coincidía con los saludos exactos; la
  respuesta de reserva resumía compras, estados y documentación de la pantalla.
  Confundía una petición social con una consulta de datos.
- El proveedor LLM era opcional. La URL configurada ocasionaba el envío de
  contexto operativo, fragmentos de documentación y un historial suministrado
  por el navegador. No existía memoria server-side para este diálogo.
- Los especialistas de expedientes, compras, ítems, RUC y pantalla ya existen.
  Los módulos de fórmulas y propuestas de pago tienen sus propios contratos:
  no duplicarlos ni ejecutarlos a través del nuevo diálogo.
- PR #546 integra perfiles estructurales y evidencias de aprendizaje por tenant.
  NEXUS consulta el estado del banco existente; no añade otro extractor, no
  modifica plantillas OCR, ni cambia confirmaciones y umbrales de aprendizaje.
- Issue #302 H3 y #229, más la frontera IA/OCR del H1/H2, orientan este trabajo.
  H4 (alertas) y H5 (integración GitHub y despliegue supervisado) requieren
  sus propios criterios y autorización. Etapa 7 comercial queda fuera.

## Arquitectura aplicada en la rama

1. Reconocer saludos, conversación, agradecimientos, capacidades, recuerdo y
   confirmación/cancelación antes de consultar datos de la pantalla.
2. Reutilizar especialistas determinísticos y separar preguntas no reconocidas:
   solicitar aclaración en vez de mostrar montos o fuentes irrelevantes.
3. Memoria autenticada en tabla independiente `conversaciones_nexus`
   (migración aditiva 0057_nexus, posterior a 0056_ger, reversible). UUID generado por el servidor,
   tenant + cuenta + rol + miembro/usuario/gestor efectivos. Se conserva tema,
   referencia del último expediente autorizado, y propuesta pendiente.
   Se revalida el expediente y el ámbito al ejecutar. El frontend guarda
   únicamente el UUID en sessionStorage por actor; no guarda el texto
   ni el consentimiento externo. El cambio de rol remonta el componente.
4. Vencimiento por dos horas de inactividad; las conversaciones vencidas no
   se recuperan y se limpian con la próxima consulta NEXUS del tenant.
   Una propuesta expira a los cinco minutos y se consume o cancela ante
   la siguiente interacción. «Nueva conversación» vacía el estado.
   El historial externo opcional tiene un máximo de seis mensajes de hasta
   2.000 caracteres cada uno, únicamente de los turnos con proveedor y
   consentimiento. Al retirar consentimiento en una consulta, se elimina.
   No se almacenan respuestas de especialistas en esa memoria.
   El borrado físico periódico de conversaciones de tenants inactivos
   queda como pendiente de explotación; no existe un trabajador de fondo nuevo.
5. El orquestador ofrece dos herramientas de lectura supervisada
   (pendientes y compras), con confirmación explícita, ámbito actual y auditoría.
   El modelo puede sugerir únicamente un nombre de la lista cerrada, sin
   parámetros, IDs, SQL, URLs ni ejecución autónoma. No existen herramientas
   de escritura en este contrato. Los reprocesos/retiradas/pagos siguen
   mediante los módulos y permisos ya establecidos.
6. El aprendizaje documental permanece íntegro: administrador recibe
   conteos de estados registrados en los perfiles de su tenant; otras
   funciones reciben la explicación del mecanismo, sin conteos globales.
   Un perfil registrado como VALIDADO no implica vigencia futura:
   el servicio existente verifica evidencias al reutilizarlo.
7. Cerrar accesos en NEXUS para ámbitos incompletos y para la agregación
   documental de Gerencia. Secretaría dispone de conversación local,
   pero no de un bypass de sus permisos por módulo mediante el chat.

## Proveedor externo y costes

El contrato actual es HTTPS compatible con Chat Completions, sin dependencias
adicionales. El backend exige configurar tanto proveedor como
`FC_NEXUS_LLM_PERMITIR_TEXTO=true` y consentimiento explícito por diálogo.
Sin ellos solo funciona el motor local; **ninguna API de IA externa se ha
activado ni probado con una clave real**. El texto escrito por la persona y
el diálogo externo acotado pueden enviarse; no se incluyen automáticamente
datos de PostgreSQL, nombres del actor, documentos, ni Knowledge Base técnica.
Se bloquean identificadores/credenciales evidentes; esto no sustituye una
política de privacidad, contrato de tratamiento o clasificación de datos.
Las integraciones existentes RUC/Internet conservan sus controles independientes.

Variables (configurar por secreto protegido; nunca colocar claves en Git):
`FC_NEXUS_LLM_URL`, `FC_NEXUS_LLM_TOKEN`, `FC_NEXUS_LLM_MODEL`,
`FC_NEXUS_LLM_TIMEOUT_SECONDS`, `FC_NEXUS_LLM_PERMITIR_TEXTO`,
`FC_NEXUS_LLM_MAX_OUTPUT_TOKENS` (600 por defecto, máximo interno 1200).
Solo endpoints HTTPS; no seguir redirecciones; respuesta limitada; fallback
local ante errores. Las consultas locales no consumen tokens de ese proveedor.

Evaluación referencial de texto, 28/12/2026: 1.000 solicitudes externas con
2.000 tokens de entrada y 500 de salida cada una (2M entrada, 0,5M salida);
USD, sin impuestos, búsquedas externas, almacenamiento, ni otras tarifas.
El historial, tokens de razonamiento y volumen real pueden variar.

| Proveedor/modelo | USD/M entrada | USD/M salida | USD/1.000 |
|---|---:|---:|---:|
| OpenAI GPT-6 Luna | 0.10 | 0.50 | 0.45 |
| OpenAI GPT-6.1 Terra | 1.00 | 5.00 | 4.50 |
| Google Gemini 3.1 Flash-Lite (pagado) | 0.25 | 1.50 | 1.25 |
| Anthropic Claude Haiku 5.5 (contexto corto) | 0.10 | 0.50 | 0.45 |

Fuentes oficiales:
- https://developers.openai.com/api/docs/models/gpt-6-luna
- https://developers.openai.com/api/docs/models/gpt-6.1-terra
- https://ai.google.dev/gemini-api/docs/pricing
- https://ai.google.dev/gemini-api/docs/openai
- https://platform.claude.com/docs/en/models/haiku-5-5/overview

Recomendación: piloto de calidad y latencia con GPT-6 Luna y presupuesto
de proyecto limitado, comparar con Gemini pagado; comprobar el contrato
real, incluyendo límite de tokens, antes de activar. Claude requiere
validar su interfaz o implementar adaptador separado, no se probó aquí.
Un modelo local evita tarifa por llamada pero requiere medir RAM, CPU,
latencia y capacidad de la VPS; no instalar en el servidor productivo.
No almacenar facturas ni enviar datos privados a servicios gratuitos.

## Pruebas y próximos hitos

Pruebas de regresión: diálogo sin dashboard, memoria y reinicio, expiración,
aislamiento por tenant/cuenta/rol, confirmaciones fabricadas y repetidas,
propuestas de herramientas inválidas, privacidad y fallo del proveedor,
perfiles documentales existentes, migración 0057_nexus reversible en SQLite,
compilación/lint y pruebas frontend. CI PostgreSQL y circuito completo
de despliegue deben acreditarse con evidencias separadas.

No se ejecutó OCR de producción ni se alteraron documentos, fórmulas,
cuentas, ficheros PDF, autenticación o datos de tenants. Pendiente
ejecutar un piloto real de proveedor con datos sintéticos y autorización,
y evaluar acciones de escritura con previsualización, autorización propia,
idempotencia, auditoría, restauración y pruebas (no implementadas aquí).

## Cierre C → T: control de consumo y piloto aislado

Sin configurar ni llamar a un proveedor real, el piloto sintético reproduce
tres casos: conversación, seguimiento y propuesta de consulta supervisada
de pendientes. No requiere PostgreSQL, no lee facturas ni obtiene información
de tenants. No ejecuta herramientas. Desde `backend`:

```sh
uv run python -m scripts.piloto_nexus
```

Para el piloto REAL debe existir un proyecto de API con credenciales y un
modelo contratado, presupuesto propio y autorización expresamente confirmada.
Configurar URL HTTPS, modelo y token mediante el entorno protegido, nunca en
Git, texto de chat o argumentos de comandos. Con `FC_NEXUS_LLM_PERMITIR_TEXTO=true`:

```sh
uv run python -m scripts.piloto_nexus --real --confirmar-costo
```

Máximo tres intentos de consultas sintéticas fijas, máximo 256 tokens de salida
y 8.000 bytes JSON por intento. No reintenta automáticamente ni registra
respuestas del proveedor o credenciales. Reporta acción, duración y contadores
de uso declarados; la valoración semántica con proveedor real sigue pendiente.

### Límites del runtime

| Variable | Predeterminado | Función |
|---|---:|---|
| `FC_NEXUS_LLM_MAX_INTENTOS_DIA` | 100 | Intentos totales por instalación y día UTC |
| `FC_NEXUS_LLM_MAX_INTENTOS_TENANT_DIA` | 20 | Intentos por tenant y día UTC |
| `FC_NEXUS_LLM_MAX_INPUT_BYTES` | 16000 | Tamaño máximo real JSON, techo interno 32000 |
| `FC_NEXUS_LLM_MAX_OUTPUT_TOKENS` | 600 | Tope solicitado al proveedor, techo interno 1200 |

Cero en cualquiera de las cuotas de intentos deshabilita el motor externo;
los especialistas locales siguen funcionando. El historial externo solo
reutiliza hasta seis mensajes y se recorta por antigüedad para respetar el
límite del JSON, sin truncar la consulta actual. Se conservan consentimiento
doble, HTTPS, no redirecciones y catálogo cerrado de herramientas.

PostgreSQL reserva un evento `NEXUS_LLM_INTENTO` en la auditoría existente
en una transacción independiente y serializada por candado dedicado. La reserva
se confirma antes de la llamada, de modo que errores, timeouts o caídas también
consumen el intento; no se guarda texto ni identidad del proveedor. Las
consultas locales y las bloqueadas antes de reservar no gastan intentos.
SQLite se usa para pruebas secuenciales; la prueba concurrente exige PostgreSQL
y se ejecuta en CI. No se incorporan migraciones adicionales.

Los límites controlan volumen y tamaño; no constituyen un tope monetario
contractual. Los bytes no son tokens y los contadores devueltos por un proveedor
pueden estar ausentes. El presupuesto, precio y facturación del proyecto externo
deben verificarse por separado antes de usar una clave real. No se envían datos
tributarios al proveedor durante el piloto. La configuración inicial es por
entorno del administrador de plataforma, todavía no un editor de credenciales
desde la interfaz ni un selector libre de proveedor por tenant.


## Reconciliación con PR #549 (31/12/2026)

- Base actual: main `2a8aa13cfcca1006bd43bf02e557a5de9f0e2600`.
- Secuencia: `0055 → 0056_ger → 0057_nexus`. La revisión original 0056
  del borrador nunca fue desplegada. Se sustituye por 0057_nexus sin editar
  revisiones históricas ni el contenido de 0056_ger.
- Se conservan los cambios en modelos, esquemas, tipos y coordinación de ambos
  PR. La reversión de NEXUS no revierte pedidos ni excepciones de retención.
- CI previa 9/9 corresponde al SHA anterior; exigir CI nueva sobre el SHA
  reconciliado. Sin fusión a main, despliegue ni activación de proveedor real.
