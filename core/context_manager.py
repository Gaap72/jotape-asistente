"""
Gestor de contexto (core/context_manager.py).
Guarda el historial y, cuando se acerca al límite de tokens, resume los turnos
más antiguos COMPLETOS (desde un mensaje 'user' hasta el siguiente), para no
dejar nunca un resultado de herramienta sin su llamada (la API lo rechaza).
"""

import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import tiktoken

ROLE_USER: str = "user"
SUMMARY_HEADER: str = "Resumen de la conversación anterior:\n"
SUMMARY_SNIPPET_CHARS: int = 300
# El resumen ocupa como máximo ~1/4 de la ventana (≈ 4 caracteres por token).
SUMMARY_WINDOW_FRACTION: float = 0.25
TOOL_RESULT_MAX_CHARS: int = 2000


@dataclass
class Message:
    role: str
    content: str
    name: Optional[str] = None
    tool_call_id: Optional[str] = None
    tool_calls: Optional[List[Dict]] = None

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {"role": self.role, "content": self.content}
        if self.name:
            d["name"] = self.name
        if self.tool_call_id:
            d["tool_call_id"] = self.tool_call_id
        if self.tool_calls:
            d["tool_calls"] = self.tool_calls
        return d

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Message":
        return cls(
            role=d["role"],
            content=d.get("content") or "",
            name=d.get("name"),
            tool_call_id=d.get("tool_call_id"),
            tool_calls=d.get("tool_calls"),
        )


@dataclass
class ContextManager:
    max_tokens: int = 8192
    auto_summarize_threshold: float = 0.85
    _messages: List[Message] = field(default_factory=list)
    _system_prompt: str = ""
    _summary: str = ""
    _extra_tokens: int = 0  # definiciones de herramientas enviadas en cada petición
    _tokenizer: Any = None

    def __post_init__(self) -> None:
        try:
            self._tokenizer = tiktoken.get_encoding("cl100k_base")
        except Exception:
            self._tokenizer = None

    # ---------------------------------------------------------------- entrada
    def set_system_prompt(self, prompt: str) -> None:
        self._system_prompt = prompt

    @property
    def system_prompt(self) -> str:
        return self._system_prompt

    def add_message(self, message: Message) -> None:
        self._messages.append(message)
        self._maybe_truncate()

    def add_user_message(self, content: str) -> None:
        self.add_message(Message(role=ROLE_USER, content=content))

    def add_assistant_message(self, content: str, tool_calls: Optional[List[Dict]] = None) -> None:
        self.add_message(Message(role="assistant", content=content, tool_calls=tool_calls))

    def add_tool_result(self, tool_call_id: str, content: str) -> None:
        if len(content) > TOOL_RESULT_MAX_CHARS:
            content = content[:TOOL_RESULT_MAX_CHARS] + f"\n... [truncado {len(content) - TOOL_RESULT_MAX_CHARS} caracteres]"
        self.add_message(Message(role="tool", content=content, tool_call_id=tool_call_id))

    # ---------------------------------------------------------------- tokens
    def set_extra_tokens(self, n: int) -> None:
        """Tokens fijos de cada petición que no son mensajes (p. ej. las herramientas)."""
        self._extra_tokens = max(0, n)
        self._maybe_truncate()

    def count_tokens(self, text: str) -> int:
        return self._count_tokens(text)

    def _count_tokens(self, text: str) -> int:
        if self._tokenizer is not None:
            return len(self._tokenizer.encode(text, disallowed_special=()))
        return len(text) // 4

    def _total_tokens(self) -> int:
        total = self._count_tokens(self._system_prompt) + self._count_tokens(self._summary) + self._extra_tokens
        for msg in self._messages:
            total += self._count_tokens(msg.content or "")
            if msg.tool_calls:
                total += self._count_tokens(json.dumps(msg.tool_calls))
        return total

    def _maybe_truncate(self) -> None:
        limite = self.max_tokens * self.auto_summarize_threshold
        while self._total_tokens() > limite and self._summarize_oldest_turn():
            pass

    def _summarize_oldest_turn(self) -> bool:
        """Resume el turno más antiguo; nunca toca el turno en curso. Devuelve False si no puede."""
        inicios = [i for i, m in enumerate(self._messages) if m.role == ROLE_USER]
        if len(inicios) < 2:
            return False

        fin = inicios[1]
        turno, self._messages = self._messages[:fin], self._messages[fin:]

        lineas = []
        for msg in turno:
            if msg.role == "tool" or not msg.content:
                continue
            lineas.append(f"- {msg.role}: {msg.content[:SUMMARY_SNIPPET_CHARS]}")
        resumen = (self._summary + "\n" + "\n".join(lineas)).strip()
        # Conserva lo más reciente si el resumen también crece demasiado.
        max_chars = int(self.max_tokens * SUMMARY_WINDOW_FRACTION * 4)
        self._summary = resumen[-max_chars:]
        return True

    # ---------------------------------------------------------------- salida
    def get_messages(self) -> List[Dict[str, Any]]:
        messages: List[Dict[str, Any]] = []
        if self._system_prompt:
            messages.append({"role": "system", "content": self._system_prompt})
        if self._summary:
            messages.append({"role": "system", "content": SUMMARY_HEADER + self._summary})
        messages.extend(msg.to_dict() for msg in self._messages)
        return messages

    def get_history(self) -> List[Dict[str, Any]]:
        """Solo los mensajes de la conversación (sin system prompt ni resumen)."""
        return [msg.to_dict() for msg in self._messages]

    def get_token_usage(self) -> Dict[str, Any]:
        usados = self._total_tokens()
        return {"used": usados, "max": self.max_tokens, "percentage": usados / self.max_tokens}

    def clear(self) -> None:
        self._messages.clear()
        self._summary = ""

    def export(self) -> str:
        return json.dumps(
            {
                "system_prompt": self._system_prompt,
                "summary": self._summary,
                "messages": [msg.to_dict() for msg in self._messages],
            },
            indent=2,
            ensure_ascii=False,
        )

    @classmethod
    def import_from(cls, data: str, **kwargs: Any) -> "ContextManager":
        obj = json.loads(data)
        cm = cls(**kwargs)
        cm._system_prompt = obj.get("system_prompt", "")
        cm._summary = obj.get("summary", "")
        cm._messages = [Message.from_dict(m) for m in obj.get("messages", [])]
        return cm
