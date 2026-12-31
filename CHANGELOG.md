# Changelog

All notable changes to this project will be documented here.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/).

---

## [Unreleased]

### Fixed

- **A new install can call the default Claude model again.** With `anthropic` 1.0.0 (2026-08-20) or newer, every
  call to `claude-opus-4-6` (the default) stopped with a `TypeError` before it was sent, because the library
  removed the `temperature` argument. The same happened with the other Claude models that get a temperature from
  the coder: those up to 4.6, and most names that are not in its table. The coder now sends the value in the body
  of the request and, only in these calls, asks for API version `2023-06-01`, because `2026-10-21` refuses
  `temperature`. `--temperature`, `SYNESIS_CODER_TEMPERATURE` and the corrections at 0.0, 0.2 and 0.5 work again
  as documented. Calls without a temperature (Claude 4.7 and later) and the OpenAI-compatible backend do not
  change.
- **`abstract --resume` only adds to the output files.** The text already in a file stays byte for byte, and the
  new records go at the end. Until now the command rebuilt each file from the records it recognised. With no
  warning, it lost blocks above the first `SOURCE @ref` it recognised (an ONTOLOGY, an ITEM before its SOURCE,
  a SOURCE written `source @ref`), a file with only comments, and what somebody saved in the file during the run.
  With `--per-reference`, only a file that starts with `# $status: failed` is still replaced. Without `--resume`,
  the single file and `--split-every` also keep what somebody saves in a file after the first batch that writes to it.
- **`abstract --resume` replaces a failed call.** The new answer takes the place of the block that the coder wrote
  when the call to the model failed. Until now, in the single file and with `--split-every`, that block stayed and
  the answer went to the end of the file: the source was there twice, and the project did not compile. A block that
  somebody changed stays, but a note at the end of its `# ERROR` line does not. With `--per-reference`, a file that
  starts with a failed call now keeps the text below it, unless somebody changed the block: then the file is still
  replaced whole.
- **An error with more than one line does not break the output file.** When a call failed with such an error, for
  example the HTML page of a proxy, the compiler could not read the file, and in a project that includes it, the next
  `--resume` stopped. Now the error is written on one line. In a file that already has this problem, delete
  everything between the `# ERROR` line and `SOURCE`, blank lines too.
- **`abstract --resume` does not code again a source that already has a SOURCE and an ITEM in the file**, in any
  spelling the compiler accepts.
- **`abstract --per-reference` and `dataset` never write over a file that holds another source.** The check now
  reads every SOURCE and ITEM in the file, in any spelling the compiler accepts. Until now it read only the first
  `SOURCE @ref` in the usual spelling, so a source written `source @ref`, one after another SOURCE, or an ITEM
  without its SOURCE was lost, with no warning. A file that cannot be read, for example because it is not UTF-8,
  is not written over either.
- **`dataset` goes on when the file of a record holds another record.** Only that record fails, with a message that
  names the file and the other key, and before the call to the model. Until now the whole command stopped, after
  paying for the call.

**Check after `--resume --per-reference`:** a SOURCE that has no ITEM used to be replaced. Now it stays, and the
model's SOURCE is added after it. The project does not compile until one of the two is deleted. The same happens
to a failed record that has other text above it, except a failed call that nobody changed.

## [0.18.0] - 2026-12-30

**Read first:** `anchor` now checks ITEMs that it used to skip (see Added and Fixed). A project where
`anchor --strict` exited with 0 can now exit with 3, because a quotation that was never checked is not in the source.

### Added

- **ITEM labels (`ITEM @ref AS label`, SEP-0004) are recognised and kept.** Until now the coder skipped an ITEM
  with a label, with no warning: `anchor` did not check its quotation (an invented one passed as "Verified"),
  `phase` did not fill it, and `abstract --resume` took a source annotated only with labelled ITEMs for
  unfinished and coded it again (with `--per-reference`, over the existing file). `refine` rewrote the ITEM
  without its label. Now these commands read a labelled ITEM as they read one without a label, and `refine`
  keeps the label. If the version it keeps has more than one ITEM in place of a labelled one, only the first has
  the label, and a warning in the log gives the source and the label. The coder does not create labels: one
  written by the model is removed. To compile, a label needs a `synesis` version that accepts `AS`.

### Fixed

- **`anchor`, `phase`, `critique`, `refine`, `incorporate`, `normalize` and `abstract --resume` read more
  spellings of the lines that open and close an ITEM**, with or without a label: keyword in any case, no space
  before `@` (`ITEM@ref`) or after `END` (`ENDITEM`), and a comment at the end of the line. The compiler already
  accepted them. Until now, with no warning:
  - `anchor` and `phase` skipped the ITEM, or read it and the next one as a single ITEM (`anchor` then checked
    the quotation of the second against the source of the first);
  - `refine` deleted the ITEM after one closed with `END ITEM  # comment`, and any SOURCE between them;
  - `abstract --resume` coded the source again (with `--per-reference`, over the existing file).

  The concept cards of the prompt and what `--verify` measures in the existing annotations do not read these
  spellings yet, except a comment after a space. The lines of a SOURCE are read as before.
- **`critique` keeps the lines of a quotation that look like the start or the end of an ITEM**, such as
  `ITEM @ref said`. It dropped them, and marked only part of the quotation for the critic, or none of it.
- **The help of `anchor --strict` gives the right exit code.** It said 1; the command exits with 3.

## [0.17.0] - 2026-12-15

Requires `synesis>=0.18.0` (`--until-phase`, SEP-0003, and the corrected handling of values).

**Read first:** the JSON prompts now say `null` for an optional field with no content (see Changed), so the same
model can extract a different number of ITEMs; and the `synesis` / `synesis-coder` commands on the PATH may be
isolated installs of an older version (`pipx`/`uv tool`), which do not know the phase features.

### Added

- **`PHASE ANNOTATIONS` runs** (SEP-0003, accepted 2026-12-15). The unit of a phase follows from its plan: a phase
  with `INPUT` and only ITEM fields **enriches** existing ITEMs (`synesis-coder phase <project> <name>`):
  it writes only the phase's fields inside each ITEM, never over a filled field (unless `--overwrite`),
  rejects an invalid unit alone, and a second run finds nothing to do. A phase without `INPUT`
  **extracts**: `document` and `abstract` take `--phase <name>`, generate only that phase's fields and
  validate up to it. An ITEM is located by its source and the fingerprint of its quotation; an ITEM
  that quotes nothing, or whose quotation repeats, is refused, not guessed. `phase --list` says how to
  run each annotation phase. A file edited while the model answers is never overwritten: nothing is
  written to it, the proposal is kept in `<file>.<phase>.proposed` and the report says to run again.
  The rebuilt file is validated whole before writing; repeated field occurrences (bundles) are kept.
  With `--phase`, `document` and `abstract` use the phase's model and connection
  (`SYNESIS_CODER_PHASE_<NAME>_*`).
- **Annotation phases are resumable.** `<project>.<phase>.manifest.json` beside the `.synp` records each
  validated proposal as it arrives (every 5 units and on exit, even on Ctrl-C or an exception). A run that
  died is resumed by the next one: the stored proposals with the same input and configuration are reused
  **without calling the model** (and still pass the barrier against the current file). A unit rejected with
  the same input is not retried without `--retry-rejected`; a failed model call is not remembered; the
  proposals of a file that changed during the run are kept and reused. A change of model, fields, algorithm
  or template drops the stored proposals. `--dry-run` reads the manifest and writes nothing; `phase --list`
  shows the last run of each annotation phase.
  The manifest is written every 5 proposals and on exit: an abrupt kill (power loss, `kill -9`) can repeat up
  to 4 model calls on the next run; a normal exit, an exception or Ctrl-C loses none.
- **The enrichment phase no longer fills OPTIONAL fields it has nothing for.** The system prompt told the
  model to omit an optional field with no content, while the JSON schema requires the key (optional fields
  accept `null`); with an instruction it could not follow, the model filled them. The enrichment prompt now
  says to return `null` and adds a generic rule (no field names) to answer `null` unless the ITEM text states
  it. On the pilot, an optional field went from 19 to 9 of 19 ITEMs, the other optional field from 3 to 1,
  and the classification stayed the same in 18 of 19. Stored proposals of the previous prompt are not reused
  (`enrich-2`).
- **Prompts of the JSON path now say `null` for an OPTIONAL field with no content, not "omit"** (`document`,
  `abstract`, `item` and `ontology`, and the SOURCE values prompt). The schema requires every key (`strict: True`;
  an optional field accepts `null`) and the assembler drops `None`, so "omit" asked for something the schema
  does not allow. The free-text prompts, which have no schema, still say to omit. **Expect the extraction to
  change** with the same model: on the pilot's single call (3 short documents, one run each) the number of
  ITEMs went from 22 to 29, with the same recall of the core evidence (14 of 20) and 100% literal excerpts;
  the optional field filled without support did not drop in absolute terms (4 of 22 before, 4 of 29 after).
- **The excerpt is checked against the source inside the correction loop** (`document`). An excerpt that
  is not in the source, or that ends with a section heading of it, becomes a correction request instead
  of being found out afterwards by `anchor`. `SYNESIS_CODER_QUOTE_CHECK=0` turns it off,
  `SYNESIS_CODER_QUOTE_LITERAL=1` requires the exact text, `SYNESIS_CODER_QUOTE_HEADINGS=0` turns off
  the heading rule only.
- **Synonyms in concept reuse.** With a vocabulary that declares `ROLE LABEL ALTERNATIVE`, the list
  "EXISTING PROJECT CONCEPTS" shows each concept with its alternative labels, and a NEW concept whose
  normalized name is an unambiguous synonym is replaced by the preferred one (each replacement is logged;
  an ambiguous synonym is only warned). Only CODE and CHAIN values are touched; a quotation, text or
  memo is never changed, and a replacement that would alter a quotation is undone. `document` and `abstract`.
- **Overlapping excerpts are warned about, never removed** (`document`, `abstract`): exact, contained and
  partial overlap between ITEMs of the same source.

### Fixed

- **One recognition of the fields of an ITEM** (`item_structure.py`). Several modules rebuilt the structure
  of an ITEM with their own regular expressions, and all took a CONTINUATION line of a value for a field
  (the grammar's rule: fields share one indentation, a deeper line continues the previous value, and a
  value may start on the next line). Fixed in the anchor, the phase inventory and merge, the synonym
  swap, the concept list and the quotation read by the critic:
  - a text field written as `nota:` followed by an indented `conceitos: x` line was altered by the
    synonym swap, while the real CODE field stayed as it was (the swap now changes only CODE and CHAIN
    values, and undoes itself if any other field would change);
  - an indented line of a quotation that looked like a field (`categoria: B`) made the phase executor
    think the field was filled, and the run ended with "nothing to do" on an incomplete project;
  - such a line also entered the concept list shown to the model between batches, and a note line that
    looked like the quotation was taken as the quotation by the critic.
  Checked against the original code on 509 ITEMs of the Observatório (8 fields each) and 4,422 ITEMs of the
  procedures runs: no difference in any result.
- **`--overwrite` no longer keeps an old optional value the model now answers `null` for.** The assembler
  drops `null`, so the new category was written next to the justification of the previous one. With
  `--overwrite`, a phase field answered `null` is removed; without it nothing is removed. The stored
  proposal remembers what to clear, so resuming gives the same result.

### Changed

- **One invalid ITEM no longer sinks the whole chunk** (`document`). After the corrections are exhausted,
  each ITEM is validated alone: the valid ones go to the `.syn`, only the invalid ones to `.rejected`.
  If the survivors do not validate together, the old behaviour applies (the whole chunk is rejected).

## [0.16.1] — 2026-12-11

Requer `synesis>=0.17.0`.

### Changed

- README and package description present the coder within the Synesis positioning (method-guided AI
  extraction); the compatibility matrix and the `synesis` requirement are current.

### Fixed

- **`ontology`: the model now sees the topics already in the project.** The mode loads the project
  without compiling the ontology (`load_ontology=False`, so an old or incomplete `.syno` never blocks
  it), and that left `topic_index` empty: the "EXISTING TOPICS" section never reached the prompt and
  every new concept invented its own theme, even when updating an ontology that already had them.
  The topics are now read from the text of the project's `.syno` files (the same reading the
  block merge uses) and offered as suggestions, without an `enum` in the schema, so a concept that
  fits none can still open a new topic. Checked with Qwen4-35B-A3B (llama.cpp): updating an ontology
  with 7 topics, the 3 new concepts reused existing topics instead of inventing 2 new ones. The
  `taxonomy` and `phase` modes, which share the generator, are unchanged.

## [0.16.0] — 2026-12-09

Requer `synesis>=0.17.0` (leitura do projeto pelo compilador, `synesis.read_project`).

### Changed — leitura do projeto igual à do compilador
- Com `synesis` que exporta `read_project` (≥ 0.17.0), o carregamento do projeto usa a
  leitura do próprio compilador: INCLUDE ausente vira erro (`C020`, `ProjectLoadError`)
  em vez de ser pulado; ontologias homônimas em pastas diferentes deixam de se
  sobrescrever; `TEMPLATE` comentado é ignorado; erros de template (ex.: E069) recusam
  o projeto; `.bib` ilegível e `INCLUDE DATASET` ausente também recusam; o dataset vem do
  compilador (linha `INCLUDE DATASET` comentada não é mais lida); `.bib` declarado e vazio
  continua validando os bibrefs.
- Novo código de erro `C020` (`ProjectLoadError`) para projeto que o compilador não
  consegue ler.

### Added — uso nativo por agentes (Estudo_Coder_Nativo_para_Agentes)

- **Esquemas publicados** (`synesis_coder/schemas/`, JSON Schema 2020-12): `unit` (linhas de
  `units.jsonl`), `summary` (`summary.json` e `status --json`), `error` e `json-output` (o `--json`).
  `synesis-coder schema <nome>`, `api.get_schema(nome)`, `api.SCHEMA_NAMES`; testados contra as
  saídas reais. `jsonschema` entra nas dependências de desenvolvimento.
- **Erros estruturados** (`errors.py`): `CoderError` com código próprio `Cnnn` (distinto dos
  diagnósticos E/W/I do compilador), mensagem, dica e código de saída; `classify(exc)` para
  qualquer exceção. As 44 saídas da CLI passam por `_fail`: a mensagem no stderr e o código de
  saída são os mesmos de antes, e o `--json` grava o objeto `error`. `InputsChanged` (C010),
  `ManifestConflict` (C011) e o caminho fora do projeto (`ProjectPathError`, C075, ainda
  `ValueError` com "E075" na mensagem) herdam de `CoderError` sem perder a classe original.
- **Progresso**: `units.jsonl` documentado como fluxo (uma linha por tarefa, descarregada assim
  que termina). A pasta do relatório é anunciada no início (`Run report: …`,
  `run_state.CURRENT_RUN_DIR`); `status` informa `in_progress` e aceita `--run-dir`. Sem
  protocolo de eventos.
- **Teto de gasto** (`budget.py`): `--budget-tokens`/`--budget-cost` nos comandos em lote
  (`SYNESIS_CODER_BUDGET_TOKENS`/`_BUDGET_COST`, preços em `SYNESIS_CODER_PRICE_IN`/`_OUT`).
  Verificado antes de cada chamada ao modelo (`_call_sync_inner` e `call_json`): atingido, a
  chamada não começa (`BudgetExceeded`, C040), as tarefas restantes ficam pendentes e o comando
  sai com 3; o `summary.json` registra `budget`. Conta gerador, correções e crítico. Nomes
  distintos de `--max-tokens`/`SYNESIS_CODER_MAX_TOKENS` (limite de saída por chamada).
- **Fila de arquivos** (`queue_client.py`, `api.QueueClient`, `api.PendingRequest`): outro agente
  responde no lugar do modelo, sem chave de API (protocolo `queue/1`: `requests/<id>.md`/`.json`,
  `responses/<id>.txt`). Teste de contrato com uma execução completa do `abstract`.
- **Servidor MCP** (`synesis-coder mcp`, extra opcional `[mcp]`): `project_info`, `prompt`,
  `run_abstract`, `run_document`, `run_dataset`, `status`, `schema`. Toda execução exige
  `budget_tokens` e pasta de saída fora do projeto; uma execução por vez; erros como objeto.
  Testado com um cliente MCP real por stdio.

### Changed — conformidade MCP declarada e testada (revisão contra a especificação)

- Falha de ferramenta volta com `isError=true` (era um resultado normal com `error`): o texto é o
  prefixo do SDK seguido do objeto de erro em JSON. Teto atingido não é falha: devolve o resumo com
  `error` C040 informativo.
- Compatibilidade publicada: protocolo `2025-11-25`, SDK `mcp>=1.27,<2` (extra `[mcp]`), stdio;
  `2026-07-28` declarada como não suportada (`mcp_server.MCP_PROTOCOL_VERSIONS`).
- `outputSchema` específicos (`project_info`, `prompt`, execuções); `status` e `schema` apontam
  para os esquemas publicados. Anotações (`readOnlyHint`, `destructiveHint`, `idempotentHint`,
  `openWorldHint`) e `notifications/progress` nas execuções (tarefas registradas / esperadas).
- CI instala `.[dev,mcp]`; no CI os testes MCP falham em vez de serem pulados.
  `tests/test_mcp_protocol.py`: versão negociada, `isError`, esquemas, anotações, progresso.
- Nome de esquema inválido passa a ser C003 (entrada inválida), não C001.
- Portabilidade: os contratos de saída usavam `typing.TypedDict`, que o Pydantic recusa em Python
  < 3.12; o servidor MCP não iniciava em 3.10/3.11, embora o pacote declare `>=3.10`. Agora vêm de
  `typing_extensions` (no extra `[mcp]`). Verificado num Python 3.10.19 real com `mcp` 1.30.0: a
  suíte completa passa (1.283, mais as 5 falhas conhecidas).

### Fixed — revisão de 2026-12-09 do uso autônomo por agentes (8 achados)

- **[P1] Escrita fora da pasta de saída.** A chave do `.bib` virava nome de arquivo: `../proj/x`
  sobrescrevia arquivos do projeto, até com o bloco de falha. `safe_paths.py`: `safe_stem` troca só
  caracteres perigosos (chaves comuns ficam iguais) e `file_in` confere o destino resolvido (C003).
  Vale para `abstract` e `dataset`; a retomada acha a chave sanitizada pelo SOURCE.
- **[P1] Cancelar uma execução MCP tirava o teto.** A thread do modo continuava, mas o ambiente e
  a trava eram liberados. Agora só são liberados quando a thread termina (`asyncio.shield` +
  callback de conclusão).
- **[P1] O `.env` de um projeto contaminava o seguinte** (modelo, chave, idioma). O servidor MCP
  parte sempre do ambiente de início e volta a ele; consultas passam pela mesma trava das
  execuções. Na API, `api.project_env(projeto)` aplica o `.env` e restaura ao sair.
- **[P2] Nova tentativa sem conferir o teto.** A verificação entrou em cada tentativa (dentro da
  função repetida pela tenacity), nos dois backends.
- **[P2] MCP sem retomada.** `run_abstract(resume=true)` continua as referências restantes.
- **[P2] `status` perdia `usage`, `budget` e `finished`.** Esses campos vêm do `summary.json`.
- **[P2] Progresso só no fim do lote.** `abstract` registra cada referência e `document` cada
  pedaço assim que terminam; a linha final registra o arquivo gravado.
- **[P2] Fila com pedido respondido ainda pendente.** Responder tira o id de `pending`.
- Testes: `tests/test_review_2026_12_09.py` (um por achado, mais a captura do ambiente base).
- **2ª revisão (3 achados):** (P1) a sanitização não era injetiva: `a:b` e `a_b` davam o mesmo
  arquivo e a falha de um apagava a anotação do outro. Chave alterada pela sanitização ganha
  `~<sha1[:8]>`; chaves seguras não mudam; e nenhuma gravação sobrescreve arquivo cujo SOURCE é
  de outra chave (`owned_by_other`; no relatório, falha "belongs to another reference").
  (P2) A retomada recodificava ausências declaradas: `is_complete_output` aceita `# $absence:`
  com motivo. (P2) A fila podia lançar pendência sem pedido: JSON respondido (mesmo inválido)
  libera o texto livre da tarefa, e a pendência de texto aponta para o pedido JSON existente.
  (P2, 3ª revisão) Referência recusada pela proteção de dono contava como OK no resumo textual
  ("1 OK · 0 failures") enquanto o relatório dizia falha: agora conta como falha nos dois.

### Fixed — servidor MCP travava no Windows ao importar a API dentro de uma ferramenta

- Carregar a extensão C do numpy (via o compilador) enquanto o transporte stdio lia o stdin em
  outro thread travava o processo para sempre. O servidor importa os módulos pesados antes de
  começar a ler o stdin.

### Added — codebook interno nos prompts de extração (ligado por padrão)

- A cada carregamento do projeto, o coder monta na memória, a partir dos `.syn` já gravados,
  o equivalente ao codebook do pesquisador e o envia na extração (`abstract`, `dataset`,
  `document`, `item` e a reextração do `refine`):
  - **fichas de conceito**: para os conceitos mais usados (nós de CHAIN e valores de CODE),
    usos, fontes e um trecho em que o conceito foi aplicado. Sem as cadeias: com elas, o
    modelo copiava o padrão `X -> INFLUENCES -> conceito_central` e introduzia o conceito em
    trechos que não o sustentavam;
  - **exemplos por valor**: para cada relação de CHAIN e cada valor de ENUMERATED/ORDERED de
    ITEM, o mesmo número de exemplos (2), de referências distintas, sem frequência. Valor que
    acompanha a cadeia (BUNDLE) vem com a cadeia da mesma posição; ORDERED mostra o número.
- Sem estado e determinístico: nenhum arquivo, nenhum modelo; arquivos em ordem alfabética e
  escolha por hash md5 estável. Correções do pesquisador nas anotações entram na próxima
  execução; entre lotes do mesmo comando, as anotações recém-gravadas também.
- Genérico pelo tipo dos campos (QUOTATION, CHAIN, CODE, ENUMERATED, ORDERED); nenhum nome de
  campo fixo. Projeto sem anotações: nenhuma ficha.
- A referência em codificação nunca aparece nas fichas: cada modo informa as referências do lote
  (`codebook.exclude`; `abstract`, `dataset`, `document`, `item`), e os ITEMs delas ficam fora dos
  exemplos e das contagens. Sem isso, ao recodificar uma fonte já anotada (campanha da Skill,
  `--overwrite`), o modelo receberia como exemplo o trecho e o conceito da anotação anterior dela.
  A lista de nomes continua como antes (inclui os conceitos da fonte).
- O crítico (`critique`, `refine`, `--verify`) não recebe as fichas; o prompt do escopo SOURCE
  também não.
- `SYNESIS_CODER_CODEBOOK`: `0`/`off` desliga; um número define o máximo de fichas de conceito
  (padrão 200). Desligado, o prompt é idêntico ao anterior (verificado caractere por caractere).
- Medição (bateria de 2026-12-08/09, Qwen 4 35B-A3B, Social Acceptance 2.0, 20 referências):
  conceitos novos por referência 1,82 → 0,85, reuso 78% → 88%, relação igual à do Sonnet
  0,84 → 0,88; divergência do crítico 0,28 → 0,27 (sem diferença significativa). Custo de
  montagem: 1,3 s no face85 (14 mil ITEMs), uma vez por carregamento.
  Estudo: synesis-planning/synesis-coder/Estudo_Ficha_por_Conceito.md (Rev. 3).

### Added — `abstract --verify`: verificação por campanha (frente C, experimental)

- Nova opção `--verify` no `abstract`, com `--verify-threshold` (padrão 0,20) e
  `--verify-rounds` (0–5, padrão 2). Depois que um registro é aceito, uma triagem
  determinística por tipo de campo marca os ITEMs suspeitos: QUOTATION que não se ancora
  no texto-fonte e conceito novo fora do índice do projeto. A coerência entre memo e cadeia
  ficou fora da triagem: comparar palavras supõe um estilo de memo que nenhum template
  garante e marcava 32–38% dos ITEMs do Sonnet por paráfrase; o crítico julga o sentido.
  Só os suspeitos vão ao crítico (`SYNESIS_CODER_CRITIQUE_MODEL`); os que passam do
  limiar são refeitos pelo laço do `refine`, até `--verify-rounds` vezes.
- O relatório de execução (`units.jsonl`) registra, por fonte, quem julgou
  (`judged_by.interpretation = critic:<modelo>`), a interpretação (`accepted` ou
  `inconclusive`) e a nota `verify: N suspect(s) of M, R repaired, I inconclusive`. O
  resumo final ganha a linha `Verify: …`.
- Triagem por rótulo de campo TEXT: o valor curto (até 8 palavras) de um campo TEXT que
  não aparece no trecho citado vira suspeita. A regra só vale para os campos TEXT que o
  próprio projeto usa como rótulo do trecho, medido nas anotações existentes (ao menos 20
  ITEMs e 60% com o rótulo no trecho); a comparação tolera flexão e acento e ignora as
  palavras genéricas do campo, aprendidas dos rótulos (ex.: "teoria"). Medido: o
  `theories_mobilized` do face85 se qualifica (71%) e marcaria 1,2% dos ITEMs existentes;
  o `condition` do Social Acceptance 2.0 não (33%). Sem esse filtro, a regra mandaria 93%
  dos ITEMs do SA 2.0 ao crítico.
- Tokens do crítico: o resumo ganha a linha `critic tokens: …` (o crítico é outro cliente;
  o total de `Tokens` conta só a extração e os reparos), o `summary.json` do relatório
  ganha `usage.generator` e `usage.critic`, e o cabeçalho `--format verbose` e o relatório
  de depuração também mostram os dois. Crítico igual ao gerador não é contado duas vezes.
- ITEM suspeito mantido com nota no limiar ou acima (o crítico diverge e nenhuma candidata
  melhorou) passa a ser `interpretation: rejected`, na fila de leitura (`pending`), sem
  mudar o código de saída; antes saía como `accepted`. A linha `Verify:` mostra
  `kept (N above threshold)` e a nota da tarefa lista todas as suspeitas de cada ITEM.
- Sem `--verify` nada muda: nenhuma chamada extra e o mesmo arquivo de saída.
- API: `process_abstract(..., verify=True, verify_threshold=, verify_rounds=, critic=)`;
  `critic` aceita um cliente injetado.

### Fixed — `SYNESIS_CODER_CRITIQUE_MODEL` era ignorada

- A variável estava documentada, mas `critique` e `refine` usavam o modelo de extração
  quando `--model` não era passado. Agora os dois (e o `--verify`) leem
  `get_critique_model()`, que cai no modelo de extração se a variável não existir.

### Fixed — crítica que falha não conta como aprovação (A1)

- `critique`: uma chamada ao crítico que falha, ou uma resposta sem nota de divergência
  legível (ausente ou não numérica, como "high"), passava como ITEM aprovado (nota 0,0)
  e entrava na concordância. Agora o ITEM fica **inconclusivo**: não recebe marca no
  `.synr`, é listado no log e contado em `metrics.items_inconclusive`, e a concordância
  (`metrics.agreement`) passa a ser calculada só sobre os ITEMs julgados (`n/a` se nenhum
  foi julgado). O resumo mostra `N inconclusive` e `over N judged ITEMs`.
- `refine`: com o crítico falhando na nota inicial, o ITEM era tratado como "sem suspeita"
  e saía do laço como se estivesse bom. Agora fica como está e inconclusivo; se o crítico
  falha num candidato, fica a última versão julgada, também inconclusiva. Novas métricas
  `metrics.refine.items_inconclusive`; as médias usam só os ITEMs com nota inicial legível.
- O parser da crítica não preenche mais `divergence: 0.0` quando a resposta não traz nota.

### Fixed — ausência com motivo (A2)

- O esquema JSON exigia ao menos um ITEM (`minItems: 1`), o que obrigava o modelo a inventar
  uma anotação quando a fonte não tinha nada a anotar. Em `item`, `abstract`, `dataset` e
  `document`, o esquema passa a admitir `items` vazio com o motivo em `absence_reason`
  (campo obrigatório, compatível com o modo `strict` do caminho OpenAI). No texto livre, o
  modelo escreve a linha `# $absence: <motivo>`. O `refine` não muda: ali uma lista vazia
  apagaria o ITEM.
