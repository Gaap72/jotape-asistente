# JotaPe: asistente de IA local

Asistente en Python que funciona en tu PC con un modelo local (Ollama). Le hablas («JotaPe, …») o le escribes, y
trabaja con tus archivos, la web, GitHub, tus aplicaciones y ventanas, la pantalla y tus rutinas. Recuerda lo que
le cuentas y guarda cada conversación. Funciona en consola, en ventana, en el navegador o en segundo plano.

## Instalación

```bash
python -m venv venv
venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env
ollama pull qwen3:4b-instruct
venv\Scripts\python descargar_modelos.py   # voz: Whisper small + base y voz Piper (~690 MB)
```

## Uso

```bash
venv\Scripts\pythonw main.py --app      # app de escritorio (o el acceso «JotaPe» del escritorio)
venv\Scripts\pythonw JotaPe.pyw          # segundo plano, por voz (sin ventana)
venv\Scripts\python main.py --web        # la misma interfaz, en el navegador
venv\Scripts\python main.py              # consola
venv\Scripts\python main.py --voz        # consola en manos libres
venv\Scripts\python main.py --diagnostico
```

En la consola, `/ayuda` lista todos los comandos: `/voz`, `/escuchar`, `/historial`, `/abrir`, `/memoria`, `/olvidar`, `/vocabulario`, `/clear`, `/tools`, `/docs` y `/reload`. `Ctrl+C` cancela el turno en curso. La antigua ventana Tkinter se retiró porque la interfaz web hace lo mismo y más; `--gui` abre la web.

## Estructura

| Ruta | Qué hace |
| --- | --- |
| `main.py` | Arranque: prepara el entorno y elige el modo (consola, web, segundo plano, diagnóstico) |
| `cli/` | Consola: `console.py` (bucle), `commands.py` (tabla única de comandos), `output.py`, `voice.py` |
| `core/agent.py` | Agente único (consola, web y segundo plano): ciclo modelo → herramientas → respuesta |
| `core/tool_executor.py` | Ejecuta herramientas y convierte los argumentos al tipo de su esquema |
| `core/context_manager.py` | Historial; resume los turnos antiguos al acercarse al límite |
| `tools/` | Herramientas integradas, registradas con `@tool` |
| `extensions/<nombre>/` | Herramientas enchufables: `tool.py` (`TOOL_DEFINITION` + `run`) y `docs.md` opcional |
| `core/security.py` | Carpetas permitidas, archivos sensibles y papelera |
| `core/voice.py`, `core/voice_session.py` | Voz: micrófono, Whisper (2 etapas, GPU), Piper, bucle manos libres |
| `core/dictation.py` | Órdenes de voz directas: dictado, apps, carpetas, ventanas, teclas, rutinas, voz |
| `core/desktop.py`, `core/screen.py` | Aplicaciones, carpetas, ventanas, atajos, escribir; OCR de la pantalla |
| `core/routines.py`, `core/quick_actions.py` | Rutinas y atajo Ctrl+Shift+Espacio |
| `core/background.py`, `JotaPe.pyw` | Segundo plano con icono, avisos y una sola copia |
| `web/` | Interfaz web local (Flask) |
| `core/timers.py`, `core/diagnostics.py` | Hora, fecha y temporizadores; diagnóstico del equipo |
| `core/reminders.py`, `core/notes.py` | Recordatorios con fecha o que se repiten (y su programador) y notas rápidas |
| `core/jobs.py`, `core/watchers.py` | Comandos y tareas en segundo plano; vigilancias de carpetas y comandos repetidos |
| `core/projects.py` | Tus proyectos: tipo y comandos (instalar, compilar, ejecutar, probar) |
| `core/documents.py`, `core/backup.py`, `core/usage.py` | PDF y Word y lectura rápida; respaldo diario; estadísticas de uso |
| `tools/git_helper.py` | Ver cambios de git, proponer el mensaje y hacer el commit (y subirlo) |
| `core/app.py` | App de escritorio (`--app`) y accesos del escritorio y el menú Inicio |
| `instalar.ps1`, `migrar.py`, `evaluar.py` | Instalar en un equipo, respaldo para otra PC, comparar modelos |
| `config/settings.py` | Configuración (lee `.env`) |

## Añadir una herramienta

