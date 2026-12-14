# fontes-de-referencia-cep-ibge

Consulta de CEP gerada a partir do **CNEFE, Cadastro Nacional de Endereços para Fins Estatísticos, Censo Demográfico 2022**. Fonte: **IBGE**. Este não é um produto dos Correios nem do IBGE.

## Consultar um CEP

Pegue os **3 primeiros dígitos** do CEP, baixe o arquivo e procure o CEP (8 dígitos) como chave:

```
https://raw.githubusercontent.com/ciladvogado/fontes-de-referencia-cep-ibge/main/cep/010.json
```

```js
const cep = "01001000";
const url = `https://raw.githubusercontent.com/ciladvogado/fontes-de-referencia-cep-ibge/main/cep/${cep.slice(0, 3)}.json`;
const resposta = await fetch(url);
const endereco = resposta.ok ? (await resposta.json())[cep] : undefined;
```

Carga completa num banco de dados: [`cep.csv.gz`](cep.csv.gz) (UTF-8, ponto e vírgula).

## Campos

`cep`, `tipo_logradouro`, `logradouro`, `complemento`, `bairro`, `municipio`, `uf`, `codigo_ibge`.

- `logradouro` e `bairro` só vêm preenchidos quando ao menos 80% dos endereços do CEP têm o mesmo valor. Um CEP geral de cidade fica sem rua.
- `bairro` é o campo "localidade" do CNEFE, que nem sempre é o bairro dos Correios.
- `complemento` fica sempre vazio (mantido por compatibilidade de formato).
- Os textos vêm como o IBGE os registrou.

## Limites

- Retrato de 2022: CEPs criados depois não aparecem.
- Coleta de campo: pode haver erros de digitação e faltar CEPs de caixa postal e de grandes usuários.
- Trate o CEP não encontrado deixando o usuário preencher o endereço à mão.

## Gerar de novo

Aba **Actions** → **Gerar CEP** → **Run workflow**. O script (`scripts/gerar.py`) baixa os 27 arquivos do IBGE, publica apenas os dados agregados por CEP e só faz commit e tag se os dados mudarem.
