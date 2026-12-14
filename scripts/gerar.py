#!/usr/bin/env python3
"""Gera a tabela de CEP a partir do CNEFE 2022 (IBGE). Requer pyarrow.

Uso: python scripts/gerar.py
Lê a tabela que o Ipea publica no GitHub a partir do CNEFE (os servidores de arquivos
do IBGE não respondem aos computadores do GitHub Actions) e agrega por CEP.
Números e coordenadas NÃO são publicados.
"""
import csv
import gzip
import hashlib
import io
import json
import re
import shutil
import sys
import tempfile
import time
import urllib.request
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pyarrow.parquet as pq

RAIZ = Path(__file__).resolve().parent.parent
# Versão fixa e conferida por sha256. Projeto: https://github.com/ipea/padronizacao_cnefe
FONTE = ("https://github.com/ipea/padronizacao_cnefe/releases/download/v0.5.0/"
         "municipio_logradouro_cep_localidade.parquet")
SHA256 = "fd0f43259b45e2e20ad3aaedd7f78a2f9301bcd2634eec0e2398b1260854b86e"
MUNICIPIOS = ("https://raw.githubusercontent.com/ciladvogado/fontes-de-referencia/main/"
              "municipios/municipios.json")
TIPOS = {"RUA", "AVENIDA", "ESTRADA", "TRAVESSA", "RODOVIA", "ALAMEDA", "PRACA", "BECO", "VIELA", "RAMAL",
         "ACESSO", "ENTRADA", "CAMINHO", "LINHA", "VICINAL", "PASSAGEM", "CORREDOR", "SERVIDAO", "VIA",
         "QUADRA", "LADEIRA", "LARGO", "PASSARELA", "ESCADARIA", "PARQUE", "TRAVESSAO"}
COLUNAS = ["cep", "tipo_logradouro", "logradouro", "complemento", "bairro", "municipio", "uf", "codigo_ibge"]
# Rua e bairro só são preenchidos se concentrarem ao menos esta fração dos endereços do CEP.
DOMINANTE = 0.8
MINIMO_CEPS = 900_000


def abrir_url(url, tentativas=5):
    pedido = urllib.request.Request(url, headers={"User-Agent": "fontes-de-referencia"})
    for n in range(1, tentativas + 1):
        try:
            destino = tempfile.NamedTemporaryFile(delete=False)
            with urllib.request.urlopen(pedido, timeout=300) as r, destino:
                shutil.copyfileobj(r, destino, 1 << 20)
                esperado = r.headers.get("Content-Length")
            caminho = Path(destino.name)
            if esperado and caminho.stat().st_size != int(esperado):
                raise OSError("download incompleto")
            return caminho
        except Exception as erro:
            if n == tentativas:
                sys.exit(f"ABORTADO: falha ao baixar {url}: {erro}")
            time.sleep(30 * n)


def nomes_municipios():
    caminho = abrir_url(MUNICIPIOS)
    lista = json.loads(caminho.read_text("utf-8"))
    caminho.unlink()
    return {m["codigo_ibge"]: (m["nome"], m["uf"]) for m in lista}


def separar_tipo(logradouro):
    tipo, _, nome = logradouro.partition(" ")
    return (tipo, nome) if tipo in TIPOS and nome else ("", logradouro)


def agregar(caminho):
    """{cep: Counter((municipio, tipo, logradouro, bairro) -> endereços)}"""
    ceps = {}
    colunas = ["code_muni", "logradouro", "cep", "localidade", "n_casos"]
    for lote in pq.ParquetFile(caminho).iter_batches(batch_size=200_000, columns=colunas):
        for codigo, logradouro, cep, bairro, n in zip(*(lote.column(c).to_pylist() for c in colunas)):
            cep = (cep or "").replace("-", "")
            if not re.fullmatch(r"[0-9]{8}", cep) or cep == "00000000":
                continue
            tipo, nome = separar_tipo(" ".join((logradouro or "").split()))
            chave = (str(codigo), tipo, nome, " ".join((bairro or "").split()))
            contador = ceps.get(cep)
            if contador is None:
                contador = ceps[cep] = Counter()
            contador[chave] += n
    return ceps


