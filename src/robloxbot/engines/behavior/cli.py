"""CLI / checkpoint do motor de personalidade e consistência (robloxbot-persona)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from robloxbot.core.config import load_settings, resolve_project_root
from robloxbot.engines.behavior.persona import (
    compile_system_prompt,
    list_available_personas,
    load_persona,
    validate_and_sanitize_reply,
)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Checkpoint CLI de Personas & Guardrail (Fase 5).")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", help="Lista personas no repo e no cofre Obsidian.")

    show_p = sub.add_parser("show", help="Exibe persona e system prompt compilado.")
    show_p.add_argument("path", help="Caminho para arquivo .yaml ou .md.")

    check_p = sub.add_parser("check", help="Testa o guardrail pré-TTS em uma resposta.")
    check_p.add_argument("path", help="Caminho para arquivo .yaml ou .md.")
    check_p.add_argument("reply", help="Texto candidato a validar/higienizar.")
    check_p.add_argument("--json", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    root = resolve_project_root()
    settings = load_settings()
    obs_raw = settings.app.obsidian_personas_dir.strip()
    obs_dir = Path(obs_raw) if obs_raw else None

    if args.cmd == "list":
        entries = list_available_personas(root / "config" / "personas", obs_dir)
        for e in entries:
            print(f"{e.label} -> {e.path}")
        return 0

    if args.cmd == "show":
        persona = load_persona(Path(args.path))
        print(f"=== {persona.name} ({persona.id}) | temp={persona.temperature} ===")
        print(compile_system_prompt(persona))
        return 0

    persona = load_persona(Path(args.path))
    rep = validate_and_sanitize_reply(args.reply, persona)
    if args.json:
        print(
            json.dumps(
                {
                    "persona": persona.name,
                    "ok": rep.ok,
                    "repaired": rep.repaired,
                    "violations": rep.violations,
                    "text": rep.text,
                },
                indent=2,
                ensure_ascii=False,
            )
        )
    else:
        print(f"OK={rep.ok} | reparado={rep.repaired} | violações={rep.violations}")
        print(f"Saída: {rep.text}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
