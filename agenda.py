#!/usr/bin/env python3
"""
Decide se a execução agendada deve coletar agora.

O GitHub atrasa os horários agendados em várias horas. O workflow tenta a cada meia
hora e este script compara a hora da última coleta publicada com os horários de
coleta.json ("horarios_coleta", hora de Brasília). Só libera quando um horário já
passou e ainda não foi atendido, ou quando a última coleta falhou ou ficou parcial
há mais de "horas_para_repetir_apos_falha". Execução manual sempre coleta.
"""

import argparse
import json
import os
import sys
from datetime import timedelta
from pathlib import Path

import pncp

BASE = Path(__file__).resolve().parent


def ultimo_horario(agora, horarios):
    """Horário de coleta mais recente que já passou."""
    for dias in range(0, 8):
        dia = agora - timedelta(days=dias)
        horas = horarios.get("fim_de_semana" if dia.weekday() >= 5 else "dias_uteis", [])
        for h in sorted(horas, reverse=True):
            alvo = dia.replace(hour=int(h), minute=0, second=0, microsecond=0)
            if alvo <= agora:
                return alvo
    return None


def decidir(agora, dados, cfg):
    """Devolve (rodar, motivo)."""
    if not dados:
        return True, "painel anterior não encontrado"
    ex = dados.get("execucao") or {}
    feita = pncp.parse_data(dados.get("atualizado_em"))
    if not feita:
        return True, "painel sem data de coleta"
    # uma tentativa que falhou por completo não muda atualizado_em, só ultima_tentativa
    tentativa = max(feita, pncp.parse_data(ex.get("ultima_tentativa")) or feita)
    if ex.get("status") != "ok":
        espera = timedelta(hours=float(cfg.get("horas_para_repetir_apos_falha", 3)))
        if agora - tentativa >= espera:
            return True, f"última coleta com status {ex.get('status')}"
    alvo = ultimo_horario(agora, cfg.get("horarios_coleta") or {"dias_uteis": [5, 12], "fim_de_semana": [5]})
    if alvo and tentativa < alvo:
        return True, f"horário das {alvo:%H}h de {alvo:%d/%m} ainda não atendido"
    return False, f"em dia (última coleta em {tentativa:%d/%m %H:%M})"


def main():
    ap = argparse.ArgumentParser(description="Verifica se há coleta pendente")
    ap.add_argument("--anterior", required=True)
    ap.add_argument("--evento", default="schedule")
    ap.add_argument("--config", default=str(BASE / "coleta.json"))
    args = ap.parse_args()
    if args.evento != "schedule":
        rodar, motivo = True, "execução manual"
    else:
        cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
        rodar, motivo = decidir(pncp.agora(), pncp.ler_json(args.anterior), cfg)
    pncp.log(f"{'Coletar' if rodar else 'Não coletar'}: {motivo}")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write(f"rodar={'true' if rodar else 'false'}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
