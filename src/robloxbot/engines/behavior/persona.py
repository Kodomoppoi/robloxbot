"""Carregador, compilador e guardrail determinístico de Personas (YAML + Obsidian .md)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from robloxbot.core.contracts import Mood

Verbosity = Literal["short", "medium"]

_FRONTMATTER_RE = re.compile(r"\A---\s*\r?\n(.*?)\r?\n---\s*(?:\r?\n|\Z)", re.DOTALL)
_URL_RE = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_MD_DECOR_RE = re.compile(r"(\*\*|__|\*|_|`+|~+)")
_MD_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+", re.MULTILINE)
_MD_BULLET_RE = re.compile(r"^\s*[-*•]\s+", re.MULTILINE)
_EMOJI_RE = re.compile(
    "["
    "\U0001f300-\U0001faff"
    "\U00002600-\U000027bf"
    "\U0001f1e6-\U0001f1ff"
    "]+",
    flags=re.UNICODE,
)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?…])\s+")


class PersonaTone(BaseModel):
    """Ajustes numéricos de tom da personalidade."""

    model_config = ConfigDict(extra="forbid")

    warmth: float = Field(default=0.75, ge=0.0, le=1.0)
    humor: float = Field(default=0.5, ge=0.0, le=1.0)
    energy: float = Field(default=0.5, ge=0.0, le=1.0)
    formality: float = Field(default=0.3, ge=0.0, le=1.0)
    verbosity: Verbosity = "short"


class PersonaExample(BaseModel):
    """Par few-shot (user/assistant) para ancorar consistência em modelos pequenos."""

    model_config = ConfigDict(extra="forbid")

    user: str = Field(min_length=1, max_length=300)
    assistant: str = Field(min_length=1, max_length=400)


class PersonaProfile(BaseModel):
    """Contrato completo e facilmente editável de uma persona do NPC."""

    model_config = ConfigDict(extra="ignore")

    id: str = Field(default="default-ptbr", min_length=1)
    name: str = Field(default="Caderno", min_length=1)
    language: str = "pt-BR"
    role: str = "NPC companheiro amigável dentro do Roblox Studio"
    temperature: float = Field(default=0.35, ge=0.0, le=1.5)
    max_sentences: int = Field(default=2, ge=1, le=6)
    max_chars: int = Field(default=220, ge=40, le=800)
    tone: PersonaTone = Field(default_factory=PersonaTone)
    invariants: list[str] = Field(default_factory=list)
    style_rules: list[str] = Field(default_factory=list)
    forbidden_phrases: list[str] = Field(default_factory=list)
    vocabulary: list[str] = Field(default_factory=list)
    default_mood: Mood = "idle"
    allowed_moods: list[Mood] = Field(
        default_factory=lambda: ["idle", "curious", "happy", "surprised", "annoyed", "thinking"]
    )
    mood_hints: dict[str, str] = Field(default_factory=dict)
    examples: list[PersonaExample] = Field(default_factory=list)
    quick_replies: dict[str, list[str]] = Field(default_factory=dict)


@dataclass(frozen=True)
class PersonaEntry:
    """Entrada descoberta no repositório ou no cofre Obsidian."""

    path: Path
    source: Literal["repo", "obsidian"]
    id: str
    name: str
    label: str


@dataclass(frozen=True)
class GuardrailReport:
    """Resultado da validação e sanitização determinística pré-TTS."""

    text: str
    ok: bool
    repaired: bool
    violations: list[str] = field(default_factory=list)


def _extract_yaml_data(path: Path) -> dict[str, Any]:
    raw = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".md":
        match = _FRONTMATTER_RE.match(raw)
        if not match:
            raise ValueError(
                f"Arquivo Markdown sem frontmatter YAML válido (--- ... ---): {path}"
            )
        parsed = yaml.safe_load(match.group(1))
    else:
        parsed = yaml.safe_load(raw)
    if parsed is None:
        return {}
    if not isinstance(parsed, dict):
        raise ValueError(f"Esperado dicionário YAML em {path}")
    return parsed


def load_persona(path: Path | None = None) -> PersonaProfile:
    """Carrega e valida persona a partir de .yaml ou .md com frontmatter YAML (Obsidian)."""
    if path is None or not path.is_file():
        return PersonaProfile(
            invariants=[
                "Você é sempre o Caderno, um NPC leve e companheiro no Roblox.",
                "Nunca diga que é um modelo de linguagem ou assistente genérico.",
            ],
            style_rules=[
                "Responda sempre em português do Brasil em 1 a 2 frases curtas.",
                "Não use markdown, emojis nem links.",
            ],
            forbidden_phrases=["como uma ia", "modelo de linguagem", "sou um assistente"],
        )
    data = _extract_yaml_data(path)
    return PersonaProfile.model_validate(data)


def list_available_personas(
    repo_dir: Path,
    obsidian_dir: Path | None = None,
) -> list[PersonaEntry]:
    """Lista personas válidas (.md no Obsidian e .yaml no repo), ignorando prefixo '_'."""
    entries: list[PersonaEntry] = []
    sources: list[tuple[Literal["obsidian", "repo"], Path | None, tuple[str, ...]]] = [
        ("obsidian", obsidian_dir, (".md", ".yaml", ".yml")),
        ("repo", repo_dir, (".yaml", ".yml", ".md")),
    ]
    for source, folder, exts in sources:
        if folder is None or not folder.is_dir():
            continue
        for file_path in sorted(folder.iterdir()):
            if not file_path.is_file() or file_path.name.startswith("_"):
                continue
            if file_path.suffix.lower() not in exts:
                continue
            try:
                profile = load_persona(file_path)
            except Exception:
                continue
            tag = "Obsidian" if source == "obsidian" else "Repo"
            entries.append(
                PersonaEntry(
                    path=file_path,
                    source=source,
                    id=profile.id,
                    name=profile.name,
                    label=f"[{tag}] {profile.name} ({file_path.name})",
                )
            )
    return entries


def export_persona_to_markdown(persona: PersonaProfile, *, notes: str = "") -> str:
    """Serializa uma PersonaProfile como nota Markdown com frontmatter YAML para Obsidian."""
    payload = persona.model_dump(mode="json")
    frontmatter = yaml.safe_dump(payload, allow_unicode=True, sort_keys=False).strip()
    body = notes.strip() or (
        f"# {persona.name}\n\n"
        "Edite o YAML acima e salve (`Ctrl+S`). "
        "Depois clique em **Recarregar Personas -> Aplicar Persona** no testador visual."
    )
    return f"---\n{frontmatter}\n---\n\n{body}\n"


def _tone_descriptor(persona: PersonaProfile) -> str:
    t = persona.tone
    parts = [
        "caloroso" if t.warmth >= 0.65 else ("reservado" if t.warmth <= 0.35 else "equilibrado"),
        "bem-humorado" if t.humor >= 0.6 else ("sério" if t.humor <= 0.3 else "humor leve"),
        "energético" if t.energy >= 0.65 else ("calmo" if t.energy <= 0.35 else "energia média"),
        "formal" if t.formality >= 0.65 else ("informal" if t.formality <= 0.35 else "neutro"),
    ]
    return ", ".join(parts)


def compile_system_prompt(
    persona: PersonaProfile,
    *,
    mood: Mood | None = None,
    mood_hint: str = "",
) -> str:
    """Compila system prompt enxuto, ancorado com invariantes, regras e few-shot."""
    active_mood = mood or persona.default_mood
    lines: list[str] = [
        f"Você é {persona.name}. Papel: {persona.role}.",
        f"Idioma obrigatório: {persona.language}. Tom base: {_tone_descriptor(persona)}.",
        f"Limite rígido: no máximo {persona.max_sentences} frase(s) curta(s) "
        f"e até {persona.max_chars} caracteres.",
    ]

    if persona.invariants:
        lines.append("Invariantes (nunca quebre):")
        for inv in persona.invariants:
            lines.append(f"- {inv}")

    if persona.style_rules:
        lines.append("Regras de estilo:")
        for rule in persona.style_rules:
            lines.append(f"- {rule}")

    if persona.forbidden_phrases:
        forbidden = ", ".join(f'"{p}"' for p in persona.forbidden_phrases)
        lines.append(f"Nunca use estas expressões: {forbidden}.")

    if persona.vocabulary:
        vocab = ", ".join(persona.vocabulary)
        lines.append(f"Vocabulário opcional que combina com você: {vocab}.")

    hint = mood_hint or persona.mood_hints.get(active_mood, "")
    if hint:
        lines.append(f"Humor atual ({active_mood}): {hint}")

    if persona.examples:
        lines.append("Exemplos exatos do seu jeito de falar:")
        for ex in persona.examples:
            lines.append(f"Jogador: {ex.user}")
            lines.append(f"{persona.name}: {ex.assistant}")

    return "\n".join(lines).strip()


def sanitize_stream_chunk(text: str) -> str:
    """Limpeza leve para texto exibido/falado em streaming."""
    if not text:
        return ""
    cleaned = _MD_LINK_RE.sub(r"\1", text)
    cleaned = _URL_RE.sub("", cleaned)
    cleaned = _MD_DECOR_RE.sub("", cleaned)
    cleaned = _EMOJI_RE.sub("", cleaned)
    return cleaned


def validate_and_sanitize_reply(
    text: str,
    persona: PersonaProfile,
) -> GuardrailReport:
    """Valida e corrige saída do LLM para manter voz/limites consistentes antes do TTS."""
    violations: list[str] = []
    repaired = False
    curr = text.strip()

    if not curr:
        return GuardrailReport(
            text=f"Opa, me perdi aqui. Pode repetir pro {persona.name}?",
            ok=False,
            repaired=True,
            violations=["empty_reply"],
        )

    # 1. Markdown, links e emojis (proibidos no TTS e balão)
    no_links = _MD_LINK_RE.sub(r"\1", curr)
    no_urls = _URL_RE.sub("", no_links)
    if no_urls != curr:
        violations.append("removed_link")
        repaired = True
        curr = no_urls

    no_md = _MD_HEADING_RE.sub("", curr)
    no_md = _MD_BULLET_RE.sub("", no_md)
    no_md = _MD_DECOR_RE.sub("", no_md)
    if no_md != curr:
        violations.append("removed_markdown")
        repaired = True
        curr = no_md

    no_emoji = _EMOJI_RE.sub("", curr)
    if no_emoji != curr:
        violations.append("removed_emoji")
        repaired = True
        curr = no_emoji

    # Colapsa espaços e quebras de linha em fala natural única
    curr = " ".join(curr.split())

    # 2. Bloqueio determinístico de frases proibidas (anti-quebra de personagem)
    lower = curr.lower()
    hit_forbidden = [p for p in persona.forbidden_phrases if p.lower() in lower]
    if hit_forbidden:
        violations.append(f"forbidden_phrase:{','.join(hit_forbidden)}")
        repaired = True
        # Substitui por resposta neutra fiel à persona em vez de deixar vazar "como uma IA".
        fallback_pool = persona.quick_replies.get("identity_check") or [
            f"Eu sou {persona.name}! Vamos voltar pro nosso papo aqui no Roblox."
        ]
        curr = fallback_pool[0]

    # 3. Limite de frases (agrupando interjeições curtas como "Opa!" / "Oi!" com a frase seguinte)
    raw_parts = [s.strip() for s in _SENTENCE_SPLIT_RE.split(curr) if s.strip()]
    sentences: list[str] = []
    for part in raw_parts:
        if sentences and len(sentences[-1]) < 10:
            sentences[-1] = f"{sentences[-1]} {part}"
        else:
            sentences.append(part)
    if len(sentences) > persona.max_sentences:
        violations.append(f"trimmed_sentences:{len(sentences)}->{persona.max_sentences}")
        repaired = True
        curr = " ".join(sentences[: persona.max_sentences]).strip()

    # 4. Limite rígido de caracteres (balão + fala curta)
    if len(curr) > persona.max_chars:
        violations.append(f"trimmed_chars:{len(curr)}->{persona.max_chars}")
        repaired = True
        cut = curr[: persona.max_chars].rsplit(" ", 1)[0].rstrip(" ,;:-")
        if cut and cut[-1] not in ".!?…":
            cut += "."
        curr = cut or curr[: persona.max_chars]

    return GuardrailReport(
        text=curr,
        ok=len(violations) == 0,
        repaired=repaired,
        violations=violations,
    )
