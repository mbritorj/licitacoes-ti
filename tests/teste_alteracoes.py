"""Testa a releitura de documentos e o registro do que mudou no painel, sem rede."""
import json, sys, tempfile
from datetime import timedelta
from pathlib import Path
RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
import pncp, painel

iso = lambda d: (pncp.agora() + timedelta(days=d)).isoformat(timespec="seconds")
doc = lambda n, titulo, dias, tipo="Edital": {"titulo": titulo, "tipo": tipo, "url": f"http://x/{n}", "data": iso(dias)[:10]}
tmp = Path(tempfile.mkdtemp())


def reg(n, atualizado, enc, valor):
    return {"numeroControlePNCP": f"id{n}", "objetoCompra": "Aquisição de licenças Microsoft 365",
            "orgaoEntidade": {"cnpj": "1", "razaoSocial": "Órgão"}, "unidadeOrgao": {"ufSigla": "SP"},
            "anoCompra": 2026, "sequencialCompra": n, "modalidadeId": 8, "modalidadeNome": "Dispensa",
            "valorTotalEstimado": valor, "dataEncerramentoProposta": enc, "dataAtualizacaoGlobal": atualizado}


PRAZO, NOVO_PRAZO = iso(5), iso(9)
antigo = lambda n, docs: {"id": f"id{n}", "encerramento": PRAZO, "valor": 100.0, "beneficio": "Ampla",
                          "orcamento_sigiloso": "nao", "arquivos": docs, "arquivos_em": iso(-3), "primeiro_visto": "2026-12-01"}
E = [doc(1, "Edital.pdf", -10)]
ant = tmp / "data.json"
ant.write_text(json.dumps({"itens": [antigo(1, E), antigo(2, E), antigo(3, E)]}))
bruto = tmp / "bruto"
pncp.gravar_json(bruto / "SP.json.gz", {"grupo": "SP", "ufs": ["SP"], "status": "ok", "registros": [
    reg(1, iso(-1), NOVO_PRAZO, 100.0),      # retificada: edital novo e prazo novo
    reg(2, iso(-5), PRAZO, 100.0),           # sem atualização depois da leitura: não relê
    reg(3, iso(-1), PRAZO, 100.0),           # só esclarecimento
]}, comprimir=True)

lidos = []
def arquivos(cliente, item):
    lidos.append(item["_seq"])
    # "Anexo antigo" é anterior à última leitura: só não cabia na lista, não é alteração
    return {1: E + [doc(9, "Anexo antigo.pdf", -8), doc(2, "Edital_RETIFICADO.pdf", -1)],
            3: E + [doc(3, "RESPOSTA_PEDIDO_DE_ESCLARECIMENTO.pdf", -1)]}[item["_seq"]]
pncp.consultar_arquivos = arquivos
pncp.consultar_itens = lambda c, i: ("Ampla", "nao")


def rodar(anterior, site):
    sys.argv = ["x", "--bruto", str(bruto), "--grupos", "SP", "--anterior", str(anterior), "--site", str(site)]
    assert painel.main() == 0
    return {i["_seq"]: i for i in json.loads((site / "data.json").read_text())["itens"]}


r = rodar(ant, tmp / "s1")
assert sorted(lidos) == [1, 3], lidos
assert {(a["tipo"], a.get("titulo")) for a in r[1]["alteracoes"]} == {("prazo", None), ("edital", "Edital_RETIFICADO.pdf")}, r[1]["alteracoes"]
assert r[2]["alteracoes"] == []
assert [a["tipo"] for a in r[3]["alteracoes"]] == ["consulta"]
assert len(r[1]["arquivos"]) == 3

# segunda rodada: nada mudou, não relê e mantém o histórico
lidos.clear()
r2 = rodar(tmp / "s1" / "data.json", tmp / "s2")
assert lidos == [] and r2[1]["alteracoes"] == r[1]["alteracoes"], (lidos, r2[1]["alteracoes"])
# tipos de documento vistos no PNCP
for titulo, esperado in [
    ("3 -Termo de Retificacao do Edital - Autoridades competentes.pdf", "edital"),
    ("2 - Manifestacao tecnica quanto a inclusao da exigencia.pdf", "consulta"),
    ("Pedido de Esclarecimento - Starlink.pdf", "consulta"),
    ("REPUBLICACAO_EDITAL_E_0882026", "edital"),
    ("Publica__o_Prorroga__o_PE_386_2026.pdf", "edital"),
    ("PUBLICACAO EM JORNAL DE GRANDE CIRCULACAO", "documento"),
    ("Decisao Autoridade Competente - Impugnacao.pdf", "consulta"),
    ("Aviso_de_Adiamento.pdf", "edital")]:
    assert pncp.tipo_do_documento({"titulo": titulo, "tipo": "Edital"}) == esperado, titulo

# caso de Ipuã: retificação do edital seguida de muitos esclarecimentos não pode sumir da lista
ret = {"em": "2026-12-21", "tipo": "edital", "titulo": "Retificação", "url": "r"}
consultas = [{"em": f"2026-12-{22 + n % 8}", "tipo": "consulta", "titulo": "Resposta", "url": f"c{n}"} for n in range(20)]
l = pncp.juntar_alteracoes([ret], consultas)
assert len(l) == pncp.MAX_ALTERACOES and ret in l
cheio = {"primeiro_visto": "2026-12-09", "alteracoes": consultas[:12], "arquivos": [
    {"titulo": "Edital.pdf", "tipo": "Edital", "url": "e", "data": "2026-12-08"},
    {"titulo": "3 -Termo de Retificacao do Edital", "tipo": "Edital", "url": "r", "data": "2026-12-21"}]}
assert [a["url"] for a in pncp.alteracoes_perdidas(cheio)] == ["r"]
print("ALTERACOES OK")