- A instrução vai só nas mensagens de usuário desses modos; o prompt de sistema, compartilhado
  com o `refine`, e o prefixo de cache não mudam.
- `abstract` e `dataset`: ausência com motivo conclui o registro (grava o SOURCE e a linha
  `# $absence:`); zero ITEM sem motivo continua sendo falha.
- `document`: pedaço com ausência declarada é uma conclusão; pedaço vazio sem motivo passa a
  contar como falha (antes contava como válido).
- `item`: a saída vazia deixa de ser devolvida como válida. Ausência com motivo: stdout vazio,
  `No annotation: <motivo>` no stderr, código 0. Vazio sem motivo: stdout vazio, erro
  inconclusivo no stderr, código 1. O stdout nunca recebe o motivo, porque a extensão do
  VS Code troca a seleção do editor pelo stdout.

### Fixed — `document` não grava pedaços que falharam (A4)

- Os ITEMs de um pedaço que falhou na validação (inclusive os extraídos da resposta bruta)
  entravam no `.syn` final. Agora o arquivo recebe só os pedaços válidos; os outros vão
  para `<saída>.syn.rejected`, com o número de cada pedaço, para revisão. O compilador não
  lê esse arquivo (não termina em `.syn`), como o `.rejected` do modo `ontology`. Um aviso
  diz quantos pedaços falharam e onde estão.

### Fixed — a correção em texto livre vê o texto-fonte (A5)

- A correção pelo caminho JSON já reenviava o pedido original (com a fonte); a correção em
  texto livre recebia só o system, o bloco rejeitado e os erros, e o modelo corrigia sem ver
  o texto que anotava. `LLMClient.fix`/`fix_async` e `_build_fix_messages` aceitam
  `generation_messages`: as mensagens da geração em texto livre são reenviadas (o system
  continua byte a byte o mesmo, então o cache vale) e o pedido de correção vai ao fim da
  última mensagem do usuário.
- `validate_and_fix(_async)` e `validate_ontology_entry(_async)` recebem e repassam
  `generation_messages`; `item`, `abstract`, `dataset`, `document`, `ontology`, `phase`
  (descritiva) e `taxonomy` (pais novos) passam as suas.
- O parâmetro é opcional e só é enviado quando há mensagens: clientes injetados que não o
  conhecem continuam funcionando. A `synesis-skill` 0.4.1 já o aceita; versões anteriores
  da Skill quebrariam na primeira correção por handoff.
- O nome não é `context`: nos métodos assíncronos, `context` já identifica a tarefa para o
  `DebugRecorder`.

### Changed — texto-fonte num só módulo (A6)

- Novo `synesis_coder.evidence`, com as funções públicas `quotation_fields`, `item_quotation`,
  `extract_abstract_from_bib`, `normalize_for_match` e `locate_excerpt`. Antes eram
  privadas do `critique_mode`, e o `anchor` as importava de lá. Crítica, refine e anchor
  usam agora o mesmo módulo; os nomes antigos continuam importáveis do `critique_mode`
  (são os mesmos objetos), sem mudança de comportamento.

### Fixed — instantâneo das entradas (A7, REQ-FAS-24)

- `phase`, `ontology` e `consolidate` conferem, antes de gravar, se alguma entrada mudou
  durante a execução. Havia dois buracos: (a) o projeto era carregado antes do instantâneo,
  então um arquivo alterado entre a carga e o instantâneo passava sem ser visto; (b) só os
  caminhos já conhecidos eram reconferidos, então um `.syn` novo selecionado por um
  INCLUDE de pasta ou padrão também passava. Agora `InputSnapshot.before_load` toma os
  hashes antes de `load_project`, `take(..., before=...)` os usa, e `changed()` expande os
  INCLUDE de novo: arquivo novo ou removido conta como mudança, e a gravação é recusada
  (conflito). O hash do destino continua sendo o do momento do instantâneo, porque a
  recuperação do manifesto pode ter concluído antes uma gravação legítima.

### Added — relatório por tarefa e comando `status` (A8)

- `abstract`, `dataset`, `document`, `critique` e `refine` gravam
  `<projeto>.runs/<execução>/units.jsonl`: um cabeçalho com as tarefas esperadas e uma
  linha por tarefa (registro, pedaço ou ITEM), com o estado por dimensão (`structure`,
  `anchoring`, `interpretation`, `coverage`: `accepted`, `rejected`, `inconclusive`,
  `not_evaluated`, `not_applicable`), quem julgou, a ausência declarada, a fila
  (`pending`/`none`) e onde a saída foi gravada. Ao fim, `summary.json` e uma linha no
  resumo do terminal.
- O relatório só registra: o `.syn` continua sendo o resultado e a retomada continua a de
  cada modo. A pasta só tem `.jsonl` e `.json`, que o compilador não lê (um INCLUDE de
  pasta que a cubra compila igual). Pode ser versionada ou ignorada pelo projeto.
- Novo comando `synesis-coder status <projeto.synp> [--run ID] [--json]`: lê o relatório
  sem chamar o modelo; mostra tarefas esperadas e registradas, pendências, tarefas sem
  linha (não avaliadas, nunca aceitas) e saídas registradas que não existem mais. A
  última linha incompleta (execução interrompida) é ignorada e avisada.
- `SYNESIS_CODER_REPORT=0` desliga o relatório (a suíte de testes o desliga).
- As fases (`phase`, `ontology`, `consolidate`) continuam com o manifesto próprio.

### Changed — códigos de saída (A9) — **mudança visível**

| código | significado |
|---|---|
| 0 | concluído |
| 1 | erro |
| 2 | uso incorreto do comando (click) |
| 3 | concluído com pendências: num comando em lote (`abstract`, `dataset`, `document`, `critique`, `refine`), alguma tarefa falhou, ficou inconclusiva ou ficou sem registro; no `anchor --strict`, citação não verificada |
| 4 | conflito: uma entrada do projeto mudou durante a execução e nada foi gravado (`phase`, `ontology`, `consolidate`) |

- **Antes:** o conflito de `phase` e `consolidate` saía com 2, o mesmo código do erro de uso;
  o conflito de entrada do `ontology` e o do instantâneo de `phase`/`consolidate` saíam
  com 1; `anchor --strict` saía com 1 para "não verificado"; um lote com registros falhos
  saía com 0. Scripts que testem esses códigos precisam ser ajustados.
- Sugestões de revisão do `critique` (divergência acima do limiar) não contam como
  pendência para o código de saída: são o resultado esperado do comando, e
  `critique && incorporate` continua funcionando.
- O `item` continua com 0 e 1 (a extensão do VS Code trata qualquer outro como erro).
- Nova exceção `InputsChanged` (subclasse de `RuntimeError`) para o conflito de entrada.
- Documentação do coder (PT e EN) atualizada.

### Fixed — achados do teste real com o face85 (2026-12-08)

- `load_project` descartava em silêncio o TEMPLATE e os INCLUDE fora da pasta do projeto,
  que o compilador recusa (E075). Como o coder lê os arquivos por conta própria e
  `synesis.load()` não vê os caminhos, a carga seguia sem bibliografia nem anotações, e a
  extração rodaria sem a lista de conceitos e sem conferir as chaves. Agora a carga falha
  com o E075, listando os caminhos. `INCLUDE SHARED ONTOLOGY` continua podendo apontar
  para fora; pasta ou curinga vazio continua tolerado (projeto novo).
- `synesis_coder.api` ganha `load_project_env(projeto)`: carrega o `.env` da pasta do
  projeto (ou de uma pasta acima) e o arquivo de padrões `SYNESIS_CODER_ENV_FILE`, com a
  mesma precedência da CLI (o ambiente vence). Antes, só a CLI carregava o `.env`, ao ser
  importada; quem usava a API rodava sem o modelo, o idioma e a conexão do projeto.

### Added — contrato para agentes (A10)

- Novo `synesis_coder.api` (`API_VERSION = "1"`): o que ferramentas externas (a
  `synesis-skill`, orquestradores, scripts) devem importar, em vez de módulos internos.
  Reúne os modos (`process_abstract`, `process_dataset`, `process_document`,
  `process_ontology`, `process_item`, e `MODES`), a correção e a leitura de respostas
  (`build_fix_messages`, `parse_json_response`), o texto-fonte (`read_document`,
  `clean_document`, `extract_abstract_from_bib`, `locate_excerpt`, `quotation_fields`,
  `item_quotation`), o relatório (`run_status`, `read_run`, `list_runs`) e `TokenUsage`,
  `altered_guideline_lines`, `InputsChanged`, `NoAnnotation`, `LLMClient`.
  `InjectedClient` descreve o cliente de modelo injetável (`client=`), inclusive a regra
  de aceitar argumentos nomeados novos nos métodos de correção.
- `abstract`, `dataset`, `document`, `critique` e `refine` ganham `--json <arquivo>`
  (resumo da execução: contagens, pendências, tarefas incompletas, pasta do relatório) e
  `--report-dir <pasta>` (onde gravar o relatório; `SYNESIS_CODER_REPORT_DIR` faz o mesmo).
- Teste de contrato: todos os modos aceitam `client=`; um cliente de agente roda o `item`
  só pela API; e, quando a `synesis-skill` está na máquina, o cliente de handoff dela roda
  o `item` de ponta a ponta (pedidos, respostas, correção com o texto-fonte).

## [0.15.1] — 2026-11-23

### Alterado — piso do compilador

- `synesis>=0.16.0` (era `>=0.15.0`): o compilador passa a gravar caminhos
  relativos à pasta do projeto (C-3) e o `anchor` lê os `.syn` com as linhas de
  continuação corrigidas (C-1).

### Fixed — identificador SPDX da licença (L-1)

- `license` passa de `AGPL-3.0-only AND LicenseRef-Synesis-data-output-exception` para
  `LicenseRef-Synesis-AGPL-3.0-with-Data-Output-Exception`. Em SPDX, `AND` significa duas
  licenças cumulativas, não uma permissão adicional sobre a AGPL; uma exceção não
  cadastrada se representa por um único `LicenseRef` com o conjunto dos termos
  (`LICENSE` + `LICENSE.exception`). A licença em si não mudou. O `CITATION.cff` segue
  `AGPL-3.0-only` (o CFF só aceita a lista SPDX).


### Fixed — `anchor` relatava "no problems" sem ter verificado (D-2)

- Cada citação recebe um de três estados: **found**, **not found** ou
  **unverifiable** (sem texto-fonte). Antes, uma referência sem abstract era
  pulada e o relatório dizia "no problems"; agora ela aparece como não
  verificável, e o relatório só diz "Verified." sem nenhuma citação não
  encontrada ou não verificável.
- Todos os campos QUOTATION de cada ITEM são verificados, em todas as
  ocorrências e com as linhas de continuação. Antes, só o primeiro campo
  preenchido e só a primeira linha do valor.
- `--source-dir` lê os textos de entrevistas e documentos (`<bibref>.txt|.md`,
  com a mesma limpeza do modo `document`); eles têm prioridade sobre o abstract.
- `--literal` compara sem normalização; o relatório declara a normalização
  usada. `--json` grava o relatório completo.
- `--strict` falha também com citação não verificável.
- API: `check_quotations`, `summarize`, `format_results`; `check_anchoring` e
  `format_report` mantêm a assinatura, e `check_anchoring` passou a verificar
  todos os campos.

### Added — aviso de campo sem GUIDELINES e `--require-guidelines` (D-3)

- Ao carregar o projeto, o coder avisa (uma vez por template) quais campos não
  têm GUIDELINES: sem elas o modelo recebe só a DESCRIPTION, ou nada.
- `synesis-coder --require-guidelines …` ou `SYNESIS_CODER_REQUIRE_GUIDELINES=1`
  (inclusive no `.env` do projeto) transforma o aviso em erro, a cada carga.

### Added — cliente de modelo injetável nos modos de codificação (D-4)

- `process_item`, `process_abstract`, `process_document`, `process_dataset` e
  `process_ontology` aceitam `client=` (só por palavra-chave, padrão `None` =
  comportamento atual). Permite cliente de teste, de registro de chamadas ou de
  handoff sem substituir `LLMClient` no módulo. A CLI não muda.

### Fixed — configuração lida do lugar onde o coder está instalado (D-6)

- `llm_client` chamava `load_dotenv()` na importação, procurando um `.env` a
  partir da pasta do pacote até a raiz do disco, e a CLI lia sempre o `.env` da
  pasta acima do pacote. O resultado dependia de onde o coder estava instalado:
  uma instalação editável levava o `.env` do repositório (modelo, idioma) para
  todo projeto, e o `.env` do projeto não conseguia sobrescrever esses valores
  (`override=False`). `_validate_phase_env` (`critique`, `normalize`, `refine`)
  repetia a carga pelo mesmo caminho.
- Agora: variável de ambiente > `.env` do projeto (a partir da pasta onde o
  comando roda) > arquivo de padrões opcional em `SYNESIS_CODER_ENV_FILE`.
- **Mudança de comportamento:** quem contava com o `.env` ao lado da instalação
  (por exemplo, o do repositório numa instalação editável) deve copiá-lo para a
  pasta do projeto ou apontar `SYNESIS_CODER_ENV_FILE` para ele. Quem usa o
  coder como biblioteca carrega a configuração por conta própria.

### Fixed — primeira ontologia (D-1, via synesis C-2)

- `ontology` não criava um `.syno` novo porque validava o estado anterior vazio,
  que o compilador rejeitava. Resolvido pela correção C-2 do synesis; exige
  `synesis` com essa correção (subir o piso `synesis>=` na release).


## [0.15.0] — 2026-11-17

### Changed — saídas em inglês (idioma oficial dos CLIs, 2026-11-17)

- Mensagens, relatórios, avisos, sumário de campanha, banner do motor,
  relatório de depuração e erros do coder passam a sair em inglês. Prompts
  enviados ao modelo não mudam (o do modo `document` segue em português).
- Valores gravados também passam a inglês, para que manifestos e CSVs sejam
  legíveis por quem lê a saída: estados (`applying`, `interrupted`,
  `conflict`, `no_change`, `obsolete`), tipos de fase (`descriptive`,
  `taxonomy`, `synonyms`), chaves de `notes` (`precheck`, `parent_creation`,
  `grouping`, `top`, `groups`, `duplicates`, `terms_without_concept`),
  propostas de pai novo (`new:<nome>`), colunas do CSV de `review`
  (`stratum`, `inclusion_prob`, `weight`, `items_reached`, `unit`,
  `judgement`, `direction_ok`, `species_ok`, `note`…), arquivo
  `.review_<unidade>.csv` e manifesto `.consolidation.manifest.json`.
  Manifestos gravados pelas versões de teste anteriores continuam legíveis
  (mapeamento na leitura; o manifesto antigo de consolidação é renomeado).
- Separador de milhar em inglês (`16,384`) no banner e no sumário.

### Fixed — integridade (avaliação de 2026-11-17, R1–R4 e R6)

- **Barreira de escrita** (`validate_changes`, usada por `ontology`, `phase`
  e `consolidate`): compara os erros do projeto inteiro por identidade estável
  (código e mensagem sem posições), não a contagem por bloco do destino. Uma
  fase não aplica mais ligações que fecham um ciclo com aresta preexistente,
  nem troca um erro por outro no mesmo bloco. Erro sem dono claro aciona
  aceitação incremental; se ainda sobrar erro novo, nada é aplicado.
- **`consolidate`** recusa antes de gravar quando há aliases do preterido em
  outro `.syno` (viravam E146), e valida o conjunto de forma atômica.
- **Entrada alterada durante a execução** (template, anotações, outro
  `.syno`): a fase e o modo `ontology` abortam sem gravar, com o arquivo
  nomeado e o manifesto em `conflict`. Antes "revalidavam" com o contexto
  antigo.
- **Taxonomia:** um pai novo pode receber pai na segunda passada (e servir de
  filho a outro pai novo com `--new-generations 2`); pais novos acionam a
  segunda passada; ligações do modelo descartadas antes da validação vão para
  `notes.discarded` e para o relatório.
- **`review --score`:** não publica IC de largura zero por falta de
  informação. Censo sem erro amostral; estrato com menos de 2 julgados → IC
  não publicado; proporção extrema com Agresti–Coull; estratos sem julgamento
  e não resposta declarados.

### Fixed

- **O `.env` da pasta do projeto passa a ser lido** (`find_dotenv(usecwd=True)`),
  antes do `.env` do coder: precedência variável de ambiente > `.env` do projeto
  > `.env` do coder. Antes o python-dotenv subia a partir do pacote, e o `.env`
  do pesquisador nunca era lido. É ali que cada projeto declara
  `SYNESIS_CODER_LANGUAGE` (Social Acceptance `en`, face85 `pt-BR`).
- O prompt do bloco SOURCE em texto livre (modo `document`) segue o idioma do
  projeto: português com `pt-*`, inglês nos demais casos.
- Dependência `synesis>=0.15.0` (era `>=0.13.3`): `phase`, `review` e
  `consolidate` importam `synesis.semantic.project_blocks`, que só existe no
  synesis 0.15. No release, vira `synesis>=0.15.0`.
- `review` aceitava na CLI as unidades e estratos em inglês, mas o módulo
  comparava com os nomes em português: a amostra saía vazia. Agora os dois
  usam os mesmos nomes.

### Changed — ajuda com o vocabulário do modelo de conhecimento

- Grupo "Building the ontology" passa a "Building the knowledge model";
  `ontology` "Generates model entries (.syno)…"; `phase` "Runs a PHASE: fills
  one declared group of template fields (ontology phases…)"; `consolidate`
  "Merges a duplicate model entry into the one that remains (ROLE USE)";
  `suggest` "Suggests codes already used in the project" (é o que ele faz:
  sugere entre os códigos das anotações). As primeiras linhas de `--help`
  desses comandos seguem o mesmo texto. Nomes de comando inalterados.

### Added — `synesis-coder consolidate` (etapa U)

- `consolidate <projeto.synp> <preterido> --into <alvo>`: leva ao alvo os
  rótulos ALTERNATIVE/HIDDEN e os pais do preterido (sem ciclo nem
  autorreferência), preenche campos vazios do alvo, arquiva no manifesto o
  que o alvo já tinha e o `LABEL PREFERRED` do preterido, redireciona os
  aliases do preterido e grava o preterido só com `USE`. Validação do
  conjunto, conferência das entradas e manifesto
  (`<destino>.consolidation.manifest.json`). `--dry-run`, `--backup`.
- `--revert`: restaura o preterido e o alvo; se o alvo foi editado depois,
  ele fica e o preterido volta sem os campos transferidos.
- Fases e modo `ontology` ignoram blocos preteridos (não são conceitos).

### Added — fases de taxonomia e de sinônimos; `review` por amostragem (etapas B4, B5)

- **O algoritmo da fase vem dos papéis dos FIELDS**: `HIERARCHY` → taxonomia
  (mais, no máximo, um TEXT sem papel para a justificativa); `LABEL
  ALTERNATIVE|HIDDEN` → sinônimos; demais → descritiva. Misturar hierarquia
  e rótulos numa fase é erro.
- **Taxonomia** (estudo §6.5): tabela dos conceitos com bloco (definição pelo
  papel, classificação, pais, rótulos, uso no corpus); trabalho dividido em
  grupos (`--group-by`, `--group-size`) e segunda passada entre
  intermediários de grupos diferentes. Reconhece pais existentes pelo teste da
  espécie (KIND/PART/INSTANCE) e cria pais novos (`--new-generations`, padrão
  1; 0 desliga) com os campos obrigatórios gerados a partir de trechos dos
  descendentes (evidência derivada, registrada); sem herança. Checagem
  prévia dos REQUIRED (produzível, conhecido, bloqueante): `LABEL
  ALTERNATIVE` obrigatório desliga a criação de pais, e o relatório diz por
  quê. Pai novo com nome ou rótulo de conceito existente é reaproveitado.
  Políticas desligadas por padrão: `--within-topic`, `--min-children`,
  `--max-new`; orçamento `--max-calls`. `--hide-relations` tira relações da
  CHAIN do prompt (separação do gabarito num piloto avaliado). Validação do
  conjunto com cascata: pai novo que cai leva as ligações que dependem dele.
  Relatório com ligações por espécie, pais novos (e os sem questão),
  conceitos de topo decididos e conceitos sem posição.
- **Sinônimos** (estudo §6.4): candidatos por semelhança de nome
  (separadores, caixa, acentos, plurais do português e do inglês); um termo
  do corpus sem bloco vira rótulo do conceito quando o modelo confirma;
  conceitos com bloco parecidos vão ao relatório como candidatos a duplicata
  (sem chamada ao modelo; consolidação na etapa U). Embeddings: ainda não.
- **`synesis-coder review <projeto> <fase>`**: amostra estratificada
  (`--unit edge|label|concept`, `--stratify
  depth|topic|origin|none`) das propostas aplicadas, com probabilidade de
  inclusão e peso; `--score` estima a precisão (e as de direção e de espécie)
  com IC 95% e, à parte, a precisão ponderada por ITEMs alcançados. Pais
  novos sem questão formam estrato próprio.
- Manifesto ganha `notes` (topo decidido, checagem prévia, hashes por grupo,
  duplicatas). A moldura comum das fases foi para `phase_run.py`.

### Fixed

- `phase`: `--new-generations 0` era descartado como opção não informada.

### Added — `synesis-coder phase`: fases do `.synp`, manifesto e fase descritiva (etapas B2, B3)

- **`synesis-coder phase <projeto.synp> <fase>`** executa uma `PHASE ONTOLOGY`
  descritiva; `--list` mostra as fases (campos, destino, conexão, último
  estado). O plano é lido pelo parser do synesis e validado pelo compilador
  (E133–E144): um plano com erro não roda. `PHASE ANNOTATIONS` (B6) e fases com
  campos CODE/CHAIN/LABEL (taxonomia e sinônimos, B4/B5) são recusadas com
  mensagem.
- **Conexão por fase**: `SYNESIS_CODER_PHASE_<NOME>_MODEL`, `_BACKEND`,
  `_API_URL`, `_API_KEY`; sem variáveis, a configuração global. Validada antes
  da primeira chamada.
- **Fase descritiva**: só os campos da fase que estão vazios (todos com
  `--overwrite`); bloco novo recebe os FIELDS e os REQUIRED geráveis; conceito
  com bloco em outro `.syno` fica pendente (`--output` troca o destino). O
  contexto de cada conceito é filtrado pelo `INPUT`. Grava pela mesclagem por
  bloco (A0a), com validação do conjunto e conferência das entradas.
- **Manifesto** `<destino>.<fase>.manifest.json`: entradas (hashes), hash de
  antes e de depois, configuração sem segredos, propostas com estado
  (proposta, aplicada, rejeitada, interrompida, obsoleta, pendente) e motivo de
  parada. Registro "aplicando" atômico antes da troca; ao iniciar, recuperação
  pelo hash do destino (aplicada, interrompida e retomada sem nova chamada ao
  modelo, ou conflito). Execução repetida sem mudança não chama o modelo;
  mudança de entrada marca a proposta como obsoleta; rejeitadas não se repetem
  sem entrada nova ou `--retry-rejected`. `--dry-run` mostra o diff sem gravar.

### Fixed — fins de linha na mesclagem do `.syno`

- O modo ontology lia o destino com `read_text` (CRLF virava LF) e gravava em
  modo texto (LF virava CRLF no Windows). `safe_write_output` ganhou
  `newline=`; a mesclagem lê e grava com `newline=""`: LF fica LF, CRLF fica
  CRLF, sem `
`.

### Added — papéis (ROLE) no modo ontology (etapa A0b) e identidade única

- Campos com papel `LABEL` não são gerados pelo modo descritivo (rótulos são
  da fase de sinônimos).
- A linha do campo mostra o papel ao modelo (`definicao (TEXT, NOTE
  DEFINITION)`); sem DESCRIPTION nem GUIDELINES, a instrução vem do papel.
- A definição do conceito é o campo `NOTE DEFINITION`; a heurística pela
  descrição ("defin…") só vale em templates sem esse papel.
- `synesis_coder.identity.concept_key`: um único ponto de identidade de
  conceito, delegado ao `normalize_code` do compilador (com NFC). As cópias de
  `concept_index`, `ontology_mode`, `variant_candidates` e `syno_merge` usam-no.
- A validação isolada de um bloco ONTOLOGY não trata como erro estrutural um
  conceito citado sem bloco (`SYNESIS_E101`): os demais blocos não estão
  carregados ali, e a referência é conferida na validação do conjunto.

### Changed — modo `ontology` mescla por bloco num único `.syno` (etapa A0a)

- **O `.syno` de destino é editado bloco a bloco, não regravado.** Um bloco
  existente recebe só os campos gerados; os demais campos, a ordem, os
  comentários e os campos de várias linhas ficam como estavam. Conceitos sem
  bloco ganham bloco no fim do arquivo. Antes, sem `--update`, o arquivo inteiro
  era regenerado e blocos escritos à mão para conceitos fora do corpus sumiam.
- **Campos CODE e CHAIN do ONTOLOGY não são mais gerados** (regra pelo tipo):
  são estrutura, não descrição. Ficam como estão no bloco.
- **`--update` completa blocos incompletos.** Um bloco ao qual falta um campo
  REQUIRED gerável recebe só esse campo; antes, o bloco inteiro era pulado. Por
  isso `--update` não exige mais que a ontologia antiga compile.
- **Destino inequívoco.** `--output` aponta o arquivo. Se ele é um `INCLUDE
  ONTOLOGY` do projeto, precisa ser local: um `.syno` de `INCLUDE SHARED` é
  recusado antes de qualquer chamada ao modelo. Um conceito cujo bloco está em
  outro `.syno` do projeto não é duplicado no destino.
- **Validação do conjunto.** Com as alterações em memória, o projeto inteiro é
  compilado; só os blocos que introduzem erro novo são rejeitados (vão para o
  `.rejeitados`), e os erros que já existiam não são atribuídos à aplicação.
- **Conferência das entradas.** Os arquivos lidos no início são conferidos
  antes de gravar: se o destino mudou, nada é gravado; se outro arquivo do
  projeto mudou, o conjunto é revalidado com a versão atual.
- No prompt, a seção "OBSERVED RELATIONS" passa a "RELATIONS STATED BY SOURCES",
  com a instrução de não copiá-las como valor de campo.

### Added — questões de competência no contexto do projeto (etapa Q)

- O bloco `QUESTIONS` do `.synp` (synesis >= 0.15) entra no mesmo "PROJECT
  CONTEXT" do `DESCRIPTION`, em todos os modos. Um projeto sem o bloco, ou um
  compilador anterior a ele, gera exatamente o prompt de antes.

### Fixed — campo de várias linhas achatado na validação

- A normalização de indentação aplicada a todo texto validado punha todas as
  linhas de um bloco no mesmo nível, e um campo cujo valor começa na linha
  seguinte (`exemplos:` e as linhas recuadas abaixo) deixava de compilar. A
  profundidade relativa ao primeiro campo do bloco agora é preservada.

---

## [0.14.2] — 2026-11-16

Duas correções de execução. Continua exigindo `synesis>=0.13.3`.

### Fixed — `INCLUDE` comentado no `.synp` era lido

- O coder achava os `INCLUDE` do `.synp` por expressão regular sem âncora
  de linha, e um include comentado (`# INCLUDE SHARED ONTOLOGY "..."`) era
  lido como se valesse. O compilador o ignora; o coder lia o arquivo. Um
  `.syno` vazio derrubava o modo `ontology` com "Token inesperado <EOF>"
  (Phishing/UFG, 2026-10-14).
- A expressão agora exige o `INCLUDE` no início da linha (após espaços).
- Testes em `tests/test_project_loader_includes.py`.

### Fixed — `--concurrent N` derrubava a campanha

- A opção chegava como texto em 7 dos 8 comandos (`abstract`, `document`,
  `dataset`, `ontology`, `critique`, `refine`, `finetune`; só o `normalize`
  já convertia), e o
  `asyncio.Semaphore` recebia `'5'`: a execução morria logo após o banner com
  `'<' not supported between instances of 'str' and 'int'`, antes da primeira
  chamada ao modelo. Observado na campanha de ontologia do face85.
- As 8 opções passam a usar `click.IntRange(min=1)`: o valor chega como
  inteiro, e `--concurrent 0` é recusado na hora, em vez de travar o semáforo.
