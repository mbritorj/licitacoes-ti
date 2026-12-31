"""
Biblioteca comum dos robôs de licitação (coletor e painéis).

Usa só a biblioteca padrão do Python (3.9+). O mesmo arquivo é usado nos
repositórios licitacoes-ti (ISAKMP) e licitacoes-bluebelt; ao alterar aqui,
copie para o outro repositório.
"""

import gzip
import json
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

try:
    from zoneinfo import ZoneInfo
    TZ = ZoneInfo("America/Sao_Paulo")
except Exception:  # pragma: no cover
    TZ = None

API = "https://pncp.gov.br/api/consulta/v1"
API_ITENS = "https://pncp.gov.br/api/pncp/v1/orgaos/{cnpj}/compras/{ano}/{seq}/itens"
API_ARQUIVOS = "https://pncp.gov.br/api/pncp/v1/orgaos/{cnpj}/compras/{ano}/{seq}/arquivos"
MAX_ARQUIVOS = 60
USER_AGENT = "robo-licitacoes/2.0 (consulta publica; github.com/mbritorj)"

REGIOES = {
    "Norte": ["AC", "AM", "AP", "PA", "RO", "RR", "TO"],
    "Nordeste": ["AL", "BA", "CE", "MA", "PB", "PE", "PI", "RN", "SE"],
    "Centro-Oeste": ["DF", "GO", "MS", "MT"],
    "Sudeste": ["ES", "MG", "RJ", "SP"],
    "Sul": ["PR", "RS", "SC"],
}
TODAS_UFS = sorted(uf for ufs in REGIOES.values() for uf in ufs)

# situacaoCompraId do PNCP: 1 divulgada, 2 revogada, 3 anulada, 4 suspensa
SITUACOES_ENCERRADAS = {2, 3, 4}


# --------------------------------------------------------------------------
# utilitários
# --------------------------------------------------------------------------

def agora():
    return datetime.now(TZ).replace(tzinfo=None) if TZ else datetime.now()


def log(msg):
    print(f"[{agora():%H:%M:%S}] {msg}", flush=True)


def normalizar(texto):
    if not texto:
        return ""
    t = unicodedata.normalize("NFKD", str(texto))
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", t.lower()).strip()


def parse_data(valor):
    if not valor:
        return None
    s = str(valor).replace("Z", "")
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(s[:26], fmt)
        except ValueError:
            continue
    return None


