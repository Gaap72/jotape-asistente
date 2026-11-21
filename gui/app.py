import asyncio
import concurrent.futures
import threading
import tkinter as tk
from tkinter import ttk, scrolledtext, messagebox, filedialog
from typing import Optional
from core.agent import Agent
from config.settings import settings
from core.history import get_history
from core.memory import get_memory


class AgentApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title(f"AI Agent - {settings.model}")
        self.root.geometry("1000x700")
        self.root.minsize(800, 600)

        self.agent = Agent(ask_user=self._ask_user)
        from core.reminders import start_scheduler

        start_scheduler()
        self.root.title(f"AI Agent - {self.agent.model}")
        self.loop: Optional[asyncio.AbstractEventLoop] = None
        self.loop_thread: Optional[threading.Thread] = None
        self.current_task: Optional[asyncio.Task] = None
        self.running = False
        self._streaming = False

        # Voz: se carga al primer uso (modelos de varios cientos de MB).
        self.voice = None
        self._voice_lock = threading.Lock()
        self._voice_turn = False  # el turno actual empezó por voz: se responde hablando
        self._turn_done = threading.Event()
        self._turn_done.set()
        self._voice_reply_target = None  # (evento, caja) del hilo de voz que espera la respuesta
        self._listen_stop = threading.Event()

        self._setup_ui()
        self._start_event_loop()

    def _setup_ui(self) -> None:
        main_frame = ttk.Frame(self.root, padding=10)
        main_frame.pack(fill=tk.BOTH, expand=True)

        self.chat_display = scrolledtext.ScrolledText(
            main_frame,
            wrap=tk.WORD,
            state=tk.DISABLED,
            font=("Consolas", 10),
        )
        self.chat_display.pack(fill=tk.BOTH, expand=True, pady=(0, 10))
        self.chat_display.tag_config("user", foreground="#0066cc", font=("Consolas", 10, "bold"))
        self.chat_display.tag_config("assistant", foreground="#008800", font=("Consolas", 10))
        self.chat_display.tag_config("tool", foreground="#cc6600", font=("Consolas", 9))
        self.chat_display.tag_config("error", foreground="#cc0000", font=("Consolas", 10, "bold"))
        self.chat_display.tag_config("system", foreground="#888888", font=("Consolas", 9, "italic"))

        input_frame = ttk.Frame(main_frame)
        input_frame.pack(fill=tk.X)

        self.input_text = tk.Text(input_frame, height=3, font=("Consolas", 10), wrap=tk.WORD)
        self.input_text.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 5))
        self.input_text.bind("<Return>", self._on_enter)
        self.input_text.bind("<Shift-Return>", lambda e: None)
        self.input_text.focus()

        button_frame = ttk.Frame(input_frame)
        button_frame.pack(side=tk.RIGHT, fill=tk.Y)

        self.send_btn = ttk.Button(button_frame, text="Send", command=self._on_send)
        self.send_btn.pack(fill=tk.X, pady=(0, 2))

        self.cancel_btn = ttk.Button(button_frame, text="Cancel", command=self._on_cancel, state=tk.DISABLED)
        self.cancel_btn.pack(fill=tk.X, pady=(0, 2))

        self.clear_btn = ttk.Button(button_frame, text="Clear", command=self._on_clear)
        self.clear_btn.pack(fill=tk.X, pady=(0, 2))

        self.talk_btn = ttk.Button(button_frame, text="🎤 Hablar", command=self._on_talk)
        self.talk_btn.pack(fill=tk.X, pady=(0, 2))

        self.listen_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            button_frame,
            text=f"👂 «{settings.voice_wake_word}»",
            variable=self.listen_var,
            command=self._on_toggle_listen,
        ).pack(fill=tk.X)

        status_frame = ttk.Frame(main_frame)
        status_frame.pack(fill=tk.X, pady=(5, 0))

        self.status_var = tk.StringVar(value="Ready")
        self.status_label = ttk.Label(status_frame, textvariable=self.status_var)
        self.status_label.pack(side=tk.LEFT)

        self.token_var = tk.StringVar(value=f"Tokens: 0/{settings.context_window_size}")
        self.token_label = ttk.Label(status_frame, textvariable=self.token_var)
        self.token_label.pack(side=tk.RIGHT)

        menubar = tk.Menu(self.root)
        self.root.config(menu=menubar)

        file_menu = tk.Menu(menubar, tearoff=0)
        menubar.add_cascade(label="File", menu=file_menu)
        file_menu.add_command(label="Save Chat", command=self._save_chat)
        file_menu.add_command(label="Load Chat", command=self._load_chat)
        file_menu.add_separator()
        file_menu.add_command(label="Exit", command=self.root.quit)

        settings_menu = tk.Menu(menubar, tearoff=0)
        menubar.add_cascade(label="Settings", menu=settings_menu)
        settings_menu.add_command(label="System Prompt", command=self._edit_system_prompt)
        settings_menu.add_command(label="API Key", command=self._edit_api_key)
        menubar.add_command(label="Historial", command=self._show_history)
        menubar.add_command(label="Memoria", command=self._show_memory)

    def _ask_user(self, herramienta: str, accion: str) -> "asyncio.Future[bool]":
        """
        Se llama desde el hilo del agente: abre el diálogo en el hilo de Tk
        y devuelve un future que el agente espera.
        """
        futuro: "concurrent.futures.Future[bool]" = concurrent.futures.Future()

        if self._voice_turn and self.voice is not None:
            # Orden dada por voz (quizá lejos de la pantalla): el permiso también se pide por voz.
            def preguntar_por_voz() -> None:
                self.root.after(0, lambda: self._append_chat(f"⚠ Confirmación por voz: {accion}", "system"))
                ok = self.voice.confirm(accion, stop=self._listen_stop)
                self.root.after(0, lambda: self._append_chat("✔ Permitido (voz)" if ok else "✖ Rechazado (voz)", "system"))
                futuro.set_result(ok)

            threading.Thread(target=preguntar_por_voz, daemon=True).start()
            return asyncio.wrap_future(futuro)

        def preguntar() -> None:
            self._append_chat(f"⚠ Confirmación requerida: {accion}", "system")
            ok = messagebox.askyesno(
                "Confirmar acción",
                f"[{herramienta}]\n\n{accion}\n\n¿Permitir?",
                parent=self.root,
            )
            self._append_chat("✔ Permitido" if ok else "✖ Rechazado", "system")
            futuro.set_result(ok)

        self.root.after(0, preguntar)
        return asyncio.wrap_future(futuro)

    def _start_event_loop(self) -> None:
        def run_loop():
            self.loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self.loop)
            self.loop.run_forever()

        self.loop_thread = threading.Thread(target=run_loop, daemon=True)
        self.loop_thread.start()

    def _on_enter(self, event) -> str:
        if not (event.state & 0x1):
            self._on_send()
            return "break"
        return None

    def _on_send(self) -> None:
        text = self.input_text.get("1.0", tk.END).strip()
        if not text or self.running:
            return

        self.input_text.delete("1.0", tk.END)
        self._send_text(text)

    def _send_text(self, text: str, by_voice: bool = False) -> None:
        if self.running:
            self._finish_turn("Estoy ocupado con otra petición; repítelo en un momento.")
            return
        self._voice_turn = by_voice
        self._turn_done.clear()
        self._append_chat(("You (voz): " if by_voice else "You: ") + text, "user")
        self._set_running(True)
        self._schedule_agent_run(text)

    def _schedule_agent_run(self, user_input: str) -> None:
        if not self.loop:
            return

        async def run_agent():
            respuesta = ""
            try:
                async for event in self.agent.run(user_input):
                    if event["type"] == "final":
                        respuesta = event["message"]
                    elif event["type"] == "error":
                        respuesta = "Hubo un error: " + event["message"]
                    self.root.after(0, lambda e=event: self._handle_event(e))
            except Exception as e:
                self.root.after(0, lambda: self._append_chat(f"Error: {e}", "error"))
            finally:
                self.root.after(0, lambda: self._set_running(False))
                self.root.after(0, self._update_token_count)
                self._finish_turn(respuesta)

        self.current_task = asyncio.run_coroutine_threadsafe(run_agent(), self.loop)

    def _end_stream(self) -> None:
        """Cierra la respuesta que se estaba escribiendo en streaming."""
        if self._streaming:
            self._append_chat("", "assistant")
            self._streaming = False

    def _handle_event(self, event: dict) -> None:
        etype = event.get("type")
        if etype == "delta":
            self.chat_display.config(state=tk.NORMAL)
            if not self._streaming:
                self.chat_display.insert(tk.END, "Assistant: ", "assistant")
                self._streaming = True
            self.chat_display.insert(tk.END, event["text"], "assistant")
            self.chat_display.see(tk.END)
            self.chat_display.config(state=tk.DISABLED)
            return

        if etype == "final" and self._streaming:
            self._end_stream()
            return
        self._end_stream()

        if etype == "tool_call":
            self._append_chat(f"🔧 Calling {event['tool']}...", "tool")
        elif etype == "tool_result":
            result = event.get("result", {})
            if "error" in result:
                self._append_chat(f"❌ Error: {result['error']}", "error")
            else:
                res_str = str(result.get("result", ""))[:500]
                self._append_chat(f"📤 Result: {res_str}", "tool")
        elif etype == "final":
            self._append_chat(f"Assistant: {event['message']}", "assistant")
        elif etype == "error":
            self._append_chat(f"Error: {event['message']}", "error")
        elif etype == "cancelled":
            self._append_chat("⚠ Cancelled", "system")

    # ------------------------------------------------------------------ voz
    def _finish_turn(self, respuesta: str) -> None:
        """Avisa al hilo de voz (si el turno vino de ahí) con la respuesta para que la lea."""
        destino = self._voice_reply_target
        self._voice_reply_target = None
        if destino is not None:
            evento, caja = destino
            caja["respuesta"] = respuesta
            evento.set()
        self._turn_done.set()

    def _run_agent_from_voice(self, texto: str) -> str:
        """Lo llama la sesión de voz (otro hilo): envía el texto por la interfaz y espera la respuesta."""
        evento, caja = threading.Event(), {}
        self._voice_reply_target = (evento, caja)
        self.root.after(0, lambda: self._send_text(texto, by_voice=True))
        evento.wait()
        return caja.get("respuesta", "")

    def _voice_session(self):
        from core.voice_session import VoiceSession

        estados = {
            "esperando": f"👂 Esperando «{settings.voice_wake_word}»...",
            "activado": "🔔 ¡Te escucho!",
            "pensando": "🤔 Pensando...",
            "hablando": "🔊 Hablando... (di «silencio» para callarme)",
            "dictando": "📝 Dictando... (di «fin del dictado»)",
            "abriendo": "🚀 Abriendo...",
        }

        def log(texto: str) -> None:
            if not texto.startswith("👤"):  # la orden ya aparece como «You (voz)»
                self.root.after(0, lambda: self._append_chat(texto, "system"))

        return VoiceSession(
            self.voice,
            run_agent=self._run_agent_from_voice,
            log=log,
            on_state=lambda e: self.root.after(0, lambda: self.status_var.set(estados.get(e, e))),
        )

    def _get_voice(self):
        """Crea y prepara la voz una sola vez (desde un hilo: tarda unos segundos)."""
        with self._voice_lock:
            if self.voice is None:
                from core.voice import VoiceAssistant

                self.root.after(0, lambda: self.status_var.set("🎙️ Cargando voz y midiendo el ruido (silencio)..."))
                voz = VoiceAssistant()
                voz.prepare()
                self.voice = voz
            return self.voice

    def _voice_error(self, exc: Exception) -> None:
        self.listen_var.set(False)
        self._listen_stop.set()
        self.status_var.set("Ready")
        messagebox.showerror("Voz no disponible", f"No se pudo usar la voz:\n{exc}", parent=self.root)

    def _on_talk(self) -> None:
        """Dicta una frase (pulsar para hablar)."""
        if self.running or self.listen_var.get():
            return
        self.talk_btn.config(state=tk.DISABLED)

        def escuchar() -> None:
            try:
                voz = self._get_voice()
                self.root.after(0, lambda: self.status_var.set("🎤 Habla ahora..."))
                texto = voz.hear(start_timeout=8.0)
            except Exception as exc:
                self.root.after(0, lambda: self._voice_error(exc))
                texto = ""
            finally:
                self.root.after(0, lambda: self.talk_btn.config(state=tk.NORMAL))
            if texto:
                # Misma lógica que manos libres: «abre X y escribe…» dicta; lo demás va al agente.
                self._voice_session().handle(texto, self._listen_stop)
                self.root.after(0, lambda: self.status_var.set("Ready"))
            else:
                self.root.after(0, lambda: self.status_var.set("🎤 No oí nada" if self.voice else "Ready"))

        threading.Thread(target=escuchar, daemon=True).start()

    def _on_toggle_listen(self) -> None:
        """Activa/desactiva el modo manos libres («JotaPe, …»)."""
        if not self.listen_var.get():
            self._listen_stop.set()
            if self.voice is not None:
                self.voice.tts.stop()
            self.status_var.set("Ready")
            return
        self._listen_stop = threading.Event()
        threading.Thread(target=self._listen_loop, args=(self._listen_stop,), daemon=True).start()

    def _listen_loop(self, stop: threading.Event) -> None:
        nombre = settings.voice_wake_word
        try:
            self._get_voice()
        except Exception as exc:
            self.root.after(0, lambda: self._voice_error(exc))
            return
        self.root.after(0, lambda: self._append_chat(
            f"👂 Escuchando: di «{nombre}» (o «JP») y tu petición. «{nombre}, deja de escuchar» lo apaga.", "system"))
        try:
            # La sesión no escucha mientras el agente trabaja o habla (no se oye a sí misma).
            self._voice_session().loop(stop)
        except Exception as exc:
            self.root.after(0, lambda: self._voice_error(exc))
            return
        if not stop.is_set():  # el usuario dijo «deja de escuchar»
            self.root.after(0, lambda: (self.listen_var.set(False), self._on_toggle_listen()))

    def _on_cancel(self) -> None:
        if self.voice is not None:
            self.voice.tts.stop()
        if self.current_task and not self.current_task.done():
            self.current_task.cancel()
        self.agent.cancel()
        self._append_chat("⚠ Cancelling...", "system")

    def _on_clear(self) -> None:
        self._clear_display()
        self.agent.reset()
        self._update_token_count()

    def _set_running(self, running: bool) -> None:
        self.running = running
        self.send_btn.config(state=tk.DISABLED if running else tk.NORMAL)
        self.cancel_btn.config(state=tk.NORMAL if running else tk.DISABLED)
        self.input_text.config(state=tk.DISABLED if running else tk.NORMAL)
        self.status_var.set("Running..." if running else "Ready")
        if not running:
            self.input_text.focus()

    def _append_chat(self, text: str, tag: str = "") -> None:
        self.chat_display.config(state=tk.NORMAL)
        self.chat_display.insert(tk.END, text + "\n\n", tag)
        self.chat_display.see(tk.END)
        self.chat_display.config(state=tk.DISABLED)

    def _update_token_count(self) -> None:
        usage = self.agent.get_context().get_token_usage()
        self.token_var.set(f"Tokens: {usage['used']}/{usage['max']} ({usage['percentage']:.0%})")

    def _save_chat(self) -> None:
        path = filedialog.asksaveasfilename(defaultextension=".json", filetypes=[("JSON", "*.json")])
        if path:
            with open(path, "w", encoding="utf-8") as f:
                f.write(self.agent.get_context().export())
            messagebox.showinfo("Saved", f"Chat saved to {path}")

    def _clear_display(self) -> None:
        self.chat_display.config(state=tk.NORMAL)
        self.chat_display.delete("1.0", tk.END)
        self.chat_display.config(state=tk.DISABLED)

    def _load_chat(self) -> None:
        path = filedialog.askopenfilename(filetypes=[("JSON", "*.json")])
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                self.agent.load_context(f.read())
        except (OSError, ValueError, KeyError) as exc:
            messagebox.showerror("Error", f"No se pudo cargar el chat: {exc}")
            return
        self._render_conversation()

    def _render_conversation(self) -> None:
        """Vuelve a pintar en pantalla la conversación que tiene el agente."""
        self._clear_display()
        for msg in self.agent.get_context().get_history():
            content = msg.get("content") or ""
            if msg["role"] == "user":
                self._append_chat("You: " + content, "user")
            elif msg["role"] == "assistant" and content:
                self._append_chat("Assistant: " + content, "assistant")
        self._update_token_count()

    def _show_history(self) -> None:
        """Ventana con los chats guardados: buscar, reabrir para continuar o borrar."""
        dialog = tk.Toplevel(self.root)
        dialog.title("Historial de chats")
        dialog.geometry("800x450")

        barra = ttk.Frame(dialog)
        barra.pack(fill=tk.X, padx=10, pady=(10, 0))
        ttk.Label(barra, text="Buscar:").pack(side=tk.LEFT)
        consulta = tk.StringVar()
        entrada = ttk.Entry(barra, textvariable=consulta)
        entrada.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=5)

        lista = tk.Listbox(dialog, font=("Consolas", 10))
        lista.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        ids: list[str] = []

        def refrescar(*_: object) -> None:
            lista.delete(0, tk.END)
            ids.clear()
            texto = consulta.get().strip()
            if texto:
                vistos: set[str] = set()
                for c in get_history().search(texto, limit=50):
                    if c.chat.id in vistos:
                        continue
                    vistos.add(c.chat.id)
                    ids.append(c.chat.id)
                    lista.insert(tk.END, f"{c.chat.actualizado}  {c.chat.titulo}  —  {c.fragmento}")
            else:
                for c in get_history().list_chats(limit=200):
                    ids.append(c.id)
                    lista.insert(tk.END, f"{c.actualizado}  ({c.mensajes} msj)  {c.titulo}")
            if not ids:
                lista.insert(tk.END, "(nada que mostrar)")

        def seleccionado() -> Optional[str]:
            sel = lista.curselection()
            return ids[sel[0]] if sel and sel[0] < len(ids) else None

        def abrir(*_: object) -> None:
            chat_id = seleccionado()
            if chat_id is None:
                return
            if self.running:
                messagebox.showwarning("Ocupado", "Espera a que termine la respuesta actual.", parent=dialog)
                return
            try:
                self.agent.open_chat(chat_id)
            except (FileNotFoundError, ValueError) as exc:
                messagebox.showerror("Error", str(exc), parent=dialog)
                return
            self._render_conversation()
            self._append_chat(f"📂 Chat del {chat_id[:10]} reabierto: puedes continuarlo.", "system")
            dialog.destroy()

        def borrar() -> None:
            chat_id = seleccionado()
            if chat_id and messagebox.askyesno("Borrar", "¿Borrar este chat del historial?", parent=dialog):
                get_history().delete(chat_id)
                refrescar()

        botones = ttk.Frame(dialog)
        botones.pack(fill=tk.X, padx=10, pady=(0, 10))
        ttk.Button(botones, text="Abrir y continuar", command=abrir).pack(side=tk.LEFT)
        ttk.Button(botones, text="Borrar", command=borrar).pack(side=tk.LEFT, padx=5)
        ttk.Button(botones, text="Cerrar", command=dialog.destroy).pack(side=tk.RIGHT)

        consulta.trace_add("write", refrescar)
        lista.bind("<Double-Button-1>", abrir)
        entrada.focus()
        refrescar()

    def _edit_system_prompt(self) -> None:
        dialog = tk.Toplevel(self.root)
        dialog.title("System Prompt")
        dialog.geometry("600x400")
        text = scrolledtext.ScrolledText(dialog, wrap=tk.WORD)
        text.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        text.insert("1.0", self.agent.base_prompt)

        def save():
            # Se guarda el prompt base; la documentación de extensiones se añade sola.
            self.agent.set_base_prompt(text.get("1.0", tk.END))
            dialog.destroy()

        ttk.Button(dialog, text="Save", command=save).pack(pady=5)

    def _show_memory(self) -> None:
        """Ventana con los recuerdos guardados; permite olvidar los seleccionados."""
        dialog = tk.Toplevel(self.root)
        dialog.title("Memoria del agente")
        dialog.geometry("700x400")

        ttk.Label(dialog, text=f"Guardada en: {get_memory().path}").pack(anchor=tk.W, padx=10, pady=(10, 0))
        lista = tk.Listbox(dialog, selectmode=tk.EXTENDED, font=("Consolas", 10))
        lista.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        ids: list[int] = []

        def refrescar() -> None:
            lista.delete(0, tk.END)
            ids.clear()
            entradas = get_memory().all()
            if not entradas:
                lista.insert(tk.END, "(sin recuerdos: pide al agente que recuerde algo)")
            for e in entradas:
                ids.append(e.id)
                lista.insert(tk.END, f"[{e.id}] ({e.categoria}) {e.texto}")

        def olvidar() -> None:
            seleccion = [ids[i] for i in lista.curselection() if i < len(ids)]
            if not seleccion:
                return
            if messagebox.askyesno("Olvidar", f"¿Olvidar {len(seleccion)} recuerdo(s)?", parent=dialog):
                for entrada_id in seleccion:
                    get_memory().remove(entrada_id)
                refrescar()

        botones = ttk.Frame(dialog)
        botones.pack(fill=tk.X, padx=10, pady=(0, 10))
        ttk.Button(botones, text="Olvidar seleccionados", command=olvidar).pack(side=tk.LEFT)
        ttk.Button(botones, text="Actualizar", command=refrescar).pack(side=tk.LEFT, padx=5)
        ttk.Button(botones, text="Cerrar", command=dialog.destroy).pack(side=tk.RIGHT)
        refrescar()

    def _edit_api_key(self) -> None:
        dialog = tk.Toplevel(self.root)
        dialog.title("API Key")
        dialog.geometry("500x150")
        ttk.Label(dialog, text="OpenAI API Key (herramientas multimedia):").pack(pady=5)
        entry = ttk.Entry(dialog, show="*", width=60)
        entry.pack(pady=5)
        entry.insert(0, settings.openai_api_key)

        def save():
            settings.openai_api_key = entry.get().strip()
            dialog.destroy()

        ttk.Button(dialog, text="Save", command=save).pack(pady=5)

    def on_closing(self) -> None:
        self._listen_stop.set()
        if self.voice is not None:
            self.voice.tts.stop()
        if self.loop:
            self.loop.call_soon_threadsafe(self.loop.stop)
        if self.loop_thread:
            self.loop_thread.join(timeout=1)
        self.root.destroy()


def main():
    root = tk.Tk()
    app = AgentApp(root)
    root.protocol("WM_DELETE_WINDOW", app.on_closing)
    root.mainloop()


if __name__ == "__main__":
    main()