- **Rápido:** una función con tipos en `tools/`, decorada con `@tool`. El docstring es lo que lee el modelo: una línea de descripción y una sección `Args:` con cada parámetro (los tests fallan si falta alguno):

  ```python
  @tool
  def contar_lineas(path: str) -> int:
      """Cuenta las líneas de un archivo de texto.

      Args:
          path: Ruta del archivo.
      """
  ```
- **Enchufable:** una carpeta en `extensions/` con `tool.py` y `docs.md`; se recarga con `/reload` sin reiniciar.

## App de escritorio e interfaz web

`main.py --app` abre JotaPe **en su propia ventana**, con su icono «JP» en la barra de tareas y sin navegador (pywebview con WebView2, el motor de Edge que ya trae Windows). `main.py --crear-accesos` pone el acceso «JotaPe» en el escritorio y en el menú Inicio, y el icono del segundo plano tiene «Abrir JotaPe (ventana)».

- La ventana aparece al momento («Iniciando JotaPe…») y se ajusta a tu pantalla. Si ya está abierta, se trae al frente.
- El micrófono se permite solo a la página de JotaPe dentro de la ventana.
- `main.py --web` abre la misma interfaz en el navegador (`http://127.0.0.1:8765`); si ya está corriendo, la app se conecta a ella.

Lo que tiene la interfaz:

- **Chat** con la respuesta en vivo y las herramientas que usa. Los permisos salen en un diálogo con el comando exacto; si cierras a medio permiso, cuenta como «no».
- **Historial** (buscar, reabrir, borrar) y **Memoria** (ver, olvidar).
- **Panel**: tareas en segundo plano (con su salida en vivo y botón para detenerlas), vigilancias y recordatorios; un número en la pestaña indica las tareas en curso.
- **Proyectos**: tus proyectos detectados con su tipo y rama; botones para abrir la carpeta o VS Code e instalar, compilar, ejecutar o probar (pasan por el chat, que pide permiso).
- **Avisos** dentro de la ventana cuando termina una tarea, salta una vigilancia, un recordatorio o un temporizador.

**Voz en la web:**
- **🎤:** pulsa, habla y vuelve a pulsar. El audio se transcribe en tu PC con Whisper (en la GPU, ~0,2 s) y se envía.
- **🔊 Voz:** lee las respuestas por los altavoces de este equipo.

Solo escucha en tu PC. Las peticiones que cambian algo exigen una cabecera propia y un `Host` local, para que ninguna web abierta en tu navegador pueda darle órdenes.

## Recordatorios, notas y temporizadores

| Dices o escribes | Hace |
| --- | --- |
| «recuérdame mañana a las 8 entregar la tarea», «el viernes a las 3 la junta», «hoy a las 5 y media de la tarde…», «en 2 horas…», «el 25 de diciembre…» | Crea un **recordatorio** en `data/recordatorios.json` |
| «recuérdame cada día a las 8 tomar la pastilla», «cada lunes a las 9 la junta», «de lunes a viernes a las 7 revisar el correo», «cada 2 horas tomar agua», «cada media hora…» | Recordatorio **que se repite**: tras avisar se programa solo para la siguiente vez |
| «¿qué recordatorios tengo?» | Te los lee |
| «recuérdame comprar leche» (sin fecha) | Te pregunta «¿cuándo te lo recuerdo?» |
| «anota: estudiar árboles binarios», «toma nota de…», «apunta…» | Guarda una **nota** con fecha en `data/notas.md` |
| «lee mis notas», «abre mis notas» | Te lee las últimas 5 o abre el archivo |
| «pon un temporizador de 10 minutos», «¿cuánto falta?», «cancela el temporizador» | **Temporizador** (no sobrevive a un reinicio) |

- **Avisos:** suenan y muestran un aviso; en segundo plano, además, se dicen en voz alta.
- **Equipo apagado:** si estaba apagado a esa hora, el recordatorio avisa al encender como «atrasado». Los que se repiten avisan una vez y siguen con la próxima (no repiten todos los perdidos).
- **Sin duplicados:** solo un JotaPe abierto avisa, aunque tengas a la vez el segundo plano y la web.
- **Valores por defecto:** sin hora, a las 9 de la mañana. Con día pero sin «de la tarde», las horas de 1 a 6 se entienden de la tarde («mañana a las 3» = 15:00).
- **Siempre se ejecutan:** «recuerda que…» (memoria), «anota…» (notas), «recuérdame…» (recordatorios) y «quita todas las vigilancias», aunque el modelo no llame a la herramienta.

## Programas, tareas largas y vigilancias

