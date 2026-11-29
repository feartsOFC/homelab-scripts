#!/usr/bin/env python3
# Consumo de energia do servidor (iMac) e custo na Tarifa Branca da Enel SP. Chamado a cada 2 min pelo
# homelab-painel-extras.py, que manda o resultado para o painel; imprime um JSON.
#   potência  chave PDTR do SMC da Apple ("DC In Total": tudo o que entra na placa, já em 12 V), média de
#             5 leituras; na tomada = PDTR / eficiência da fonte interna (FONTE)
#   preço     Tarifa Branca B1 residencial da ELETROPAULO (Enel SP) vigente + bandeira do mês, dos dados
#             abertos da ANEEL (busca 1x por dia), com ICMS e PIS/COFINS "por dentro"
#   acumulado consumo e custo de hoje e do mês, somados minuto a minuto pelo preço de cada horário
#             (estado em /var/lib/homelab-energia/)
#   histórico ao virar o mês, o total do mês que acabou vai para historico.json (antes de zerar); a saída leva
#             "meses" = mês atual + os 2 anteriores (null se não houver registro) para a tabela do painel
import datetime as dt
import json
import os
import struct
import sys
import time
import urllib.parse
import urllib.request

FONTE = 0.87                      # eficiência estimada da fonte interna do iMac (tomada → 12 V)
ICMS, PIS_COFINS = 0.18, 0.05     # tributos sobre a tarifa (SP); ajustar pela fatura se quiser exatidão
DISTRIBUIDORA = "ELETROPAULO"     # nome da Enel SP nos dados da ANEEL
# postos da Tarifa Branca da Enel SP em dias úteis (minutos do dia); fim de semana e feriado = fora de ponta
PONTA = (17 * 60 + 30, 20 * 60 + 30)
INTERMEDIARIO = ((16 * 60 + 30, 17 * 60 + 30), (20 * 60 + 30, 21 * 60 + 30))
PASTA = "/var/lib/homelab-energia"
SMC = "/sys/devices/platform/applesmc.768"
ANEEL = "https://dadosabertos.aneel.gov.br/api/3/action/datastore_search"
RES_TARIFAS = "fcf2906c-7c32-4b9b-a637-054e7a5234f4"
RES_BANDEIRA = "0591b8f6-fe54-437b-b72b-1aa2efd46e42"
MAX_LACUNA = 600                  # mais que 10 min sem medir (servidor desligado ou cron parado) não conta
NOVA_TENTATIVA = 3600            # segundos entre consultas à ANEEL quando falta a bandeira do mês ou ela falhou
MESES_HISTORICO = 36              # quantos meses fechados ficam guardados em historico.json


def ler_json(nome, padrao):
    try:
        return json.load(open(os.path.join(PASTA, nome)))
    except (OSError, ValueError):
        return padrao


def gravar_json(nome, dado):
    caminho = os.path.join(PASTA, nome)
    with open(caminho + ".tmp", "w") as f:
        json.dump(dado, f)
    os.replace(caminho + ".tmp", caminho)


# ---------- potência (SMC) ----------
def indice_pdtr():
    """O índice da chave PDTR no SMC não muda; procura uma vez e guarda."""
    cache = ler_json("smc.json", {})
    if "PDTR" in cache:
        return cache["PDTR"]
    for i in range(int(open(f"{SMC}/key_count").read())):
        open(f"{SMC}/key_at_index", "w").write(str(i))
        if open(f"{SMC}/key_at_index_name").read().strip() == "PDTR":
            gravar_json("smc.json", {"PDTR": i})
            return i
    raise RuntimeError("chave PDTR não encontrada no SMC")


def potencia_dc():
    i, leituras = indice_pdtr(), []
    for _ in range(5):
        open(f"{SMC}/key_at_index", "w").write(str(i))
        leituras.append(struct.unpack("<f", open(f"{SMC}/key_at_index_data", "rb").read()[:4])[0])
        time.sleep(1)
    return sum(leituras) / len(leituras)