- Teste: `test_concurrent_flag_is_parsed_as_int` percorre todos os comandos
  que têm a flag (falha no código anterior).

---

## [0.14.1] — 2026-10-14

Requer `synesis>=0.13.3` (antes 0.13.1): o compilador entrega as GUIDELINES como
foram escritas, e os testes de fidelidade ao template conferem isso.

### Changed — aviso de GUIDELINES alteradas aponta para o synesis 0.13.3

- O synesis 0.13.3 entrega as GUIDELINES como foram escritas. O aviso de
  `template_lint` continua como proteção (instalação com compilador antigo), mas agora diz que
  a alteração vem do compilador anterior à 0.13.3 e sugere atualizá-lo.
- Os testes de `TestAvisoDeTemplate` dependiam do defeito: esperavam que o
  compilador alterasse `Include` para `INCLUDE`. Agora conferem que o compilador
  atual entrega a linha intacta, e a detecção é testada simulando o compilador
  anterior.

### Performance — `ontology` valida cada entrada só contra o template

A validação de cada entrada ONTOLOGY carregava o projeto inteiro: todas as
anotações e toda a bibliografia. No Social Acceptance 2.0 (453 anotações), isso
custava 2,3 a 3,3 s por conceito, numa chamada síncrona que bloqueava as demais
chamadas concorrentes. Só a validação somava cerca de 8 min em série para 194
conceitos.

- `validate_ontology_entry` e a versão assíncrona carregam só projeto, template
  e a entrada (`_ontology_load_kwargs`): **0,02 s por entrada**.
- **O veredito não muda.** Em 80 entradas reais (Social Acceptance OTIC e
  synesis_nt), as duas formas de carga aprovaram as mesmas entradas. Em 5 tipos
  de erro (campo inexistente, valor ORDERED inválido, campo obrigatório
  ausente, sintaxe quebrada), as duas rejeitaram com o mesmo diagnóstico.
- Testes: `TestOntologyValidationIsTemplateOnly` (entrada válida passa sem
  anotações nem bibliografia na carga; entrada inválida continua rejeitada).

---

## [0.14.0] — 2026-10-12

Fidelidade ao template: o que o autor escreve no `.synt` passa a chegar ao modelo,
e o bundle passa a ser estrutural no caminho JSON. Origem:
`synesis-planning/synesis-coder/Estudo_Fidelidade_Template_Prompt.md` (Rev. 3),
a partir da revisão do template Social Acceptance 2.0.

### Changed — o bundle é um array de objetos no schema (P11)

O ITEM do schema JSON tinha um valor por campo. O modelo podia omitir um campo do
bundle (E016) ou pôr relações independentes num único `chain`, com um só `status`
e um só `note` (E017). E um template não conseguia ter vários bundles no mesmo
ITEM sem repetir o trecho.

- **Schema:** cada bundle do ITEM vira um array de objetos (`bundles`; com mais
  de um bundle, `bundles_<1º campo>`), na posição do primeiro campo. Dentro de
  cada objeto todos os campos são obrigatórios e não-nulos: um objeto é um
  bundle completo. `OPTIONAL BUNDLE` aceita o array vazio; `BUNDLE` exige ao
  menos um objeto.
- **Assembler:** grava os objetos em sequência, na ordem do bundle. Um objeto
  cujo CHAIN reúne caminhos desconectados é dividido num bundle por caminho, com
  cópia dos demais campos. JSON no formato plano antigo continua montável.
- **Prompt:** o contrato do caminho JSON explica o array (um objeto por bundle,
  um caminho por CHAIN). Substitui a linha "BUNDLE CONSTRAINT".
- **Medido** (template Social Acceptance com vários bundles por ITEM, 5 abstracts
  × 3 modelos × 2 rodadas): 30/30 registros OK, **0 correções**, 0 E016/E017,
  0 trechos duplicados. No teste de viabilidade, a estabilidade entre rodadas
  subiu nos três modelos (DeepSeek Pro: Jaccard 0,29 → 0,68).
- **Atenção:** muda o contrato JSON de todo template com bundle. Templates sem
  bundle (como o face85) mantêm o schema anterior.

### Changed — a correção usa o caminho JSON (P12)

A correção rodava sempre em texto livre e o bloco corrigido perdia as garantias
do schema.

- `validate_and_fix`/`validate_and_fix_async` aceitam o gancho `json_fix`.
  `make_json_fix(_async)` monta a correção com o mesmo prompt de valores, o
  mesmo schema e o mesmo assembler da geração. Sem o gancho, ou se ele falhar,
  vale a correção em texto livre de antes.
- Ligado nos modos abstract, dataset, document, refine e item.
- `call_json`/`call_json_async(correction=True)` contam a chamada como correção.

### Changed — o template chega ao modelo como foi escrito (P1–P5, P7)

- **`OPTIONAL BUNDLE` lido pelo loader** (P1). Antes só `BUNDLE` era lido, e
  `bundle_pairs` saía vazio. O ctx ganha `required_bundles` e `optional_bundles`.
- **DESCRIPTION e GUIDELINES juntas** (P2). Antes a DESCRIPTION do campo era
  descartada sempre que havia GUIDELINES. Agora vai como `Definition: …`, sem
  repetir quando já está contida nas GUIDELINES. Vale para SOURCE, ITEM,
  ONTOLOGY, `critique` e o modo document.
- **Sem regras que não vêm do template** (P3). Saíram do prompt:
  - a definição fixa de ITEM ("one finding, causal relation or argument");
  - "Concepts in snake_case";
  - a sintaxe com setas no caminho JSON, que pede hops;
  - "with a note indicating this";
  - a referência a `EXISTING PROJECT CONCEPTS` quando a lista não é enviada.
- **Campos do bundle na ordem do BUNDLE** (P4), no prompt, no schema e no `.syn`,
  em vez da ordem das definições FIELD. O dado não muda: o compilador associa os
  campos do bundle por índice.
- **Recuo uniforme das GUIDELINES no prompt** (P5).
- **`ontology --prompt-only` com a evidência real** (P7). Antes imprimia
  "0 occurrence(s)" sempre; agora usa o contexto do primeiro conceito ou
  declara a omissão.

### Added — aviso de linha de GUIDELINES alterada pelo compilador (P8)

Novo `template_lint.py`. O parser do compilador altera a palavra-chave no início
de uma linha de GUIDELINES (`Include` → `INCLUDE`, `bundles` → `BUNDLE s`,
`Formativo` → `FORMAT ivo`) e listas numeradas (`1.` → `1 .`). O coder avisa,
uma vez por template, quais linhas chegam diferentes. Não altera nenhuma saída.
No face85, aponta 6 linhas do campo `aspect`.

### Tests

- `tests/test_template_fidelity.py`: 34 testes sobre um projeto mínimo real.
- `test_schema_builder.py` e `test_abstract_mode.py` ajustados ao bundle dentro
  do array.

### Known issues

- **Sonnet 5.5 pelo OpenRouter exige raciocínio.** O coder o desativa no caminho
  JSON, o OpenRouter responde HTTP 400 ("Reasoning is mandatory for this
  endpoint") e a extração cai para texto livre, sem as garantias do schema. O
  único sinal é `fallbacks` no resumo da campanha. Contorno: definir
  `SYNESIS_CODER_REASONING_EFFORT=low`. O Haiku 5.5 e o DeepSeek não são afetados.

---

## [0.13.0] — 2026-10-09

Compatibilidade com os modelos Claude 5.x e ajustes pequenos para a qualidade do
vocabulário. Origem: `synesis-planning/synesis-coder/Estudo_Aprimoramento_Coder_Vocabulario.md`
(Rev. 2), que trocou a síntese/recodificação automática de vocabulário — cara e
sem ganho de recuperação no face85 — por correções pontuais e verificáveis.

Recomendado com `synesis>=0.13.2`: o compilador passa a coletar campos CHAIN pelo
tipo, e a lista de conceitos existentes de um template com CHAIN de nome
arbitrário deixa de sair vazia. Funciona com `synesis>=0.13.1`.

### Fixed — o coder falhava com todo modelo Claude 5.x

Sonnet, Haiku e Opus 5.5 recusam `temperature` com HTTP 400, e a lista de
omissão só tinha `claude-opus-4-7`: o caminho JSON caía para texto livre, que
falhava igual. Verificado em chamadas diretas à API em 2026-10-09.

As listas de nomes deram lugar a uma **tabela de capacidades por modelo**
(`anthropic_caps.py`), refinada pela Models API quando ela responde
(`capabilities.thinking.types`, `capabilities.effort`, `max_tokens`):

- **`temperature`** só é enviada a quem aceita.
- **Raciocínio:** sem campo `thinking`, os 5.5 raciocinam por padrão. Quando o
  chamador não pede raciocínio (caminho JSON, correção), o coder envia o que o
  modelo aceita para desligá-lo: Sonnet 5.5 → `between_tools`, Haiku 5.5 →
  `disabled` (com esforço ≤ `high`). **O Opus 5.5 não desliga**: o coder avisa
  uma vez, mostra no banner e soma uma reserva ao `max_tokens`
  (`SYNESIS_CODER_THINKING_RESERVE`, padrão 8000), porque os tokens de raciocínio
  contam no limite e, sem reserva, a resposta seria truncada.
- **Três controles separados:** modo (pedir raciocínio:
  `SYNESIS_CODER_THINKING_BUDGET > 0`), **esforço** (novo
  `SYNESIS_CODER_EFFORT` → `output_config.effort`) e orçamento (só para extended
  thinking, Claude 4.6). Num modelo só-adaptativo, o orçamento liga o raciocínio
  e o aviso explica que a profundidade vem do esforço.
- **Nova tentativa só para o 400 de parâmetro não suportado** (`temperature` ou
  `thinking.type.X` na mensagem de `invalid_request_error`), uma vez, memorizada
  para a sessão. Qualquer outro 400 segue como antes.
- **O registro (`--debug`) grava o que foi ENVIADO** (temperature e max_tokens
  efetivos), não o que foi pedido.
- **Streaming quando o `max_tokens` exige.** O SDK recusa chamada não-streaming
  estimada em mais de 10 min (≈ 21.333 tokens). A reserva do Opus 5.5 com
  `SYNESIS_CODER_MAX_TOKENS=16000` já passa disso — e a re-tentativa do caminho
  JSON, que dobra para 32.000, **nunca funcionava** na API real. Acima de 21.000
  tokens, a chamada usa `messages.stream` (mesmo resultado).

### Changed — o `critique` vê o que o extrator viu (paridade de contexto)

Fase 3 do `Estudo_Assimetria_Contexto_Critique.md`, planejada em 2026-08-18 e
não implementada até aqui. A categoria `granularity` pede julgar reuso no corpus,
mas o crítico não recebia a lista de conceitos existentes.

- Os critérios por campo delegam a `_field_instruction` (a mesma fonte da
  extração): valores de ENUMERATED/ORDERED, faixa de SCALE, relações de CHAIN,
  REQUIRED/OPTIONAL e BUNDLE. Um campo sem GUIDELINES nem descrição deixava de
  aparecer nos critérios — agora aparece.
- A lista de conceitos (e a de tópicos, quando há campo TOPIC no ITEM) entra com
  **enquadramento de avaliação**: referência para julgar reuso, sem induzir o
  crítico a gerar conceitos nem a forçar reuso de um conceito inadequado. O
  texto da extração ("prefer these") fica idêntico.

### Changed — a lista de conceitos existentes em mais modos

- **`dataset`:** carregava o projeto sem anotações e a lista saía vazia. Agora
  recarrega com as anotações (erros tolerados) quando o template tem CODE/CHAIN
  abertos no ITEM. Extração determinística (lista fechada) não muda.
- **`document`:** os trechos usavam a lista do início e não viam os conceitos uns
  dos outros. Agora rodam em lotes que compartilham uma VERSÃO da lista; só
  trechos concluídos e válidos (após `validate_and_fix`) entram na versão
  seguinte, então o contexto não depende da ordem em que as chamadas terminam.
  `SYNESIS_CODER_CONCEPT_REFRESH` define o lote (padrão `max(10, concurrent)`;
  `0` restaura a lista única). Cada versão nova quebra o cache de prompt, como
  já acontece no `abstract` a cada lote.

### Changed — `normalize` lê os campos pelo tipo

Reconhecia os campos de termo pelos nomes `chain` e `code` — no regex e no
despacho. Agora usa o TIPO declarado no template (CODE/CHAIN abertos no ITEM);
sem campo de termo no template, cai nos nomes tradicionais.

### Added — candidatos a variante (só diagnóstico)

`variant_candidates.py` aponta rótulos que podem ser variantes por flexão,
separador ou acento (`questionário`/`questionários`, `Decision-Making`/
`Decision_Making`) e o `normalize` os lista no inventário e no log. **Nada é
substituído por essa regra:** ela também junta `pais`/`país`, `avó`/`avô`,
`economic`/`economics`. A única equivalência que a linguagem garante é a de
`normalize_code` (caixa e espaços).

### Fixed — campos lidos pelo TIPO do template (auditoria de 2026-10-09)

Nos estudos de caso o QUOTATION se chama `text` em 21 templates, `citation` em
14 e `trecho` em 11; o MEMO, `memo` em 24 e `note` em 13.

- **Modo `ontology` gerava o `.syno` sem evidência.** `_build_semantic_ctx`
  partia do `code_usage` (só CODE), lia `item.source_ref` (o ItemNode tem
  `bibref`) e atributos `text`/`note`/`chain` inexistentes. No face85, todo
  conceito saía com frequência 0, 0 fontes e nenhum exemplo. Agora lê todos os
  campos CODE/CHAIN pelo tipo (`concept_index.concept_occurrences`), e os
  exemplos trazem os campos QUOTATION e MEMO do template e o valor do campo de
  termo. Medido no face85: `comprometimento_organizacional` passa de 0 para 22
  ocorrências em 7 fontes, com 3 exemplos.
- **`critique`/`refine` só achavam o trecho num campo chamado `text`.** Com
  `citation` ou `trecho`, o crítico perdia o escopo do ITEM e voltava a avaliar
  contra o abstract inteiro. Agora usa os campos QUOTATION do template
  (`quotation_fields`).
- **`anchor` pulava em silêncio o ITEM sem o campo `text`** e relatava "nenhum
  problema". O padrão agora são os QUOTATION do template (`--field` continua
  aceito), e o relatório informa quantos ITEMs ficaram sem trecho.
- **Correções do campo `note` eram descartadas como metadado.** `note` era tag
  reservada (o modelo a usa como raciocínio). Quando o template DECLARA um campo
  `note`, a tag passa a ser a correção dele (`meta_tags_for`), no `incorporate` e
  nas dicas do `refine`, e a instrução do crítico muda de acordo. Campos com nome
  de tag que o coder escreve (`comment`, `reason`, `model`...) geram aviso.
- **Relações do 1º CHAIN aplicadas a todos.** `_field_instruction` usa as
  RELATIONS do próprio campo; um CHAIN simples não recebe relações que não declarou.
- **`suggest` lia a definição por `ontology_description`.** Agora usa o campo
  TEXT do ONTOLOGY cuja descrição declara definição (`definition_field`).
- **Deduplicação do `document` lia como cadeia qualquer valor com `->`.** Agora
  só os campos CHAIN, cada um no seu modo (simples ou com relações).

Não alterado, por exigir decisão: as instruções de CHAIN/CODE pedem "snake_case"
e o assembler grava os conceitos de CHAIN em minúsculas, o que contraria
templates que pedem `Title_Case`.

### Fixed — o SOURCE do modo `document` lia só o início do documento

Com abstract no `.bib`, o contexto do SOURCE passa a ser título + palavras-chave
+ abstract; sem abstract, os primeiros 500 caracteres do documento, como antes.
O `load_project` expõe `bib_entries` (campos de cada entrada).

### Fixed — raciocínio no OpenRouter

O OpenRouter ignora as chaves do Ollama (`think`, `chat_template_kwargs`): um
modelo de raciocínio pensava até esgotar o `max_tokens` e caía para texto livre.
Agora o coder envia `reasoning.effort` no OpenRouter (`none`, ou `low` para
modelos de raciocínio obrigatório como o gpt-oss);
`SYNESIS_CODER_REASONING_EFFORT` força um nível. O banner mostra o controle
efetivamente enviado.

### Testes

Novos: `test_anthropic_caps.py` (34), `test_critique_context_parity.py` (12),
`test_concept_index.py` (10), `test_variants_and_normalize_by_type.py` (9) e
`test_fields_by_type.py` (13). Os testes de `_build_semantic_ctx` passam a usar
ItemNode reais (antes simulavam os atributos inexistentes).
Os testes de re-tentativa do caminho JSON passam a simular o caminho com streaming.

---

## [0.12.0] — 2026-09-28

⚠ **Exige `synesis>=0.13.1`.** Projetos com vários `.bib`, pastas em `INCLUDE`
e lotes de anotação; proteções de campanha contra troca de bibref (rodada Kely);
leitura de `.bib` idêntica com o bibtexparser 1.x e 2.x.

As duas primeiras correções vieram do primeiro uso em campanha real com backend
local, por observação em execução, não de teste.

### Fixed — a campanha não anunciava que havia começado

`BatchProgress` só emitia ao concluir uma unidade. Num backend lento — 20
abstracts a dezenas de minutos cada — a primeira linha levaria mais de meia
hora, e o terminal ficava indistinguível de um processo travado. Justamente o
silêncio que a 0.11.0 se propôs a eliminar, sobrevivendo no intervalo inicial.

`BatchProgress.start()` anuncia o total antes da primeira chamada, e os 8 modos
em lote passam a chamá-lo. Um teste varre `modes/*_mode.py` e falha se algum
instanciar `BatchProgress` sem anunciar o início.

O `dataset` perdeu a linha `"Iniciando geração (concurrent=N)"`: a concorrência
já aparece no banner de motor e o início agora é anunciado pelo progresso — três
mensagens para o mesmo fato.

### Added — `SYNESIS_CODER_CONCURRENT` no `.env`

`--concurrent` só existia na linha de comando, com defaults divergentes por
comando (5 em `abstract`/`dataset`/`ontology`/`finetune`, 3 nos demais). Num
servidor local o valor correto é 1 — e o pesquisador precisava lembrar da flag
em **cada** comando, sem nada avisá-lo se esquecesse.

O valor adequado depende de que servidor atende, que é exatamente o que o `.env`
já descreve em `BACKEND`/`API_URL`/`MODEL`. Precedência:

```
--concurrent (flag)  →  SYNESIS_CODER_CONCURRENT (.env)  →  default do comando
```

A flag vence porque descreve **esta** execução; o `.env` descreve o ambiente
habitual. Os defaults históricos de cada modo são preservados quando nada é
configurado, então nada muda para quem não define a variável. Valor inválido
(não-inteiro, zero, negativo) cai no default com aviso — configuração errada não
derruba a campanha, e um `0` travaria o semáforo.

### Fixed — banner mostrava a quantização no lugar do nome do modelo

Com GGUF do Hugging Face o banner exibia `Modelo UD-Q3_K_XL · Q3_K_M`. O nome
saía de `short_name()`, que corta o ID no `:` — correto para tags como
`qwen3:27b`, errado aqui, onde o que vem depois do `:` é a **quantização**.

Passa a ler `general.basename` dos metadados do GGUF, com a tag como último
recurso: `Modelo Gemma-4-26B-A4B-It · 25.2B parâmetros · Q3_K_M`.

### Changed — `--output-dir` deixa de ser obrigatório

`abstract` e `dataset` exigiam o destino, e o comando mais curto — o da primeira
tentativa de quem experimenta o modo — parava com `Missing option
'--output-dir'`. Ambos passam a usar o **diretório atual** como padrão: é onde o
pesquisador está e onde espera encontrar o resultado.

A proteção contra sobrescrita continua valendo, agora com mais razão de ser: um
`annotations.syn` preexistente na pasta interrompe o comando e sugere
`--overwrite` ou `--resume`.

O `finetune` mantém `--output` obrigatório — ali a saída é um **arquivo**
(JSONL), sem nome óbvio por padrão, não uma pasta.

### Fixed — o aviso de contexto empurrava para configuração pior

O alerta comparava a janela servida com a do modelo por fração (menos de 25% ⇒
avisa) e sugeria aumentar `OLLAMA_CONTEXT_LENGTH`, citando o máximo do modelo.

**O critério era inválido.** Quanto contexto cabe depende da VRAM da máquina,
que o coder não conhece: o KV cache cresce linearmente com o contexto e disputa
memória com os pesos. Num modelo de janela muito grande, usá-la inteira é
inviável na maioria das placas — servir menos costuma ser dimensionamento
correto. Seguir o aviso ao pé da letra faz o modelo vazar para a RAM do sistema,
onde a CPU processa as camadas excedentes: ordens de grandeza mais lento, o
oposto do pretendido.

Caso medido que motivou a correção: servidor entregando 16.384 de 262.144
(6,25%) era o **teto viável** da placa — e o coder alertava como se fosse
defeito.

A propriedade `context_underused` deu lugar a `context_at_vendor_default`, que
não compara fração alguma: detecta a janela em **4.096**, o default de fábrica
do Ollama, herdado por quem nunca definiu a variável. Não é escolha, é ausência
de escolha — e é a única coisa afirmável sem conhecer o hardware. O nome
anterior também carregava o juízo errado: "subutilizado" pressupõe que usar mais
seria melhor.

A mensagem deixou de prescrever número: orienta a usar "o maior valor que a VRAM
comportar", explicando o custo do KV cache. Um teste garante que ela nunca cite
o máximo do modelo como alvo.

### Fixed — campanha `abstract` atribuía o texto a outro artigo, marcado OK

Rodada da Kely (face85, 65 referências): **nenhuma** das 65 chaves saiu certa,
inclusive nos 47 registros marcados OK. Havia três defeitos, cada um silencioso.

1. **O `.bib` do `--input` nunca entra na validação**, que confere cada saída
   contra o `INCLUDE BIBLIOGRAPHY` do `.synp`. Todo registro nascia com E001.
2. **O E001 traz "chaves similares", e o laço de correção as repassava ao
   modelo.** 47 de 47 trocas foram exatamente a 1ª sugestão. A chave trocada era
   válida no projeto, então o registro compilava e era marcado OK.
3. **Os avisos iam ao modelo junto com os erros.** O validador não recebe a
   ontologia, então **todo** código gera UndefinedCode, até os que existem. O
   modelo apagava as chains "para evitar erros": 269 de 347 ITEMs ficaram sem
   chain.

Correções:

- **Checagem prévia de chaves** (`assert_input_keys_in_project`): antes de
  criar a saída ou o cliente LLM, toda chave do `--input` precisa existir na
  bibliografia do projeto. Senão a campanha aborta, lista as chaves que faltam e
  diz como incluir o arquivo. Custo zero; a rodada da Kely teria parado em 1 s.
- **Guarda de identidade** (`block_assembler.foreign_bibrefs`), nos modos
  `abstract` e `dataset`: saída com `SOURCE`/`ITEM` de chave diferente da pedida
  é rejeitada com motivo explícito, sem passar pelo modelo.
- **O E001 nunca vai ao modelo** nos laços de anotação: a chave é dada pela
  campanha, não gerada. O registro falha na hora, com cabeçalho próprio.
- **Só erros vão ao modelo de correção**, nos 4 laços de `validator.py`. Os
  avisos continuam no log, no `--debug` e no bloco de falha que o pesquisador lê.

### Fixed — `bibtexparser` 2.x quebrava toda leitura de `.bib`

A 2.0 foi publicada com API nova, sem `bibtexparser.loads`. A restrição
`>=1.4`, sem teto, passou a instalá-la, e o CI falhou em todas as plataformas:
tanto o `abstract_mode` quanto o `synesis` 0.12 publicado chamam `loads`. A
dependência agora é `>=1.4,<2`. Os 3 testes da Fase B que exigem pastas em
`INCLUDE` (synesis >= 0.13) são pulados quando a versão instalada é a 0.12.

O `parse_bib_entries` do `abstract` passou a usar o `parse_bibtex` do synesis
(>= 0.13.1), que dá o mesmo resultado com a 1.x e a 2.x. Os 65 abstracts da Kely
saem idênticos nas duas versões. Com um synesis mais antigo, o coder usa a API
1.x direto. Efeito colateral bem-vindo: entradas `@online`/`@dataset`, antes
descartadas em silêncio pela 1.x, passam a ser lidas quando o synesis é o
0.13.1.

⚠ **Exige `synesis>=0.13.1`** (antes `>=0.12.0`). O coder não importa mais o
`bibtexparser` direto: o `.bib` é lido só pelo `parse_bibtex` do synesis, e a
dependência (`>=1.4,<3`, 1.x e 2.x) passa a vir de lá.

### Added — várias bibliografias e datasets no projeto

- **Todos os `.bib` declarados passam a valer.** O coder expandia o curinga de
  `INCLUDE BIBLIOGRAPHY`, mas cada arquivo sobrescrevia o anterior e só o último
  ficava. Com o `synesis` 0.13, as chaves repetidas entre arquivos viram E089.
  - Com `synesis` >= 0.13, também valem pastas (`INCLUDE BIBLIOGRAPHY
    "Sources"`), e os arquivos vão separados ao compilador.
  - Com a 0.12, os arquivos são concatenados; o coder detecta a versão.
  - `ctx["bib_contents"]` guarda cada arquivo; `ctx["bib_content"]` continua
    sendo o texto concatenado.
  - Toda chamada a `synesis.load()` usa o helper `bibliography_kwargs(ctx)`.
- **Todas as linhas `INCLUDE DATASET` passam a valer**, pela regra do
  compilador: arquivo, curinga ou pasta, restritos ao projeto. Antes só a
  primeira contava, e o caminho podia ser absoluto (o `synesis compile`
  recusava). Chave repetida entre arquivos aborta. O `--dataset` mantém o
  comportamento anterior.

---

## [0.11.0] — 2026-09-14

Uma campanha em lote deixava de dar sinal de vida enquanto rodava. O
pesquisador via silêncio por dezenas de minutos e um arquivo no fim — sem saber
se faltava muito, se algo ia mal, nem sob que condições o motor estava
operando. Esta versão torna a execução observável, do primeiro segundo ao
resumo final.

Nada foi removido nem mudou de contrato: sem configuração nova, o que já
funcionava continua igual, apenas visível.

### Added — indicador de progresso unificado (`progress.py`)

`BatchProgress` emite uma linha periódica com posição, percentual, ritmo e ETA,
e passa a ser a única implementação de progresso do coder. Antes havia **três**:
uma completa no `finetune`, uma barra TTY no `document`, e um contador em
`logger.debug` no `abstract` — que nunca aparecia, porque o nível padrão da CLI
é INFO.

```
[ 18/25 |  72.0%] · 1 falha · 2 correções · 1 fallback | 1.4 ref/min | ETA ~4min
```

- **Throttling de 5s** (`DEFAULT_MIN_INTERVAL`): uma linha por registro numa
  campanha de 2.800 é ruído. A última linha é sempre emitida.
- **Ritmo na escala legível**: `ref/s` para API rápida, `ref/min` ou `ref/h`
  para backend local — sem isso um modelo local mostraria `0.0 ref/s`.
- **Sinais de ajuste** (falhas, correções, fallbacks) aparecem **durante** a
  campanha, lidos do `TokenUsage` do cliente. Ver fallbacks subindo aos dez
  minutos é o que permite parar e corrigir o contexto; vê-los só no fim é
  tarde. Campanha limpa não exibe nenhum deles.
- **Emissão por `logger.info` em stderr**, não escrita direta no terminal: o
  stdout carrega o `.syn` no modo `plain`, `-q`/`-qq` silenciam naturalmente, e
  a saída continua legível sob `nohup`, `| tee` e CI — onde barras que
  reescrevem a linha viram lixo de escape. Por isso `_ChunkProgress`
  (`document_mode`) foi removido em favor da linha textual.

Cobertura: os **8 modos em lote** (`abstract`, `dataset`, `document`,
`ontology`, `critique`, `normalize`, `refine`, `finetune`). Nos que usam
`asyncio.gather` — que só retorna quando tudo termina — a notificação parte de
dentro de cada tarefa, preservando as assinaturas existentes e a ordem do
`gather`.

### Added — sumário final unificado (`campaign_summary`)

Fecha a campanha com o que custou, não apenas com quantos registros saíram:

```
──────────────────────────────────────────────────
  Campanha    abstract · face85
  Modelo      Qwen3.8-27B-GSQ-RCO-IQ3_S

  Referências 25 total · 23 OK (92%) · 2 falhas
  Retomadas   4 já processadas (puladas)

  Tentativas  chamadas 31 · correções 3 · fallbacks 1
  Tokens      in 412.300 · out 88.140 · cache r 310.220
  Ritmo       40.2s por ref · 88 tok/s no lote

  Tempo       16m45s
  Saída       out/
──────────────────────────────────────────────────
```

Todos os dados já eram medidos — `TokenUsage` conta chamadas, correções e
fallbacks desde versões anteriores. O que faltava era exibi-los: os sumários do
`abstract`, do `ontology` e do `finetune` eram emitidos em `logger.debug`.

- **`Tentativas`** é a linha nova em substância: `chamadas` acima do total de
  registros revela retrabalho (correções e fallbacks) que o contador de
  OK/falhas não mostra.
- **`Ritmo`** informa `tok/s no lote` — vazão agregada, não velocidade do
  modelo: com concorrência maior que 1 há gerações simultâneas. Serve para
  comparar campanhas (local vs. API), não para aferir o modelo.
- **Duração legível** (`16m45s`, não `1005.0s`) e separador de milhar pt-BR.
- **Colapso por disponibilidade**: sem cliente LLM, saem só contagem e tempo —
  nunca "desconhecido".

### Added — banner de motor e avisos de configuração (`model_facts.py`)

O incidente que motivou esta parte: uma campanha inteira rodou com o servidor
entregando **4.096 de 262.144** tokens de contexto — 1,5% da capacidade do
modelo — sem que nada dissesse isso. O dado estava a uma chamada HTTP de
distância.

```
  Modelo      Qwen3.8-27B-GSQ-RCO-IQ3_S · 26.9B parâmetros
  Servidor    Ollama (192.168.1.47) · contexto 16.384 de 262.144
  Execução    concorrência 1 · extração JSON · raciocínio desativado
```

`ModelFacts` é um registro comum preenchido por um adaptador por provedor —
**Ollama** (`/api/show`: parâmetros, quantização, janela), **Anthropic**
(`max_input_tokens`), **OpenRouter** (`context_length`), **Gemini** (rota
**nativa** `/v1beta/models/{m}`, pois a compat-OpenAI não informa a janela) e
**OpenAI**, que não expõe janela alguma. Quem exibe não conhece provedor
nenhum; campos ausentes são omitidos, nunca impressos como "desconhecido".

Três avisos passam a ser possíveis **antes** de a campanha começar:

- **Contexto subutilizado** — servidor entregando menos de um quarto da janela
  do modelo, com a variável a definir (`OLLAMA_CONTEXT_LENGTH`).
- **Concorrência inadequada** — `--concurrent > 1` contra host local: as
  chamadas disputam a mesma GPU em vez de rodarem em paralelo. O default de 5
  do modo `abstract` foi a causa de uma campanha que levou horas.
- **Prompt que não cabe** (`warn_prompt_too_large`) — o prompt é montado
  localmente, então o excesso é detectável **antes** de a chamada ser paga; até
  aqui só aparecia como erro 400 depois do gasto.

**Metadado nunca derruba a campanha**: timeout de 3s, e qualquer falha degrada
para o registro mínimo. A leitura da janela no Ollama é por **sufixo**
(`*.context_length`), porque a chave é prefixada pela arquitetura
(`qwen35.`, `llama.`) e varia por modelo.

### Changed

- `runtime_banner()` aceita `concurrent=` e emite o bloco de motor no lugar da
  linha `Motor: backend/modelo`. A dica de atualizar `anthropic>=0.77.1`
  em texto-livre foi preservada.
- Sumários deixaram de ser emitidos por logger nos modos que já os **retornam**
  — a CLI os imprime com `click.echo`, e logar também os mostrava duas vezes.
  Regressão detectada em execução real e coberta por teste.
- `dataset_mode` passou a emitir o banner de motor (era o único modo em lote
  sem ele) e a contar **conclusões** em vez da posição na lista: com
  concorrência as tarefas terminam fora de ordem, e o número saltava.

### Tests

Suíte de **731 → 790**. Novos: `tests/test_progress.py` (16),
`tests/test_model_facts.py` (18) e casos em `tests/test_runtime_info.py`.
Cobrem throttling, plurais concordando com a contagem, degradação sem cliente
LLM, leitura de chave por sufixo entre arquiteturas, detecção de host privado,
e a garantia de que um cliente `MagicMock` — como os modos são testados — não
derruba nem o progresso nem o sumário.

---

## [0.10.0] — 2026-08-20

Acompanha a canonização de `ORDERED` no compilador (synesis 0.12.0), corrige o
idioma de `TOPIC` e remove dois bloqueios de campanha longa.

⚠ **Exige `synesis>=0.12.0`** (antes `>=0.10.0`). O coder passa a gerar o
índice em campos `ORDERED`, forma que só o compilador 0.12.0 aceita — com uma
versão anterior o par ficaria incoerente sem aviso.

### Changed — `ORDERED` passa a ser gerado como índice

O compilador canonizou `ORDERED`: o dado gravado é o **índice**, e escrever o
rótulo virou erro `E088`. O coder gerava justamente o rótulo — no corpus face85,
184 dos 210 blocos —, então produzia arquivos que o compilador agora rejeita.

- **Schema restringe `ORDERED` aos índices** (`schema_builder`). `_enum_values`
  servia a `ORDERED` e `ENUMERATED` devolvendo sempre `v.label`; agora
  `ORDERED` deriva do índice e `ENUMERATED` mantém os rótulos, já que não tem
  ordem nem índice. Sem valores declarados, `ORDERED` degrada para
  `{"type": "integer"}`.

  A restrição é expressa como **faixa** (`type: integer` + `minimum`/`maximum`)
  quando os índices são contíguos, e como `enum` quando há lacuna na sequência
  — aí a faixa admitiria um índice que o template não declara.

  A faixa não é preferência estética: o **Gemini recusa com HTTP 400 qualquer
  `enum` de valores numéricos**, com ou sem `type: integer`, sob a mensagem
  enganosa `schema at top-level requires unspecified property '<campo>'`, que
  não menciona o enum. Enum de strings passa; de inteiros, não. Medido em
  produção contra `google/gemini-3.7-flash`, onde cada recusa derrubava a
  chamada para texto livre — descartando justamente as garantias do schema.
  Verificado depois em `gemini-3.7-flash`, `gpt-5.6-luna` e
  `claude-sonnet-4.5`: os três aceitam a faixa e devolvem inteiro.

- **O saneamento para a Anthropic passa a preservar a restrição**
  (`llm_client._sanitize_schema_for_anthropic`). A Anthropic não suporta
  `minimum`/`maximum`, que eram simplesmente removidos — com a faixa, um campo
  `ORDERED` chegaria como `{"type": "integer"}` puro e o modelo poderia
  devolver qualquer inteiro. Agora uma faixa fechada de inteiros é reconstruída
  como `enum` (formato que a Anthropic aceita) antes do descarte, inclusive na
  forma nullable dos campos OPTIONAL. Faixas abertas ou muito grandes
  continuam sendo reduzidas a `{"type": "integer"}`.

  O mesmo vale para campos `SCALE`, que também perdiam os limites nesse
  caminho.

- **Prompt de texto livre passa a fixar a forma** (`prompt_builder`). A
  instrução dizia apenas *"Choose one of the ordered allowed values"* e a lista
  saía como `11: Econômico` — os dois lados com o mesmo peso, e o modelo
  escolhia qualquer um. Agora a instrução exige o número e a lista dá saliência
  ao índice, com o rótulo como glosa: `11  (Econômico) — custos, mercados`.

- **Assembler resolve rótulo→índice** (`block_assembler._render_ordered`).
  Defesa independente do backend, no mesmo espírito de `_render_code` e
  `_render_chains`: um provedor que ignore o `enum` — ou o caminho de texto
  livre — ainda pode devolver o rótulo, e a resolução é determinística
  (tolerante a caixa e acento, via `normalize_label` do compilador). Valor não
  resolvível é emitido como veio, para o compilador reportar.

  Verificado de ponta a ponta: 210 blocos gerados com o **rótulo na entrada**
  saem todos como `aspect: 11` e o projeto compila sem erros.

### Fixed — `choices: null` do provedor virava "backend não suporta schema"

- **Falha transitória custava as garantias do schema.** Quando um agregador
  (OpenRouter) repassa uma recusa do provedor final dentro de um `200 OK` com
  `choices: null`, o acesso `response.choices[0]` estourava um `TypeError` cru:

  ```
  [WARN] Caminho JSON (async) falhou na chamada ao backend
         ('NoneType' object is not subscriptable) — caindo para texto livre.
  ```

  O chamador tratava isso como "este backend não suporta schema" e desistia do
  caminho JSON — diagnóstico errado para um problema de infraestrutura que não
  é do schema nem do modelo.

  Agora a condição tem tipo próprio (`EmptyProviderResponse`), reporta o erro do
  provedor quando ele vem no payload, e **é repetida uma vez** antes de desistir
  — mesmo tratamento que o JSON malformado já recebia. Aplicado aos caminhos
  síncrono e assíncrono.

### Fixed — ontologia desatualizada impedia a própria regeneração

- **`ontology` abortava por causa do `.syno` que ia substituir.** O modo
  carregava a ontologia existente sempre (`load_ontology=True`), então um
  arquivo escrito sob regras anteriores — por exemplo `ORDERED` com rótulo,
  hoje erro `E088` — derrubava a carga do projeto e impedia justamente a
  regeneração que o corrigiria:

  ```
  $ synesis-coder ontology --project face85.synp --output face85_rev.syno
  Erro: Erro ao compilar projeto 'face85.synp':
  [!] `aspect: Econômico` — em ORDERED grave o índice (11); o rótulo é só exibição
  ```

  Fora de `--update` o `.syno` é **integralmente regerado**, e a ontologia
  antiga não é lida para nada: `ontology_index` só é consultado no ramo de
  `--update`, para pular códigos já definidos. A carga passa a ser condicional
  (`load_ontology=update`), e anotações `.syn` desatualizadas passam a ser
  toleradas — o modo lê delas apenas os códigos e o contexto semântico. Mesmo
  raciocínio que o caminho `--prompt-only` já adotava.

- **`--update` continua exigindo uma ontologia válida**, agora dizendo por quê.
  Ali o arquivo atual é preservado e as novas entradas são anexadas a ele, de
  modo que anexar a um arquivo inválido só produziria um arquivo inválido
  maior. A mensagem preserva o diagnóstico original e indica a saída:

  ```
  A ontologia existente não compila, e `--update` preserva o arquivo atual
  para anexar as novas entradas.
  Corrija os erros acima, ou rode SEM `--update` para regenerar todas as
  entradas do zero.
  ```

### Fixed — `TOPIC` ignorava `SYNESIS_CODER_LANGUAGE`

- **A instrução de idioma não citava `TOPIC`.** O texto restringia o escopo a
  "free-text values (MEMO, TEXT)", e `FieldType.TOPIC` é tipo distinto de
  `TEXT` — sem menção explícita, o modelo aplicava seu default (inglês) mesmo
  com `SYNESIS_CODER_LANGUAGE=pt-BR`. No corpus face85 isso produziu 63 tópicos
  em inglês enquanto os conceitos de `chain`, que têm regra própria, saíam em
  português.

  `TOPIC` foi incluído nos **6 sites** da instrução, que cobrem ontology,
  abstract, document e dataset — o defeito não era exclusivo do modo ontology,
  apenas invisível nos demais por ausência de campo `TOPIC` no template.

  `ENUMERATED`/`ORDERED` ficam deliberadamente de fora: seus valores são
  fixados pelo template e traduzi-los quebraria a validação.

---

## [0.9.0] — 2026-08-18

Robustez para campanhas longas (milhares de registros) e revisão calibrada.

Motivada por duas frentes de estudo com medição sobre corpus real: a lacuna de
escopo e calibração do modo `critique`, e a integridade da saída do modo
`abstract` em processamento de larga escala.

### Fixed — perda de dados no modo `abstract` (crítico)

- **Um único timeout abortava a campanha inteira.** No caminho de exceção do
  LLM, o `.syn` gravado continha **apenas comentários** — e um `.syn` só de
  comentários não é parseável. Como cada batch recarrega o projeto com glob de
  `annotations/*.syn`, o batch seguinte levantava `SynesisSyntaxError` e a
  execução morria. O bloco de falha agora traz um `SOURCE` sintaticamente
  válido, com sentinelas compatíveis com o TIPO de cada campo obrigatório
  (texto livre em `ENUMERATED` produziria `InvalidEnumeratedValue`).
  `tolerate_annotation_errors` não cobria o caso: a exceção é de *parse*,
  anterior à tolerância.
- **A recarga de projeto entre batches virou tolerante a falha**, seguindo com
  o contexto anterior. Um `.syn` malformado no diretório de saída — de edição
  manual ou de outra ferramenta — não derruba mais horas de trabalho.
- **O modo arquivo único truncava a saída a cada batch.** `annotations.syn` era
  reescrito com os registros *do batch corrente*: numa campanha de 2.800
  referências com `--batch-size 25` restariam **25 anotações**, e o resumo
  reportaria "2.800 OK". Os blocos passam a acumular entre batches.
- **Escrita agora é atômica** (`safe_write_output`, tmp + `os.replace`) em todos
  os modos. Antes, `Path.write_text` podia deixar arquivo truncado numa
  interrupção. Medido: reescrever o arquivo inteiro a cada batch custa o mesmo
  que append (0,17 s em 112 batches), com garantia mais forte.
- **Ordem de saída determinística.** As tarefas concluíam fora de ordem
  (`as_completed`), então os blocos apareciam embaralhados e o arquivo variava
  entre execuções. A gravação passa a seguir a ordem do `.bib`.
- **Metadados do `.synr` deixaram de virar valor de campo.** `_META_TAGS` não
  incluía `model`, `timestamp` nem `threshold`: um template com campo homônimo
  receberia o cabeçalho da revisão como correção.

### Fixed — perda silenciosa de dados no `incorporate`

- **Correções de `chain` colidiam e destruíam anotações.** Quando várias chains
  compartilham o nó-fonte — padrão comum de `APPLIES` —, o casamento por raiz
  não as distingue: a correção era aplicada à **primeira** ocorrência,
  apagando um valor que ela não endereçava enquanto o alvo real sobrevivia,
  e o relatório informava `changed=2` para uma linha alterada. Agora linhas
  consumidas são marcadas, e casamento ambíguo é **rejeitado** em vez de
  adivinhado. Sobre o corpus face85: 25 correções perigosas rejeitadas (15%),
  nenhuma chain perdida.
- **Correções byte-idênticas** para o mesmo campo são descartadas (rascunho do
  modelo, não duas correções legítimas).
- **Primitiva de remoção**: `# $chain: none` / `(none)` remove a ocorrência em
  vez de gravar a string literal `none` como valor.

### Added — campanhas longas (`abstract`)

- **`--resume`** — pula referências já anotadas com sucesso. O estado vem dos
  próprios `.syn`, não de um manifesto: um arquivo de progresso seria uma
  segunda fonte de verdade capaz de divergir do disco. Exige `SOURCE` **e**
  ao menos um `ITEM` **e** ausência da marca de falha — sem a terceira
  condição, um registro que falhou por zero ITEMs seria confundido com
  trabalho pronto.
- **`--split-every N`** — grava N referências por arquivo
  (`annotations_0001.syn`, …). O índice deriva da **posição global** do
  registro, o que mantém o mapeamento estável sob `--resume`. Corte apenas em
  fronteira de registro. Mutuamente exclusivo com `--per-reference`, validado
  antes de qualquer chamada de API.
- **`--overwrite` / `--backup`** — o comando não os tinha, ao contrário de
  `ontology`, `document` e `incorporate`. Verificados **uma vez**, antes de
  gastar API.
- **`--cooldown`** (`auto` | segundos | `0`).

### Changed — pausa entre batches proporcional ao trabalho

A fórmula usava o tempo **acumulado desde o início da execução**, saturando o
teto de 30 s por volta do 5º batch e permanecendo lá. Numa campanha de 112
batches isso custava ~55 min de `sleep`, sem relação com pressão de rate limit
— que depende da taxa recente de requisições, não de há quanto tempo o processo
roda. A pausa passa a ser proporcional à duração do **batch corrente**:
**~43 min economizados** em 2.800 registros.

### Added — `anchor`, verificação sem LLM

Novo comando que confere se o trecho de cada ITEM ocorre de fato na fonte.
Determinístico e gratuito. Complementa o compilador, que já valida enums,
faixas, `REQUIRED`, `BUNDLE` e relações de chain, mas não a ancoragem do
trecho — a única classe da proposta original que ele não cobria.

Ancoragem **factual**, não literalidade byte-a-byte: normaliza aspas
tipográficas, espaçamento, travessões, caixa e escapes LaTeX (`BM\&FBOVESPA`).
Sobre o face85 encontrou 4 defeitos reais em 108 ITEMs — três originados de
sujeira de PDF que o extrator limpou em silêncio.

### Changed — modo `critique` reescrito

- **Escopo do trecho.** O crítico recebia o abstract **inteiro** como fonte,
  nunca o recorte que o ITEM anota — logo julgava cada ITEM contra o artigo
  completo. O campo `text` passa a ser o `<target>`, com o abstract como janela
  de ±300 caracteres ao redor. Medido: **−45,8% de tokens** e 92,6% de
  ancoragem. Acompanha o índice `ITEM n de N` por bibref.
- **Regra de deferência.** Sem contrapeso, o modelo era recompensado por
  encontrar problemas: 78 revisões em 108 ITEMs. A régua instrui a atribuir
  `none` quando o template **admite** a anotação sob leitura razoável, e a não
  exigir precisão que as guidelines não pedem. Efeito isolado medido:
  concordância **0,306 → 0,463**, 5,6× o ganho do escopo.
- **Taxonomia universal de `reason`.** As cinco categorias anteriores chegavam
  ao modelo como nomes crus, sem definição, e duas concentravam 73% das
  ocorrências; `anchor_missing` cobria seis defeitos não relacionados. Sete
  categorias novas — `unsupported`, `overstated`, `inverted`, `granularity`,
  `infidelity`, `incomplete`, `none` — definidas pela **relação** entre
  anotação e fonte, sem citar nome de campo. A aplicabilidade é **derivada do
  template**: num template sem `CHAIN`, `inverted` e `granularity` não são
  emitidas. Validado em três templates estruturalmente distintos.
- **`reason` é validado contra o enum.** Antes qualquer string passava com
  default silencioso.
- **Aviso de calibração** quando a concordância fica abaixo de 0,70 — sinal de
  revisor descalibrado ou limiar baixo, não necessariamente de anotação ruim.

### Changed — vocabulário do `.synr` (formato 2)

O cabeçalho falava a língua da auditoria (`suspicion`, `flagged`, `threshold`),
inadequada a pesquisa qualitativa, cuja prática de referência é revisão por
pares. Precisava anexar `.formula` e `.description` a cada métrica para ser
legível — sintoma de que o nome não comunicava.

| formato 1 | formato 2 |
|---|---|
| `phase: critique` | `phase: review` |
| `suspicion_score` | `divergence` |
| `reason_detail` | `comment` |
| `threshold: 0.2` | `sensitivity: standard` |
| `metrics.items_flagged` | `metrics.items_to_review` |
| `metrics.suspicion_rate: 0.722` | `metrics.agreement: 0.278` |

A inversão para `agreement` alinha a métrica à direção em que o pesquisador
pensa — quer maximizar — e usa a mesma escala já adotada nos estudos para
comparação com padrão ouro, dispensando a nota explicativa.

`--sensitivity lenient|standard|strict` substitui o número mágico;
`--threshold` segue aceito como forma legada. **`.synr` do formato 1 continuam
legíveis** por `refine` e `incorporate`.

### Changed — ajuda da CLI

Reorganizada segundo o modelo do compilador: copyright, URL e licença no
cabeçalho, e comandos agrupados por **finalidade do pesquisador** (anotar um
corpus, construir a ontologia, revisar anotações, verificar sem LLM, dados de
treino) em vez de por estágio interno do pipeline.

### Internal

- `revision_vocab.py` e `critique_taxonomy.py` como fontes únicas. `_META_TAGS`
  e `_CRITIQUE_META_TAGS` eram duas listas literais duplicadas dos mesmos
  nomes, sem nada que as mantivesse sincronizadas — renomear com a duplicação
  de pé teria reintroduzido o defeito.
- `_build_critique_source` separada de `_get_source_text`: o `refine` consome a
  segunda para **re-extração** e precisa do texto integral; marcadores
  `<target>` vazariam para um prompt onde não fazem sentido.
- Suíte: 695 testes (era 557).

---

## [0.8.0] — 2026-08-11

Primeira publicação no PyPI.

### Security — CI e publicação

- **Todas as GitHub Actions pinadas por SHA de commit** (`.github/workflows/ci.yml`).
  As entradas `uses:` referenciavam tags mutáveis (`@v4`, `@v5`,
  `@release/v1`), então uma release comprometida ou re-taggeada rodaria no CI
  sem qualquer alteração neste repositório. Alinha com `synesis`,
  `synesis-lsp` e `synesis-graph`, que já pinavam por SHA. Cada SHA foi
  verificado contra a API do GitHub antes de ser aplicado.
- **Novo job `security`**, espelhando os outros pacotes Python do ecossistema —
  era o único dos quatro sem ele:
  - `pip-audit` sobre as dependências de runtime declaradas no
    `pyproject.toml`. Não instala o próprio pacote nem os extras `[dev]`, para
    que a auditoria seja determinística e não falhe por CVE em ferramenta de
    build.
  - Varredura de segredos com Gitleaks sobre o histórico completo
    (`fetch-depth: 0`).
  - O runner da auditoria é fixado em Python 3.11 porque o passo lê o
    `pyproject.toml` com `tomllib` (stdlib só a partir do 3.11). É a versão do
    RUNNER, não o piso do pacote: `requires-python = ">=3.10"` continua valendo
    e a matriz de testes segue cobrindo 3.10.
- **`on.push` não disparava em tags.** Faltava `tags: [ 'v*' ]`, então
  `git push origin v0.8.0` nunca acionaria o workflow — e portanto nunca
  publicaria. Sem isso toda a automação de release seria inerte.
- **Scripts órfãos removidos do controle de versão** — `interview_processor.py`,
  `abstract_processor10.py`, `semantic_memory_builder.py` e
  `topic_processor.py` (protótipos anteriores ao pacote, ~160 KB) viviam na
  raiz, rastreados desde o commit inicial. Já constavam do `.gitignore` sob
  "Sample codes", mas `.gitignore` não desrastreia o que já está rastreado.
  Nenhum era importado pelo pacote, pelos testes ou pela documentação.

### Fixed — `_get_model_output_cap` quebrava com client mockado

- **10 testes falhavam com `TypeError` fora do ambiente de desenvolvimento**
  (`llm_client.py`). `getattr(model_info, "max_tokens", 0)` num `MagicMock`
  devolve **outro MagicMock**, não o default `0` — então o `cap > 0` seguinte
  comparava MagicMock com int e estourava.
  - Invisível localmente: só aparece quando o client é mockado *e* o corpus de
    fixtures está ausente, combinação que só ocorria no CI.
  - O helper `_int_attr()` já existia exatamente para isto (checa o tipo em vez
    de confiar no default do `getattr`) e era usado em 4 pontos — menos neste.
    Agora também aqui.

### Fixed — suíte dependia de caminho absoluto da máquina de desenvolvimento

- **9 dos 12 jobs de teste falhavam no CI.** Doze arquivos de teste fixavam
  `d:/GitHub/case-studies` — um caminho absoluto que não existe em runner
  algum. A suíte passava localmente e falhava em todas as plataformas.
  - Não era regressão: o CI nunca havia executado a suíte de verdade, porque
    o passo antigo tolerava o exit code 5 do pytest (corrigido nesta mesma
    versão). Ao passar a executar, o defeito latente apareceu.
  - `tests/conftest.py` passa a resolver o corpus por `SYNESIS_CASE_STUDIES`,
    com o caminho antigo como default — comportamento local inalterado.
    Ausente o diretório, os testes que dependem dele são **pulados**, não
    falham.
  - A detecção lê o atributo `CASES_DIR`/`_PROJECT` do módulo em vez de manter
    uma lista de arquivos no conftest, para continuar correta quando um teste
    novo passar a depender do corpus.
  - Verificado apontando `SYNESIS_CASE_STUDIES` para um caminho inexistente:
    **272 passed, 272 skipped, 0 failed** (antes: 9 jobs vermelhos). Com o
    corpus presente: 544 passed, inalterado.

### Fixed — guarda dos testes de integração era inerte

- **O `skipif` que protegia os testes de chamada real de API nunca disparava.**
  Os módulos definiam `HAS_API_KEY = bool(os.environ.get("ANTHROPIC_API_KEY"))`
  no nível do módulo — avaliado no **import**, poucas linhas depois de
  `load_dotenv()`. Em qualquer máquina com `.env` (todo ambiente de dev) o valor
  era sempre `True` e o `skipif` era código morto. A única proteção efetiva era
  o marker `integration`, deselecionado por `addopts`.
  - O sintoma inverso também existia: **sem** chave, esses testes não pulavam —
    falhavam adiante com `OSError: ANTHROPIC_API_KEY não encontrada`, vindo de
    dentro do client. Medido: `pytest -m integration` sem chave dava
    **5 failed em 61s**; agora dá **14 skipped em 0,7s**.
  - Novo `tests/conftest.py` com `pytest_collection_modifyitems`, que roda
    **depois** de todos os imports e portanto lê o ambiente já com o `.env`
    aplicado. Uma única guarda cobre os quatro módulos de integração e não
    depende de ordem de import.
  - Cobre também `test_ontology_mode.py`, cujos 3 testes de integração não
    tinham guarda de credencial alguma — só o marker.
  - `HAS_API_KEY` e o `skipif` removidos dos três módulos (e o import `os` que
    ficou órfão). O marker `integration` é preservado: a defesa em profundidade
    passa a ser `addopts` + comando explícito no CI + ausência de credencial no
    CI + esta guarda.

### Added — GitHub Release automática

- O job `publish` passa a criar a **GitHub Release** ao publicar no PyPI,
  extraindo o corpo da seção `## [X.Y.Z]` correspondente deste arquivo — sem
  duplicar o texto à mão. Antes, uma tag publicava no PyPI e deixava a aba
  Releases desatualizada.
  - Exige `permissions: contents: write` além do `id-token: write` do OIDC.
  - A extração falha explicitamente (`::error::` + `exit 1`) quando a versão
    não tem seção no CHANGELOG, em vez de criar uma Release vazia em silêncio.
  - `softprops/action-gh-release` pinada por SHA, como as demais.
  - Processo documentado em `RELEASING.md` (novo), no `synesis-graph`.

### Added — contrato de empacotamento (pré-PyPI)

- **`tests/test_packaging.py`** (9 testes) — constrói o sdist de verdade e
  inspeciona o `PKG-INFO` gerado, em vez de confiar no que o `pyproject.toml`
  declara. Publicar no PyPI é irreversível: o nome fica reservado para sempre e
  uma versão enviada nunca pode ser sobrescrita.
  - Licença: `License-Expression` PEP 639 correta, **ausência** do campo
    obsoleto `License:`, e ambos os arquivos (`LICENSE`, `LICENSE.exception`)
    declarados **e** empacotados — a exceção só vale se o arquivo dela viajar
    junto.
  - Conteúdo: nenhum `config.toml` (carrega chave real), `.db`, `.env` ou
    `.vsix` no artefato; e nenhum dos quatro scripts órfãos removidos acima.
  - Consistência: versão do sdist, do `CITATION.cff` e deste arquivo conferidas
    contra o `pyproject.toml` — o CFF defasado já aconteceu duas vezes no
    ecossistema.
  - Verificado por mutação: trocando a licença pela sintaxe legada
    `{text = "..."}`, 7 dos 9 falham. `twine check` **passa** nesse cenário — é
    por isso que ele não basta.

### Fixed — metadados de publicação

- **`pyproject.toml` não declarava `authors`** — o pacote seria publicado sem
  creditar o autor. Adicionados também `description`, `readme`, `keywords`,
  `classifiers` e `[project.urls]`, todos ausentes.