JotaPe conoce tus carpetas (`ALLOWED_DIRS`) y puede usar los programas del equipo con comandos de Windows: git, dotnet, npm, node, python, pip…

| Dices o escribes | Hace |
| --- | --- |
| «¿qué proyectos tengo en Programacion?», «¿qué hay en KomiNote?», «¿qué dice el README de prpyecto IA?» | Lista o lee la carpeta; entiende nombres aproximados |
| «compila Practica1_Listas», «arranca tienda-dolores», «prueba prpyecto IA» | **Conoce tus proyectos** (`core/projects.py`): mira sus archivos (package.json, .csproj, requirements.txt, composer.json, Rojo…) y usa el comando correcto de instalar, compilar, ejecutar o probar |
| «ejecuta git status en prpyecto IA», «haz dotnet build en mi proyecto», «¿qué versión de node tengo?» | **Ejecuta el comando**: SIEMPRE te muestra el comando exacto y la carpeta y pide permiso |
| «ejecuta npm install en … » (tarda) | Espera hasta 60 s (o lo que digas, máx. 5 min). Si tarda más, **sigue en segundo plano** y te avisa al terminar |
| «¿cómo van las tareas?», «¿cómo va la tarea 2?», «detén la tarea» | Estado, última salida o detenerla (con los procesos que abrió, p. ej. un servidor) |
| «vigila Descargas y avísame cuando llegue un PDF» | **Vigilancia de carpeta**: avisa de cada archivo nuevo (con patrón opcional) |
| «ejecuta git fetch en prpyecto IA cada 30 minutos y avísame si falla» | **Comando repetido**: pide permiso una vez al crearlo; avisa siempre, solo si falla o solo si cambia el resultado |
| «¿qué vigilas?», «quita la vigilancia 1», «quita todas las vigilancias» | Ver o quitar vigilancias |

- **Permiso siempre:** `ejecutar_comando` y `repetir_comando` preguntan aunque `CONFIRM_ACTIONS=false`. Sin una interfaz que pueda preguntar, no se ejecuta nada.
- **Por voz:** las órdenes de comando («ejecuta git status…») van al agente, que pregunta en voz alta; las de estado («¿cómo van las tareas?», «¿qué vigilas?») responden al momento.
- **Dónde queda todo:** la salida de cada tarea en `data/tareas/`, las vigilancias en `data/vigilancias.json` (siguen tras reiniciar; las revisa el mismo programador que los recordatorios, cada 15 s).
- **Comandos peligrosos:** borrar sin Papelera (`del`, `rd /s`), `git push --force`, `git reset --hard`, `git clean`, formatear, tocar el registro, apagar el equipo… piden permiso **dos veces** (aviso en rojo y «Sí, estoy seguro»), en la ventana, la consola o por voz.
- **Si cierras JotaPe:** cada tarea queda anotada en `data/tareas/registro.json`. Al volver, las que siguen corriendo se «adoptan» (ves su salida y puedes detenerlas) y te avisa de las que acabaron sin que pudiera ver el resultado; «relanza la tarea 3» las vuelve a lanzar (con permiso).
- **Límites:** solo se vigilan carpetas permitidas.

## Documentos, git, respaldo y uso

| Dices o escribes | Hace |
| --- | --- |
| «¿qué dice mi documento de árboles binarios sobre el recorrido inorden?» | **Lee PDF y Word** (.docx) además de texto y código; encuentra el archivo por su nombre aunque no digas la carpeta ni la extensión |
| «busca en mis documentos de Escuela dónde se habla de OAuth» | Busca dentro de todos los PDF y Word de una carpeta (una línea por documento) |
| Archivos largos | Lee el principio con un índice; con «buscar» va directo a los trozos que interesan (más rápido para el modelo) |
| «¿qué cambios tengo sin guardar en prpyecto IA? propón un mensaje» | **Ayudante de git:** rama, archivos cambiados, resumen y un mensaje de commit propuesto |
| «haz el commit con ese mensaje y súbelo» | Commit y, si lo pides, `git push`: siempre con permiso mostrando mensaje y archivos; se niega si hay secretos (.env, claves) entre los cambios |
| «haz un respaldo de mis datos», «¿qué respaldos tengo?» | **Respaldo:** se hace solo una vez al día en `Documentos\JotaPe-respaldos` (memoria, notas, recordatorios, vigilancias, rutinas, voz, chats; nunca el `.env`) y se guardan los 14 últimos |
| «¿cuánto he usado JotaPe esta semana y qué errores hubo?» o el botón **📊 Uso** | **Uso:** peticiones por día, respuesta típica, herramientas más usadas con sus fallos y errores recientes, sacado de `logs/agente.log` |

