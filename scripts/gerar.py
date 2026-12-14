#!/usr/bin/env python3
"""Gera a tabela de CEP a partir do CNEFE 2022 (IBGE). Só biblioteca padrão.

Uso: python scripts/gerar.py
Baixa um zip por UF, lê sem descompactar em disco e agrega por CEP.
Números, complementos, coordenadas e nomes de estabelecimentos NÃO são publicados.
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
import zipfile
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
BASE = ("https://ftp.ibge.gov.br/Cadastro_Nacional_de_Enderecos_para_Fins_Estatisticos/"
        "Censo_Demografico_2022/Arquivos_CNEFE/CSV/UF/")
MUNICIPIOS = "https://servicodados.ibge.gov.br/api/v1/localidades/municipios"
UFS = {"11": "RO", "12": "AC", "13": "AM", "14": "RR", "15": "PA", "16": "AP", "17": "TO", "21": "MA",
       "22": "PI", "23": "CE", "24": "RN", "25": "PB", "26": "PE", "27": "AL", "28": "SE", "29": "BA",
       "31": "MG", "32": "ES", "33": "RJ", "35": "SP", "41": "PR", "42": "SC", "43": "RS", "50": "MS",
       "51": "MT", "52": "GO", "53": "DF"}
COLUNAS = ["cep", "tipo_logradouro", "logradouro", "complemento", "bairro", "municipio", "uf", "codigo_ibge"]
# Rua e bairro só são preenchidos se concentrarem ao menos esta fração dos endereços do CEP.
DOMINANTE = 0.8
MINIMO_CEPS = 800_000  # o IBGE informa 931.499 CEPs no CNEFE
NECESSARIAS = ["COD_MUNICIPIO", "CEP", "DSC_LOCALIDADE", "NOM_TIPO_SEGLOGR", "NOM_TITULO_SEGLOGR", "NOM_SEGLOGR"]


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
    corpo = caminho.read_bytes()
    caminho.unlink()
    if corpo[:2] == b"\x1f\x8b":
        corpo = gzip.decompress(corpo)
    return {str(m["id"]): m["nome"] for m in json.loads(corpo)}


def linhas_do_zip(caminho):
    with zipfile.ZipFile(caminho) as z:
        nome = next(n for n in z.namelist() if n.lower().endswith(".csv"))
        with z.open(nome) as bruto:
            for linha in bruto:
                try:
                    yield linha.decode("utf-8")
                except UnicodeDecodeError:
                    yield linha.decode("latin-1")


def agregar(linhas):
    """{cep: Counter((municipio, tipo, logradouro, bairro) -> endereços)}"""
    leitor = csv.reader(linhas, delimiter=";")
    cabecalho = [c.strip().lstrip("﻿").upper() for c in next(leitor)]
    faltam = [c for c in NECESSARIAS if c not in cabecalho]
    if faltam:
        sys.exit(f"ABORTADO: colunas ausentes no CNEFE: {faltam}; encontradas: {cabecalho}")
    im, ic, ib, it, itit, inome = (cabecalho.index(c) for c in NECESSARIAS)
    ceps, vistos = {}, {}
    for linha in leitor:
        cep = linha[ic].strip()
        if len(cep) != 8 or not cep.isdigit() or cep == "00000000":
            continue
        chave = (linha[im], linha[it], linha[itit], linha[inome], linha[ib])
        limpa = vistos.get(chave)
        if limpa is None:
            municipio, tipo, titulo, nome, bairro = (" ".join(v.split()) for v in chave)
            limpa = vistos[chave] = (municipio, tipo, " ".join(p for p in (titulo, nome) if p), bairro)
        contador = ceps.get(cep)
        if contador is None:
            contador = ceps[cep] = Counter()
        contador[limpa] += 1
    return ceps


def dominante(contador, campos):
    """Valor mais comum de `campos`; None se não atingir a fração mínima."""
    somas = Counter()
    for chave, n in contador.items():
        somas[tuple(chave[i] for i in campos)] += n
    valor, n = somas.most_common(1)[0]
    return valor if n / sum(somas.values()) >= DOMINANTE else None


def resumir(cep, contador, uf, municipios):
    somas = Counter()
    for chave, n in contador.items():
        somas[chave[0]] += n
    codigo = somas.most_common(1)[0][0]
    so_do_municipio = Counter({k: n for k, n in contador.items() if k[0] == codigo})
    tipo, logradouro = dominante(so_do_municipio, (1, 2)) or ("", "")
    bairro = (dominante(so_do_municipio, (3,)) or ("",))[0]
    return {"cep": cep, "tipo_logradouro": tipo, "logradouro": logradouro, "complemento": "",
            "bairro": bairro, "municipio": municipios.get(codigo, ""), "uf": uf, "codigo_ibge": codigo}


def em_csv(linhas):
    saida = io.StringIO()
    w = csv.DictWriter(saida, fieldnames=COLUNAS, delimiter=";", lineterminator="\n")
    w.writeheader()
    w.writerows(linhas)
    return saida.getvalue().encode("utf-8")


def gravar(registros, falhas_municipio):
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
        "fonte": BASE,
        "referencia": "CNEFE, Censo Demográfico 2022 (IBGE)",
        "gerado_em": datetime.now(timezone(timedelta(hours=-3))).strftime("%Y-%m-%d"),
        "total_ceps": len(linhas),
        "por_uf": dict(sorted(Counter(r["uf"] for r in linhas).items())),
        "com_logradouro": sum(1 for r in linhas if r["logradouro"]),
        "sem_nome_de_municipio": falhas_municipio,
        "sha256_cep_csv_gz": hashlib.sha256(completo).hexdigest(),
    }
    (RAIZ / "metadata.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1) + "\n", "utf-8")
    print(json.dumps(meta, ensure_ascii=False))


def main():
    municipios = nomes_municipios()
    registros, peso = {}, {}
    for codigo, uf in UFS.items():
        caminho = abrir_url(f"{BASE}{codigo}_{uf}.zip")
        ceps = agregar(linhas_do_zip(caminho))
        caminho.unlink()
        if not ceps:
            sys.exit(f"ABORTADO: nenhum CEP em {uf}")
        for cep, contador in ceps.items():
            # CEP lançado em duas UFs (erro de coleta): vale a que tem mais endereços.
            total = sum(contador.values())
            if total > peso.get(cep, 0):
                peso[cep] = total
                registros[cep] = resumir(cep, contador, uf, municipios)
        print(f"{uf}: {len(ceps)} CEPs", flush=True)

    ruins = [c for c, r in registros.items() if not re.fullmatch(r"[0-9]{7}", r["codigo_ibge"])]
    if ruins:
        sys.exit(f"ABORTADO: código IBGE inválido em {ruins[:10]}")
    if len(registros) < MINIMO_CEPS:
        sys.exit(f"ABORTADO: só {len(registros)} CEPs")
    gravar(registros, sum(1 for r in registros.values() if not r["municipio"]))


if __name__ == "__main__":
    main()
