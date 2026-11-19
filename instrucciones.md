# Instrucciones: Desacoplar Práctica TDA de la IA y Limpiar el Asistente

Actúa como Ingeniero de Software Senior. Debes separar completamente el código académico de la práctica de C# de la base de código del asistente de IA.

### Objetivo:
1. Mover todo lo relacionado con la práctica escolar (C# y documentación) a una carpeta externa independiente: `C:\Users\juany\Programacion\Practica1_TDA_Figuras\`.
2. Limpiar el asistente para que no contenga herramientas ni archivos de la práctica escolar, manteniendo su registro liviano y enfocado en multimedia, sistema de archivos y web.

---

### TAREA 1: Crear la Carpeta Externa y Mover los Archivos de la Práctica
1. Crea la carpeta de destino: `C:\Users\juany\Programacion\Practica1_TDA_Figuras` (si no existe).
2. Mueve todo el contenido de la carpeta `TDA_Figuras_Project` (archivos `.cs`, `.csproj`, etc.) dentro de `C:\Users\juany\Programacion\Practica1_TDA_Figuras\`.
3. Mueve el archivo `documentacion_practica1.md` a `C:\Users\juany\Programacion\Practica1_TDA_Figuras\`.
4. Si la carpeta `TDA_Figuras_Project` queda vacía dentro del asistente, elimínala por completo.

---

### TAREA 2: Limpiar el Asistente de IA
1. Elimina `tools/tda_geometry.py` si existe dentro del proyecto del asistente.
2. Revisa `tools/registry.py` y asegúrate de que no quede ninguna referencia o importación a `tda_geometry` ni a funciones de figuras geométricas.
3. Asegura que el asistente conserve únicamente sus herramientas esenciales:
   - Manejo de archivos (`filesystem`)
   - Multimedia / YouTube (`multimedia`)
   - Búsqueda / Web (`web` o `fetch_url`)
4. Valida ejecutando: `python -c "from tools.registry import get_global_registry; print('Registro limpio y funcional')"` para asegurar que no queden errores de importación.