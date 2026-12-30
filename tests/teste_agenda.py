"""Testa a decisão de coletar (agenda.py), sem rede."""
import sys
from datetime import datetime as D
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from agenda import decidir

CFG = {"horarios_coleta": {"dias_uteis": [5, 12, 17], "fim_de_semana": [5]}, "horas_para_repetir_apos_falha": 3}
painel = lambda em, status="ok", **k: {"atualizado_em": em, "execucao": {"status": status, **k}}
CASOS = [  # 30/12/2026 é quarta; 02/01/2027 é sábado
    ("antes das 5h, já coletado ontem à noite", D(2026, 12, 30, 4, 43), painel("2026-12-29T17:20:00"), False),
    ("depois das 5h", D(2026, 12, 30, 5, 13), painel("2026-12-29T17:20:00"), True),
    ("horário das 5h já atendido", D(2026, 12, 30, 9, 13), painel("2026-12-30T05:30:00"), False),
    ("horário das 12h pendente", D(2026, 12, 30, 12, 13), painel("2026-12-30T05:30:00"), True),
    ("sábado à tarde não coleta", D(2027, 1, 2, 18, 13), painel("2027-01-02T05:30:00"), False),
    ("coleta parcial recente espera", D(2026, 12, 30, 7, 13), painel("2026-12-30T05:30:00", "parcial"), False),
    ("coleta parcial antiga repete", D(2026, 12, 30, 9, 13), painel("2026-12-30T05:30:00", "parcial"), True),
    ("falha total recente não insiste", D(2026, 12, 30, 6, 43),
     painel("2026-12-29T17:20:00", "falha", ultima_tentativa="2026-12-30T05:30:00"), False),
    ("sem painel anterior", D(2026, 12, 30, 3, 0), None, True),
]
for nome, agora, dados, esperado in CASOS:
    r, motivo = decidir(agora, dados, CFG)
    assert r is esperado, (nome, motivo)
    print("OK  ", nome, "|", motivo)
print("AGENDA OK")