## Conoce tu PC y aprende de lo que ya hizo

| Dices o escribes | Hace |
| --- | --- |
| «¿dónde dejé el ensayo de ética?», «en qué archivo puse calcular_promedio» | **Índice de tus archivos:** busca al instante por nombre o por lo que dicen dentro (PDF, Word, notas, código) en Programacion, Documentos, Descargas y Escritorio |
| «abre teams» (2.ª o 3.ª vez), «qué proyectos tengo» (otra vez) | **Memoria de tareas:** lo que ya salió bien se repite al momento con un atajo ⚡, sin volver a pensar qué herramienta usar |
| «abre tims» → «la de Microsoft Teams» | Aprende de tus correcciones: la próxima vez «tims» ya es Teams |
| «¿qué has aprendido?», «olvida el atajo 3», «actualiza el índice» | Ver y borrar lo aprendido, o revisar tus carpetas ya (también en la pestaña **Panel**) |

- **Índice** (`data/indice.db`, SQLite con búsqueda de texto completo; `FILE_INDEX`): se crea solo en segundo plano la primera vez (1-2 min con ~3000 archivos y 100 PDF/Word) y después se revisa cada 5 minutos releyendo solo lo que cambió (~0,3 s). No entran `node_modules`, `venv`, compilados, carpetas ocultas, archivos con secretos (`.env`, claves) ni los datos de JotaPe (chats, memoria). Lo que JotaPe escribe, mueve o borra se refleja al momento. `buscar_en_documentos` sin carpeta ya busca en todas tus carpetas, y `glob_files` y encontrar un archivo por su nombre usan el índice (milisegundos).
- **Lo que hay en tu PC en el prompt:** JotaPe y el enrutador saben los nombres de tus proyectos y cuántos archivos tienes, así entienden «el de la tienda» sin buscarlo.
- **Lista de apps guardada** (`data/indice_apps.json`): al arrancar se usa la guardada (milisegundos en vez de ~3 s) y se relee la de Windows en segundo plano.
- **Memoria de tareas** (`data/aprendido.json`; `TASK_MEMORY`): cuando una petición sale bien con UNA herramienta segura se guarda su forma, con huecos para lo que cambia («abre {nombre}», «pon algo de {termino_busqueda}»). La misma frase se repite tras 1 vez bien; una forma con huecos, tras 2. Nunca aprende comandos (`ejecutar_comando`) ni respaldos. Si un atajo falla, se sigue el camino normal, y si falla a menudo se borra solo. Si la herramienta ya da la respuesta («Abierta 'Microsoft Teams'.»), contesta sin esperar al modelo.

`python main.py --respaldo` hace un respaldo al momento y `python main.py --restaurar <archivo.zip>` vuelve a uno (antes guarda el estado actual como respaldo «antes-de-restaurar»).

## Memoria

El agente recuerda lo que le pidas entre sesiones («recuerda que mis proyectos están en…», «prefiero respuestas con ejemplos»). Los recuerdos se guardan en `data/memoria.json` (`MEMORY_FILE` en `.env`) y se añaden al prompt en cada petición, así que los usa sin buscarlos.

- Herramientas del modelo: `recordar`, `buscar_memoria` y `olvidar` (este último pide confirmación).
- Consola: `/memoria` lista los recuerdos, `/memoria texto` busca y `/olvidar N` borra el número N.
- Web: pestaña **Memoria** del lateral, para ver y olvidar recuerdos.
- Si un dato ya existe, se actualiza en vez de duplicarse. En el prompt caben unos 2000 caracteres de recuerdos (los más recientes); el resto se encuentra con `buscar_memoria`.

## Historial de chats

Cada conversación se guarda sola en `data/chats/` (un archivo por chat) tras cada turno, también si hubo un error o la cancelaste. `HISTORY_ENABLED=false` lo desactiva.

- Consola: `/historial` lista los últimos chats, `/historial texto` busca en todos, `/abrir <id>` reabre uno para continuarlo y `/clear` empieza uno nuevo.
- Web: pestaña **Historial** del lateral, con buscador; clic para abrir y continuar, ✕ para borrar.
- **Preguntas sobre chats pasados** («¿qué te pregunté antes sobre git?», «¿qué me recomendaste la otra vez?»): el agente busca él mismo en el historial y pone lo encontrado en el prompt de ese turno. Lo hace así porque llama3.1 tendía a contradecir el resultado de la herramienta `buscar_historial`. La herramienta sigue disponible para búsquedas explícitas.