def ler_json(origem, timeout=60):
    """Lê JSON (ou JSON gzip) de um caminho local ou de uma URL.
    Devolve None se não existir ou não puder ser lido."""
    if not origem:
        return None
    try:
        if str(origem).startswith(("http://", "https://")):
            sep = "&" if "?" in origem else "?"
            req = urllib.request.Request(f"{origem}{sep}t={int(time.time())}",
                                         headers={"User-Agent": USER_AGENT, "Cache-Control": "no-cache"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                dados = r.read()
        else:
            p = Path(origem)
            if not p.exists():
                return None
            dados = p.read_bytes()
        if dados[:2] == b"\x1f\x8b":
            dados = gzip.decompress(dados)
        return json.loads(dados.decode("utf-8"))
    except Exception as e:
        log(f"  não foi possível ler {origem}: {e}")
        return None


def gravar_json(caminho, dados, comprimir=False):
    caminho = Path(caminho)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    corpo = json.dumps(dados, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if comprimir:
        corpo = gzip.compress(corpo, mtime=0)
    caminho.write_bytes(corpo)
    return len(corpo)


# --------------------------------------------------------------------------
# cliente da API
# --------------------------------------------------------------------------

class LimiteExcedido(Exception):
    pass


class ParametroRejeitado(RuntimeError):
    pass


class PrazoEsgotado(Exception):
    """O tempo reservado para a coleta acabou; o coletor grava o que já tem."""
    pass


class ClientePNCP:
    """Faz GET com pausa mínima entre chamadas e novas tentativas.
    A pausa existe para respeitar o limite do PNCP (cerca de 12 chamadas por minuto)."""

    def __init__(self, pausa=5.0, tentativas=5, timeout=60, prazo=None):
        self.pausa = pausa
        self.tentativas = tentativas
        self.timeout = timeout
        self.prazo = prazo          # time.time() limite; None = sem limite
        self.chamadas = 0
        self._ultima = 0.0

    def _dormir(self, seg):
        """Espera respeitando o prazo: se a espera passaria do limite, para antes."""
        if self.prazo is not None and time.time() + seg >= self.prazo:
            raise PrazoEsgotado("tempo da coleta esgotado")
        time.sleep(seg)

    def get(self, url, params=None):
        if params:
            url = url + "?" + urllib.parse.urlencode(params)
        espera_429 = 60
        for tentativa in range(1, self.tentativas + 1):
            if self.prazo is not None and time.time() >= self.prazo:
                raise PrazoEsgotado("tempo da coleta esgotado")
            intervalo = time.time() - self._ultima
            if intervalo < self.pausa:
                self._dormir(self.pausa - intervalo)
            self._ultima = time.time()
            self.chamadas += 1
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    if r.status == 204:
                        return None
                    corpo = r.read()
                    if not corpo.strip():
                        return None
                    return json.loads(corpo.decode("utf-8"))
            except urllib.error.HTTPError as e:
                if e.code == 204:
                    return None
                if e.code == 429:
                    log(f"  429 (limite de chamadas), aguardando {espera_429}s")
                    self._dormir(espera_429)
                    espera_429 = min(espera_429 * 2, 300)
                    continue
                if e.code in (500, 502, 503, 504):
                    log(f"  HTTP {e.code}, nova tentativa {tentativa}/{self.tentativas}")
                    self._dormir(10 * tentativa)
                    continue
                if e.code in (400, 404, 405, 422):
                    raise ParametroRejeitado(f"HTTP {e.code} em {url}: {e.read()[:300]!r}")
                raise RuntimeError(f"HTTP {e.code} em {url}")
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                log(f"  erro de rede ({e}), nova tentativa {tentativa}/{self.tentativas}")
                self._dormir(10 * tentativa)
            except json.JSONDecodeError:
                log(f"  resposta não-JSON, nova tentativa {tentativa}/{self.tentativas}")
                self._dormir(30)
        raise LimiteExcedido(f"falhou após {self.tentativas} tentativas: {url}")

    def paginar(self, endpoint, params, max_paginas=None):
        """Percorre todas as páginas de um endpoint de consulta e devolve a lista de registros."""
        pagina, saida = 1, []
        while True:
            resp = self.get(f"{API}/{endpoint}", {**params, "pagina": pagina, "tamanhoPagina": 50})
            if not resp:
                break
            dados = resp.get("data") if isinstance(resp, dict) else resp
            if not dados:
                break
            saida.extend(dados)
            total = resp.get("totalPaginas") if isinstance(resp, dict) else None
            restantes = resp.get("paginasRestantes") if isinstance(resp, dict) else None
            if restantes == 0 or (total and pagina >= total):
                break
            if max_paginas and pagina >= max_paginas:
                break
            pagina += 1
        return saida


# campos do registro do PNCP que o painel usa; o resto é descartado para o arquivo ficar leve
CAMPOS = ["numeroControlePNCP", "objetoCompra", "informacaoComplementar", "anoCompra", "sequencialCompra",
          "modalidadeNome", "modalidadeId", "modoDisputaNome", "numeroCompra", "processo", "srp",
          "valorTotalEstimado", "dataAberturaProposta", "dataEncerramentoProposta", "dataPublicacaoPncp",
          "dataAtualizacaoGlobal", "dataAtualizacao", "linkSistemaOrigem", "situacaoCompraId"]


def enxugar(reg):
    r = {k: reg.get(k) for k in CAMPOS if reg.get(k) not in (None, "")}
    if r.get("informacaoComplementar"):
        r["informacaoComplementar"] = str(r["informacaoComplementar"])[:600]
    org = reg.get("orgaoEntidade") or {}
    uni = reg.get("unidadeOrgao") or {}
    r["orgaoEntidade"] = {"cnpj": org.get("cnpj"), "razaoSocial": org.get("razaoSocial")}
    r["unidadeOrgao"] = {"ufSigla": uni.get("ufSigla"), "municipioNome": uni.get("municipioNome"),
                         "nomeUnidade": uni.get("nomeUnidade")}
    return r


def ainda_aberta(reg, referencia):
    if reg.get("situacaoCompraId") in SITUACOES_ENCERRADAS:
        return False
    enc = parse_data(reg.get("dataEncerramentoProposta"))
    return not (enc and enc < referencia)


# --------------------------------------------------------------------------
# classificação
# --------------------------------------------------------------------------

class Classificador:
    def __init__(self, cfg):
        self.cfg = cfg
        self.minimo = cfg.get("pontuacao_minima", 3)
        self.categorias = {
            nome: [(re.compile(p), int(w)) for p, w in termos]
            for nome, termos in cfg["categorias"].items()
        }
        self.exclusoes = [(re.compile(p), int(w)) for p, w in cfg.get("exclusoes", [])]
        # opcionais: produto citado pelo nome suspende as exclusões; nome de órgão não as aciona
        self.protegidos = [re.compile(p) for p in cfg.get("termos_protegidos", [])]
        self.sem_protecao = [re.compile(p) for p in cfg.get("protecao_nao_vale", [])]
        self.ignorados = [re.compile(p) for p in cfg.get("trechos_ignorados_nas_exclusoes", [])]
        fabs = cfg.get("fabricantes_destaque", [])
        self.fabricantes = [(f, re.compile(r"\b" + re.escape(normalizar(f)) + r"\b")) for f in fabs]
        self.rx_servico = re.compile(cfg["padrao_servico"]) if cfg.get("padrao_servico") else None
        self.rx_fornecimento = re.compile(cfg["padrao_fornecimento"]) if cfg.get("padrao_fornecimento") else None
        self.cats_material = set(cfg.get("categorias_material", []))

    def classificar(self, objeto, uf=None):
        """Pontua o objeto. Com `uf`, aplica também as regras de abrangência por UF
        (ufs_por_categoria, ufs_foco) e a regra de serviço x fornecimento."""
        texto = normalizar(objeto)
        cats, pontos_cat, termos = {}, {}, []
        for nome, regras in self.categorias.items():
            for rx, peso in regras:
                m = rx.search(texto)
                if m:
                    termos.append(m.group(0))
                    cats[nome] = max(cats.get(nome, 0), peso)
                    pontos_cat[nome] = pontos_cat.get(nome, 0) + peso
        vetos, pontos_veto = [], 0
        protegido = (any(rx.search(texto) for rx in self.protegidos)
                     and not any(rx.search(texto) for rx in self.sem_protecao))
        texto_exc = texto
        for rx in self.ignorados:
            texto_exc = rx.sub(" ", texto_exc)
        for rx, peso in ([] if protegido else self.exclusoes):
            m = rx.search(texto_exc)
            if m:
                pontos_veto += peso
                vetos.append(m.group(0))
        fabricantes = [f for f, rx in self.fabricantes if rx.search(texto)]

        # objeto de prestação de serviço: categorias de material não contam,
        # a menos que o texto também fale em fornecimento/aquisição de bens
        servico = bool(self.rx_servico and self.rx_servico.search(texto)
                       and not (self.rx_fornecimento and self.rx_fornecimento.search(texto)))
        if servico and self.cats_material:
            for c in list(cats):
                if c in self.cats_material:
                    cats.pop(c)
                    pontos_cat.pop(c)

        fora_uf = []
        if uf:
            regras = self.cfg.get("ufs_por_categoria", {})
            for c in list(cats):
                if c in regras and uf not in regras[c]:
                    fora_uf.append(c)
                    cats.pop(c)
                    pontos_cat.pop(c)
            foco = self.cfg.get("ufs_foco")
            if fabricantes and not cats and foco and uf not in foco:
                fabricantes = []

        pontos = sum(pontos_cat.values()) + pontos_veto + (3 if fabricantes else 0)
        if cats:
            topo = max(cats.values())
            categorias = [c for c, w in cats.items() if w == topo]
        else:
            categorias = []
        return {
            "relevante": pontos >= self.minimo and bool(categorias or fabricantes),
            "pontos": pontos,
            "categorias": categorias,
            "todas": sorted(cats, key=lambda c: -cats[c]),
            "termos": sorted(set(termos)),
            "vetos": vetos,
            "fabricantes": fabricantes,
            "servico": servico,
            "fora_uf": fora_uf,
        }


def alertas_do_item(item, cfg):
    alertas = []
    for cat, texto in cfg.get("alertas_por_categoria", {}).items():
        if cat in item["categorias"] and texto not in alertas:
            alertas.append(texto)
    texto_obj = normalizar(item["objeto"])
    for padrao, texto in cfg.get("alertas_por_termo", []):
        if re.search(padrao, texto_obj) and texto not in alertas:
            alertas.append(texto)
    base = cfg.get("uf_sede")
    if base and item.get("uf") and item["uf"] != base:
        alertas.append(f"Entrega fora do {base}: considere frete e prazo")
    return alertas


def montar_item(reg, cls, hoje_iso):
    org = reg.get("orgaoEntidade") or {}
    uni = reg.get("unidadeOrgao") or {}
    cnpj = org.get("cnpj") or ""
    ano = reg.get("anoCompra")
    seq = reg.get("sequencialCompra")
    link_pncp = f"https://pncp.gov.br/app/editais/{cnpj}/{ano}/{seq}" if cnpj and ano and seq else None
    texto_me = normalizar(reg.get("objetoCompra")) + " " + normalizar(reg.get("informacaoComplementar"))
    me_texto = bool(re.search(r"exclusiv\w*\s+(para\s+|a\s+|as\s+)?(participacao\s+(de\s+)?)?(me|epp|microempresas?|me/epp|me e epp)", texto_me))
    return {
        "id": reg.get("numeroControlePNCP"),
        "objeto": (reg.get("objetoCompra") or "").strip(),
        "orgao": (org.get("razaoSocial") or "").strip(),
        "unidade": (uni.get("nomeUnidade") or "").strip(),
        "uf": uni.get("ufSigla"),
        "municipio": uni.get("municipioNome"),
        "modalidade": reg.get("modalidadeNome"),
        "modalidade_id": reg.get("modalidadeId"),
        "modo_disputa": reg.get("modoDisputaNome"),
        "numero": reg.get("numeroCompra"),
        "processo": reg.get("processo"),
        "srp": bool(reg.get("srp")),
        "valor": reg.get("valorTotalEstimado"),
        "abertura": reg.get("dataAberturaProposta"),
        "encerramento": reg.get("dataEncerramentoProposta"),
        "publicacao": reg.get("dataPublicacaoPncp"),
        "categorias": cls["categorias"],
        "termos": cls["termos"],
        "fabricantes": cls["fabricantes"],
        "pontos": cls["pontos"],
        "me_epp_texto": me_texto,
        "beneficio": None,
        "orcamento_sigiloso": None,
        "arquivos": None,
        "arquivos_em": None,
        "atualizado_pncp": reg.get("dataAtualizacaoGlobal") or reg.get("dataAtualizacao"),
        "alteracoes": [],
        "link_pncp": link_pncp,
        "link_origem": reg.get("linkSistemaOrigem"),
        "_cnpj": cnpj,
        "_ano": ano,
        "_seq": seq,
        "primeiro_visto": hoje_iso,
    }


def consultar_arquivos(cliente, item):
    """Lista os documentos publicados no PNCP para a contratação (edital, termo de
    referência, anexos...). Devolve uma lista de {titulo, tipo, url, data}, que pode
    ser vazia quando o órgão ainda não anexou nada, ou None quando não foi possível ler."""
    if not (item.get("_cnpj") and item.get("_ano") and item.get("_seq")):
        return None
    url = API_ARQUIVOS.format(cnpj=item["_cnpj"], ano=item["_ano"], seq=item["_seq"])
    try:
        resp = cliente.get(url)
    except Exception as e:
        log(f"  arquivos de {item['id']}: {e}")
        return None
    if resp is None:           # 204: nenhum documento
        return []
    docs = resp.get("documentos") or resp.get("data") or [] if isinstance(resp, dict) else resp
    saida = []
    for d in docs or []:
        if not isinstance(d, dict) or d.get("statusAtivo") is False:
            continue
        link = d.get("url") or d.get("uri")
        if not link:
            continue
        saida.append({
            "titulo": (d.get("titulo") or "").strip() or (d.get("tipoDocumentoNome") or "Documento"),
            "tipo": (d.get("tipoDocumentoNome") or "").strip(),
            "url": link,
            "data": (d.get("dataPublicacaoPncp") or "")[:10],
            "seq": d.get("sequencialDocumento"),
        })
    saida.sort(key=lambda d: (d["seq"] is None, d["seq"] or 0))
    for d in saida:
        d.pop("seq", None)
    return saida[:MAX_ARQUIVOS]


RX_DOC_CONSULTA = re.compile(r"esclarec|impugna|questiona|recurso|resposta|manifestacao|pedido|decisao")
RX_DOC_OUTRO = re.compile(r"parecer|comunicacao interna|jornal|publicac|oficio|portaria")
RX_DOC_RETIFICA = re.compile(r"(termo|aviso|edital).{0,30}(retific|republic|adiament|prorrog|suspens|alterad)|errata|republicacao")
RX_DOC_EDITAL = re.compile(r"edital|aviso|termo de referencia|\btr\b|retific|errata|republic|adiament|prorrog|"
                           r"alterad|suspens|anexo|planilha|projeto basico|minuta")
MAX_ALTERACOES = 12


def tipo_do_documento(doc):
    """"edital" (edital, TR, anexo, retificação, adiamento), "consulta" (esclarecimento,
    impugnação e respostas) ou "documento"."""
    titulo = normalizar(re.sub(r"[_\-.]+", " ", doc.get("titulo") or ""))
    if RX_DOC_CONSULTA.search(titulo):
        return "consulta"
    if RX_DOC_RETIFICA.search(titulo):
        return "edital"
    if RX_DOC_OUTRO.search(titulo) and not re.search(r"prorrog|adiament|retific", titulo):
        return "documento"
    if RX_DOC_EDITAL.search(titulo) or RX_DOC_EDITAL.search(normalizar(doc.get("tipo"))):
        return "edital"
    return "documento"


def precisa_ler_arquivos(item, corte_vazio):
    """Contratação nova, ainda sem arquivo publicado (nova tentativa depois de `corte_vazio`)
    ou atualizada no PNCP depois da última leitura."""
    if item.get("arquivos") is None:
        return True
    lido = item.get("arquivos_em") or ""
    if not item["arquivos"] and lido < corte_vazio:
        return True
    return (item.get("atualizado_pncp") or "") > lido


def documentos_novos(antes, lido_em, agora_lista):
    """Documentos que não estavam na leitura anterior. O que tem data anterior ao dia daquela
    leitura fica de fora: já existia e só não cabia na lista guardada."""
    if antes is None:
        return []
    conhecidos = {d.get("url") for d in antes}
    dia = (lido_em or "")[:10]
    return [d for d in agora_lista if d["url"] not in conhecidos and (not d.get("data") or d["data"] >= dia)]


def comparar_dados(antigo, item, quando):
    """Mudanças de prazo e de valor entre a coleta anterior e a atual."""
    saida = []
    for campo, nome in (("encerramento", "prazo"), ("valor", "valor")):
        de, para = antigo.get(campo), item.get(campo)
        if campo == "encerramento":
            mudou = bool(de and para and parse_data(de) != parse_data(para))
        else:
            mudou = de is not None and para is not None and de != para
        if mudou:
            saida.append({"em": quando, "tipo": nome, "de": de, "para": para})
    return saida


ALTERA_EDITAL = ("edital", "prazo", "valor")


def juntar_alteracoes(antigas, novas):
    """Mais recentes primeiro. Acima do limite, saem antes os esclarecimentos e outros
    documentos: mudança de edital, prazo ou valor não pode sumir atrás deles."""
    todas = sorted((antigas or []) + novas, key=lambda a: a.get("em") or "", reverse=True)
    if len(todas) <= MAX_ALTERACOES:
        return todas
    principais = [a for a in todas if a.get("tipo") in ALTERA_EDITAL][:MAX_ALTERACOES]
    demais = [a for a in todas if a.get("tipo") not in ALTERA_EDITAL][:MAX_ALTERACOES - len(principais)]
    return sorted(principais + demais, key=lambda a: a.get("em") or "", reverse=True)


def alteracoes_perdidas(item):
    """Recupera mudança de edital que ficou fora da lista cheia (versão de 30/12/2026):
    documento de edital publicado depois que a contratação entrou no painel."""
    lista = item.get("alteracoes") or []
    if len(lista) < MAX_ALTERACOES:
        return []
    conhecidos = {a.get("url") for a in lista}
    return [{"em": d["data"], "tipo": "edital", "titulo": d["titulo"], "url": d["url"]}
            for d in item.get("arquivos") or []
            if (d.get("data") or "") > (item.get("primeiro_visto") or "9999")
            and d["url"] not in conhecidos and tipo_do_documento(d) == "edital"]


def consultar_itens(cliente, item):
    """Lê os itens da contratação no PNCP e resume:
    - benefício de ME/EPP (LC 123): "Exclusiva ME/EPP", "Parcial ME/EPP" ou "Ampla";
    - orçamento sigiloso (art. 24 da Lei 14.133): "total", "parcial" ou "nao".
    Devolve (beneficio, sigiloso); None em cada um quando não foi possível ler."""
    if not (item.get("_cnpj") and item.get("_ano") and item.get("_seq")):
        return None, None
    url = API_ITENS.format(cnpj=item["_cnpj"], ano=item["_ano"], seq=item["_seq"])
    try:
        resp = cliente.get(url, {"pagina": 1, "tamanhoPagina": 500})
    except Exception as e:
        log(f"  itens de {item['id']}: {e}")
        return None, None
    itens = resp.get("data") if isinstance(resp, dict) else resp
    if not itens:
        return None, None
    exclusivos = cota = outros = 0
    sig_sim = sig_nao = 0
    for it in itens:
        nome = normalizar(it.get("tipoBeneficioNome") or "")
        cod = it.get("tipoBeneficioId", it.get("tipoBeneficio"))
        if isinstance(cod, dict):
            cod = cod.get("id")
        if "exclusiva" in nome or cod == 1:
            exclusivos += 1
        elif "cota" in nome or cod == 3:
            cota += 1
        else:
            outros += 1
        if it.get("orcamentoSigiloso") is True:
            sig_sim += 1
        else:
            sig_nao += 1
    if exclusivos and not (cota or outros):
        beneficio = "Exclusiva ME/EPP"
    elif exclusivos or cota:
        beneficio = "Parcial ME/EPP"
    else:
        beneficio = "Ampla"
    sigiloso = "total" if sig_sim and not sig_nao else ("parcial" if sig_sim else "nao")
    return beneficio, sigiloso
