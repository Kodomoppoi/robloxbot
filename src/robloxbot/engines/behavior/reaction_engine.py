"""Máquina de estados emocional leve para consistência de tom em texto (sem rigs R15)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from robloxbot.core.contracts import DecisionResult, Mood, ReactionState
from robloxbot.engines.behavior.persona import PersonaProfile

# Prioridade impede que ruído ou saudação fraca quebre estados fortes em cooldown.
_MOOD_PRIORITY: dict[Mood, int] = {
    "idle": 0,
    "thinking": 1,
    "curious": 2,
    "happy": 3,
    "surprised": 4,
    "annoyed": 4,
}

_DEFAULT_COOLDOWN_SEC: dict[Mood, float] = {
    "idle": 0.0,
    "thinking": 3.0,
    "curious": 5.0,
    "happy": 8.0,
    "surprised": 6.0,
    "annoyed": 12.0,
}


class ReactionEngine:
    """Mantém humor consistente com prioridade, cooldown e decaimento temporal."""

    def __init__(
        self,
        persona: PersonaProfile | None = None,
        *,
        decay_after_sec: float = 20.0,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.persona = persona or PersonaProfile()
        self.decay_after_sec = max(1.0, decay_after_sec)
        self._clock = clock or (lambda: datetime.now(UTC))
        now = self._clock()
        self._state = ReactionState(
            mood=self.persona.default_mood,
            intensity=0.0,
            cooldown_until=None,
            changed_at=now,
        )
        self.history: list[tuple[datetime, Mood, Mood, str]] = []

    def set_persona(self, persona: PersonaProfile) -> None:
        self.persona = persona
        self.reset()

    def reset(self) -> None:
        now = self._clock()
        self._state = ReactionState(
            mood=self.persona.default_mood,
            intensity=0.0,
            cooldown_until=None,
            changed_at=now,
        )
        self.history.clear()

    def _apply_decay(self, now: datetime) -> None:
        if self._state.mood == self.persona.default_mood and self._state.intensity == 0.0:
            return
        elapsed = max(0.0, (now - self._state.changed_at).total_seconds())
        if elapsed >= self.decay_after_sec:
            prev = self._state.mood
            self._state = ReactionState(
                mood=self.persona.default_mood,
                intensity=0.0,
                cooldown_until=None,
                changed_at=now,
            )
            if prev != self._state.mood:
                self.history.append((now, prev, self._state.mood, "decay"))
        elif self._state.cooldown_until is None or now >= self._state.cooldown_until:
            ratio = 1.0 - (elapsed / self.decay_after_sec)
            self._state = self._state.model_copy(update={"intensity": round(max(0.0, ratio), 2)})

    @property
    def state(self) -> ReactionState:
        self._apply_decay(self._clock())
        return self._state

    def cooldown_remaining_sec(self) -> float:
        now = self._clock()
        st = self._state
        if st.cooldown_until is None or now >= st.cooldown_until:
            return 0.0
        return round((st.cooldown_until - now).total_seconds(), 1)

    def update(self, decision: DecisionResult) -> ReactionState:
        """Atualiza o estado emocional respeitando cooldown, prioridade e allowed_moods."""
        now = self._clock()
        self._apply_decay(now)

        target: Mood = decision.emotion
        if target not in self.persona.allowed_moods:
            target = self.persona.default_mood

        # Ruído ignorado nunca altera o humor.
        if decision.route == "ignore":
            return self._state

        curr = self._state.mood
        in_cooldown = self._state.cooldown_until is not None and now < self._state.cooldown_until

        if in_cooldown and target != curr:
            if _MOOD_PRIORITY[target] < _MOOD_PRIORITY[curr]:
                return self._state

        cooldown_sec = _DEFAULT_COOLDOWN_SEC.get(target, 0.0)
        new_intensity = round(min(1.0, max(0.35, decision.confidence)), 2)
        if target == self.persona.default_mood:
            new_intensity = 0.0
        cooldown_until = now + timedelta(seconds=cooldown_sec) if cooldown_sec > 0 else None

        prev = self._state.mood
        self._state = ReactionState(
            mood=target,
            intensity=new_intensity,
            cooldown_until=cooldown_until,
            changed_at=now,
        )
        if prev != target:
            self.history.append((now, prev, target, decision.intent))
        return self._state

    def hint_for_prompt(self) -> str:
        st = self.state
        return self.persona.mood_hints.get(st.mood, "")