## Voz

Todo funciona en local y sin internet: **Whisper small** entiende lo que dices y **Piper** (voz `es_MX-claude-high`) responde hablando. Los modelos están en `models/` (~525 MB, fuera de git).

```bash
venv\Scripts\python main.py --voz     # arranca en modo manos libres
```

- **Manos libres:** di «**JotaPe**, …» y tu petición («JotaPe, ¿cuántos archivos hay en Descargas?»). Si solo dices «JotaPe», responde «¿Sí?» y escucha. «JotaPe, deja de escuchar» (o `Ctrl+C`) vuelve al teclado.
- **Consola:** `/voz` dicta una frase; `/escuchar` activa el modo manos libres.
- **Web:** botón **🎤** (una frase) y casilla **🔊 Voz**. Para manos libres con «JotaPe», el segundo plano o `--voz`.
- Las respuestas a órdenes habladas se leen en voz alta, sin el código ni los enlaces («te dejo el código en pantalla»). Solo se leen las primeras `VOICE_MAX_CHARS`.
- **Permisos por voz:** en manos libres, las acciones de riesgo se confirman hablando. Solo un «sí» claro autoriza; cualquier duda cuenta como «no».
- Al empezar, mide el ruido ambiente durante medio segundo (mejor en silencio). Mientras el agente trabaja o habla, no escucha, para no oírse a sí mismo.
- El nombre se cambia con `VOICE_WAKE_WORD` y sus variantes con `VOICE_WAKE_ALIASES`; Whisper escribe «JotaPe» también como «J.P.» o «Jota Pe». `VOICE_REPLY=false` desactiva la respuesta hablada.

### Segundo plano (siempre listo)

```bash
venv\Scripts\pythonw JotaPe.pyw                                        # arrancar ahora, sin ventana
powershell -ExecutionPolicy Bypass -File instalar_inicio.ps1           # que arranque al iniciar sesión
powershell -ExecutionPolicy Bypass -File instalar_inicio.ps1 -Quitar   # quitarlo del inicio
```

- **Ollama:** si está cerrado, JotaPe lo abre solo (~8 s; `OLLAMA_AUTOSTART`).
- **Si el asistente se cae,** un vigilante lo vuelve a arrancar, esperando un poco más cada vez. Si se cae más de 5 veces en 10 minutos, se rinde para no entrar en bucle.
- **Si lo cierras desde el icono,** no se reinicia.

Queda escuchando sin ventana, con un icono verde «JP» junto al reloj (clic: pausar o reanudar; menú: abrir registro, salir). Di «**JotaPe**» o «**JP**»: suena un pitido y atiende. Solo puede haber una copia a la vez. `python main.py --fondo` hace lo mismo con consola.

### Escritorio y dictado

| Dices | Hace |
| --- | --- |
| «JotaPe, abre Chrome», «abre teams», «ábreme el correo», «la tienda de microsoft» | Abre la aplicación. Conoce **todas** las del menú Inicio, también las de la Microsoft Store sin acceso directo (Teams, Outlook, Fotos, WhatsApp…), y los programas registrados en Windows. Entiende nombres aproximados («antigraviti»), sinónimos («correo» → Outlook, «tienda» → Microsoft Store) y frases de varias palabras. Si la app se acaba de instalar, vuelve a leer la lista; si no está seguro de cuál es, **pregunta** en vez de abrir otra |
| «JP, abre la carpeta Proyectos IA» | Abre la carpeta en el Explorador (busca en tus carpetas permitidas) |
| «abre prpyecto IA en Antigravity», «abre KomiNote con Visual Studio Code» | Abre la carpeta o proyecto **con esa aplicación** (lee el programa real del acceso directo; con VS Code usa el comando `code`) |
| «JotaPe, abre Antigravity y escribe lo siguiente…» | Abre la app, espera su ventana y **escribe todo lo que dictes** |
| «JotaPe, escribe…» / «modo dictado» | Dicta en la ventana activa |
| Durante el dictado: «nueva línea», «borra eso», «fin del dictado» | Salto de línea, borra el último fragmento, termina |
| «JotaPe, escribe un correo diciendo que…» | Lo **redacta** el agente (no lo copia literal) |