- **`CITATION.cff` citava a obra errada** — `title` trazia *"Synesis: A DSL
  compiler for knowledge engineering"*, o título do compilador, então quem
  citasse o synesis-coder creditaria o pacote errado. (O mesmo título copiado
  está no `synesis-lsp` — vale corrigir lá também.)

### Fixed — documentação

- **Matriz de compatibilidade do README desatualizada em todas as linhas:**
  `synesis 0.5.5` (real: 0.11.0), `synesis-coder 0.7.3` (0.8.0), `synesis-lsp
  0.15.4` (0.22.0), `synesis-graph 0.2.0` (0.5.0), e o constraint listado como
  `≥0.5.5` quando os três consumidores exigem `>=0.10.0`. A seção Requirements
  repetia o mesmo `≥ 0.5.5`.
- **O subcomando `dataset` não era documentado** no README, embora exposto na
  CLI e descrito abaixo nesta mesma versão. Seção adicionada com as opções
  reais lidas do `--help`. `dataset_mode.py` e `prompt_dump.py` também faltavam
  na árvore de arquivos.
- **Duas variáveis de ambiente lidas em runtime não constavam do README:**
  `SYNESIS_CODER_MAX_TOKENS` (`llm_client.py`) e `SYNESIS_CODER_LANGUAGE`
  (`project_loader.py`).

### Fixed — CI

- **CI reportava verde com zero testes executados.** O passo de testes
  tolerava o exit code 5 do pytest (`no tests collected`) como sucesso:

  ```
  python -c "... sys.exit(0 if code == 5 else code)"      # antes
  pytest -m "not integration" --cov=synesis_coder ...     # agora
  ```

  Não era hipotético: o mesmo padrão mascarou uma quebra real no
  `synesis-lsp`, onde um `jsonschema` desatualizado fazia `test_contract.py`
  falhar no import, abortando a coleta da suíte inteira enquanto o CI seguia
  verde. Corrigido em `synesis`, `synesis-lsp`, `synesis-graph` e
  `synesis-coder`. O filtro `-m "not integration"` foi preservado.

- **`ruff check synesis_coder/` falhava** por blocos de import fora de ordem em
  `modes/abstract_mode.py`, `modes/dataset_mode.py` e `modes/document_mode.py`.
  Como o ruff é bloqueante no CI, isso sozinho quebrava o pipeline. Suíte
  reverificada após a correção: 505 passaram, 14 deselecionados.

### Fixed

- **Campos SOURCE não recebiam os valores permitidos no prompt**
  (`prompt_builder.py`) — `_build_source_fields_section` montava a instrução com
  `guidelines or description or genérica`, **sem** chamar `_field_instruction`.
  Os escopos ITEM e ONTOLOGY chamavam. Consequência: um `ENUMERATED` em SOURCE
  chegava ao modelo sem a lista de valores, um `SCALE` sem a faixa, um `CHAIN`
  sem as RELATIONS.
  - **Medido no face85** (FACE/UFMG, ~2.500 abstracts): a GUIDELINE de
    `knowledge_area` diz *"O valor deve ser exatamente uma das opções acima"* —
    e nenhuma opção era enviada. No caminho JSON o `enum` do schema ainda
    restringia a saída; no caminho de **texto livre** não havia defesa alguma.
    Coerente com os valores inválidos encontrados no `.syn` do projeto
    (`Business_Administration`, `Not_Specified`, ambos fora dos 8 valores).
  - As **descrições** dos valores (`Administração — Teoria organizacional,
    pesquisa operacional…`) nunca chegavam ao modelo por via alguma: o `enum`
    do schema carrega apenas os labels. São elas que desambiguam a escolha.
  - `_field_instruction` ganha o parâmetro `fallback`, e SOURCE passa o seu
    genérico **por nome** (`_generic_source_instruction`). Sem isso, adotar o
    genérico por tipo degradaria campos de metadado documental — `description`
    cairia de *"Describe the study objective and scope"* para *"Provide relevant
    descriptive text"*. Há teste de regressão para exatamente esse ponto.
- **Resposta não-JSON não era re-tentada nem contabilizada** (`llm_client.py`) —
  `call_json`/`call_json_async` devolviam `None` quando `_parse_json_response`
  falhava, sem re-tentar **e sem incrementar `schema_fallbacks`**. O registro
  saía em texto livre, sem as restrições do schema, e nada no pipeline
  registrava a degradação — nem o aviso de fim de execução, que lê esse mesmo
  contador.
  - Verificado antes da correção: resposta `"isto nao e json"` →
    `retorno=None`, `schema_fallbacks=0`, `api_calls=0`.
  - Dos gatilhos de fallback, apenas `TokenBudgetExhausted` re-tentava. Erro do
    backend (400/rede) segue sem retry — repetir não ajuda —, mas já
    contabilizava.
  - Agora: **1 re-tentativa** com `temperature=0.2`. A geração roda em `0.0`;
    repetir com o mesmo valor tende a reproduzir a mesma saída malformada — é a
    lógica de `validator.CORRECTION_TEMPERATURES`. Retry bem-sucedido **não**
    conta como fallback (o schema foi preservado); só a desistência conta.
    Caminho feliz inalterado: uma chamada, custo zero.
- **Envelope JSON com forma errada caía em silêncio** (`abstract_mode.py`) — um
  dict sem as chaves `source`/`items` fazia o modo cair para texto livre sem
  registro algum: `call_json` já havia devolvido um dict (logo, não contabilizou
  fallback) e o bloco resultante saía válido e marcado OK. Agora emite WARNING
  **nomeando o bibref** e as chaves recebidas, e contabiliza o fallback.
- **A indentação do bloco deixa de depender do modelo** (`block_assembler.py`,
  `validator.py`) — a moldura do bloco é FORMA, não conteúdo. No caminho JSON o
  `_assemble_block` já emitia `_INDENT` por construção; o caminho de texto
  livre entregava o que o LLM digitasse. Novo `normalize_indentation()`
  reescreve a indentação para a forma canônica (abertura/`END` na coluna 0,
  campos com 4 espaços), encadeado em `_strip_markdown_fences` — o ponto de
  passagem obrigatório de todo texto que chega ao validador (12 sítios), o que
  torna a garantia universal sem tocar em cada laço.
  - **Medido em produção** (`inclusionai/ling-2.6-flash`): um registro emitiu o
    SOURCE sem indentação alguma, o parser LALR rejeitou com `Token inesperado
    TEXT_LINE`, as 3 correções falharam e o registro foi **perdido**. Outro usou
    2 espaços. Reprocessando o arquivo real: **PARSE FAIL → compila com 0
    erros**, 15 ITEMs recuperados.
  - Deliberadamente mínima: não altera valores, preserva linhas em branco e
    texto fora de blocos (`# ERRO`), e é idempotente.
- **Loop degenerativo do modelo gerava ITEMs duplicados sem detecção**
  (`block_assembler.py`, `dataset_mode.py`, `abstract_mode.py`) — modelos fracos
  re-emitem o mesmo ITEM até esgotar o orçamento. Medido: **121 ITEMs para 22
  únicos** num registro, com um `criterio` repetido 88 vezes. Nada barrava:
  ITEMs repetidos são sintaticamente válidos (um código PODE reaparecer em
  trechos distintos), o compilador aceita, o schema não limita contagem e a
  guarda de idempotência só rejeita PERDA. Novo `dedupe_item_blocks()`,
  determinístico por texto do bloco (espaços colapsados) — dois ITEMs com o
  mesmo `criterio` mas trechos diferentes são preservados. O `document_mode` já
  tinha dedup para o caso análogo de chunks; abstract/dataset não tinham.
  Reprocessando o arquivo real: **121 → 22 ITEMs, 99 duplicatas removidas**.
- **Registro sem nenhuma anotação era reportado como OK**
  (`dataset_mode.py`, `abstract_mode.py`) — `validate_and_fix` garante SINTAXE,
  não COBERTURA. Um `.syn` com SOURCE e zero ITEMs é válido: `ok=True` voltava,
  o arquivo era gravado e o resumo contava como sucesso. Em lote grande isso é
  invisível — o operador vê "N OK" sem saber que k registros saíram vazios.
  Agora `count_item_blocks() == 0` rebaixa para falha, com log em ERROR e status
  `SEM ITEMs` distinto de `FALHA NA VALIDAÇÃO`.
  - Testes: `tests/test_output_normalization.py` (novo, 18 casos) — indentação
    (incluindo os dois casos reais), idempotência, preservação de valores e de
    texto fora de blocos, dedup (incluindo a forma real 22/121) e contagem.
    Suíte: 487 → 505 passed.

- **Caminho JSON caía para texto livre em silêncio quando o raciocínio esgotava
  o orçamento de tokens** (`llm_client.py`) — modelos de raciocínio podem pensar
  por conta própria mesmo com `thinking=False` no payload (o coder não controla
  isso). Quando o raciocínio consumia todo o `max_tokens`, a resposta chegava
  com `stop_reason="max_tokens"` e só blocos de thinking; o `RuntimeError`
  genérico era capturado por `call_json`, logado em WARNING e convertido em
  `None` — "caia para texto livre". O registro saía válido e marcado OK, sem
  nada indicando que perdera enum/minimum/maximum/additionalProperties.
  - Nova exceção tipada `TokenBudgetExhausted` distingue a condição operacional
    (orçamento insuficiente, corrigível) da limitação de backend (schema não
    suportado) — que exigem ações opostas e antes se confundiam no mesmo log.
  - **Retry automático** com o dobro do orçamento (`_retry_max_tokens`, teto de
    64.000) antes de desistir. Os tokens da primeira tentativa já foram pagos;
    refazer em texto livre pagaria de novo sem recuperar as garantias.
  - `_call_sync_inner` ganha `force_max_tokens=`, que **vence
    `SYNESIS_CODER_MAX_TOKENS`** — sem isso o retry repetiria o mesmo orçamento
    que acabou de estourar (o env var vencia tudo na precedência anterior),
    tornando a correção inerte exatamente no cenário de produção que a motivou.
  - Desistência definitiva agora loga em **ERROR** (não WARNING), nomeando as
    garantias perdidas e a variável a ajustar.
- **Fallbacks de schema eram invisíveis** (`token_usage.py`, `llm_client.py`) —
  em lote, alguns registros rodavam com schema e outros sem, e a diferença não
  aparecia em lugar nenhum. Novo contador `schema_fallbacks` +
  `record_schema_fallback()`, exibido em `summary_line()` só quando não-zero.
- **O loop de correção podia truncar o arquivo** (`validator.py`) — caso
  documentado em produção: 19 ITEMs → 1, com perda do bloco SOURCE. Como a saída
  seguia sintaticamente válida, nada detectava a mutilação. Nova guarda
  `_accept_fix()` rejeita correções que **perdem** blocos (menos ITEMs, ou
  SOURCE que existia e sumiu) e mantém a versão anterior, logando o motivo.
  Deliberadamente conservadora: contagem igual ou maior passa, porque dividir um
  ITEM malformado em dois é resultado legítimo. Aplicada nos 4 pontos de
  reatribuição de `output` (item e annotation, ambos os laços).
- **`cache_control` era descartado para Anthropic via OpenRouter**
  (`_translate_messages_openai`) — a maioria dos provedores OpenAI-compatíveis
  faz caching automático por prefixo, mas Anthropic e Qwen exigem breakpoints
  explícitos. Sem eles, o system prompt (grande e estável) era reprocessado a
  preço cheio em toda chamada. `_provider_requires_explicit_cache()` detecta
  pelo prefixo do ID (`anthropic/`, `qwen/`) e emite o content-block com
  `cache_control`; os demais seguem como string simples.
  - Testes: `tests/test_json_path_and_guards.py` (novo, 25 casos) cobrindo os
    quatro defeitos — exceção tipada vs. genérica, retry e teto, precedência
    sobre o env var, contabilização, guarda de idempotência (incluindo o caso
    real de truncagem) e detecção de provedor. Suíte: 462 → 487 passed.

- **O loop de correção descartava o system prompt (GUIDELINES)** (`llm_client.py`,
  `validator.py`) — `fix()`/`fix_async()` montavam a chamada de correção como uma
  única mensagem `role: "user"` (bloco anterior + diagnóstico + "conserte"), sem
  nenhuma mensagem `system`. Como o branch Anthropic só anexa `system` quando
  `system_blocks` é não-vazio, e o branch OpenAI apenas repassa as mensagens, a
  correção ia à API **sem as GUIDELINES do template** — réguas de score,
  proibições de domínio, regras de multiplicidade e `code_index`.
  - **O efeito era cumulativo:** `validate_and_fix[_async]` reatribui `output` a
    cada iteração (até 3, com temperatura escalando 0.0→0.2→0.5), então cada
    rodada corrigia um artefato já produzido sem as regras, também sem as regras.
    Isso explica a degradação progressiva observada em produção.
  - **Agnóstico de modelo:** diferente dos defeitos que um modelo forte mascara,
    aqui a instrução literalmente não estava na chamada — nenhum modelo podia
    obedecer uma régua que não recebeu.
  - Correção: `_build_fix_messages()` (novo) insere o system como PRIMEIRA
    mensagem, marcada `cache: True`. `fix`/`fix_async` ganham os parâmetros
    `system=` e `schema=` (ambos opcionais, default `None` → comportamento
    antigo preservado).
  - `validator.py` ganha `_fix_system_prompt(ctx, scope)`, que remonta o prompt
    a partir do mesmo `ctx` da geração — `"item"` (item/document/refine),
    `"abstract"` (abstract/dataset) e `"ontology"`. Falha na remontagem degrada
    graciosamente para `None` (correção cega, como antes), nunca derruba a
    validação. As **8** chamadas a `fix`/`fix_async` no validator repassam o
    system, incluindo os caminhos de erro de parse e as duas funções de ontology.
  - **Ganho de custo, não só de qualidade:** sendo byte-a-byte idêntico ao da
    geração, o prefixo casa com o cache já gravado — o reenvio custa ~0.1x
    (Anthropic) ou ~0.25–0.5x (OpenAI-compat, cache automático) em vez de 1.0x.
    Antes desta correção o coder pagava o prêmio de escrita do cache em toda
    geração e descartava o prefixo justamente na única chamada que o reusaria.
  - **`schema=` foi adicionado à assinatura de `fix`/`fix_async`, mas o
    validator deliberadamente NÃO o usa** — e o defeito irmão (fix perde as
    garantias estruturais do schema) **continua aberto**. Motivo: com schema o
    modelo devolve JSON de valores, enquanto o laço de correção trata o retorno
    como texto Synesis (`_extract_*` → `synesis.load()`). Propagá-lo faria o
    JSON cru chegar ao compilador e falhar em toda tentativa. Fechar aquele
    defeito exige um caminho JSON completo para a correção (prompt de valores +
    schema + `block_assembler` no retorno) — mudança de escopo maior,
    documentada em `validator.py` e no estudo §6.2.
  - `document_mode` e `refine_mode` passam `scope="item"` (geram só ITEMs);
    os demais usam o default do escopo correspondente.
  - **Testes**: `tests/test_fix_preserves_context.py` (novo, 16 casos) —
    montagem das mensagens, presença de `system` + `cache_control` no payload
    real dos dois backends, propagação de `schema`, os três escopos de
    reconstrução, degradação graciosa e repasse em ambos os validators.
    15 dos 16 foram verificados falhando contra a versão anterior.
    Suíte: 446 → 462 passed.
  - Estudo completo: `Planning/Estudo_Fix_Perde_System_Prompt.md`.

### Added

- **`--prompt-only`: extração do prompt montado** (`prompt_dump.py` novo,
  `cli.py`, modos `item`/`abstract`/`document`/`ontology`) — grava em Markdown
  o prompt que **seria** enviado ao modelo, e encerra. Nenhuma chamada LLM,
  nenhum token gasto.
  - Destino padrão `<projeto>_<modo>_prompt.md` ao lado do `.synp`;
    `--output` escolhe outro caminho (criando diretórios intermediários), e no
    `abstract` o `--output-dir` é respeitado. O caminho é reportado em
    **stderr por escrita direta**, não pelo logger: `-q` eleva o nível para
    WARNING e engoliria um `log(22)`/DEST — e `-q` é justamente o que se usa
    para calar o banner neste modo. Com `-qq` a saída é uma linha: o arquivo
    gerado.
  - Arquivo, não stdout, porque o artefato é para leitura e revisão — o dump
    do face85 passa de 460 linhas, tamanho em que rolar o terminal não serve.
  - Motivação: a qualidade da extração é governada pelas GUIDELINES do
    template, e não havia como lê-las na forma renderizada sem executar o
    pipeline. O `--debug` (`debug_log.py`) grava os prompts, mas só **depois**
    de rodar e pagar.
  - Reusa as funções de `prompt_builder` que rodam em produção — o dump não
    pode divergir do prompt real. O caminho (JSON vs texto livre) é resolvido
    como os modos resolvem: `resolve_path()` espelha
    `supports_json_schema()` **sem instanciar `LLMClient`**, para que a
    inspeção não exija credencial de API.
  - Saída autossuficiente: seções `## SYSTEM` / `## USER` em blocos de código,
    com cerca dimensionada ao conteúdo (GUIDELINES podem conter crases).
    Serve para colar num chat, alimentar um harness de teste de prompt, ou
    versionar junto a uma revisão do `.synt`.
  - `--output`/`--output-dir` deixam de ser obrigatórios nesses quatro
    comandos, com guarda explícita que preserva a exigência fora do
    `--prompt-only` (`Missing option '--output' (required unless
    --prompt-only)`).
  - Anotações desatualizadas em relação ao template **não** bloqueiam a
    inspeção (`tolerate_annotation_errors=True`): revisar GUIDELINES é o que se
    faz enquanto o template muda e o corpus antigo ainda não migrou. No modo
    `ontology` o `.syno` é dispensado pelo mesmo motivo.
  - Encontrou dois defeitos reais no primeiro uso: a ausência dos VALUES em
    SOURCE (corrigida acima) e, no `face85.synt`, a contradição entre
    `EXISTING PROJECT CONCEPTS` em snake_case e a regra PascalCase do campo
    `code` — esta última é conteúdo de template, não do coder.
- **Aviso de degradação silenciosa do schema** (`runtime_info.py`, quatro modos
  geradores) — novo `warn_schema_fallbacks()`, emitido em **WARNING** ao fim da
  execução quando algum registro caiu para texto livre.
  - O contador `schema_fallbacks` já existia, mas só aparecia em
    `usage.summary_line()` — emitido **apenas** com `--format verbose`. No
    formato padrão o pesquisador via `OK: 3 (100%)` sem sinal algum de que
    parte do corpus rodou sem `enum`, `minimum/maximum` e
    `additionalProperties`.
  - WARNING (não INFO) porque a condição é corrigível — aumentar
    `SYNESIS_CODER_MAX_TOKENS` cobre o caso dominante — e porque o silêncio
    aqui compromete a validade do dado, não apenas o custo. Sobrevive a `-q`.
  - **Limitação conhecida:** o aviso é agregado por execução ("N registros"),
    não identifica quais — exceto no caso do envelope inválido, que nomeia o
    bibref. Ver *Registrado para implementação futura* abaixo.
- **Testes**: 30 novos casos, todos verificados falhando contra a versão
  anterior — `tests/test_source_field_values_and_fallback_warning.py` (11:
  ENUMERATED/ORDERED/SCALE em SOURCE, descrições dos valores, precedência da
  GUIDELINE, preservação do fallback por nome, ausência de bloco espúrio em
  campo sem VALUES, e o aviso de fallback), `tests/test_malformed_json_retry.py`
  (10: retry sync e async, temperatura elevada, retry bem-sucedido não conta
  fallback, desistência conta, caminho feliz sem chamada extra), 3 em
  `tests/test_abstract_mode.py` (envelope inválido) e 6 em `tests/test_cli.py`
  (contrato do `--prompt-only`: presença no help dos quatro modos, nome padrão
  derivado de projeto+modo, `--output` explícito com criação de diretório, e o
  destino em stderr — regressão do caso em que `-q` engolia a linha).
  Suíte: 505 → 535 passed.

### Registrado para implementação futura

- **Marcar no próprio `.syn` os registros gerados sem as garantias do schema.**
  O aviso de `warn_schema_fallbacks()` é agregado por execução: informa que N
  registros degradaram, não **quais**. Num corpus de 3 abstracts isso basta;
  nos ~2.500 do face85, não — o pesquisador saberia que há um problema sem
  saber onde auditar, e o `.syn` gravado não carrega vestígio algum da
  degradação (o bloco é sintaticamente válido e conta como OK).
  - Forma provável: um comentário no bloco do registro afetado (ex.
    `# schema-fallback: gerado em texto livre`), preservado pelo compilador
    como comentário e legível por `grep` ou pelo LSP.
  - **Não implementado agora porque altera o formato de saída** — o `.syn` é
    consumido pelo compilador, pelo `synesis-lsp`, pelo `synesis-graph` e pelo
    pipeline ACT (`critique` → `normalize` → `incorporate`). A marcação precisa
    sobreviver ao round-trip dessas etapas sem virar ruído nem ser descartada,
    o que é decisão de design de formato, não detalhe de implementação.
  - Estudo: `Planning/Marcacao_Registros_Degradados.md`.

- **Instrumentação de prompt caching** (`token_usage.py`, `llm_client.py`) — o
  coder passa a ler e reportar as métricas de cache que os dois backends já
  devolviam e que eram silenciosamente descartadas. Sem elas não havia como
  saber se o `cache_control` (marcado em todos os prompts desde sempre) estava
  funcionando, nem medir o que ele economiza.
  - `TokenUsage` ganha `cache_write_tokens` e `cache_read_tokens`; os kwargs
    de `record()` têm default `0`, então todos os chamadores existentes seguem
    funcionando sem alteração.
  - Backend **Anthropic**: lê `cache_creation_input_tokens` /
    `cache_read_input_tokens`. O rate limiting proativo passa a contar o prompt
    inteiro (cache também consome cota), não apenas o resto não-cacheado.
  - Backend **OpenAI-compat**: lê `prompt_tokens_details.cached_tokens` /
    `.cache_write_tokens`. Prompt caching é **automático** na maioria desses
    provedores (OpenAI, DeepSeek, Grok, Moonshot, Z.AI) — não exige
    `cache_control` — e o OpenRouter sempre inclui usage accounting.
  - **Semântica divergente tratada:** na Anthropic `input_tokens` é apenas o
    resto não-cacheado (total = input + write + read); no OpenAI-compat
    `prompt_tokens` já é o total e `cached_tokens` é subconjunto. Somar
    ingenuamente causaria dupla contagem no caminho OpenAI. Nova propriedade
    `total_prompt_tokens` trata a diferença via o flag `input_excludes_cache`;
    `total_tokens` passa a usá-la.
  - `summary_line()` ganha o segmento `cache w N/r N`, exibido **apenas** quando
    há atividade de cache — a linha permanece idêntica em provedores sem cache,
    preservando os testes e a saída existentes.
  - Helper `_int_attr()` coage atributos ausentes/não-inteiros para `0`
    (necessário porque `getattr` num `MagicMock` devolve outro `MagicMock`, não
    o default — os testes existentes usam mocks assim).
  - **Testes**: 11 novos casos (`tests/test_token_usage.py`) cobrindo default-zero,
    acumulação, as duas semânticas de total, exibição condicional, e captura real
    nos dois branches do client. Cada um foi verificado falhando contra a versão
    anterior. Suíte: 435 → 446 passed.
  - Diagnóstico habilitado: `cache_write > 0` com `cache_read == 0` indica cache
    escrito e nunca reusado; `cache_read == 0` em execuções repetidas indica
    invalidador silencioso no prefixo. Ver
    `Planning/Estudo_Fix_Perde_System_Prompt.md` §8.

### Licença — sem licença → AGPL-3.0-only + Synesis Data-Output Exception

