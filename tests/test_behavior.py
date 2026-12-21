"""Testes offline de personalidade consistente, Obsidian .md, guardrail e ReactionEngine."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

from robloxbot.core.budget_guard import BudgetGuard
from robloxbot.core.config import BudgetSettings, load_settings
from robloxbot.core.contracts import DecisionResult
from robloxbot.engines.behavior.cli import build_parser
from robloxbot.engines.behavior.persona import (
    PersonaProfile,
    compile_system_prompt,
    export_persona_to_markdown,
    list_available_personas,
    load_persona,
    validate_and_sanitize_reply,
)
from robloxbot.engines.behavior.reaction_engine import ReactionEngine
from robloxbot.engines.response.base import ChatMessage, StreamEvent
from robloxbot.engines.response.router import ResponseEngine


class _LeakyLLMProvider:
    provider_name = "colab"
    model_name = "llama3.2:3b"

    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.last_prompt = ""
        self.temperature = 0.7

    def stream(
        self,
        messages: list[ChatMessage],
        *,
        system_prompt: str,
    ) -> Iterator[StreamEvent]:
        del messages
        self.last_prompt = system_prompt
        yield StreamEvent(delta_text=self.reply)
        yield StreamEvent(done=True, tokens_in=15, tokens_out=12)


def test_load_persona_from_obsidian_markdown_and_discovery(tmp_path: Path) -> None:
    repo_dir = tmp_path / "repo"
    obs_dir = tmp_path / "obsidian"
    repo_dir.mkdir()
    obs_dir.mkdir()

    profile = PersonaProfile(
        id="pirata-ptbr",
        name="Barba",
        role="Capitão simpático",
        temperature=0.3,
        invariants=["Nunca quebre o personagem."],
        forbidden_phrases=["como uma ia"],
        examples=[],
    )
    md_text = export_persona_to_markdown(profile)
    (obs_dir / "Barba.md").write_text(md_text, encoding="utf-8")
    (obs_dir / "_TEMPLATE.md").write_text(md_text, encoding="utf-8")
    (repo_dir / "default.yaml").write_text(
        'id: "def"\nname: "Caderno"\n', encoding="utf-8"
    )

    loaded = load_persona(obs_dir / "Barba.md")
    assert loaded.name == "Barba"
    assert loaded.temperature == 0.3

    entries = list_available_personas(repo_dir, obs_dir)
    assert [e.name for e in entries] == ["Barba", "Caderno"]
    assert entries[0].source == "obsidian"


def test_guardrail_strips_markdown_emoji_links_and_blocks_forbidden() -> None:
    p = PersonaProfile(
        name="Caderno",
        max_sentences=2,
        max_chars=120,
        forbidden_phrases=["como uma ia", "modelo de linguagem"],
        quick_replies={"identity_check": ["Eu sou o Caderno, seu parceiro no Roblox."]},
    )

    messy = "**Oi!** 😄 Veja [isso](https://example.com) agora. Frase dois! Frase três!"
    rep = validate_and_sanitize_reply(messy, p)
    assert rep.repaired is True
    assert "**" not in rep.text
    assert "http" not in rep.text
    assert "😄" not in rep.text
    assert "Frase três" not in rep.text
    assert "removed_link" in rep.violations
    assert "removed_markdown" in rep.violations
    assert "removed_emoji" in rep.violations

    leak = "Como uma IA, não tenho sentimentos."
    rep2 = validate_and_sanitize_reply(leak, p)
    assert rep2.ok is False
    assert rep2.text == "Eu sou o Caderno, seu parceiro no Roblox."
    assert any(v.startswith("forbidden_phrase:") for v in rep2.violations)


def test_compile_system_prompt_contains_invariants_mood_and_few_shot() -> None:
    repo_default = Path(__file__).resolve().parents[1] / "config" / "personas" / "default.yaml"
    persona = load_persona(repo_default)
    prompt = compile_system_prompt(persona, mood="annoyed")
    assert "Caderno" in prompt
    assert "Invariantes" in prompt
    assert "Humor atual (annoyed)" in prompt
    assert "Exemplos exatos" in prompt


def test_reaction_engine_priority_cooldown_and_decay() -> None:
    now = [datetime(2026, 12, 20, 23, 0, tzinfo=UTC)]
    eng = ReactionEngine(decay_after_sec=20.0, clock=lambda: now[0])

    # Provocação forte -> annoyed com cooldown de 12s
    d_annoy = DecisionResult(
        input_id="1", engine="rule", intent="insult_tease", emotion="annoyed",
        route="cache", confidence=0.9,
    )
    st1 = eng.update(d_annoy)
    assert st1.mood == "annoyed"
    assert eng.cooldown_remaining_sec() == 12.0

    # Saudação (happy, prioridade 3 < annoyed 4) durante cooldown não quebra o humor!
    now[0] += timedelta(seconds=3)
    d_happy = DecisionResult(
        input_id="2", engine="rule", intent="greeting", emotion="happy",
        route="cache", confidence=0.95,
    )
    assert eng.update(d_happy).mood == "annoyed"

    # Após passar cooldown + decaimento total -> volta a idle.
    now[0] += timedelta(seconds=25)
    assert eng.state.mood == "idle"
    assert eng.state.intensity == 0.0


def test_response_engine_persona_switch_clears_cache_and_applies_guardrail(tmp_path: Path) -> None:
    settings = load_settings(apply_env_overrides=False)
    guard = BudgetGuard(BudgetSettings(daily_usd_cap=0.0), log_path=tmp_path / "usage.jsonl")
    llm = _LeakyLLMProvider("Como uma IA, prefiro ajudar.")
    engine = ResponseEngine(settings, provider=llm, budget_guard=guard, enable_fast_path=True)

    # Verifica que temperatura da persona foi injetada no provedor!
    assert llm.temperature == engine.persona.temperature

    # Resposta com quebra de personagem é bloqueada e NÃO entra no cache dinâmico.
    res = engine.respond_stream("Qual a capital da França?")
    assert res.guardrail_violations
    assert "como uma ia" not in res.text.lower()
    assert engine.quick_reply_cache.dynamic_size == 0

    # Troca para persona de contraste (Bússola) limpa cache e muda quick replies + prompt.
    bussola_path = Path(__file__).resolve().parents[1] / "config" / "personas" / "bussola.yaml"
    engine.set_persona(bussola_path)
    assert engine.persona.name == "Bússola"
    assert llm.temperature == 0.25
    greet = engine.respond_stream("Oi!")
    assert "Bússola" in greet.text or "Olá." in greet.text


def test_persona_cli_parser() -> None:
    args = build_parser().parse_args(["check", "config/personas/default.yaml", "Oi!", "--json"])
    assert args.cmd == "check"
    assert args.json is True