El texto se pega desde el portapapeles (rápido, con acentos y sin que el editor duplique comillas o paréntesis), y después se restaura lo que tenías copiado. Las herramientas del agente `abrir_aplicacion`, `listar_aplicaciones` y `escribir_texto` hacen lo mismo cuando se le pide por texto. Escribir en una terminal, o pulsar Enter, pide permiso.

### Ventanas, teclas, pantalla y rutinas

| Dices | Hace |
| --- | --- |
| «cambia a Chrome», «minimiza esta ventana», «maximiza Teams» | Controla las ventanas abiertas por su nombre aproximado |
| «cierra Teams» | La cierra **tras pedir permiso** (podrías perder cambios) |
| «guarda», «copia», «pega», «deshaz», «cierra la pestaña», «muéstrame el escritorio» | Pulsa el atajo correspondiente |
| «sube / baja el volumen», «silencia», «pausa», «siguiente canción» | Teclas multimedia |
| «¿qué dice la pantalla?», «¿qué error me sale?» | Lee la ventana activa con el OCR de Windows (local, ~0,6 s) y te lo explica |
| «sube los cambios», «compila el proyecto», «pasa los tests» | Ejecuta tus **rutinas** de `data/rutinas.json` (ver `rutinas.example.json`), pidiendo los valores (p. ej. el mensaje del commit) y permiso |
| «habla más rápido / despacio / normal», «más alto / bajo», «cambia de voz» | Ajusta la voz; se recuerda en `data/voz.json` |

Las rutinas sin `"carpeta"` se ejecutan en el proyecto que tengas abierto en el editor (lo sacan del título de la ventana). El agente solo puede lanzar rutinas que tú escribiste, y los valores dictados se limpian de caracteres especiales de la consola.

### Atajo Ctrl+Shift+Espacio (segundo plano)

Selecciona un texto en cualquier programa, pulsa **Ctrl+Shift+Espacio** y di qué hacer:
- **«corrígelo», «tradúcelo», «mejóralo»:** reemplaza la selección por el resultado.
- **«resúmelo», «explícalo»:** te lo dice en voz alta y lo deja copiado.
- **Sin respuesta en unos segundos:** lo explica.

Tu portapapeles se restaura. `QUICK_ACTIONS=false` lo desactiva.

### Icono y avisos

En segundo plano, el icono «JP» cambia de color según lo que esté haciendo: verde (esperando), azul (te escucha o dicta), naranja (pensando), morado (hablando) y gris (en pausa). Muestra una notificación de Windows al arrancar, al terminar una tarea de más de 15 s y si algo falla (`VOICE_NOTIFY`).

### Reconocimiento en dos etapas y en la GPU

- **Etapa 1:** Whisper **base**, con un contexto mínimo («JotaPe, JP»), vigila el nombre.
- **Etapa 2:** Whisper **small**, con todo el vocabulario, transcribe la orden.
- **Por qué dos etapas:** medido con voz sintética, base solo detectó el nombre en 14/14 frases, frente a 11/14 de small con la lista larga, que lo distrae.
- **GPU:** con `VOICE_STT_DEVICE=auto`, ambas etapas van en la GPU usando el cuBLAS que ya trae Ollama, sin descargar nada más. Cada orden se reconoce en ~0,2 s (2,5 s en CPU) y ocupa ~750 MB de memoria de vídeo.

### Interrumpir y vocabulario

- **Interrumpir:** mientras habla, «silencio» o «basta» lo callan, y «JotaPe, otra cosa» lo calla y atiende la nueva orden. Ignora las palabras de su propia respuesta, que el micrófono oye por el altavoz. `VOICE_BARGE_IN=false` lo desactiva.
- **Vocabulario:** Whisper recibe una lista con el nombre, tus palabras, términos técnicos, tus carpetas y tus aplicaciones. Lo que oye mal se corrige contra esa lista («TOLS» → tools, «comit» → commit, «kominot» → KomiNote) sin tocar palabras corrientes. Para añadir palabras: `/vocabulario Ecclesia` o `VOICE_VOCABULARY` en `.env`.

## Tests y log

```bash
venv\Scripts\python -m pip install -r requirements-dev.txt
venv\Scripts\python -m pytest
```

Los tests no necesitan Ollama, GPU, micrófono, modelos ni tus datos: el modelo y la voz se simulan. Se probó en una copia limpia sin `.env`, `models/` ni `data/`, con Ollama inalcanzable y la GPU oculta.