# ---------- preço (ANEEL) ----------
def aneel(recurso, **params):
    q = urllib.parse.urlencode({"resource_id": recurso, **{k: json.dumps(v) if isinstance(v, dict) else v for k, v in params.items()}})
    with urllib.request.urlopen(f"{ANEEL}?{q}", timeout=30) as r:
        return json.load(r)["result"]["records"]


def num(texto):
    return float(str(texto).replace(".", "").replace(",", ".") or 0)


def buscar_tarifa():
    hoje = dt.date.today().isoformat()
    linhas = aneel(RES_TARIFAS, q=DISTRIBUIDORA, limit=50, sort="DatInicioVigencia desc",
                   filters={"DscSubGrupo": "B1", "DscBaseTarifaria": "Tarifa de Aplicação", "DscModalidadeTarifaria": "Branca",
                            "DscSubClasse": "Residencial", "DscDetalhe": "Não se aplica"})
    vigentes = [x for x in linhas if x["SigAgente"] == DISTRIBUIDORA and x["DatInicioVigencia"] <= hoje <= x["DatFimVigencia"]]
    postos = {x["NomPostoTarifario"]: (num(x["VlrTUSD"]) + num(x["VlrTE"])) / 1000 for x in vigentes}  # R$/MWh → R$/kWh
    if not {"Ponta", "Intermediário", "Fora ponta"} <= postos.keys():
        raise RuntimeError(f"Tarifa Branca vigente incompleta: {postos}")
    mes = dt.date.today().replace(day=1).isoformat()
    b = [x for x in aneel(RES_BANDEIRA, limit=12, sort="DatCompetencia desc") if x["DatCompetencia"] <= mes]
    return {"postos": postos, "vigencia": [vigentes[0]["DatInicioVigencia"], vigentes[0]["DatFimVigencia"]],
            "bandeira": b[0]["NomBandeiraAcionada"] if b else "?", "bandeira_kwh": num(b[0]["VlrAdicionalBandeira"]) / 1000 if b else 0,
            "bandeira_mes": b[0]["DatCompetencia"][:7] if b else None, "buscado": hoje}


def tarifa():
    # busca 1x por dia; enquanto a bandeira do mês não sai (ou a ANEEL está fora), tenta de novo só a cada
    # NOVA_TENTATIVA (antes era a cada execução = a cada 2 min). "tentado" guarda a última tentativa.
    t = ler_json("tarifa.json", None)
    mes = dt.date.today().isoformat()[:7]
    precisa = not t or t.get("buscado") != dt.date.today().isoformat() or t.get("bandeira_mes") != mes
    if precisa and (not t or time.time() - t.get("tentado", 0) >= NOVA_TENTATIVA):
        try:
            t = {**buscar_tarifa(), "tentado": time.time()}
            gravar_json("tarifa.json", t)
        except Exception as e:
            print(f"[aviso] ANEEL: {e}", file=sys.stderr)  # segue com a última tarifa guardada
            if t:
                gravar_json("tarifa.json", {**t, "tentado": time.time()})
    if not t:
        raise RuntimeError("sem tarifa (ANEEL fora do ar e nada guardado)")
    return t


# ---------- horário ----------
def pascoa(ano):
    a, b, c = ano % 19, ano // 100, ano % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    mes = (h + l - 7 * m + 114) // 31
    return dt.date(ano, mes, (h + l - 7 * m + 114) % 31 + 1)


def feriado(dia):
    # feriados nacionais da regulação da ANEEL (fora de ponta o dia todo)
    p = pascoa(dia.year)
    moveis = {p - dt.timedelta(days=47), p - dt.timedelta(days=2), p + dt.timedelta(days=60)}  # carnaval (terça), paixão, corpus christi
    fixos = {(1, 1), (4, 21), (5, 1), (9, 7), (10, 12), (11, 2), (11, 15), (11, 20), (12, 25)}
    return dia in moveis or (dia.month, dia.day) in fixos


