"""Simula o PNCP fora do ar ou instável para conferir que o coletor:
- para de insistir depois de várias consultas seguidas sem resposta;
- grava o que já tinha quando o tempo máximo acaba;
- termina sem marcar a execução como erro quando há coleta anterior para usar."""
import json, sys, tempfile, threading, time
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
import pncp, coletor

pncp.time.sleep = lambda s: None
FUT = (datetime.now() + timedelta(days=5)).strftime("%Y-%m-%dT10:00:00")
MODO = {"v": "ok"}          # ok | fora | lento
CHAMADAS = []


def reg(n, uf, mod):
    return {"numeroControlePNCP": f"00000000000{n:03d}-1-{n:06d}/2026", "objetoCompra": f"Objeto {n}",
            "unidadeOrgao": {"ufSigla": uf}, "anoCompra": 2026, "sequencialCompra": n, "modalidadeId": mod,
            "dataEncerramentoProposta": FUT, "situacaoCompraId": 1}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        CHAMADAS.append(self.path)
        if MODO["v"] == "fora":
            self.send_response(503); self.end_headers(); return
        q = parse_qs(urlparse(self.path).query)
        uf, mod = q["uf"][0], int(q["codigoModalidadeContratacao"][0])
        n = {"RJ": 10, "ES": 20, "MG": 30}[uf] + mod
        d = json.dumps({"data": [reg(n, uf, mod)], "totalPaginas": 1, "paginasRestantes": 0}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
        self.wfile.write(d)


srv = HTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
pncp.API = f"http://127.0.0.1:{srv.server_port}/api/consulta/v1"

tmp = Path(tempfile.mkdtemp())
cfg = tmp / "coleta.json"
cfg.write_text(json.dumps({"grupos": {"G": ["RJ", "ES", "MG"]},
                           "modalidades": {"4": "Concorrência", "6": "Pregão", "7": "Presencial", "8": "Dispensa"},
                           "pausa_entre_chamadas_seg": 0, "falhas_seguidas_para_interromper": 4}))


def rodar(*argv):
    sys.argv = ["x", "--grupo", "G", "--config", str(cfg), *argv]
    return coletor.main()


# 1. coleta normal, para servir de "anterior"
assert rodar("--base", f"{tmp}/b0/", "--saida", f"{tmp}/b1") == 0
b1 = pncp.ler_json(tmp / "b1" / "G.json.gz")
assert len(b1["registros"]) == 12 and b1["status"] == "ok"

# 2. PNCP fora do ar: interrompe depois de 4 consultas e não marca erro, porque há coleta anterior
MODO["v"] = "fora"; CHAMADAS.clear()
assert rodar("--base", f"{tmp}/b1/", "--saida", f"{tmp}/b2", "--completa") == 0
assert len(CHAMADAS) == 4 * 5, f"deveria parar após 4 consultas (5 tentativas cada), fez {len(CHAMADAS)} chamadas"
b2 = pncp.ler_json(tmp / "b2" / "G.json.gz")
assert b2["status"] == "falha" and len(b2["registros"]) == 12, "deveria manter a coleta anterior"

# 3. sem coleta anterior e PNCP fora: aí sim é erro
assert rodar("--base", f"{tmp}/vazio/", "--saida", f"{tmp}/b3", "--completa") == 1

# 4. prazo curtíssimo: o que não deu tempo fica com a coleta anterior e a janela incremental não avança
MODO["v"] = "ok"; CHAMADAS.clear()
assert rodar("--base", f"{tmp}/b1/", "--saida", f"{tmp}/b4", "--tempo-max-min", "0.0000001") == 0
b4 = pncp.ler_json(tmp / "b4" / "G.json.gz")
assert len(b4["registros"]) == 12 and b4["ultima_sincronizacao"] == b1["ultima_sincronizacao"], b4.get("status")

# 5. prazo no meio da coleta: grava a parte coletada como parcial
class Relogio:
    t = time.time()
orig = pncp.time.time
cont = {"n": 0}
def falso():
    cont["n"] += 1
    return Relogio.t + (0 if cont["n"] < 12 else 10_000)   # o prazo vence depois de algumas consultas
pncp.time.time = falso; coletor.time.time = falso
CHAMADAS.clear()
assert rodar("--base", f"{tmp}/vazio/", "--saida", f"{tmp}/b5", "--completa", "--tempo-max-min", "60") == 0
pncp.time.time = orig; coletor.time.time = orig
b5 = pncp.ler_json(tmp / "b5" / "G.json.gz")
assert b5["status"] == "parcial" and 0 < len(b5["registros"]) < 12, (b5["status"], len(b5["registros"]))
assert any("tempo máximo" in e for e in b5["erros"])

print("FALHAS OK")