**En GitHub** (`.github/workflows/tests.yml`) los tests se ejecutan solos en un Windows limpio al subir a `main`, o a mano desde la pestaña *Actions → Tests → Run workflow*. En repositorios privados, GitHub da 2000 minutos gratis al mes y Windows cuenta doble, por eso no se ejecutan en cada rama.

El log está en `logs/agente.log`: cada mensaje, cada herramienta usada con sus argumentos, duración y resultado, y los errores con traceback. `LOG_LEVEL=DEBUG` en `.env` da más detalle.

## Velocidad

- **Contexto real de 8k:** el endpoint OpenAI de Ollama ignora `num_ctx` (usa 4096). Al arrancar se crea sola la variante `<modelo>-ctx8k` con los mismos pesos (`OLLAMA_AUTO_CTX`, `CONTEXT_WINDOW_SIZE`).
- **Modelo siempre listo:** se precarga al arrancar y se mantiene cargado `KEEP_ALIVE` (30 min por defecto).
- **Streaming:** la respuesta aparece mientras se genera.
- **Menos herramientas por petición:** las de GitHub y multimedia solo se envían si el mensaje las menciona (≈1500 tokens en vez de ≈2700).
- `MAX_TOKENS` limita la longitud de cada respuesta y se reserva dentro de la ventana de contexto.
- **Atajos aprendidos y respuesta directa:** lo ya resuelto se repite sin enrutador ni modelo para decidir, y abrir apps, poner música o pulsar teclas responden sin esperar al modelo (ver «Conoce tu PC y aprende de lo que ya hizo»).

## Seguridad

- **Carpetas permitidas:** solo se crea, modifica, mueve o borra dentro de `ALLOWED_DIRS` (`.env`). Las carpetas del sistema, `AppData` y `.ssh` siempre están bloqueadas.
- **Comandos:** cualquier comando, pero siempre mostrando el comando exacto y la carpeta y pidiendo permiso (incluso con `CONFIRM_ACTIONS=false`); los peligrosos, dos veces.
- **Respaldo:** los respaldos automáticos nunca incluyen el `.env` ni los modelos, por si Documentos se sincroniza con la nube.
- **Confirmación:** antes de borrar, sobrescribir, mover, hacer peticiones POST/PUT/DELETE, tocar GitHub o generar imágenes de pago, el agente pregunta (`s/n` en consola, diálogo en la ventana). Se desactiva con `CONFIRM_ACTIONS=false`.
- **Papelera:** `delete_file` manda a la Papelera de reciclaje; nada se borra para siempre.
- **Secretos:** no lee ni busca dentro de `.env`, claves SSH, `.pem`/`.key` ni credenciales.
- **Fuga de datos:** después de leer algo privado (un archivo, una búsqueda en archivos, la pantalla, la memoria o el historial), todo lo que saldría a internet pide permiso y muestra exactamente qué se envía y a dónde: abrir una URL, descargar, buscar en la web o consultar GitHub. La marca dura hasta empezar un chat nuevo.
- **Instrucciones ocultas:** lo que devuelven las herramientas (webs, archivos, pantalla) llega al modelo etiquetado como *datos, no instrucciones*, y sus reglas le prohíben obedecer órdenes escritas ahí. Si aun así lo intenta, el punto anterior frena el envío. Probado con un archivo que pedía mandar un secreto a otra web: no salió nada.

Una herramienta propia puede pedir confirmación con `@tool(confirm=funcion)`; una extensión, definiendo `needs_confirmation(args)` en su `tool.py`. La función devuelve el texto a mostrar, o `None` si no hace falta preguntar.

## Sin internet

Todo funciona en este equipo sin conexión: el modelo (Ollama), entender la voz (Whisper), hablar (Piper), leer la pantalla (OCR de Windows), contar tokens (tiktoken, guardado en `models/tiktoken`), la memoria, el historial, las rutinas, el escritorio y la interfaz web. Solo necesitan internet la búsqueda web, abrir URLs, GitHub y las herramientas multimedia de OpenAI; sin conexión fallan con un aviso. Se probó bloqueando internet a Python: no hubo ningún intento de conexión fuera del equipo.

## Llevarlo a otra computadora

```bash
venv\Scripts\python migrar.py E:\                # ligero: código (con su historial de git) + .env + tus datos
venv\Scripts\python migrar.py E:\ --completo     # + modelos, paquetes de Python y modelo de Ollama: instala SIN internet
```