def posto(momento):
    if momento.weekday() >= 5 or feriado(momento.date()):
        return "Fora ponta"
    m = momento.hour * 60 + momento.minute
    if PONTA[0] <= m < PONTA[1]:
        return "Ponta"
    if any(a <= m < b for a, b in INTERMEDIARIO):
        return "Intermediário"
    return "Fora ponta"


def preco(t, momento):
    """R$/kWh com bandeira e tributos (ICMS e PIS/COFINS calculados "por dentro", como na fatura)."""
    return (t["postos"][posto(momento)] + t["bandeira_kwh"]) / (1 - ICMS - PIS_COFINS)


# ---------- histórico mensal ----------
def fechar_mes(e):
    """Guarda o total do mês que acabou (chamado uma vez, na primeira medição do mês novo, antes de zerar)."""
    h = [x for x in ler_json("historico.json", []) if x.get("mes") != e["mes"]]
    h.append({"mes": e["mes"], "kwh": round(e["kwh_mes"], 3), "custo": round(e["custo_mes"], 2),
              "desde": e.get("desde"), "ate": e.get("dia")})
    gravar_json("historico.json", sorted(h, key=lambda x: x["mes"])[-MESES_HISTORICO:])


def ultimos_meses(e, n):
    """Mês atual (parcial) + os n-1 anteriores, do mais recente ao mais antigo; null quando não há registro."""
    h = {x["mes"]: x for x in ler_json("historico.json", [])}
    ano, mes = map(int, e["mes"].split("-"))
    saida = [{"mes": e["mes"], "kwh": round(e["kwh_mes"], 2), "custo": round(e["custo_mes"], 2),
              "desde": e.get("desde"), "ate": e.get("dia"), "atual": True}]
    for _ in range(n - 1):
        ano, mes = (ano, mes - 1) if mes > 1 else (ano - 1, 12)
        x = h.get(f"{ano}-{mes:02d}")
        saida.append({k: x.get(k) for k in ("mes", "kwh", "custo", "desde", "ate", "estimado")} if x else {"mes": f"{ano}-{mes:02d}"})
    return saida


# ---------- acumulado ----------
def main():
    os.makedirs(PASTA, exist_ok=True)
    agora = time.time()
    w = potencia_dc() / FONTE
    t = tarifa()
    e = ler_json("estado.json", {})
    hoje = dt.date.today().isoformat()
    hoje_mes = hoje[:7]
    # o mês fecha antes de o dia virar, para o histórico guardar o último dia medido ("ate")
    if e.get("mes") != hoje_mes:
        if e.get("mes") and e.get("kwh_mes"):
            fechar_mes(e)
        e.update(mes=hoje_mes, kwh_mes=0.0, custo_mes=0.0, desde=hoje)
    if e.get("dia") != hoje:
        e.update(dia=hoje, kwh_dia=0.0, custo_dia=0.0)
    if e.get("t") and 0 < agora - e["t"] <= MAX_LACUNA:
        # soma minuto a minuto, com a potência média entre a leitura anterior e esta
        media, inicio = (e["w"] + w) / 2, e["t"]
        while inicio < agora:
            fim = min(agora, inicio + 60)
            kwh = media * (fim - inicio) / 3600 / 1000
            custo = kwh * preco(t, dt.datetime.fromtimestamp(inicio))
            e["kwh_dia"] += kwh; e["custo_dia"] += custo
            e["kwh_mes"] += kwh; e["custo_mes"] += custo
            inicio = fim
    e.update(t=agora, w=w)
    gravar_json("estado.json", e)
    print(json.dumps({"w": round(w, 1), "dc": round(w * FONTE, 1), "preco": round(preco(t, dt.datetime.now()), 3),
                      "hoje": {"kwh": round(e["kwh_dia"], 3), "custo": round(e["custo_dia"], 2)},
                      "mes": {"kwh": round(e["kwh_mes"], 2), "custo": round(e["custo_mes"], 2), "desde": e.get("desde")},
                      "meses": ultimos_meses(e, 3),
                      "bandeira": t["bandeira"], "vigencia": t["vigencia"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