def dominante(contador, campos):
    """Valor mais comum de `campos`; None se não atingir a fração mínima."""
    somas = Counter()
    for chave, n in contador.items():
        somas[tuple(chave[i] for i in campos)] += n
    valor, n = somas.most_common(1)[0]
    return valor if n / sum(somas.values()) >= DOMINANTE else None


def resumir(cep, contador, municipios):
    somas = Counter()
    for chave, n in contador.items():
        somas[chave[0]] += n
    codigo = somas.most_common(1)[0][0]
    so_do_municipio = Counter({k: n for k, n in contador.items() if k[0] == codigo})
    tipo, logradouro = dominante(so_do_municipio, (1, 2)) or ("", "")
    bairro = (dominante(so_do_municipio, (3,)) or ("",))[0]
    municipio, uf = municipios.get(codigo, ("", ""))
    return {"cep": cep, "tipo_logradouro": tipo, "logradouro": logradouro, "complemento": "",
            "bairro": bairro, "municipio": municipio, "uf": uf, "codigo_ibge": codigo}


def em_csv(linhas):
    saida = io.StringIO()
    w = csv.DictWriter(saida, fieldnames=COLUNAS, delimiter=";", lineterminator="\n")
    w.writeheader()
    w.writerows(linhas)
    return saida.getvalue().encode("utf-8")


def gravar(registros):
    """registros: {cep: linha}. Grava tudo só depois de validar."""
    linhas = [registros[c] for c in sorted(registros)]
    shutil.rmtree(RAIZ / "cep", ignore_errors=True)
    (RAIZ / "cep").mkdir()
    prefixos = {}
    for linha in linhas:
        prefixos.setdefault(linha["cep"][:3], {})[linha["cep"]] = {k: v for k, v in linha.items() if k != "cep"}
    for prefixo, grupo in prefixos.items():
        corpo = ",\n".join(f'"{c}":' + json.dumps(v, ensure_ascii=False, separators=(",", ":")) for c, v in grupo.items())
        (RAIZ / "cep" / f"{prefixo}.json").write_bytes(f"{{\n{corpo}\n}}\n".encode("utf-8"))
    completo = gzip.compress(em_csv(linhas), mtime=0)
    (RAIZ / "cep.csv.gz").write_bytes(completo)
    meta = {
        "fonte": FONTE,
        "referencia": "CNEFE, Censo Demográfico 2022 (IBGE), padronizado pelo Ipea (padronizacao_cnefe v0.5.0)",
        "gerado_em": datetime.now(timezone(timedelta(hours=-3))).strftime("%Y-%m-%d"),
        "total_ceps": len(linhas),
        "por_uf": dict(sorted(Counter(r["uf"] for r in linhas).items())),
        "com_logradouro": sum(1 for r in linhas if r["logradouro"]),
        "sha256_cep_csv_gz": hashlib.sha256(completo).hexdigest(),
    }
    (RAIZ / "metadata.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1) + "\n", "utf-8")
    print(json.dumps(meta, ensure_ascii=False))


def main():
    municipios = nomes_municipios()
    caminho = Path(sys.argv[1]) if len(sys.argv) > 1 else abrir_url(FONTE)
    with open(caminho, "rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != SHA256:
            sys.exit("ABORTADO: o arquivo de origem não confere com o sha256 esperado")
    registros = {cep: resumir(cep, c, municipios) for cep, c in agregar(caminho).items()}
    ruins = [c for c, r in registros.items() if not r["municipio"]]
    if ruins:
        sys.exit(f"ABORTADO: município desconhecido em {ruins[:10]}")
    ufs = {r["uf"] for r in registros.values()}
    if len(registros) < MINIMO_CEPS or len(ufs) != 27:
        sys.exit(f"ABORTADO: {len(registros)} CEPs em {len(ufs)} UFs")
    gravar(registros)


if __name__ == "__main__":
    main()