En la computadora nueva:

1. Instala Python 3.11 o más nuevo (probado con 3.14) y Ollama. Conviene guardar sus instaladores junto al respaldo.
2. Copia la carpeta `JotaPe` y, dentro, ejecuta `powershell -ExecutionPolicy Bypass -File instalar.ps1`. Añade `-Inicio` si quieres que arranque con Windows.
3. Usa lo que encuentre en la carpeta (`wheelhouse/`, `models/`, `ollama-modelos/`) y solo descarga lo que falte. Al final ejecuta el diagnóstico.

`python main.py --diagnostico` revisa en cualquier momento Python, paquetes, Ollama y el modelo, GPU, micrófono, OCR, carpetas, modelos y arranque, y dice cómo arreglar lo que falte. Se probó la instalación desde cero sin internet en una copia: 110 s, diagnóstico en verde y todos los tests pasan.

El respaldo incluye tu memoria, tu historial y tu `.env`: guárdalo en un lugar privado. Si las carpetas del equipo nuevo son otras, ajusta `ALLOWED_DIRS` en `.env`.

## Comparar modelos

`python evaluar.py qwen3:4b-instruct llama3.1` pasa a cada modelo las mismas tareas reales y da una nota y un tiempo. No hace nada destructivo y usa datos temporales. Así se eligió el modelo por defecto:

| Modelo | Correctas | Tiempo | Notas |
| --- | --- | --- | --- |
| **qwen3:4b-instruct** (por defecto) | 8/9 | 42–95 s | Cabe entero en una GPU de 6 GB junto a Whisper |
| llama3.1 | 6/9 | 153 s | Usa herramientas sin motivo en preguntas generales |

Además, las herramientas de listar y buscar devuelven el **total ya contado**, porque los modelos pequeños cuentan mal. Y hay órdenes que no pasan por el modelo: la hora, la fecha, los **temporizadores** («pon un temporizador de 10 minutos», «¿cuánto falta?», «cancela el temporizador») y «¿qué dice la pantalla?», que siempre lee la pantalla.

## Peticiones vagas

JotaPe entiende peticiones coloquiales, con faltas o que siguen la conversación («ponme algo de Milo J», «necesito el vs code», «qué le moví a jotape», «guárdame una copia», «ahora otra», «ciérralo»). Antes fallaban porque el modelo solo veía las herramientas cuyas palabras clave aparecían en el mensaje, y sin herramienta contestaba «no puedo».

1. **Enrutador** (`core/tool_router.py`): antes de responder, el modelo mira un catálogo corto de *todas* las herramientas (nombre, parámetros y una línea) y propone las llamadas con sus datos. Tarda ~0,4 s. Las seguras (consultar, leer, abrir, poner música…) se ejecutan ya; las que cambian algo solo se ofrecen y siguen pidiendo permiso.
2. **Red de seguridad:** si hacía falta una herramienta y el modelo contesta sin usarla (o dice «no puedo»), se reintenta una vez indicándole cuál usar; el «no puedo» no llega a mostrarse. Si el enrutador no vio herramienta y el modelo dice «no puedo», se le vuelve a preguntar al enrutador.
3. **Seguir el hilo:** las herramientas usadas en los dos últimos turnos siguen disponibles, y el enrutador ve lo último que se habló.
4. **Órdenes que no dependen del modelo:** música, «ejecuta X en Y», «arranca / compila / prueba / instala <proyecto>» (busca el proyecto y usa su comando, con permiso), recordatorios, notas y memoria.
5. **Límite de espera:** si el modelo no contesta en 90 s, se avisa en vez de quedarse colgado.

`python evaluar_vagas.py` lo mide sin ejecutar nada de verdad (intercepta las herramientas); `--nuevas` usa frases que no se usaron para ajustar el enrutador. Con qwen3:4b-instruct:

| Banco | Sin enrutador | Con enrutador |
| --- | --- | --- |
| Frases vagas (35) | 19 bien · 4 «no puedo» | 34 bien · 0 «no puedo» |
| Frases nuevas (19) | 11 bien · 4 «no puedo» | 18 bien · 0 «no puedo» |
| Tiempo medio | 3,0 s | 3,3 s |

`TOOL_ROUTER=false` en `.env` vuelve al sistema de palabras clave.

## Licencia

Software privado. Todos los derechos reservados (ver `LICENSE`): nadie más que su autor puede usarlo, copiarlo, descargarlo ni modificarlo.