- Migração aplicada em 2026-08-02, junto com o restante do ecossistema.
  Estudo completo: `synesis-planning/synesis/new_licence_policy.md`.
  - `synesis-coder` **não tinha `LICENSE` nem campo `license` algum** ("todos
    os direitos reservados" de facto) — é o único pacote sem histórico
    prévio no PyPI, por isso estreia direto em AGPL, sem MIT anterior a
    conciliar.
  - Novo `LICENSE` (AGPL-3.0 integral, obtido de gnu.org) + `LICENSE.exception`
    (idêntico ao do core).
  - `pyproject.toml`: `license = "AGPL-3.0-only AND LicenseRef-Synesis-data-output-exception"`
    + `license-files = ["LICENSE", "LICENSE.exception"]`; `setuptools>=77`.
  - `README.md`: seção "License" (antes só "MIT") substituída pelo bloco de
    aviso que ativa a exceção — sem esse aviso a exceção não se aplica a
    nenhum arquivo.
  - `CITATION.cff`: `license: AGPL-3.0-only`, exceção referenciada no
    `abstract` (o schema 1.2.0 rejeita `LicenseRef-` no campo `license`).

### Added

- **Novo subcomando `dataset`** — processa um corpus TOML declarado por
  `INCLUDE DATASET` no `.synp`, gerando SOURCE + ITEMs por registro (espelha
  `abstract`, que itera um corpus `.bib`). Requer `synesis >= 0.10.0`.
  - `synesis-coder dataset --project lattes.synp --output-dir annotations/`
    processa o corpus inteiro (o caminho vem do `INCLUDE DATASET` do `.synp`);
    `--dataset <glob>` sobrescreve pontualmente sem editar o projeto.
  - `modes/dataset_mode.py` (novo): `parse_dataset_records` +
    `_serialize_record` (contexto por `CONTEXT FROM DATASET`, com pré-filtro —
    determinístico, testável sem LLM) + `process_dataset` (reusa
    `_generate_abstract_syn` para a geração SOURCE+ITEMs).
  - `project_loader`: `_dataset_key_path` descobre a chave de indexação do
    campo `IDENTIFIES` + `ON DATASET` do template (agnóstico de domínio — não
    presume schema de currículo); `ctx["dataset_index"]` populado e propagado a
    `synesis.load()`.
- Menu de comandos e `_EPILOG_DATASET` com exemplos de uso.

### Added (correção pré-commit)

- **Feedback de progresso no `dataset` (`dataset_mode.py`)** — o comando
  processava o corpus inteiro em silêncio (nenhuma linha entre o início e o
  resumo final), dando a impressão de travamento em corpora grandes ou com
  `--concurrent` baixo. Três pontos de `logger.info` adicionados (nível padrão
  do CLI já é INFO — sem flag nova):
  - início do lote: `Iniciando geração (concurrent=N)`;
  - por registro concluído, na ordem real de conclusão (não de submissão —
    `asyncio.gather` não preserva ordem): `[i/N] <bibref> — OK` /
    `ERRO: <motivo>` / `FALHA NA VALIDAÇÃO`;
  - resumo final ganhou tempo decorrido: `Processados N registro(s): X OK, Y
    com falha (Zs)`.
  - Granularidade deliberadamente por registro, não por chamada LLM interna
    (um registro pode disparar até 4 chamadas via `validate_and_fix_async`) —
    evita ruído sem esconder progresso real.

### Fixed

- **Prompt e schema pediam ao LLM campos com origem-de-valor externa**
  (`ON BIBLIOGRAPHY`/`ON DATASET`) — o modelo era instruído a gerar valores que
  o compilador já resolve da fonte externa, desperdiçando tokens e, em pelo
  menos um caso real, induzindo um valor fabricado (`false`) para um campo TOML
  vazio. `_build_source_fields_section` (prompt_builder) e
  `_scope_object_schema` (schema_builder) agora excluem esses campos.
- **`block_assembler._assemble_block` não pulava campos de origem externa** —
  gravava `NA` para um campo `REQUIRED` ausente no JSON do LLM mesmo quando o
  campo é `ON BIBLIOGRAPHY`/`ON DATASET` (cujo valor nunca deveria vir do LLM).
  Agora esses campos são pulados incondicionalmente na montagem do bloco.
- **Validador do coder (`validator.py`) não repassava o dataset ao compilador**
  — as 4 chamadas a `synesis.load()` agora passam `dataset_index=
  ctx.get("dataset_index")`, sem o que a validação de projetos com dataset
  falhava por não enxergar os valores resolvidos.
- **Rede de segurança contra alucinação no caminho texto-livre** —
  `_strip_external_fields` (dataset_mode) remove linhas de campo externo que o
  fallback texto-livre eventualmente escreva, aplicada antes e depois do loop
  de validação/correção.

### Changed

- **`CONTEXT FROM DATASET` mudou de ancoragem no `synesis` 0.10.0** (de cláusula
  do bloco `SOURCE/ITEM FIELDS` para propriedade do bloco `FIELD`). **Nenhuma
  alteração foi necessária neste pacote:** `_declared_context_sections`
  (dataset_mode) lê `spec.context_from_dataset` — o atributo do `FieldSpec` —,
  não a estrutura do bloco do template. Registrado aqui porque o requisito
  `synesis >= 0.10.0` agora implica a sintaxe nova: um `.synt` com a forma
  antiga passa a ser erro de sintaxe.

### Fixed (correção pré-commit)

- **`INCLUDE ANNOTATIONS`/`ONTOLOGY` com padrão glob era descartado em
  silêncio** (`project_loader._collect_includes`) — a resolução testava cada
  literal do `.synp` com `Path.is_file()`, que é sempre `False` para um
  padrão como `"annotations/*.syn"`; o `continue` subsequente descartava o
  include sem warning. `code_index`/`ontology_index` ficavam vazios mesmo com
  anotações reais no disco, e como `code_index` alimenta o prompt de extração
  ("conceitos existentes"), a própria geração rodava sem o vocabulário
  acumulado do corpus. Corrigido delegando a `synesis.parser.paths.has_glob`/
  `resolve_glob` (mesmos utilitários do compilador principal, com a mesma
  contenção de diretório — `../*.syn` não escapa do projeto).
- **`INCLUDE SHARED ONTOLOGY` nunca era reconhecido** (mesma função) — a
  regex de includes não cobria a palavra `SHARED`, então uma ontologia
  compartilhada fora do diretório do projeto (`INCLUDE SHARED ONTOLOGY
  "../ontologia.syno"`) nunca era lida. Regex ajustada para aceitar o
  qualificador opcional e repassar `shared=True` a
  `synesis.parser.paths.resolve_include` (que autoriza o alvo externo).
  **Combinado com o bug do glob acima**, o efeito em `ontology --update` era
  duplo: nem os códigos pendentes nem a ontologia já definida eram vistos.
- **`synesis-coder ontology --update` apagava entradas curadas do `.syno`**
  (`ontology_mode.process_ontology`) — `_get_pending_codes` exclui de
  propósito os códigos já definidos (é o próprio objetivo do `--update`), mas
  a escrita final gravava só as entradas recém-geradas com `overwrite=True`,
  descartando todo o conteúdo pulado. Observado em caso real: uma ontologia
  compartilhada com 74 entradas curadas virou 59 após um `--update`. Corrigido
  lendo o `.syno` existente antes de escrever e anexando as novas entradas ao
  final (separadas por um cabeçalho de seção), em vez de substituir o arquivo.
- **Schema JSON rejeitado (HTTP 400) por provedores `strict` (OpenAI/Azure via
  OpenRouter)** (`schema_builder._scope_object_schema`) — o schema declarava
  `required` só com os campos `REQUIRED` do template, mas `llm_client` envia
  `strict: True` fixo para o backend `openai`-compatível; a spec de
  *structured outputs* da OpenAI exige que **todo** campo de `properties`
  conste em `required` sob `strict`, expressando opcionalidade por tipo
  nullable, não por ausência. O erro 400 (`'required' is required to be an
  array including every key in properties`) fazia o caminho JSON cair
  silenciosamente para texto livre — descartando por baixo dos panos as
  garantias que o schema existe para dar: `enum` de ENUMERATED/ORDERED,
  `minimum`/`maximum` de SCALE, `enum` de relação de CHAIN e
  `additionalProperties: false`. Corrigido: todo campo agora entra em
  `required`; os que o template declara `OPTIONAL` recebem tipo nullable
  (novo helper `_nullable`, que trata os três formatos de fragmento — `type`,
  `enum`, `const`). `block_assembler._has_value` já descarta `None`, então um
  campo opcional omitido pelo modelo continua ausente no `.syn` gerado.

### Testing (correção pré-commit)

- `tests/test_project_loader_includes.py` (novo, 9 testes) — cobre expansão
  de glob, contenção de diretório, `INCLUDE SHARED ONTOLOGY` com e sem alvo
  externo, e o cenário combinado (glob + shared + bibliography) do case study
  Quinto Andar. Cada teste foi verificado falhando contra a versão anterior à
  correção antes de ser aceito.
- `tests/test_schema_builder.py` — nova classe `TestStrictModeConformance` (6
  testes): `required == properties` para ITEM e SOURCE, campos `OPTIONAL`
  aceitam `null`, campos `REQUIRED` continuam não-nulos, `minimum`/`maximum`
  de SCALE sobrevivem à conversão nullable, e tratamento de `enum`/`const`
  pelo novo `_nullable`.
- `tests/test_ontology_mode.py` — nova classe `TestUpdatePreservesExistingEntries`:
  simula `--update` com LLM mockado e confirma que entradas preexistentes no
  `.syno` sobrevivem à escrita, com as novas anexadas.
- Suíte completa antes/depois das quatro correções: 420 → 435 passed, 0
  regressões (`_scope_object_schema` tem blast radius CRITICAL — 13 símbolos,
  20 fluxos de execução, todos os modos de extração — confirmado sem
  regressão pela suíte completa, não só pelos testes novos).
- Validação ponta a ponta no projeto real (Quinto Andar / Dados_Lattes):
  `synesis compile` foi de 9 erros + ~180 warnings para 0/0;
  `ontology --update` (antes falhava com "nenhum código encontrado") gerou
  59/59 códigos pendentes preservando as 74 entradas curadas (133 no total);
  `dataset` (3 currículos, backend `openai`/OpenRouter) não apresentou mais
  fallback para texto livre.

### Testing

- Codificação real de 3 currículos TOML do corpus Quinto Andar (backend
  Anthropic, claude-sonnet-5, pt-BR): 3/3 `.syn` gerados corretamente.
- `tests/test_dataset_mode.py` (offline — sem chamada de LLM/API; 7 testes ao
  final desta versão, ver detalhamento abaixo).
- Após a mudança de ancoragem: contexto serializado do `lattes.synt` verificado
  idêntico ao anterior (105176 / 71343 / 175203 chars nos 3 currículos); suíte
  offline relevante 97 passed.
- Feedback de progresso: smoke test com `_generate_abstract_syn`/
  `validate_and_fix_async` mockados (offline, sem chamada de LLM) exercitando
  `_process_dataset_async` ponta a ponta — confirma ordem `[i/N]` correta e
  ausência de duplicação com o log pré-existente de `parse_dataset_records`.
  `tests/test_dataset_mode.py` 7 passed (2 novos, override de dataset).

---

## [0.7.7] — 2026-07-06

### Fixed

- **Bibref rejeitado em projetos sem bibliografia (`INCLUDE BIBLIOGRAPHY` ausente)** (`project_loader.py`)
  - `assert_bibref_known()` tratava `bib_keys` vazio como erro de configuração incondicional ("verifique a diretiva INCLUDE BIBLIOGRAPHY"), mesmo quando o `.synp` legitimamente não declara bibliografia — caso do compilador `synesis` >= 0.6.0, que permite SOURCEs definidos exclusivamente pelo template (ex.: `lattes.synp`, cujo bibref é o ID Lattes, não uma chave `.bib`). Todo `document`/`item` contra esses projetos abortava antes de chamar o LLM.
  - A validação agora distingue os dois casos: se o `.synp` não declara `INCLUDE BIBLIOGRAPHY`, o bibref é aceito sem checagem contra `.bib` (o compilador já teria abortado o `load_project()` se o projeto fosse inválido); se a diretiva está presente mas o `.bib` carregou zero chaves, o erro é mantido, com mensagem revisada apontando o arquivo `.bib` como a causa (antes apontava a diretiva ausente, que não é o caso).
  - `synesis>=0.5.5` → `synesis>=0.6.0` em `pyproject.toml`, refletindo a dependência real desta capacidade.
  - Testes: `TestAssertBibrefKnown` em `tests/test_item_mode.py` cobre os dois ramos nas condições de `bib_keys` vazio.

---

## [0.7.6] — 2026-07-06

### Added

- **Caminho JSON (Opção 3) no modo `ontology`** (`schema_builder.py`, `block_assembler.py`, `prompt_builder.py`, `modes/ontology_mode.py`)
  - Até então o modo `ontology` só tinha o caminho de texto livre: o LLM escrevia o bloco `ONTOLOGY ... END ONTOLOGY` inteiro, incluindo a moldura estrutural (keyword, nomes de campo, `END`). Isso permitia alucinações de sintaxe — por exemplo, uma linha `ITEM <code> TYPE variable` dentro do bloco, que o compilador rejeita com "Token inesperado" e que corrompe o `.syno` inteiro no processamento subsequente.
  - `build_ontology_schema(ctx, topics=...)`: gera o JSON Schema dos campos ONTOLOGY do template (`additionalProperties: false` elimina por construção qualquer chave fora de `ONTOLOGY FIELDS`); quando há tópicos existentes no projeto, o campo TOPIC vira `enum` restrito a eles.
  - `assemble_ontology(ctx, code, data)`: monta o bloco `ONTOLOGY <code> ... END ONTOLOGY` a partir de valores JSON, reaproveitando `_assemble_block` (agora com o parâmetro `with_at`, default `True`, para preservar 100% o comportamento existente de SOURCE/ITEM que usam `@bibref`).
  - `build_ontology_values_prompt`: prompt análogo ao do modo `abstract`, pedindo apenas os VALORES dos campos — o LLM nunca digita `ONTOLOGY`, `END ONTOLOGY` ou nomes de campo.
  - `_generate_ontology_syno` (novo, em `ontology_mode.py`): espelha `_generate_abstract_syn` — usa o caminho JSON quando `supports_json_schema()` é `True`; cai para o texto livre existente em caso de falha ou SDK sem suporte (degradação graciosa idêntica à do modo `abstract`, ver [0.7.3]).
  - **Testado sem custo de API**: montagem determinística do bloco a partir de valores simulados, incluindo chaves alucinadas (`item`, `type`) que o schema/assembler descartam por construção; bloco resultante validado com `synesis.load()` real sem erros.

### Fixed

- **Blocos ONTOLOGY que falham a validação eram gravados no `.syno`, corrompendo-o** (`modes/ontology_mode.py`)
  - `_process_ontology_async` concatenava TODOS os resultados no `.syno` final, inclusive os que retornaram `success=False` (contendo o comentário `# ERRO: validação falhou após N tentativa(s)` seguido do texto malformado). Um único código mal-extraído corrompia o arquivo inteiro para qualquer `compile`/`load` posterior.
  - Blocos com `success=False` agora são desviados para `<output>.syno.rejeitados` (mesmo diretório, sobrescrito a cada execução) em vez de entrar no `.syno`; o resumo da execução já reportava a contagem de falhas via "Falhas: N", agora complementado por um aviso de log apontando o arquivo de rejeitados.

### Changed

- **Testes de integração (API real) não são mais executados por padrão** (`pyproject.toml`)
  - `pytest` sem flags rodava toda a suíte incluindo `@pytest.mark.integration` (`process_abstract`/`process_ontology` reais, consumindo tokens) sem aviso. Adicionado `addopts = "-m 'not integration'"`: agora esses testes só rodam com `pytest -m integration` explícito (e `ANTHROPIC_API_KEY` configurada). Suíte padrão: 423 testes coletados, 3 deselected.

---

## [0.7.5] — 2026-07-06

### Fixed

- **`load_project` falhava com `PermissionError` ao encontrar um diretório no lugar de um `.syn`/`.syno`/`.bib` referenciado por `INCLUDE`** (`project_loader.py`)
  - `_collect_includes` checava apenas `file_path.exists()` antes de `read_text()`; um diretório homônimo (por exemplo, criado por engano ao confundir `--output` do comando `abstract` com nome de arquivo — ver [0.7.4]) também satisfaz `exists()`, levando a `read_text()` tentar abrir um diretório como arquivo. No Windows isso aparece como `PermissionError: [Errno 13] Permission denied` em vez de um erro claro.
  - Troca para `file_path.is_file()`, que exclui diretórios: um `INCLUDE` cujo caminho aponta para uma pasta agora é silenciosamente ignorado (mesmo comportamento já existente para arquivo ausente), sem quebrar `load_project`.

---

## [0.7.4] — 2026-07-06

### Fixed

- **`abstract --output` confundido com nome de arquivo em vez de diretório** (`cli.py`, `modes/abstract_mode.py`)
  - O comando `abstract` sempre tratou `--output` como diretório de saída (escreve `annotations.syn` ou `<bibref>.syn` dentro dele), mas o nome da flag e os exemplos do `--help` não deixavam essa distinção clara. Um usuário passando `--output abstracts.syn` (esperando um arquivo) fazia o comando criar uma **pasta** com esse nome; uma tentativa subsequente de abrir o mesmo caminho como arquivo falhava com `PermissionError: [Errno 13] Permission denied`, sem indicar a causa real.
  - Flag renomeada para `--output-dir`, alinhando com o comando `normalize` que já usa esse nome para o mesmo conceito; `--output` mantido como alias retrocompatível. Help text agora diz explicitamente "a folder, not a file path". Exemplos do epílogo atualizados.
  - `process_abstract` passa a validar o caminho antes de criar o diretório: se já existir como arquivo, falha cedo com `ValueError` explicando o conflito e sugerindo `--output-dir annotations`, em vez de deixar o erro estourar depois como `PermissionError` genérico.

---

## [0.7.3] — 2026-07-06

### Added

- **Caminho JSON (Opção 3) no backend Anthropic via structured outputs nativo** (`llm_client.py`, `runtime_info.py`, `pyproject.toml`, `.env.example`)
  - Até então o "caminho JSON" (LLM devolve só VALORES conforme JSON Schema → `block_assembler` monta o bloco) existia apenas no backend `openai`-compatível; o backend `anthropic` sempre caía no caminho de texto-livre (regex). A API Anthropic lançou **structured outputs** (`output_config.format`), o equivalente nativo do `response_format` da OpenAI com constrained decoding.
  - `supports_json_schema()` passa a retornar `True` para o backend `anthropic` **quando o SDK instalado suporta `output_config`** (via `_anthropic_sdk_supports_output_config()`, introspecção cacheada da assinatura). Em SDK anterior, retorna `False` → texto-livre → **comportamento idêntico ao anterior** (degradação graciosa).
  - Novo `_sanitize_schema_for_anthropic()`: remove do schema enviado ao wire os keywords que o constrained decoding da Anthropic não aceita (`minimum`/`maximum`/`multipleOf`/`minLength`/`maxLength`/`pattern`/`exclusive*`). A garantia desses limites permanece no `validate_and_fix` (compilador Synesis), que roda sempre depois — nada é enfraquecido. O schema original (usado pelo backend OpenAI, que aceita esses keywords) é preservado intacto.
  - Ramo `anthropic` de `_call_sync_inner`: quando `schema` é fornecido, monta `output_config={"format":{"type":"json_schema","schema": <saneado>}}`. Falha/refusal/truncamento → `call_json` cai no texto-livre (piso de segurança preservado em todos os cenários).
  - **Sem mudança nos modos nem no assembler**: os 4 modos que usam o caminho JSON (`item`, `abstract`, `document`, `refine`) e o `block_assembler` são agnósticos ao backend — o contrato de dados (`dict` → assembler) é idêntico. A alteração se concentra em `llm_client.py`.
  - **Floor do SDK**: `anthropic>=0.40.0` → `anthropic>=0.77.1` (versão que introduziu structured outputs; 0.77.1 corrigiu o beta header).
  - `runtime_info`: banner mostra "JSON assembler" para anthropic com structured outputs; a dica de fallback passou a orientar a atualização do SDK (`anthropic>=0.77.1`) em vez de trocar de backend.
  - **Testes**: novos casos para `_sanitize_schema_for_anthropic` (remoção recursiva, preservação de `enum`/`const`/`additionalProperties`, não-mutação do original), `supports_json_schema()` por backend (gate no SDK), e construção do `output_config` no ramo anthropic (mock da API). Corrigidos 3 testes pré-existentes de `test_runtime_info.py` que asseriam strings que a implementação não emitia.

---

## [0.7.2] — 2026-07-06

### Fixed

- **Chamada de crítica redundante no loop do modo `refine`** (`modes/refine_mode.py`)
  - Cada iteração de `_refine_single_item` re-executava `_critique_tags` sobre o bloco `current` no início do loop, recomputando um score já obtido (o `initial_score` na 1ª iteração, ou o `cand_score` da iteração anterior nas seguintes) — uma chamada de LLM inteira desperdiçada por iteração.
  - Agora as tags do critique mais recente (`current_tags`) são reaproveitadas como feedback de entrada da iteração seguinte. Reduz de até 7 para até 5 chamadas de LLM por ITEM com `max_iter=2`, sem alterar o resultado do loop (mesma lógica de não-regressão, ponto-fixo e trace).
  - Testes de `test_refine_mode.py` ajustados: mocks de `critique_scores` que assumiam a chamada duplicada foram corrigidos para a sequência real de chamadas.

---

## [0.7.1] — 2026-07-05

### Added

- **Conexão de crítica (2ª API) para `critique` e `refine`** (`llm_client.py`, `modes/critique_mode.py`, `modes/refine_mode.py`, `.env.example`)
  - `LLMClient` ganha os parâmetros opcionais `api_url` e `api_key` (além do já existente `backend`), com fallback ao ambiente — permite instanciar clients com conexões explícitas, mantendo comportamento idêntico quando omitidos (retrocompatível bit-a-bit).
  - `get_critique_connection()` resolve a família `SYNESIS_CODER_CRITIQUE_{BACKEND,API_URL,API_KEY}`; cada eixo omitido herda a conexão primária. A fase `critique` e o **crítico** do `refine` passam a usar essa conexão; o **gerador** do refine e as demais fases seguem na conexão primária.
  - Habilita independência epistêmica real (ex.: gerador no OpenRouter + crítico na Anthropic nativa) sem afetar as outras fases. Ver Planning/Estudo_API_por_Fase.md.
  - `_validate_phase_env` **não** foi alterado (contenção de blast-radius); a conexão de crítica é resolvida na instanciação do client.

### Changed

- **`.env` simplificado** — seção "ATIVO AGORA" consolida conexão primária, conexão de crítica opcional, modelos/thresholds por fase e parâmetros globais; seção "Pipeline ACT" separada removida. Sem mudança nas variáveis efetivamente lidas.

---

## [0.7.0] — 2026-07-05

### Added

- **Modo `refine` — re-extração com feedback (Fase R do pipeline ACT)** (`modes/refine_mode.py` *(novo)*, `prompt_builder.py`, `modes/critique_mode.py`, `cli.py`, `.env.example`)
  - Loop opt-in Self-Refine/Reflexion: para cada ITEM suspeito, o crítico aponta o erro e o **gerador** reescreve a anotação raciocinando de novo sobre o texto-fonte — em vez de aplicar mecanicamente o palpite do crítico (como o `incorporate`).
  - **Cláusulas de segurança** embutidas no loop: não-regressão estrita (só aceita versão com `suspicion_score` menor), `MAX_ITER` rígido, detecção de ponto-fixo/oscilação (histórico normalizado), validação estrutural obrigatória via `validate_and_fix_async`, e crítico ≠ gerador (clients/modelos distintos) contra viés de auto-validação.
  - **Rastreabilidade**: o `.syn` final traz cabeçalho `# $metrics.refine.*` com métricas agregadas (com fórmulas) e o trace de score por iteração por ITEM (`# $refine.@bibref.trace: 0.62 -> 0.18`).
  - **Aditivo**: reaproveita critique, validação, obtenção de source-text e assembler como biblioteca. Extraído `_critique_tags`/`_score_of` de `critique_mode` (sem mudança de comportamento do modo `critique`).
  - **CLI**: subcomando `synesis-coder refine` com `--max-iter`, `--threshold`, `--critique-model`, `--refine-model`, `--thinking-budget`, `--overwrite`/`--backup`, e guarda de I/O que impede sobrescrever a fonte por acidente.
  - **Config**: `SYNESIS_CODER_REFINE_MODEL` (gerador) e `SYNESIS_CODER_REFINE_MAX_ITER`; crítico reusa `SYNESIS_CODER_CRITIQUE_MODEL`; limiar reusa `SYNESIS_CODER_SUSPICION_THRESHOLD`.
  - **Novos prompts** puros: `build_item_refinement_prompt` (texto-livre) e `build_item_refinement_values_prompt` (caminho JSON), reusando o system prompt de valores para preservar o `cache` das GUIDELINES.

---

## [0.6.2] — 2026-06-16

### Added

- **Flags `--overwrite` e `--backup` em todos os modos geradores** (`cli.py`, `synr_io.py` *(novo: `safe_write_output`)*, `modes/document_mode.py`, `modes/ontology_mode.py`, `modes/incorporate_mode.py`, `modes/finetune_mode.py`)
  - Antes, qualquer modo sobrescrevia o arquivo de saída silenciosamente.
  - `--overwrite`: sobrescreve sem confirmação (útil em scripts/CI).
  - `--backup`: cria cópia `.bak` do arquivo existente antes de gravar.
  - Sem `--overwrite`: em TTY pergunta ao usuário; em não-TTY (CI/pipe) aborta com mensagem clara.
  - `safe_write_output(output_path, content, overwrite, backup)` em `synr_io.py`: escrita atômica via `tempfile.mkstemp` + `os.replace()` — arquivo nunca fica truncado em caso de Ctrl-C ou crash. Centraliza R2+R3+R4 para todos os modos.
  - Modo `ontology`: `--update` continua implicando sobrescrita intencional (`overwrite=update or overwrite`).

- **Tolerância a erros de anotação pré-existente no modo `document`** (`project_loader.py`, `modes/document_mode.py`)
  - Resolução do "deadlock de regeneração": o arquivo `.syn` de saída é referenciado em `INCLUDE ANNOTATIONS` do `.synp`, portanto `load_project` o compilava antes que a extração pudesse começar. Se o `.syn` usava um template antigo, o compilador abortava antes de qualquer chamada LLM — impossível regenerar o arquivo que o comando deveria substituir.
  - `load_project(tolerate_annotation_errors=True)`: erros cujo `location.file` aponta para um arquivo `.syn` são emitidos como warnings em vez de abortar. Erros de template, `.synp` ou bib continuam sendo fatais.
  - `_split_and_tolerate_errors()`: classifica cada erro por origem, agrega os tolerados com `Counter` e emite um `[WARN]` com bullet por categoria (`Nx mensagem`). Erros fatais reconstroem um `ValidationResult` parcial e abortam normalmente.

### Changed

- **Apresentação de console completamente reformulada** (`cli.py`, `runtime_info.py`, `modes/document_mode.py`, `project_loader.py`, `synr_io.py`)
  - Cabeçalho do produto impresso uma vez por invocação em stderr antes de qualquer log:
    ```
    SYNESIS CODER (v0.6.2) | Core (v0.5.7)
    Extraction engine for generating valid annotations in the Synesis ecosystem.
    The template defines all fields, relations, and constraints — nothing is hardcoded.
    ```
  - Rótulos de log padronizados: `[INFO]`, `[WARN]` (era `[WARNING]`), `[ERROR]`, `[OK]` *(novo — nível 21)*, `[DEST]` *(novo — nível 22)*.
  - `_BracketFormatter` em `_configure_logging`: formata `[LABEL] mensagem` sem nome do módulo; suprime `WARNING` em favor de `WARN`.
  - `[INFO] Motor: backend/model | JSON assembler` — banner de LLM compacto (era uma linha longa com versões e dica).
  - `[INFO] Origem: arquivo.md (94k chars, 12 chunks, −1% após limpeza)` — novo label de progresso.
  - `[WARN] Ignorando anotações anteriores (N erros):\n       - Nx mensagem` — erros tolerados agregados por tipo com bullet indentado.
  - `[INFO] Processando: [████████████] 12/12 chunks (0 falhas)` — barra de progresso preenchida in-place (era grade `[1][2][3]...`). Suprimida em não-TTY e com `-v`.
  - `[PROMPT] arquivo.syn já existe. Sobrescrever? [y/N]:` — prompt de confirmação com label explícito via stderr.
  - `[OK] Validação concluída. N itens únicos extraídos (de M totais) em Xs.` — resultado final.
  - `[DEST] D:\caminho\para\lattes.syn` — destino do arquivo gravado.
  - Modo `plain`: stdout silencioso (return `""`). Modo `verbose`: retorna header com metadados.

### Added (banner)

- **Banner de runtime no início de cada execução com LLM** (`runtime_info.py` *(novo)*, todos os modos com LLM)
  - `runtime_banner(llm_client, format)` emite uma linha única e legível por
    pesquisador não-técnico informando: versão do `synesis-coder`, versão do
    compilador `synesis`, backend/modelo LLM em uso e — crucialmente — se o
    caminho ativo é **JSON assembler (determinístico)** ou **texto-livre (regex)**.
    O caminho determinístico (Opção 3) só ativa quando o backend suporta
    `response_format json_schema` (`supports_json_schema()` → backend `openai`);
    no backend padrão `anthropic` o coder cai em texto-livre, antes sem nenhum
    sinal visível. Quando aplicável, a linha sugere `SYNESIS_CODER_BACKEND=openai`.
  - Emitido via `logger.info` (stderr na CLI), nunca em stdout — preserva o
    `.syn` cru do formato `plain` e respeita `-q`/`-qq`.
  - Chamado em `item`, `document`, `abstract`, `suggest`, `ontology`, `critique`
    e `finetune`. `incorporate` é determinístico (sem LLM) e não emite banner.
  - `tests/test_runtime_info.py` *(novo)*: 6 casos (4 infos presentes, rótulo de
    caminho conforme `supports_json_schema()`, dica só no anthropic, emissão via logger).

### Changed

- **Logging centralizado na CLI agora cobre TODOS os modos** (`modes/critique_mode.py`, `modes/finetune_mode.py`, `modes/normalize_mode.py`, `modes/ontology_mode.py`)
  - A migração anterior (ver abaixo) removeu `basicConfig(force=True)` apenas de
    `document` e `abstract`. Os modos `critique`, `finetune`, `normalize` e
    `ontology` ainda o chamavam com `level=INFO` fixo e `force=True`, **derrubando**
    a configuração da CLI: `-v`/`-q` eram ignorados e o ruído de `httpx`/`openai`/
    `anthropic` voltava. Agora todos delegam o logging a `_configure_logging`.
  - `critique --debug` preserva a elevação para `DEBUG` via
    `logging.getLogger().setLevel(DEBUG)`, sem reinstalar handlers.
  - `finetune` perdeu também o loop redundante de silenciamento de loggers de
    terceiros (a CLI já o faz, e o loop ignorava `-v`).
  - `tests/test_logging_centralized.py` *(novo)*: teste-guarda que falha se
    qualquer modo reintroduzir `basicConfig`.

- **Saída de console minimalista nos modos `document` e `abstract`** (`modes/document_mode.py`, `modes/abstract_mode.py`, `cli.py`)
  - Logs de bibliotecas de terceiros silenciados na saída padrão — `httpx`/`httpcore`/`openai`/`anthropic`/`urllib3` ficam em `WARNING` (eliminam a enxurrada de `HTTP Request: POST ...`, uma por chamada LLM). Voltam com `-v`.
  - Logs de progresso individual (chunk por chunk, referência por referência, batch headers, "Escrito:", cooldown) rebaixados de `INFO` para `DEBUG` — só aparecem com `-v`.
  - Modo `document`: barra de progresso compacta `[1][2][3]…` que se preenche conforme os chunks concluem (chunks com falha marcados com `✗`). Renderizada in-place só em TTY; suprimida em pipes/redireções e quando `-v` está ativo.
  - Mensagem de inicialização consolidada (`Inicializando… arquivo.md (94k chars, 12 chunks, −1% após limpeza)`) e linha `Concluído! N itens extraídos → M únicos em Xs`.
  - Sumário final reformatado com separadores e alinhamento de colunas.
  - `basicConfig(force=True)` removido dos modos — configuração de logging centralizada na CLI. Com `-v`, o formato inclui timestamp e nome do módulo; sem `-v`, apenas `[LEVEL] mensagem`.

- **Mensagens de diagnóstico compactas para o usuário pesquisador** (`project_loader.py`, `modes/document_mode.py`)
  - Erros de compilação exibidos ao usuário agora usam `get_diagnostics(verbose=False)`: uma linha por erro, avisos `UndefinedCode` agrupados por código com contagem de ocorrências e dica `synesis-coder ontology`.
  - O caminho do LLM (auto-correção em `validator.py`) continua usando `verbose=True` (mensagens pedagógicas completas), preservando a qualidade da auto-correção.
  - Caso típico: saída reduzida de ~500 linhas para ~10 linhas.

- **Bloco SOURCE do modo `document` migrado para JSON + assembler** (`modes/document_mode.py`, `prompt_builder.py`)
  - `_generate_source_block` agora usa o mesmo caminho determinístico já adotado para ITEMs e pelo modo `abstract`: `build_source_schema` → `call_json_async` → `assemble_source`. A moldura é montada em Python (indentação canônica, separadores, `NA` por construção), eliminando de raiz os erros de extração por regex, indentação inconsistente e campo REQUIRED ausente no SOURCE.
  - Novo `build_document_source_values_prompt` e `_build_values_system_prompt(scope="source")` no `prompt_builder`.
  - Caminho de texto livre preservado como fallback (extração por regex agora tolerante a indentação, texto explicativo antes/depois e whitespace em `END SOURCE`; com dedent automático via `_dedent_block`).

### Fixed

- **Extração frágil do bloco SOURCE no fallback de texto livre** (`modes/document_mode.py`)
  - A regex exigia `SOURCE`/`END SOURCE` no início absoluto da linha; quando o LLM indentava o bloco ou o precedia de explicação, a extração falhava e caía para o SOURCE mínimo. Agora tolera indentação (com dedent), caixa, whitespace variável em `END SOURCE` e texto ao redor. O warning de fallback passou a registrar os primeiros 200 chars da resposta para depuração.

- **Indentação inconsistente no SOURCE corrigido pelo modo `document`** (`modes/document_mode.py`)
  - `_patch_required_source_fields` agora detecta a indentação dos campos já presentes no bloco (via `_detect_block_indent`) e a replica ao inserir `campo: NA`. Antes inseria 4 espaços fixos; quando o LLM usava 2 espaços, o Indenter da gramática aninhava o campo (`_INDENT` extra) e ele sumia do SOURCE, reaparecendo como `Campo obrigatorio ausente`.

- **Campos REQUIRED ausentes no SOURCE gerado pelo modo `document`** (`modes/document_mode.py`)
  - `_generate_source_block` agora chama `_patch_required_source_fields` tanto no caminho do LLM quanto no fallback mínimo: campos REQUIRED omitidos pelo LLM recebem `campo: NA`, evitando erro de compilação `Campo obrigatorio ausente no bloco SOURCE`.
  - Espelha o comportamento já existente no `block_assembler` para blocos ITEM.

- **Normalização de case em códigos gerados pelo LLM** (`block_assembler.py`)
  - `_render_code` agora converte tokens CODE para lowercase antes de emitir, alinhando com `normalize_code()` do compilador Synesis.
  - `_normalize_concept` (CHAIN) também aplica lowercase, evitando que variantes como `Graduacao_Curso` e `graduacao_curso` apareçam como dois códigos distintos no relatório e no `code_index`.
  - 2 novos testes em `test_block_assembler.py` cobrem os casos de normalização.

---

## [0.6.1] — 2026-06-15


### Added

- **Caminho JSON + assembler no modo `abstract`** — os três modos de anotação
  (`item`, `document`, `abstract`) usam agora o caminho JSON por padrão.
  - `schema_builder.py`: `build_abstract_schema(ctx)` — envelope combinado
    `{"source": {...}, "items": [...]}` gerado a partir dos campos SOURCE e ITEM
    do template. `additionalProperties: false` em todos os níveis.
  - `prompt_builder.py`: `build_abstract_values_prompt(ctx, bibref, abstract)` /
    `_build_abstract_values_system_prompt(ctx)` — contrato JSON com `"source"` e
    `"items"` como chaves obrigatórias; reutiliza seções de GUIDELINES e índices;
    omite seção de formato de bloco.
  - `abstract_mode.py`: `_generate_abstract_syn(ctx, bibref, abstract, llm_client,
    context)` — caminho JSON com `call_json_async → assemble_source + assemble_items`;
    fallback automático para `build_abstract_prompt + call_async`.
  - `tests/test_abstract_mode.py`: `TestAbstractSchema` (4 casos), `TestAbstractValuesPrompt`
    (5 casos), `TestAssembleAbstractFromData` (2 casos, incluindo compilação real).

---

## [0.6.0] — 2026-06-15

### Added

- **Pré-validação de bibref com abort precoce** — elimina o erro dominante E001
  (bibref inexistente no `.bib`) antes de gastar qualquer chamada LLM.
  - `ctx["bib_keys"]` em `project_loader.py`: lista ordenada das chaves do `.bib`
    parseado pelo compilador, sem reparse adicional.
  - `assert_bibref_known(ctx, bibref)` *(novo)*: valida que o bibref (com ou sem `@`)
    existe em `bib_keys`; levanta `ValueError` com amostra das chaves disponíveis e,
    quando o `.synp` traz `DESCRIPTION`, cita a convenção do projeto.
  - `item_mode.py` e `document_mode.py`: guard chamado logo após `load_project`, antes
    de qualquer chamada LLM.
  - `tests/test_item_mode.py`: `TestAssertBibrefKnown` (4 casos) + `test_bib_keys_populated`.

- **Opção 3 — geração via JSON + assembler determinístico** — o LLM devolve apenas
  valores em JSON; o Python monta a moldura estrutural inteira (palavras-chave, nomes de
  campo, indentação, `@{bibref}`, setas `->` de chains). Elimina por construção E022
  (campo desconhecido), E033/E015 (separador de CODE), E008/E010/E011 (sintaxe de chain)
  e fences Markdown. Ativo por padrão no backend openai-compat, com fallback automático.
  - `schema_builder.py` *(novo)*: `FieldSpec` → JSON Schema. CODE→array, ENUMERATED/
    ORDERED→`enum`, SCALE→integer com min/max de `[lo..hi]`, CHAIN→array de hops
    `{source, relation, target}` com `relation` por enum. `additionalProperties:false`.
  - `block_assembler.py` *(novo)*: dict de valores → texto Synesis. CODE→`", "`,
    CHAIN hops→`A -> rel -> B` com interleave de hops contíguos e snake_case;
    campos REQUIRED ausentes → `NA`; OPTIONAL ausentes omitidos; chaves extras ignoradas.
  - `llm_client.py`: `call_json` / `call_json_async` (retornam `None` para acionar
    fallback); `supports_json_schema()`; `response_format: json_schema` em `create_kwargs`;
    `_parse_json_response()` tolera fences de markdown.
  - `prompt_builder.py`: `build_item_values_prompt` / `build_document_values_prompt` —
    prompts sem seção de formato de bloco. Fallback de CODE menciona vírgula.
  - `item_mode.py` / `document_mode.py`: caminho `call_json → assembler → validate_and_fix`,
    com fallback para texto livre.
  - Testes: `test_schema_builder.py`, `test_block_assembler.py`, `test_call_json.py` *(novos)*.

- **NA fallback para campos REQUIRED ausentes** — quando o LLM omite ou deixa vazio um
  campo obrigatório, o assembler emite `campo: NA` em vez de omiti-lo, garantindo
  conformidade estrutural sem retry adicional.
  - `block_assembler.py`: `_assemble_block` recebe `required: set`; `assemble_items` /
    `assemble_source` passam `set(ctx["required_item"])` / `set(ctx["required_source"])`.
  - `tests/test_block_assembler.py`: 3 novos casos (`test_required_absent_field_gets_na`,
    `test_required_empty_string_gets_na`, `test_optional_absent_never_gets_na`).

- **Filtragem de ruído pré-chunking** (`text_cleaner.py`) — saneamento de documentos
  longos antes do envio ao LLM. Quatro camadas em ordem:
  1. Seções ATX com marcador de ausência (`Não informado.`, `Nenhum item cadastrado.`,
     `N/A.`) — cabeçalho + marcador removidos.
  2. Boilerplate Lattes/CNPq: rodapé de geração, endereço de CV, data de atualização.
  3. Paginação (`Página X de Y`) e separadores visuais (`----`, `____`).
  4. Espaços/tabs múltiplos → espaço único; `\n{3+}` → `\n\n`.
  - `text_cleaner.py` *(novo)*: `clean_document(text) → str` (stateless, idempotente).
  - `document_mode.py`: `clean_document` chamado após `read_document`, antes de
    `split_into_chunks`; log reporta redução percentual; `input_chars` no debug recorder
    reflete o tamanho pós-limpeza.
  - `tests/test_text_cleaner.py` *(novo)*: 18 testes (cada camada, idempotência,
    preservação de conteúdo real).

### Notes

- O modo `abstract` permanece no caminho de texto livre (envelope JSON combinado
  SOURCE+ITEM fica como follow-up). Os modos `item` e `document` usam o caminho JSON.
- Reinjeção/revalidação do SOURCE no loop de correção por chunk (E020/E022): fora de
  escopo, registrado para follow-up.
- Impacto do `text_cleaner` depende da origem do documento. O conversor Lattes utilizado
  neste projeto já entrega Markdown limpo (~1% de redução medida em documento real de
  95 k chars). Efeito maior em exportações HTML→Markdown genéricas.

---

## [0.5.0] — 2026-06-14

### Added

- **Flag `--debug` no modo `document`** — gera um relatório Markdown de auditoria
  do pipeline LLM ao lado do `.syn` de saída (`<projeto>_<bibref>_debug.md`),
  legível por pesquisadores não-técnicos.
  - **`synesis_coder/debug_log.py`** *(novo)*:
    - `DebugRecorder` — acumulador thread-safe de eventos (chamadas LLM, ciclos
      de validação, correções). Contexto por chunk propagado via `threading.local`
      (mesmo padrão de `_correction_local`), pois as chamadas LLM rodam em threads
      worker via `asyncio.to_thread`. Quando ausente (sem `--debug`), overhead zero.
    - `render_markdown()` / `write(path)` — relatório cronológico: cabeçalho da
      sessão → bloco SOURCE → por trecho (system prompt com GUIDELINES, user
      message, resposta bruta, latência, tokens) → verificação do compilador
      tentativa a tentativa (✅/🔴) com correções → resumo final.
    - `classify_error(err)` → `"structural" | "value" | "other"` (mesma taxonomia
      da Opção 0 do `Estudo_Reducao_Tokens`).
    - `translate_diagnostics(result)` — converte erros do compilador em frases
      amigáveis reaproveitando `to_cli_line()`, com o código técnico
      (`SYNESIS_E0xx`) anexado como nota secundária. Ignora `OrphanItem`.
  - **`synesis_coder/llm_client.py`**: `LLMClient.__init__` aceita `recorder=None`.
    `_call_sync_inner` mede latência e emite evento bruto (system/user/resposta/
    tokens/params resolvidos) apenas quando há recorder. `call_async`/`fix_async`
    aceitam `context` e o setam dentro da thread worker.
  - **`synesis_coder/validator.py`**: `validate_and_fix_async` aceita
    `recorder`/`context` e registra cada tentativa de validação e correção.
  - **`synesis_coder/modes/document_mode.py`**: cria o recorder quando `debug=True`,
    propaga contexto por chunk, registra header/footer e grava o relatório.
  - **`synesis_coder/cli.py`**: opção `--debug` no comando `document`.

- **Flag `--debug` no modo `abstract`** — gera `<projeto>_abstract_debug.md` no
  diretório de saída, reaproveitando o `DebugRecorder`. O recorder foi
  generalizado para unidades arbitrárias de processamento: `DebugRecorder(
  unit_type, unit_label, coding_step_title)` permite que a mesma estrutura
  renderize "Trecho N de M" (document) ou "Referência N de M — @bibref"
  (abstract). O contexto de cada entrada é `("entry", índice, total, bibref)`;
  o bibref aparece no título da seção.
  - **`synesis_coder/modes/abstract_mode.py`**: `process_abstract`/
    `_process_one_abstract`/`_process_batch` aceitam `debug`/contexto; criam o
    recorder, propagam o índice global da entrada entre batches e gravam o relatório.
  - **`synesis_coder/cli.py`**: opção `--debug` no comando `abstract`.

### Changed

- **Relatório de debug não trunca mais o conteúdo** — instruções de sistema
  (com GUIDELINES), mensagens do usuário (documento/abstract) e respostas da IA
  são exibidas na íntegra. O truncamento anterior (`… (truncado para
  legibilidade)`, limites de 1200/1500/2000 chars) impedia o pesquisador de
  auditar exatamente como o prompt foi montado e o que o documento entregou —
  justamente o propósito da flag. Removidos `_truncate()` e `SOURCE_PREVIEW_CHARS`.

### Fixed

- **Bloco SOURCE ausente no relatório de debug do modo `document`** — o evento
  da chamada SOURCE recebia `phase="chunk"` (em vez de `"source"`) porque o
  contexto era setado via `set_context()` na thread do event-loop, invisível à
  thread worker do `asyncio.to_thread`. Agora `_generate_source_block` passa
  `context=("source",)` diretamente a `call_async`, e a "Etapa 1 — Geração do
  bloco SOURCE" volta a aparecer.

- **`tests/test_debug_log.py`** — além dos testes do modo document, cobre a
  unidade `entry` (rótulos "Referência", exibição do bibref, cabeçalho/rodapé
  adaptados) e a renderização ordenada das entradas.

## [0.4.2] — 2026-06-12

### Added

- **Verbosity flags `-v`/`-q` on `synesis-coder` CLI** (`synesis_coder/cli.py`)
  - `-v` / `--verbose` (count): raises log level to DEBUG. Repeatable.
  - `-q` / `--quiet` (count): lowers to WARNING (`-q`) or ERROR (`-qq`). Repeatable.
  - Both options added to `main` group; wired through `_configure_logging(verbose, quiet)`.
  - Distinct from `--format` (which controls output *style* — plain vs. verbose token usage); `-v/-q` controls Python logging only.
  - `-v, --verbose` and `-q, --quiet` added to `Global Options:` block in `_build_main_help()`.

## [0.4.1] — 2026-06-11

### Added

- **Quality toolchain and CI** (`pyproject.toml`, `.pre-commit-config.yaml`, `.github/workflows/ci.yml`)
  - `ruff==0.15.17` and `mypy==1.15.0` added to `dev` extras (pinned, in sync with ecosystem).
  - `[tool.ruff]`: `line-length=100`, `target-version="py310"`; rules `["E","F","I","UP","B","SIM","C4"]`.
  - `[tool.mypy]`: `ignore_missing_imports=true`, `disallow_untyped_defs=false`.
  - `.pre-commit-config.yaml`: `ruff` (lint + `--fix`), `ruff-format`, `mypy`, standard file-hygiene hooks.
  - CI workflow (3 OS × 3 Python): `test` (pytest, skips `integration` marker), `lint`, `build`, `integration` (`synesis-coder --help/--version`).

- **`synesis>=0.5.5` constraint** (`pyproject.toml`)
  - Updated from `>=0.3.0`; aligns with the compatibility matrix documented in the README.

- **CLI snapshot tests** (`tests/test_cli.py`)
  - Structural anchor assertions on `--help` output and `--version` — regression guard for CLI changes.

### Changed

**`synesis_coder/cli.py`**
- **CLI fully translated to English and aligned with the synesis compiler pattern.**
  - `_build_main_help()`: all user-facing strings translated to English — title, description, group labels, command summaries, option descriptions, and footer hint.
  - Group labels renamed: "Ingestão & Extração" → "Ingestion & Extraction", "Estruturação & LLM" → "Structuring & LLM", "Pipeline ACT (Revisão e Consolidação)" → "ACT Pipeline (Review & Consolidation)".
  - Phase tags translated: "[Fase N]" → "[Phase N]" in critique / normalize / incorporate summaries.
  - Section header renamed: "Opções Globais:" → "Global Options:", "Comandos:" → "Commands:", "Uso:" → "Usage:".
  - Footer hint: "Execute 'synesis-coder COMANDO --help'…" → "Run 'synesis-coder COMMAND --help'…".
  - `_ex()`: "Exemplos:" → "Examples:"; all inline comments and example paths translated.
  - All nine epilogs (`_EPILOG_ITEM` … `_EPILOG_INCORPORATE`) rewritten in English with paths matching the English terminology (e.g. `annotations/`, `revisions/`).
  - All subcommand `help=` strings and docstrings translated to English.
  - `_SynesisGroup.get_help()` now writes via `sys.stdout.buffer` with explicit UTF-8 encoding (matching the synesis compiler fix), preventing character corruption on Windows terminals when `--help` is passed.

---

## [0.4.0] — 2026-06-11

### Added

**`synesis_coder/modes/document_mode.py`**
- **Semantic Chunking (structure-aware)**: `split_into_chunks` agora detecta automaticamente documentos com estrutura Markdown (≥2 cabeçalhos ATX `#`…`######`) e usa o novo modo semântico antes de cair no algoritmo size-based existente.
  - `_ATX_HEADER`: regex compilada de escopo de módulo para detecção de cabeçalhos.
  - `_has_markdown_structure(text, min_headers=2)`: retorna `True` se o texto tem pelo menos `min_headers` cabeçalhos ATX. Threshold de 2 evita tratar documentos com título único (sem subdivisão real) como estruturados.
  - `_parse_markdown_sections(text)`: divide o texto em `(header_line, section_text)` por cabeçalho ATX; preâmbulo antes do primeiro cabeçalho vira seção com `header_line` vazia.
  - `_split_by_headers(text, chunk_size, overlap)`: empacota seções consecutivas até `chunk_size`; seções maiores que o teto são subdivididas via `_split_by_sentences` com o cabeçalho da seção replicado como prefixo de contexto em cada subchunk.
- **Degradação graciosa**: documentos sem cabeçalhos (entrevistas `.txt`, texto corrido) continuam usando o algoritmo size-based (parágrafo → sentença) sem nenhuma alteração no comportamento.
- Interface `split_into_chunks(text, chunk_size, overlap)` **inalterada** — nenhuma quebra de CLI, API ou integração.

**`tests/test_document_mode.py`**
- `TestHasMarkdownStructure` (5 casos): cobertura de `_has_markdown_structure`.
- `TestParseMarkdownSections` (4 casos): parse em seções, preâmbulo, ausência de cabeçalhos.
- `TestSplitByHeaders` (5 casos): agrupamento de seções pequenas, subdivisão de seção gigante, dispatch semântico, preservação de conteúdo, fallback size-based.
- `test_fallback_for_text_without_headers`: regressão — texto corrido produz resultado coerente via fallback.

### Changed

- Docstring do módulo `document_mode.py` atualizada para descrever modo semântico + fallback.

---

## [0.3.3] — 2026-06-11

### Fixed

**`synesis_coder/llm_client.py`**
- **P1 — Detecção de truncamento**: `_call_sync_inner` agora inspeciona `finish_reason` (branch OpenAI) e `stop_reason` (branch Anthropic) após cada chamada LLM. Quando o modelo trunca a resposta por limite de tokens, emite `WARNING` com o valor de `max_tokens` usado. Antes, truncamentos eram silenciosos — o chunk retornava um bloco ITEM cortado no meio sem nenhuma indicação.
- **P1-bis — `max_tokens` dinâmico**: introduzida precedência de três camadas para `max_tokens`:
  1. `SYNESIS_CODER_MAX_TOKENS` (env) — vence tudo
  2. `min(teto_via_API, estimativa_por_chunk)` — dinâmico: `_estimate_max_tokens()` calcula `len(chars) / 4 × 1.2` com piso `_DEFAULT_MAX_TOKENS`; `_discover_model_output_cap()` consulta o teto do modelo via API (lazy, cacheado)
  3. Valor explícito do chamador (ex.: `suggest_mode` com 512)
  Corrige também um bug em que `SYNESIS_CODER_MAX_TOKENS` era ignorado quando `thinking=False` (agora o override de env se aplica a todos os modos).
- **`_DEFAULT_MAX_TOKENS = 4096`**: literal promovido a constante nomeada nas quatro assinaturas públicas (`call`, `fix`, `call_async`, `fix_async`) — sem quebra de interface.

**`synesis_coder/modes/document_mode.py`**
- **P3 — `_item_signature` sem hardcode**: o campo de quotation buscado para a assinatura de deduplicação era hardcoded como `text:`, que não existe no template lattes (usa `trecho:`). A assinatura retornava só chains → deduplicação excessiva (51→26 ITEMs com 60% overlap). Corrigido: `_item_signature(item_text, quotation_field=None)` recebe o nome real do campo derivado do `ctx["item_fields"]`.
- **P3 — deduplicação exata**: `merge_and_dedup` substituiu o threshold de 60% de overlap por igualdade exata de `frozenset`. ITEMs com chains distintas mas com alguma sobreposição não são mais descartados. Resultado imediato: 53 ITEMs extraídos → 53 ITEMs após deduplicação (zero perdas), vs. 26 ITEMs na versão anterior para o mesmo documento.

---

## [0.3.2] — 2026-06-10

### Changed

**`synesis_coder/llm_client.py`**
- `_wait_honoring_retry_after()` — nova função de espera usada pelos dois decoradores `@retry` (backends Anthropic e OpenAI-compat). Quando a API devolve um erro 429 com header `Retry-After`, aguarda exatamente o tempo indicado em vez de calcular backoff exponencial cego. Fallback: mantém o `wait_exponential(multiplier=2, min=4, max=60)` original quando o header está ausente. Comportamento sem 429 é byte-a-byte idêntico ao anterior.
- Os dois decoradores `@retry` em `_call_sync_inner` (branch OpenAI linha ~397 e branch Anthropic linha ~452) substituem `wait=wait_exponential(...)` por `wait=_wait_honoring_retry_after`. O controle reativo de `Retry-After` agora cobre ambos os backends; o sleep proativo por janela de tokens continua exclusivo do backend Anthropic.

---

## [0.3.1] — 2026-04-25

### Fixed

**`synesis_coder/modes/incorporate_mode.py`**
- `_META_TAGS` ampliado: adicionados `"note"`, `"reason_detail"` e `"phase"`. O LLM de critique usava `# $note:` como raciocínio livre; anteriormente `incorporate` tentava substituir o campo `note:` do ITEM com esse texto.
- `_replace_field_value`: quando um ITEM tem múltiplos campos de mesmo nome (ex: vários `chain:` num ITEM complexo), a substituição agora faz match por **nó-fonte** — extrai o primeiro token antes de `->` da sugestão e seleciona a ocorrência cujo valor atual começa com o mesmo nó. Antes, sempre substituía a primeira ocorrência, independente de qual chain o LLM endereçava.
- `_apply_revision_tags`: chaves numeradas geradas pelo parser de critique (`chain.1`, `chain.2`) são normalizadas para o nome de campo base antes da substituição.

**`synesis_coder/modes/critique_mode.py`**
- `_parse_critique_response`: quando o LLM emite múltiplos `# $chain:` (um por chain a corrigir num ITEM com vários campos chain), as ocorrências adicionais são armazenadas com sufixo numérico (`chain.1`, `chain.2`) em vez de sobrescrever a chave anterior.

**`synesis_coder/prompt_builder.py`**
- `_build_critique_output_format`: introduzido `# $reason_detail:` como tag explícita para explicações livres do LLM (substitui o uso incorreto de `# $note:`). Adicionadas instruções explícitas: (a) nunca emitir `# $note:`, (b) ao corrigir múltiplos chains num ITEM, manter o mesmo nó-fonte em cada `# $chain:` para identificação unívoca da ocorrência.

---

## [0.3.0] — 2026-04-25

### Added

**Pipeline ACT (Annotation with Critical Thinking) — 4 fases**

Implementação das Fases 2, 3 e 4 do pipeline ACT descrito em `Estudo_Phases_Coder.md`.
A Fase 1 (Extração) era o comportamento pré-existente de `document` / `item`.

**`synesis_coder/synr_io.py`** *(novo)*
- Formato `.synr` — superconjunto sintático de `.syn`: comentários `# $key: value` e blocos `# REVISION` são ignorados pelo compilador Synesis (gramática inalterada)
- `SynrDocument` — dataclass com `header`, `content` e `item_revisions`
- `parse_synr(path)` — lê `.synr` ou `.syn`; extrai cabeçalho e blocos `# REVISION` por ITEM
- `write_synr(path, doc)` — persiste `SynrDocument` em disco
- `create_synr(syn_content, header, item_revisions)` — injeta blocos `# REVISION` no conteúdo `.syn` original sem alterar nenhum byte fora dos ITEMs afetados
- `extract_revision_tags(item_block)` — extrai tags `# $key: value` de um bloco ITEM
- `serialize_revision_block(tags)` — serializa dict de tags para formato `# REVISION`

**`synesis_coder/modes/critique_mode.py`** *(novo)*
- Subcomando `critique` — Fase 2 do pipeline ACT
- Por ITEM: invoca LLM configurado para critique (`SYNESIS_CODER_CRITIQUE_MODEL`) e avalia fidelidade textual dos campos ao abstract/fonte
- Items com `suspicion_score >= threshold` (padrão: 0.20) recebem bloco `# REVISION` no `.synr` gerado
- Concorrência via `asyncio.gather` com `Semaphore` configurável
- Prioridade de texto-fonte: abstract completo do `.bib` > campo `text` do ITEM > sentinel
- `_parse_critique_response()` aceita formato `# $key: value` (preferido) e `key: value` (fallback)

**`synesis_coder/modes/normalize_mode.py`** *(novo)*
- Subcomando `normalize` — Fase 3 do pipeline ACT
- Constrói inventário global de códigos cross-file: conceitos de campos `chain` e valores de campos `code`
- Normalização determinística: agrupa variantes pela chave `lowercase+underscore`; canonical = variante mais frequente (desempate: forma com underscore > ordem alfabética)
- LLM em chunks (`SYNESIS_CODER_NORMALIZATION_MODEL`) para grupos residuais com ≥2 variantes após normalização determinística
- Aceita sugestões LLM com `merge_confidence >= confidence_threshold` (padrão: 0.65)
- `_substitute_code_in_chain()` — substituição token-a-token preservando relações (`ENABLES`, `INFLUENCES`, etc.)
- `_write_inventory_txt()` — inventário de códigos em TXT com contagens e canonical por grupo
- Emite um `.synr` por arquivo de entrada com blocos `# REVISION` contendo `# $chain:` e/ou `# $code:`

**`synesis_coder/modes/incorporate_mode.py`** *(novo)*
- Subcomando `incorporate` — Fase 4 do pipeline ACT (determinístico, sem LLM)
- Aplica tags `# $<field>:` por ITEM com validação sintática via `synesis.load()` antes de cada substituição; rejeita com rollback e warning se a substituição quebrar a compilação
- Remove todos os blocos `# REVISION` e linhas de metadados `# $key: value`
- Grava métricas no cabeçalho do `.syn` final: `fields_changed`, `fields_rejected`, `items_revised`, `ACS` (Annotation Change Score = changed / (changed + rejected)), `timestamp`, `source`
- `_validate_phase_env()` em `cli.py` — valida variáveis de ambiente por fase com fallback para `SYNESIS_CODER_MODEL` e mensagem instrucional quando ausentes

**`synesis_coder/prompt_builder.py`**
- `build_critique_prompt(ctx, item_block, source_text)` — prompt parametrizado pelos `FIELD` + `GUIDELINES` do template; inclui critérios por campo e guia de pontuação de suspeição (0.00–1.00)
- `build_normalization_prompt(ctx, code_groups)` — prompt para canonicalização semântica de grupos de códigos residuais; output estruturado com `# $group:`, `# $suggested_canonical:`, `# $merge_confidence:`

**`synesis_coder/cli.py`**
- `_validate_phase_env(phase_name)` — valida `SYNESIS_CODER_<PHASE>_MODEL` com fallback para `SYNESIS_CODER_MODEL`; verifica `ANTHROPIC_API_KEY` quando backend = anthropic
- Subcomando `critique` — `SYN_FILE`, `--project`, `--output`, `--concurrent`, `--threshold`, `--format`, `--model`
- Subcomando `normalize` — `SYNR_FILES...` (múltiplos), `--project`, `--output-dir`, `--concurrent`, `--confidence`, `--inventory`, `--format`, `--model`
- Subcomando `incorporate` — `SYNR_FILE`, `--project`, `--output`, `--format`
- Help principal atualizado com seção "PIPELINE ACT" e exemplos para cada novo subcomando
- Novos subcomandos exibidos em ciano no bloco `Commands:` para distinguir dos modos de extração (verdes)

**Testes**
- `tests/test_synr_io.py` — 30 testes: round-trip, parsing de tags, namespaces, integração com `synesis.load()`
- `tests/test_phase_env_validator.py` — 17 testes: precedência de variáveis, fallbacks, backends, mensagens de erro
- `tests/test_incorporate_mode.py` — 36 testes: substituição de campos, rejeição sintática, métricas ACS, integração com `synesis.load()`
- `tests/test_critique_mode.py` — 31 testes: extração de texto-fonte, parse de resposta LLM, fluxo com mock LLM, integração com compilador
- `tests/test_normalize_mode.py` — 44 testes: normalização de chave, extração de conceitos de chain, inventário cross-file, normalização determinística, parse LLM, geração de revisões

### Changed

- `synesis_coder/cli.py` — `_cmd_line()` reconhece `critique`, `normalize`, `incorporate` como nomes de subcomandos para colorização
- `synesis_coder/prompt_builder.py` — prompt de critique parametrizado pelos GUIDELINES do template (sem campos hardcoded)

---

## [0.2.0] — 2026-04-16

### Added

**`synesis_coder/llm_client.py`**
- `SYNESIS_CODER_THINKING_BUDGET` — ativa extended thinking (Anthropic Claude 4.x); 0 = desabilitado (padrão). Valores recomendados: 4000 leve / 8000 médio (face85) / 16000 pesado (ontology)
- `_get_thinking_budget()`, `_model_supports_thinking()`, `_THINKING_CAPABLE_MODELS` — detecta suporte ao thinking por modelo; emite aviso claro quando modelo incompatível, continua sem thinking
- `_get_env_temperature()` — `SYNESIS_CODER_TEMPERATURE` agora é lida e aplicada a todos os modos analíticos (`thinking=True`); antes era variável inerte
- `_get_max_tokens_override()` — `SYNESIS_CODER_MAX_TOKENS` agora é lida e aplicada a todos os modos analíticos; antes era variável inerte
- `call()` e `call_async()` aceitam `thinking_budget: int | None` — permite override pontual sem alterar o `.env`
- Bloco 1b no `.env` e `.env.example` com `claude-opus-4-7` (recomendado com `THINKING_BUDGET=8000`)

**`synesis_coder/prompt_builder.py`**
- Injeção de instrução `OUTPUT LANGUAGE` nos system prompts de item, abstract e ontology quando `output_language` está definido no contexto

**`synesis_coder/project_loader.py`**
- Lê `SYNESIS_CODER_LANGUAGE` do ambiente e expõe como `ctx["output_language"]`; `None` quando não definida (preserva comportamento v0.1.x)

**`synesis_coder/cli.py`**
- Flags `--thinking-budget INT`, `--language TEXT`, `--max-tokens INT`, `--temperature FLOAT` adicionadas aos comandos `item`, `abstract`, `document` e `ontology`
- Precedência: flag CLI > variável `.env` > default do modo
- Exemplos de extended thinking e `--language` adicionados ao help de `item`

### Changed

- `fix()` e `fix_async()` passam `thinking=False` — chamadas de correção não ativam extended thinking (economia de custo)
- Branch Anthropic de `_call_sync_inner` itera `response.content` por `block.type == "text"` em vez de acessar `content[0].text` diretamente — necessário para receber resposta correta quando `ThinkingBlock` precede o `TextBlock`
- `SYNESIS_CODER_TEMPERATURE` e `SYNESIS_CODER_MAX_TOKENS` passam a ter efeito real (antes documentadas mas inertes); `SYNESIS_CODER_MAX_RETRIES`, `MAX_RPM`, `MAX_INPUT_TPM` e `MAX_OUTPUT_TPM` já eram funcionais

### Fixed

- Documentação enganosa no `.env.example`: seção OPCIONAIS agora reflete corretamente quais variáveis são funcionais
- Mock de testes `_make_mock_anthropic_response` atualizado para `block.type = "text"` (compatível com nova iteração de content blocks)

---

## [0.1.5] — 2026-04-09

### Added

**`synesis_coder/modes/finetune_mode.py`** *(novo)*
- `process_finetune(output_path, project_path, input_path, enrich, concurrent, model, format)` — enriquece dataset Alpaca via LLM (Camada 2)
- Duas fontes de entrada mutuamente exclusivas: `--project` (compila e gera Camada 1 internamente via `build_alpaca_pairs()`) ou `--input` (carrega JSONL pré-gerado)
- `_quality_filter()` — descarta pares com instruction < 15 chars ou output < 10 chars; sempre aplicado antes do enriquecimento
- `_enrich_one()` — enriquece um par via LLM com concorrência controlada por `asyncio.Semaphore`
- Três tipos de enriquecimento (flag `--enrich`, repetível):
  - `vary` (padrão): paráfrase da instruction via LLM; aplicado a todos os pares; duplica aproximadamente o dataset
  - `didactic`: reformula chains como explicação pedagógica; apenas pares chain/causal
  - `counterfactual`: gera par "e se X fosse diferente?"; apenas pares chain/causal
- `_is_chain_pair()` — detecta pares chain/causal por palavras-chave na instruction
- `_parse_qa_response()` — extrai campos QUESTION/ANSWER de resposta estruturada do LLM
- `_deduplicate()` — remove pares com (instruction, input) idênticos após mescla
- Formato `verbose`: exibe fonte, tipos de enriquecimento, tokens e estatísticas

**`synesis_coder/cli.py`**
- Comando `finetune` adicionado ao grupo principal
- `--project PATH` / `--input PATH` (mutuamente exclusivos): fonte dos pares Alpaca
- `--output PATH` (obrigatório): destino do JSONL enriquecido
- `--enrich [vary|didactic|counterfactual]` (múltiplo, padrão `vary`)
- `--concurrent INTEGER` (padrão 5), `--format [plain|verbose]`, `--model TEXT`
- Help (`--help`) e seção "MODO finetune" no help global explicam as duas formas de uso e os três tipos de enriquecimento com exemplos comentados

---

## [0.1.4] — 2026-04-08

### Added

**`synesis_coder/token_usage.py`** *(novo)*
- `TokenUsage` — dataclass thread-safe que acumula `input_tokens`, `output_tokens`, `api_calls` e `corrections` ao longo de uma execução
- `record(input_tok, output_tok, is_correction)` — registra tokens de uma chamada com lock; `is_correction=True` incrementa `corrections`
- `summary_line()` — formata linha para o terminal: `tokens: in X,XXX | out X,XXX | total X,XXX | calls N [| corrections N]`
- `reset()` — reinicia todos os contadores

**`synesis_coder/llm_client.py`**
- `self.usage: TokenUsage` — acumulador de sessão, exposto publicamente; reflete todas as chamadas do cliente desde sua instanciação
- `self._correction_local: threading.local` — flag por thread para marcação de correções; garante segurança em modos concorrentes (`abstract`, `document`, `ontology`) onde `fix_async()` corre em threads separadas via `asyncio.to_thread()`
- `_record_usage()` — agora acumula em `self.usage` além das deques de rate-limiting existentes; lê e reseta o flag `_correction_local.is_correction`
- `fix()` — seta `_correction_local.is_correction = True` antes de delegar para `call()`
- `fix_async()` — usa wrapper `_fix_in_thread()` para setar o flag *dentro* da thread worker, evitando que o flag do event loop seja lido pela thread errada; o rate-limiting proativo permanece no event loop
- Branch OpenAI de `_call_sync_inner` — registra tokens em `self.usage` (anteriormente ignorava `response.usage`)

**`synesis_coder/modes/`** — todos os 5 modos
- Formato `verbose` exibe `# tokens: in X | out X | total X | calls N` no cabeçalho de saída
- Modos afetados: `item_mode.py`, `suggest_mode.py`, `abstract_mode.py`, `document_mode.py`, `ontology_mode.py`
- Formato `plain` preservado inalterado (compatibilidade com pipes e extensão VSCode)

**`tests/test_token_usage.py`** *(novo)*
- `TestTokenUsageRecord` (3): acumulação, `total_tokens`, flag `is_correction`
- `TestTokenUsageSummaryLine` (3): formatação com/sem correções, estado zerado
- `TestTokenUsageReset` (1): `reset()` zera todos os campos
- `TestTokenUsageThreadSafety` (1): 10 threads concorrentes sem race condition
- `TestLLMClientCorrectionFlag` (6): `call()` não marca correção; `fix()` marca; reset após uso; `fix_async()` marca; concorrência de `fix_async()` sem colisão de flags

### Changed

**`tests/test_item_mode.py`**, **`tests/test_document_mode.py`**
- Testes de formato verbose (`test_item_verbose_format`, `test_process_document_verbose_format`) verificam presença de `"tokens:"` no output

---

## [0.1.3] — 2026-04-06

### Added

**`synesis_coder/modes/suggest_mode.py`** *(novo)*
- `process_suggest(project_path, text, format, model)` — sugere códigos relevantes para um trecho de texto
- Fluxo adaptativo: dois passos (tópico → código) para projetos com > 100 códigos; passo único para projetos menores
- `_select_topics()` — passo 1: LLM identifica 2-4 tópicos relevantes dentre os disponíveis no projeto; fallback por frequência se resposta inválida
- `_build_enriched_code_list()` — filtra e enriquece a lista de códigos com frequência (`code_index["stats"]`) e descrição semântica (`ontology_index["ontology_description"]`); limita a 60 códigos por chamada
- `_postprocess()` — verifica sugestões e marca automaticamente `[NEW]` em códigos que não existem no projeto

**`synesis_coder/prompt_builder.py`**
- `build_topic_filter_prompt(available_topics, text)` — prompt mínimo para passo 1 (identificação de tópicos); ~130 tokens, temperatura 0.0
- `build_suggest_prompt(ctx, text, enriched_codes)` — prompt para sugestão de códigos; inclui contexto do projeto (truncado a 200 chars), lista enriquecida e formato de resposta bullet

**`synesis_coder/cli.py`**
- Subcomando `suggest`: `--project`, `--text`, `--format` (plain/verbose), `--model`
- Seção de exemplos do `suggest` adicionada ao help do CLI

### Changed

**`synesis_coder/cli.py`**
- Help do CLI atualizado com seção "MODO suggest" e exemplos

---

## [0.1.2] — 2026-04-04

### Added

**`synesis_coder/llm_client.py`**
- Suporte a backends OpenAI-compatíveis via `SYNESIS_CODER_BACKEND=openai`
- `SYNESIS_CODER_API_URL` — base URL do endpoint (Ollama local, RunPod, Together AI, etc.)
- `SYNESIS_CODER_API_KEY` — chave para APIs que exigem autenticação (Ollama: ignorada)
- Rate limiting desabilitado automaticamente no backend OpenAI (sem cotas externas)
- Retry adaptado por backend: `openai.APIStatusError` / `openai.APIConnectionError`
- `_translate_messages_openai()` — converte formato interno para OpenAI Chat Completions (campo `cache` ignorado silenciosamente)
- `_translate_messages_anthropic()` — código anterior renomeado, comportamento inalterado
- Fix messages traduzidos para inglês (melhor instruction-following em modelos menores)
- `openai>=1.0` adicionado como dependência core

### Fixed

**`synesis_coder/cli.py`**
- Modelo padrão exibido no help agora reflete corretamente o valor de `SYNESIS_CODER_MODEL` no `.env` — `load_dotenv()` chamado dentro de `_default_model()` antes de ler a variável de ambiente

### Changed

**`synesis_coder/prompt_builder.py`**
- Todos os prompts traduzidos de português para inglês para melhor instruction-following com modelos open-source menores (Qwen3, Gemma)

**`tests/test_abstract_mode.py`**, **`tests/test_document_mode.py`**
- Assertions atualizadas para refletir strings em inglês nos prompts

---

## [0.1.1] — 2026-04-01

### Fixed

**`synesis_coder/cli.py`**
- Forçar encoding UTF-8 em `sys.stdout`, `sys.stderr` e `sys.stdin` no topo do
  módulo, antes de qualquer `click.echo` — corrige corrupção de acentos e
  caracteres especiais quando invocado como processo filho pelo VSCode (Windows
  usa cp1252 por padrão)

**`synesis_coder/__main__.py`**
- Mesma correção de encoding UTF-8 para invocação via `python -m synesis_coder`

### Changed

**`synesis_coder/cli.py`**
- Help CLI completamente reformulado: exibe versão do `synesis-coder`, versão
  do compilador `synesis` e modelo LLM padrão em uso (lidos em runtime)
- Exemplos de uso para todos os 4 modos (`item`, `abstract`, `document`,
  `ontology`) com todas as opções relevantes documentadas
- Cores ANSI aplicadas ao help para facilitar leitura: títulos de seção em
  amarelo, comandos em verde, flags em ciano, comentários em cinza —
  automaticamente suprimidas em pipes e redirecionamentos (detecção de TTY)
- Subclasse `_SynesisGroup` bypassa o formatter do Click, preservando
  indentação e quebras de linha exatas nos exemplos de código

---

## [0.1.0] — 2026-03-23

### Added — Phase 2: `abstract` mode

**`synesis_coder/modes/abstract_mode.py`**
- `process_abstract(project_path, bibref, format, model)` — generates structured
  academic abstracts from the project's corpus of ITEM blocks for a given bibref
- Loads all ITEM blocks, excerpts QUOTATION/MEMO/NOTE fields (template-driven),
  and injects them as context into the LLM prompt
- Validates output via compiler; correction loop with temperature escalation

**`synesis_coder/prompt_builder.py`**
- `build_abstract_prompt(ctx, bibref, excerpts)` — assembles Anthropic API message
  list for abstract generation; system prompt cached, user message dynamic
- Excerpt injection: bibref metadata (author/year via BibTeX), field content per
  ITEM block, ordered by document position

---

### Added — Phase 3: `document` mode

**`synesis_coder/modes/document_mode.py`**
- `process_document(project_path, output, format, model)` — batch-generates ITEM
  blocks for all SOURCEs in a project that have no ITEM annotations yet
- Concurrent processing via `asyncio.Semaphore` (default 5 simultaneous calls)
- Progress reporting per source; appends results to a `.syn` output file

**`synesis_coder/llm_client.py`**
- `AsyncLLMClient` — async counterpart of `LLMClient` using `anthropic.AsyncAnthropic`
- Shared rate-limiting logic (RPM + TPM semaphores) across concurrent requests
- `call_async(messages, temperature)` / `fix_async(previous_output, errors, temperature)`

---

### Added — Phase 4: `ontology` mode

**`synesis_coder/modes/ontology_mode.py`**
- `process_ontology(project_path, output_path, update, concurrent, model, format)` —
  batch-generates ONTOLOGY entries for all codes found in the project corpus
- `_build_semantic_ctx(code, ctx)` — assembles rich per-code context:
  frequency (# items using the code), sources (# distinct SOURCEs), relations
  from CHAIN fields (up to 15), co-occurrences with other codes (up to 20),
  representative examples (up to 3 excerpts from QUOTATION/NOTE fields)
- `_get_pending_codes(ctx, update)` — with `--update`: skips codes already
  defined in `ontology_index`; without: generates all codes
- Concurrent processing via `asyncio.Semaphore`
- Raises `ValueError` if the project template has no ONTOLOGY scope fields

**`synesis_coder/prompt_builder.py`**
- `build_ontology_prompt(ctx, code, semantic_ctx)` — ontology prompt with cached
  system message (template fields, project description, available TOPIC codes)
  and dynamic user message (code name, semantic stats, relations, co-occurrences,
  examples)

**`synesis_coder/validator.py`**
- `validate_ontology_entry(output, ctx, llm_client, ontology_key, max_tries)` —
  validates ONTOLOGY blocks via `synesis.load(..., ontology_contents={key: output})`
- `validate_ontology_entry_async(...)` — async counterpart for concurrent use
- `_extract_ontology_blocks(text)` — extracts only `ONTOLOGY...END ONTOLOGY`
  blocks from LLM output (discards ITEM/SOURCE noise)

**`synesis_coder/project_loader.py`**
- `load_project()` now returns `required_ontology: List[str]` — required fields
  in ONTOLOGY scope, derived from `result.template.required_fields[Scope.ONTOLOGY]`
- `has_ontology_scope: bool` — True when template defines at least one ONTOLOGY field

**`synesis_coder/cli.py`**
- `ontology` subcommand fully implemented: `--project`, `--output`, `--update`,
  `--concurrent` (default 5), `--format`, `--model`

---

### Added — Backup feature

- When running `ontology` mode **without** `--update` and the output `.syno` already
  exists, a backup is automatically created as `{stem}_bkp.syno` before overwriting
- Prevents accidental loss of hand-curated ontology entries

---

### Added — Tests

**`tests/test_ontology_mode.py`** — 15 unit tests + 3 integration tests:
- `TestGetPendingCodes` (3): all codes returned without `--update`; defined codes
  excluded with `--update`; empty result when all codes already defined
- `TestBuildSemanticCtx` (4): frequency/source counts; relation extraction from
  CHAIN triples; examples from QUOTATION fields; graceful empty ctx for codes with
  no linked data
- `TestOntologyPromptBuilder` (5): system + user structure; system prompt cached;
  code name in user message; frequency/source stats in user message; relations in
  user message
- `TestValidateOntologyEntry` (3): single ONTOLOGY block extracted; ITEM/SOURCE
  blocks discarded; empty string on no blocks
- `TestOntologyModeIntegration` (3, require `ANTHROPIC_API_KEY`): social_acceptance
  generates valid entry; `--update` skips existing codes; thompson project raises
  `ValueError` (no ONTOLOGY scope)

---

### Changed

- `--version` flag now reports `0.1.0`

---

## [0.0.1] — 2026-03-10

### Added — Phase 1: `item` mode

This release implements the MVP of `synesis-coder`: generating Synesis ITEM blocks
from text and a bibliographic reference, with compiler-based validation and an
automatic LLM correction loop.

#### New modules

**`synesis_coder/project_loader.py`**
- `load_project(project_path, load_annotations, load_ontology)` — the single
  function that invokes `synesis.load()` to load project context
- Separates fields by scope (`SOURCE`, `ITEM`, `ONTOLOGY`) from
  `result.template.field_specs`
- Detects the `CHAIN` field in `ITEM` scope and extracts its relations
- Builds `code_index` by combining `code_usage` (from `CODE` fields) with nodes
  from `all_triples` — so CHAIN-only projects (no `CODE` field) still get a
  populated index
- Builds `topic_index` from `linked_project.topic_index`
- Reads project description via `result.linked_project.project.description`
  (the compiler already processes the `DESCRIPTION...END DESCRIPTION` block)
- `load_ontology=False` by default — prevents errors when loading projects
  whose `.syno` references fields absent from the current template
- Bibliography (`.bib`) always loaded regardless of `load_annotations` flag,
  since it is required for compiler validation

**`synesis_coder/prompt_builder.py`**
- `build_item_prompt(ctx, bibref, text)` — assembles the Anthropic API message
  list with prompt caching on the system message
- Cached system prompt contains: absolute Synesis format rules, project
  description, per-field instructions derived from the template, existing
  concept index (`code_index`), and existing topic index (`topic_index`)
- `_field_instruction(name, spec, ctx)` — generates per-field instruction using
  `guidelines` > `description` > generic instruction by `FieldType`
- `CHAIN` fields: injects available relations and list of existing concepts
- `ORDERED`/`ENUMERATED` fields: injects allowed values with labels
- `SCALE` fields: injects range from format string
- Dynamic user message: `BIBREF: @{bibref}` + `<text>{text}</text>`
- Prompt caching active from `item` mode (reduces latency and cost per session)

**`synesis_coder/llm_client.py`**
- `LLMClient` class — the only module that imports `anthropic`
- Loads `ANTHROPIC_API_KEY` via `python-dotenv` (`.env` in project root)
- Supports alternative model via `model` parameter or `SYNESIS_CODER_MODEL` env var
- Default model: `claude-opus-4-6`
- Rate limiting: RPM semaphore + 60-second sliding window for TPM
  (input and output tokens tracked separately)
- `call(messages, temperature)` — translates internal format to Anthropic API
- `fix(previous_output, errors, temperature)` — correction call with previous
  output and compiler diagnostics
- `_translate_messages()` — converts `[{"role", "content", "cache"}]` to
  `system` blocks with `cache_control` and the API `messages` list

**`synesis_coder/validator.py`**
- `validate_and_fix(output, ctx, llm_client, annotation_key, max_tries)` —
  validates output via `synesis.load()` and requests LLM corrections if invalid
- `_has_structural_errors(result)` — filters `OrphanItem` from the error list;
  `OrphanItem` (ITEM without a corresponding SOURCE) is expected when validating
  an isolated ITEM — the SOURCE exists in the project's `.syn` but is not loaded
  to avoid exceeding API token limits
- `_extract_item_blocks(text)` — extracts only `ITEM...END ITEM` blocks from
  the output, discarding `SOURCE`, `ONTOLOGY`, or markdown blocks the LLM adds
  even when instructed not to
- `_strip_markdown_fences(text)` — removes ` ``` ` delimiters from LLM output
- Temperature escalation across correction attempts:
  `CORRECTION_TEMPERATURES = [0.0, 0.2, 0.5]` — avoids deterministic loops
- Error fallback: commented error header prepended to last output when all
  correction attempts are exhausted

**`synesis_coder/modes/item_mode.py`**
- `process_item(project_path, bibref, text, format, model)` — orchestrates the
  full pipeline: load project → build prompt → call LLM → validate
- `plain` format: returns only the Synesis ITEM blocks (for piping to `.syn`
  files or editor use)
- `verbose` format: prepends a header with validation status, model, bibref,
  and timestamp (for interactive terminal use)

**`synesis_coder/cli.py`**
- Click CLI with four subcommands: `item`, `abstract`, `document`, `ontology`
- `--version` flag shows `0.0.1` (read from `pyproject.toml` via
  `importlib.metadata`)
- Usage examples included in the root command `--help`
- `abstract`, `document`, `ontology` subcommands print an informative message
  and exit with code 1 (pending implementation in future phases)

**`synesis_coder/__main__.py`**
- Enables invocation via `python -m synesis_coder`

#### Support files

**`pyproject.toml`**
- Dependencies: `synesis>=0.3.0`, `anthropic>=0.40.0`, `click>=8.0`,
  `tenacity>=8.0`, `bibtexparser>=1.4`, `python-dotenv>=1.0`
- Entry point: `synesis-coder = "synesis_coder.cli:main"`
- Build backend: `setuptools.build_meta`

**`.env.example`**
- Configuration template with required `ANTHROPIC_API_KEY` and optional vars:
  `SYNESIS_CODER_MODEL`, `SYNESIS_CODER_MAX_RETRIES`, `SYNESIS_CODER_TEMPERATURE`,
  and rate limiting limits

**`.gitignore`**
- `.env` and variants excluded (except `.env.example`)
- Python build artifacts: `__pycache__`, `*.pyc`, `.eggs`, `dist`, `build`, `.venv`

#### Tests

**`tests/test_item_mode.py`** — 17 tests using real projects from `d:/GitHub/case-studies/`:

*`TestProjectLoader` (6 tests — no LLM required):*
- `test_load_social_acceptance` — full template with GUIDELINES, ORDERED,
  ENUMERATED, SCALE, CHAIN
- `test_load_thompson_no_ontology_scope` — template without ONTOLOGY scope
- `test_load_nave` — template without CHAIN field
- `test_load_aids_corpus` — template with CHAIN and Portuguese relations, no GUIDELINES
- `test_code_index_populated` — projects with existing `.syn` populate `code_index`
- `test_project_not_found_raises` — `FileNotFoundError` for invalid path

*`TestPromptBuilder` (6 tests — no LLM required):*
- `test_prompt_structure` — system (cacheable) + user (dynamic) messages
- `test_system_prompt_contains_project_description` — DESCRIPTION block injected
- `test_system_prompt_contains_field_instructions` — ITEM fields listed
- `test_system_prompt_contains_chain_relations` — CHAIN relations included
- `test_user_message_contains_bibref_and_text` — bibref and text in user message
- `test_prompt_no_ontology_scope` — works correctly without ONTOLOGY scope

*`TestItemModeIntegration` (5 tests — require `ANTHROPIC_API_KEY`):*
- `test_item_social_acceptance_compiles` — output compiles for complex template
- `test_item_thompson_no_ontology_scope` — item mode works without ONTOLOGY scope
- `test_item_aids_corpus_compiles` — template with Portuguese relations
- `test_item_verbose_format` — status header present in verbose format
- `test_item_synesis_init_project` — compatibility with `synesis init` projects

#### Architectural decisions

- **Total compiler coupling**: all template, project, bibliography, and annotation
  reads go through `synesis.load()` — compiler updates are absorbed automatically
- **Dynamic templates**: no field name, scope, or relation is hardcoded — everything
  derived from `result.template.field_specs` at runtime
- **GUIDELINES as primary instruction**: `guidelines` > `description` > generic
  instruction by `FieldType`
- **DESCRIPTION via compiler**: `result.linked_project.project.description`
  instead of regex over `project_content`
- **`OrphanItem` ignored in item mode validation**: isolated ITEM has no SOURCE
  in the same file — filtered in `_has_structural_errors()`
- **`code_index` for CHAIN-only projects**: combines `code_usage` (CODE fields)
  with nodes from `all_triples` (CHAIN fields)
- **`load_ontology=False` default**: prevents errors in projects whose `.syno`
  references fields absent from the template (thompson_bible case)
- **`.bib` always loaded**: required for compiler validation regardless of
  `load_annotations` flag
- **Output cleaning pipeline**: `_strip_markdown_fences` → `_extract_item_blocks`
  → validation → correction loop
- **Prompt caching from item mode**: system prompt built once per session,
  marked with `cache_control: ephemeral`

---

[0.12.0]: https://github.com/usuario/synesis-coder/compare/v0.11.0...v0.12.0
[0.11.0]: https://github.com/usuario/synesis-coder/compare/v0.10.0...v0.11.0
[0.10.0]: https://github.com/usuario/synesis-coder/compare/v0.9.0...v0.10.0
[0.9.0]: https://github.com/usuario/synesis-coder/compare/v0.8.0...v0.9.0
[0.8.0]: https://github.com/usuario/synesis-coder/compare/v0.7.0...v0.8.0
[0.7.0]: https://github.com/usuario/synesis-coder/compare/v0.6.2...v0.7.0
[0.6.2]: https://github.com/usuario/synesis-coder/compare/v0.6.1...v0.6.2
[0.6.1]: https://github.com/usuario/synesis-coder/compare/v0.6.0...v0.6.1
[0.6.0]: https://github.com/usuario/synesis-coder/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/usuario/synesis-coder/compare/v0.4.2...v0.5.0
[0.4.2]: https://github.com/usuario/synesis-coder/compare/v0.4.1...v0.4.2
[0.4.1]: https://github.com/usuario/synesis-coder/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/usuario/synesis-coder/compare/v0.3.3...v0.4.0
[0.3.3]: https://github.com/usuario/synesis-coder/compare/v0.3.2...v0.3.3
[0.3.2]: https://github.com/usuario/synesis-coder/compare/v0.3.1...v0.3.2
[0.3.1]: https://github.com/usuario/synesis-coder/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/usuario/synesis-coder/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/usuario/synesis-coder/compare/v0.1.5...v0.2.0
[0.1.5]: https://github.com/usuario/synesis-coder/compare/v0.1.4...v0.1.5
[0.1.4]: https://github.com/usuario/synesis-coder/compare/v0.1.3...v0.1.4
[0.1.3]: https://github.com/usuario/synesis-coder/compare/v0.1.2...v0.1.3
[0.1.2]: https://github.com/usuario/synesis-coder/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/usuario/synesis-coder/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/usuario/synesis-coder/releases/tag/v0.1.0
[0.0.1]: https://github.com/usuario/synesis-coder/releases/tag/v0.0.1
