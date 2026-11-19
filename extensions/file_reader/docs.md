# Herramienta: `file_reader`

## Propósito Operativo
Permite al agente inspeccionar y leer de forma segura el contenido de archivos de texto locales dentro del entorno de trabajo cuando el usuario solicite revisar código, configuraciones, notas o documentación.

## Cuándo Invocar Esta Herramienta
- Cuando el usuario pida leer, resumir, analizar o verificar el contenido de un archivo local específico.
- Cuando necesites consultar un archivo de configuración (`.json`), un script de Python (`.py`), documentación en Markdown (`.md`) o notas en texto plano (`.txt`).

## Restricciones y Reglas de Seguridad
1. **Extensiones estrictamente permitidas:** Solo puedes leer archivos con las siguientes extensiones:
   - `.txt` (Texto plano)
   - `.md` (Documentación Markdown)
   - `.json` (Archivos de datos o configuración JSON)
   - `.py` (Código fuente Python)
2. **Archivos prohibidos:** No intentes usar `file_reader` sobre ejecutables (`.exe`, `.bat`), bases de datos binarias, imágenes o archivos sin extensión, ya que la herramienta rechazará la operación por seguridad.
3. **Tamaño máximo:** El archivo no debe superar los 2 MB en disco y la respuesta devuelve hasta `8000` caracteres por defecto (ampliable hasta `32000` mediante el parámetro opcional `max_chars`).

## Parámetros de Entrada
- `filepath` *(string, obligatorio)*: Ruta relativa o absoluta del archivo a leer (ejemplo: `"instrucciones.md"`, `"config/settings.py"` o `"opencode.json"`).
- `max_chars` *(integer, opcional)*: Número máximo de caracteres a leer (por defecto `8000`).

## Ejemplo de Invocación
```json
{
  "filepath": "instrucciones.md",
  "max_chars": 4000
}
```
