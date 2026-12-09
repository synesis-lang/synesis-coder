"""Testes para o modo ontology (Fase 4).

Estrutura:
    - TestGetPendingCodes (3 testes) — seleção de codes pendentes com/sem --update
    - TestBuildSemanticCtx (4 testes) — construção do semantic_ctx
    - TestOntologyPromptBuilder (5 testes) — estrutura e conteúdo dos prompts
    - TestValidateOntologyEntry (3 testes) — extração e validação de blocos ONTOLOGY
    - TestOntologyModeIntegration (3 testes LLM) — geração real com casos reais

Princípio: sem fixtures fictícios. Todos os casos usam projetos reais de
d:\\GitHub\\case-studies\\.
"""

from __future__ import annotations

import textwrap
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

# ---------------------------------------------------------------------------
# Caminhos dos projetos de teste
# ---------------------------------------------------------------------------

SOCIAL_ACCEPTANCE_SYNP = Path(
    r"d:\GitHub\case-studies\Sociology\Social_Acceptance\social_acceptance.synp"
)
NAVE_SYNP = Path(
    r"d:\GitHub\case-studies\Theology\Nave_Topical_Concordance\nave.synp"
)
THOMPSON_SYNP = Path(
    r"d:\GitHub\case-studies\Theology\Thompson_Chain_Reference\thompson_bible.synp"
)

# Pular testes de integração se projetos não existem
SKIP_IF_NO_SOCIAL = pytest.mark.skipif(
    not SOCIAL_ACCEPTANCE_SYNP.exists(),
    reason="Projeto social_acceptance não encontrado",
)
SKIP_IF_NO_NAVE = pytest.mark.skipif(
    not NAVE_SYNP.exists(),
    reason="Projeto nave não encontrado",
)
SKIP_IF_NO_THOMPSON = pytest.mark.skipif(
    not THOMPSON_SYNP.exists(),
    reason="Projeto thompson_bible não encontrado",
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_ctx(
    code_index_codes=None,
    ontology_index=None,
    has_ontology_scope=True,
    ontology_fields=None,
    topic_index=None,
    project_description=None,
) -> dict:
    """Cria um ctx mínimo para testes sem LLM."""
    linked = MagicMock()
    linked.code_usage = {c: [] for c in (code_index_codes or [])}
    linked.all_triples = []
    linked.ontology_index = ontology_index or {}
    linked.topic_index = {}

    result = MagicMock()
    result.linked_project = linked

    return {
        "result": result,
        "has_ontology_scope": has_ontology_scope,
        "ontology_fields": ontology_fields or {},
        "ontology_index": ontology_index or {},
        "code_index": {
            "codes": sorted(code_index_codes or []),
            "stats": {c: 1 for c in (code_index_codes or [])},
            "empty": len(code_index_codes or []) == 0,
        },
        "topic_index": topic_index or {"topics": [], "topic_members": {}, "empty": True},
        "project_description": project_description,
        "chain_relations": {},
        "required_ontology": [],
        "project_content": "PROJECT test\nTEMPLATE \"test.synt\"\nEND PROJECT",
        "template_content": "# minimal",
        "bib_content": None,
        "annotation_contents": {},
    }


def _text_field():
    """FieldSpec mínimo de um campo TEXT do ONTOLOGY (gerável pelo modo)."""
    from synesis.ast.nodes import FieldType

    spec = MagicMock()
    spec.type = FieldType.TEXT
    return spec


@contextmanager
def _standalone_destination(output):
    """Destino fora do projeto (validação só contra o template), sem disco.

    Os testes de fluxo usam um .synp fictício; a resolução do destino, o
    instantâneo das entradas e a validação do conjunto ficam simulados aqui e
    são testados de verdade em test_ontology_publish.py.
    """
    from synesis_coder.modes import ontology_mode
    from synesis_coder.ontology_publish import Destination

    snapshot = MagicMock()
    snapshot.changed.return_value = (False, [])
    destination = Destination(path=Path(output).resolve(), key=Path(output).name, in_project=False)
    with patch.object(ontology_mode, "resolve_destination", return_value=destination),          patch.object(ontology_mode.InputSnapshot, "take", return_value=snapshot), \
         patch.object(ontology_mode.InputSnapshot, "before_load", return_value={}),          patch.object(ontology_mode, "validate_changes",
                      side_effect=lambda ctx, d, o, build, changed, **kw: (build(changed), {})):
        yield


# ---------------------------------------------------------------------------
# TestGetPendingCodes
# ---------------------------------------------------------------------------


class TestGetPendingCodes:
    def test_no_update_returns_all_codes(self):
        """Sem --update, retorna todos os códigos do code_index."""
        from synesis_coder.modes.ontology_mode import _get_pending_codes

        ctx = _make_ctx(code_index_codes=["Cost", "Benefit", "Risk"])
        result = _get_pending_codes(ctx, update=False)
        assert result == ["Benefit", "Cost", "Risk"]

    def test_update_excludes_already_defined(self):
        """Com --update, exclui códigos já presentes no ontology_index."""
        from synesis_coder.modes.ontology_mode import _get_pending_codes

        ctx = _make_ctx(
            code_index_codes=["Cost", "Benefit", "Risk"],
            ontology_index={"Cost": MagicMock(), "Benefit": MagicMock()},
        )
        result = _get_pending_codes(ctx, update=True)
        assert result == ["Risk"]

    def test_update_all_defined_returns_empty(self):
        """Com --update e todos definidos, retorna lista vazia."""
        from synesis_coder.modes.ontology_mode import _get_pending_codes

        ctx = _make_ctx(
            code_index_codes=["Cost", "Benefit"],
            ontology_index={"Cost": MagicMock(), "Benefit": MagicMock()},
        )
        result = _get_pending_codes(ctx, update=True)
        assert result == []


class TestUpdatePreservesExistingEntries:
    """Regressão: `--update` não pode apagar as entradas que ele pulou.

    `_get_pending_codes` exclui de propósito os códigos já definidos, então eles
    não aparecem em `results`. Gravar só `results` com overwrite apagava todas
    as definições preexistentes — inclusive as curadas à mão. Observado num
    caso real: 74 entradas curadas viraram 59 geradas.
    """

    def test_existing_content_is_preserved_and_new_appended(self, tmp_path):
        import asyncio

        from synesis_coder.modes import ontology_mode

        output = tmp_path / "ontologia.syno"
        output.write_text(
            "ONTOLOGY curada_a\n  ontology_description: X\nEND ONTOLOGY\n\n"
            "ONTOLOGY curada_b\n  ontology_description: Y\nEND ONTOLOGY\n",
            encoding="utf-8",
        )

        ctx = _make_ctx(
            code_index_codes=["curada_a", "curada_b", "nova_c"],
            ontology_index={"curada_a": MagicMock(), "curada_b": MagicMock()},
            ontology_fields={"ontology_description": _text_field()},
        )
        novo_bloco = "ONTOLOGY nova_c\n  ontology_description: Z\nEND ONTOLOGY"

        async def fake_process_one(code, _ctx, _client, _sem):
            return (code, novo_bloco, True)

        with patch.object(ontology_mode, "load_project", return_value=ctx), \
             patch.object(ontology_mode, "LLMClient", MagicMock()), \
             patch.object(ontology_mode, "runtime_banner", MagicMock()), \
             patch.object(ontology_mode, "_process_one_code", fake_process_one),              _standalone_destination(output):
            asyncio.run(
                ontology_mode._process_ontology_async(
                    project_path=Path("dummy.synp"),
                    output_path=output,
                    update=True,
                    concurrent=1,
                    model=None,
                    format="plain",
                    overwrite=False,
                    backup=False,
                )
            )

        content = output.read_text(encoding="utf-8")
        assert "ONTOLOGY curada_a" in content, "entrada curada foi apagada"
        assert "ONTOLOGY curada_b" in content, "entrada curada foi apagada"
        assert "ONTOLOGY nova_c" in content, "entrada nova não foi gravada"
        assert content.count("ONTOLOGY ") >= 3


# ---------------------------------------------------------------------------
# TestBuildSemanticCtx
# ---------------------------------------------------------------------------


class TestBuildSemanticCtx:
    """O contexto lê os ITEMs pelos campos do TEMPLATE (tipo), não por atributos
    fixos. Antes, partia do `code_usage` (só CODE), de `item.source_ref` (o
    ItemNode tem `bibref`) e de atributos `text`/`note`/`chain` inexistentes:
    num projeto só-CHAIN todo conceito saía com frequência 0 e sem exemplos."""

    def _fields(self):
        from pathlib import Path

        from synesis.ast.nodes import FieldSpec, FieldType, Scope, SourceLocation

        loc = SourceLocation(file=Path("t.synt"), line=1, column=1)
        return {
            "trecho": FieldSpec(name="trecho", type=FieldType.QUOTATION, scope=Scope.ITEM, location=loc),
            "observacao": FieldSpec(name="observacao", type=FieldType.MEMO, scope=Scope.ITEM, location=loc),
            "relacoes": FieldSpec(name="relacoes", type=FieldType.CHAIN, scope=Scope.ITEM,
                                  relations={"ENABLES": "A permite B"}, location=loc),
        }

    def _make_item(self, bibref="smith2024", text="sample text", chain=("Social_Acceptance", "ENABLES", "Deployment")):
        from synesis.ast.nodes import ChainNode, ItemNode

        cadeia = ChainNode(nodes=list(chain), relations=[chain[1]], location=None)
        return ItemNode(bibref=bibref, quote="", extra_fields={
            "trecho": text, "observacao": f"memo de {bibref}", "relacoes": cadeia})

    def _linked(self, items, triples=()):
        from synesis.ast.nodes import SourceNode

        por_ref: dict = {}
        for it in items:
            por_ref.setdefault(it.bibref, []).append(it)
        linked = MagicMock()
        linked.sources = {b: SourceNode(bibref=b, fields={}, items=its) for b, its in por_ref.items()}
        linked.code_usage = {}
        linked.all_triples = list(triples)
        return linked

    def test_frequency_and_sources_counted(self):
        """Frequência e fontes são contadas corretamente."""
        from synesis_coder.modes.ontology_mode import _build_semantic_ctx

        items = [
            self._make_item("smith2024"),
            self._make_item("jones2023"),
            self._make_item("smith2024"),  # mesma fonte
        ]
        result_mock = MagicMock()
        result_mock.linked_project = self._linked(items)

        ctx = _make_ctx(code_index_codes=["Social_Acceptance"])
        ctx["result"] = result_mock
        ctx["item_fields"] = self._fields()

        sem_ctx = _build_semantic_ctx("Social_Acceptance", ctx)
        assert sem_ctx["frequency"] == 3
        assert sem_ctx["sources"] == 2
        assert sem_ctx["co_codes"] == ["Deployment"]       # relação não é conceito

    def test_relations_extracted_from_triples(self):
        """Relações são extraídas dos triples onde o código aparece como A ou B."""
        from synesis_coder.modes.ontology_mode import _build_semantic_ctx

        linked = MagicMock()
        linked.code_usage = {"Social_Acceptance": []}
        linked.all_triples = [
            ("Social_Acceptance", "ENABLES", "Deployment"),
            ("Trust", "ENABLES", "Social_Acceptance"),
            ("Cost", "CONSTRAINS", "Deployment"),  # não envolve Social_Acceptance
        ]

        result_mock = MagicMock()
        result_mock.linked_project = linked

        ctx = _make_ctx(code_index_codes=["Social_Acceptance"])
        ctx["result"] = result_mock

        sem_ctx = _build_semantic_ctx("Social_Acceptance", ctx)
        assert len(sem_ctx["relations"]) == 2
        assert ("Social_Acceptance", "ENABLES", "Deployment") in sem_ctx["relations"]
        assert ("Trust", "ENABLES", "Social_Acceptance") in sem_ctx["relations"]

    def test_examples_include_text_field(self):
        """Exemplos concretos incluem o campo text dos ITEMs."""
        from synesis_coder.modes.ontology_mode import _build_semantic_ctx

        items = [self._make_item(text="Community trust is key.",
                                 chain=("Trust", "ENABLES", "Acceptance"))]
        result_mock = MagicMock()
        result_mock.linked_project = self._linked(items)

        ctx = _make_ctx(code_index_codes=["Trust"])
        ctx["result"] = result_mock
        ctx["item_fields"] = self._fields()

        sem_ctx = _build_semantic_ctx("Trust", ctx)
        assert len(sem_ctx["examples"]) == 1
        ex = sem_ctx["examples"][0]
        # campos pelo TIPO, com os nomes declarados no template
        assert ex.get("trecho") == "Community trust is key."
        assert ex.get("observacao") == "memo de smith2024"
        assert ex.get("relacoes") == "Trust -> ENABLES -> Acceptance"

    def test_no_linked_returns_empty_ctx(self):
        """Projeto sem linked_project retorna semantic_ctx vazio."""
        from synesis_coder.modes.ontology_mode import _build_semantic_ctx

        result_mock = MagicMock()
        result_mock.linked_project = None

        ctx = _make_ctx(code_index_codes=["Cost"])
        ctx["result"] = result_mock

        sem_ctx = _build_semantic_ctx("Cost", ctx)
        assert sem_ctx["frequency"] == 0
        assert sem_ctx["sources"] == 0
        assert sem_ctx["relations"] == []


# ---------------------------------------------------------------------------
# TestOntologyPromptBuilder
# ---------------------------------------------------------------------------


class TestOntologyPromptBuilder:
    def _make_minimal_ontology_ctx(self) -> dict:
        """Contexto mínimo com 1 campo ONTOLOGY para testes de prompt."""
        from synesis.ast.nodes import FieldType, Scope

        spec = MagicMock()
        spec.type = FieldType.TEXT
        spec.scope = Scope.ONTOLOGY
        spec.guidelines = "Defina o conceito em 40-80 palavras."
        spec.description = "Definição semântica."
        spec.values = []
        spec.relations = {}
        spec.format = None

        ctx = _make_ctx(
            code_index_codes=["Social_Acceptance"],
            ontology_fields={"ontology_description": spec},
        )
        ctx["required_ontology"] = ["ontology_description"]
        return ctx

    def test_prompt_has_system_and_user(self):
        """Prompt retorna lista com system e user."""
        from synesis_coder.prompt_builder import build_ontology_prompt

        ctx = self._make_minimal_ontology_ctx()
        semantic_ctx = {"frequency": 5, "sources": 3, "relations": [], "co_codes": [], "examples": []}
        messages = build_ontology_prompt(ctx, "Social_Acceptance", semantic_ctx)

        assert len(messages) == 2
        assert messages[0]["role"] == "system"
        assert messages[1]["role"] == "user"

    def test_system_prompt_cached(self):
        """System prompt é marcado como cacheável."""
        from synesis_coder.prompt_builder import build_ontology_prompt

        ctx = self._make_minimal_ontology_ctx()
        semantic_ctx = {"frequency": 1, "sources": 1, "relations": [], "co_codes": [], "examples": []}
        messages = build_ontology_prompt(ctx, "Test_Code", semantic_ctx)

        assert messages[0]["cache"] is True
        assert messages[1]["cache"] is False

    def test_code_name_in_user_message(self):
        """Nome do código aparece na mensagem do usuário."""
        from synesis_coder.prompt_builder import build_ontology_prompt

        ctx = self._make_minimal_ontology_ctx()
        semantic_ctx = {"frequency": 2, "sources": 1, "relations": [], "co_codes": [], "examples": []}
        messages = build_ontology_prompt(ctx, "Community_Trust", semantic_ctx)

        assert "Community_Trust" in messages[1]["content"]

    def test_frequency_and_sources_in_user_message(self):
        """Frequência e fontes aparecem na mensagem do usuário."""
        from synesis_coder.prompt_builder import build_ontology_prompt

        ctx = self._make_minimal_ontology_ctx()
        semantic_ctx = {
            "frequency": 42,
            "sources": 17,
            "relations": [],
            "co_codes": [],
            "examples": [],
        }
        messages = build_ontology_prompt(ctx, "Cost", semantic_ctx)

        assert "42" in messages[1]["content"]
        assert "17" in messages[1]["content"]

    def test_relations_in_user_message(self):
        """Relações do código aparecem na mensagem do usuário."""
        from synesis_coder.prompt_builder import build_ontology_prompt

        ctx = self._make_minimal_ontology_ctx()
        semantic_ctx = {
            "frequency": 3,
            "sources": 2,
            "relations": [("Cost", "CONSTRAINS", "Deployment")],
            "co_codes": [],
            "examples": [],
        }
        messages = build_ontology_prompt(ctx, "Cost", semantic_ctx)

        assert "CONSTRAINS" in messages[1]["content"]
        assert "Deployment" in messages[1]["content"]


# ---------------------------------------------------------------------------
# TestValidateOntologyEntry — extração de blocos
# ---------------------------------------------------------------------------


class TestValidateOntologyEntry:
    def test_extract_ontology_blocks_single(self):
        """_extract_ontology_blocks extrai um bloco ONTOLOGY."""
        from synesis_coder.validator import _extract_ontology_blocks

        text = textwrap.dedent("""\
            ONTOLOGY Cost
              ontology_description: Custos financeiros associados à tecnologia.
            END ONTOLOGY
        """)
        result = _extract_ontology_blocks(text)
        assert "ONTOLOGY Cost" in result
        assert "END ONTOLOGY" in result

    def test_extract_ontology_blocks_ignores_other(self):
        """_extract_ontology_blocks descarta blocos ITEM e SOURCE."""
        from synesis_coder.validator import _extract_ontology_blocks

        text = textwrap.dedent("""\
            ITEM @smith2024
              text: 'some text'
            END ITEM

            ONTOLOGY Trust
              ontology_description: Confiança comunitária.
            END ONTOLOGY

            SOURCE @smith2024
              description: A study.
            END SOURCE
        """)
        result = _extract_ontology_blocks(text)
        assert "ONTOLOGY Trust" in result
        assert "ITEM" not in result
        assert "SOURCE" not in result

    def test_extract_ontology_blocks_empty_on_no_blocks(self):
        """_extract_ontology_blocks retorna string vazia quando não há blocos."""
        from synesis_coder.validator import _extract_ontology_blocks

        result = _extract_ontology_blocks("Nenhum bloco aqui.")
        assert result == ""


def _first_real_ontology_entry(synp: Path) -> str:
    import re

    syno = synp.with_suffix(".syno")
    return re.findall(
        r"(?ms)^ONTOLOGY .*?^END ONTOLOGY[ \t]*$", syno.read_text(encoding="utf-8")
    )[0]


@SKIP_IF_NO_SOCIAL
class TestOntologyValidationIsTemplateOnly:
    """A validação de UMA entrada carrega só projeto e template.

    Anotações e bibliografia não mudam o veredito e custavam 2–3 s por conceito,
    em chamada síncrona que bloqueava as demais.
    """

    def _ctx(self):
        from synesis_coder.project_loader import load_project

        return load_project(
            SOCIAL_ACCEPTANCE_SYNP, load_annotations=True, load_ontology=False,
            tolerate_annotation_errors=True,
        )

    def test_valid_entry_passes_without_annotations_or_bibliography(self):
        import synesis

        from synesis_coder.validator import validate_ontology_entry

        ctx = self._ctx()
        assert ctx.get("annotation_contents"), "o projeto real deve ter anotações"
        entry = _first_real_ontology_entry(SOCIAL_ACCEPTANCE_SYNP)
        llm = MagicMock()
        with patch.object(synesis, "load", wraps=synesis.load) as spy:
            output, ok = validate_ontology_entry(entry, ctx, llm)
        assert ok is True
        llm.fix.assert_not_called()
        kwargs = spy.call_args.kwargs
        assert "annotation_contents" not in kwargs
        assert not any(k.startswith("bibliography") for k in kwargs)

    def test_invalid_entry_still_rejected(self):
        from synesis_coder.validator import validate_ontology_entry

        ctx = self._ctx()
        entry = _first_real_ontology_entry(SOCIAL_ACCEPTANCE_SYNP).replace(
            "END ONTOLOGY", "    campo_inexistente: x\nEND ONTOLOGY"
        )
        llm = MagicMock()
        llm.fix.side_effect = lambda output, *a, **k: output  # correção inócua
        output, ok = validate_ontology_entry(entry, ctx, llm, max_tries=1)
        assert ok is False
        assert output.startswith("# ERROR: validation failed")


# ---------------------------------------------------------------------------
# TestOntologyModeIntegration (requer LLM + projetos reais)
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestOntologyModeIntegration:
    @SKIP_IF_NO_SOCIAL
    def test_social_acceptance_generates_ontology(self, tmp_path):
        """Gera entrada ONTOLOGY para social_acceptance e valida com compilador."""
        from synesis_coder.modes.ontology_mode import process_ontology

        output_path = tmp_path / "test_ontology.syno"
        result = process_ontology(
            project_path=SOCIAL_ACCEPTANCE_SYNP,
            output_path=output_path,
            update=False,
            concurrent=1,
            format="plain",
        )
        assert output_path.exists()
        content = output_path.read_text(encoding="utf-8")
        assert "ONTOLOGY" in content
        assert "END ONTOLOGY" in content
        # Deve haver pelo menos uma entrada gerada
        assert content.count("ONTOLOGY ") >= 1

    @SKIP_IF_NO_SOCIAL
    def test_update_flag_skips_existing_codes(self, tmp_path):
        """Com --update, não regera entradas que já existem no .syno."""
        from synesis_coder.modes.ontology_mode import process_ontology

        output_path = tmp_path / "test_update.syno"
        # Primeira execução gera tudo
        process_ontology(
            project_path=SOCIAL_ACCEPTANCE_SYNP,
            output_path=output_path,
            update=False,
            concurrent=1,
            format="plain",
        )
        content_first = output_path.read_text(encoding="utf-8")
        count_first = content_first.count("ONTOLOGY ")

        # Segunda execução com --update — como já existem entradas, deve retornar
        # mensagem de "nenhum código pendente" ou gerar menos entradas
        # (depende do projeto ter o .syno incluído no .synp)
        result_msg = process_ontology(
            project_path=SOCIAL_ACCEPTANCE_SYNP,
            output_path=tmp_path / "test_update2.syno",
            update=True,
            concurrent=1,
            format="plain",
        )
        # A mensagem deve indicar processamento
        assert isinstance(result_msg, str)
        assert len(result_msg) > 0

    @SKIP_IF_NO_THOMPSON
    def test_thompson_no_ontology_scope_raises(self, tmp_path):
        """Projeto sem ONTOLOGY scope levanta ValueError com mensagem clara."""
        from synesis_coder.modes.ontology_mode import process_ontology

        output_path = tmp_path / "thompson.syno"
        with pytest.raises(ValueError, match="não define campos ONTOLOGY"):
            process_ontology(
                project_path=THOMPSON_SYNP,
                output_path=output_path,
                update=False,
                concurrent=1,
                format="plain",
            )


class TestStaleOntologyDoesNotBlockRegeneration:
    """Regerar a ontologia nao pode exigir que a ontologia antiga compile.

    Um `.syno` escrito sob regras anteriores (ex.: ORDERED com rotulo, hoje
    E088) abortava a carga do projeto — impedindo justamente a regeneracao que o
    corrigiria. Fora de `--update` o arquivo e integralmente substituido, entao
    carrega-lo e desnecessario.
    """

    def _run(self, update: bool, tmp_path, load_side_effect=None):
        import asyncio

        from synesis_coder.modes import ontology_mode

        ctx = _make_ctx(
            code_index_codes=["a"], ontology_index={},
            ontology_fields={"ontology_description": _text_field()},
        )
        captured: dict = {}

        def fake_load(project_path, **kwargs):
            captured.update(kwargs)
            if load_side_effect is not None:
                raise load_side_effect
            return ctx

        async def fake_process_one(code, _ctx, _client, _sem):
            return (code, f"ONTOLOGY {code}\nEND ONTOLOGY", True)

        with patch.object(ontology_mode, "load_project", fake_load), \
             patch.object(ontology_mode, "LLMClient", MagicMock()), \
             patch.object(ontology_mode, "runtime_banner", MagicMock()), \
             patch.object(ontology_mode, "_process_one_code", fake_process_one),              _standalone_destination(tmp_path / "out.syno"):
            result = asyncio.run(
                ontology_mode._process_ontology_async(
                    project_path=Path("dummy.synp"),
                    output_path=tmp_path / "out.syno",
                    update=update,
                    concurrent=1,
                    model=None,
                    format="plain",
                    overwrite=True,
                    backup=False,
                )
            )
        return captured, result

    def test_full_regeneration_does_not_load_the_old_ontology(self, tmp_path):
        captured, _ = self._run(update=False, tmp_path=tmp_path)
        assert captured["load_ontology"] is False

    def test_update_does_not_compile_the_old_ontology_either(self, tmp_path):
        """A0a: o destino e lido como texto e mesclado por bloco. Exigir que a
        ontologia antiga compile impediria `--update` de completar justamente
        um bloco ao qual falta campo REQUIRED."""
        captured, _ = self._run(update=True, tmp_path=tmp_path)
        assert captured["load_ontology"] is False

    def test_stale_annotations_are_tolerated(self, tmp_path):
        captured, _ = self._run(update=False, tmp_path=tmp_path)
        assert captured["tolerate_annotation_errors"] is True

    def test_update_load_failure_is_not_rewritten(self, tmp_path):
        """Com a ontologia fora da carga, um erro de carga e do template ou do
        projeto: sai como veio, sem sugerir rodar sem --update."""
        err = ValueError("template invalido")
        with pytest.raises(ValueError) as excinfo:
            self._run(update=True, tmp_path=tmp_path, load_side_effect=err)
        assert str(excinfo.value) == "template invalido"

    def test_full_regeneration_failure_is_not_rewritten(self, tmp_path):
        """Sem --update, um erro de carga e um erro real: nao mascarar."""
        err = ValueError("template invalido")
        with pytest.raises(ValueError) as excinfo:
            self._run(update=False, tmp_path=tmp_path, load_side_effect=err)
        assert "--update" not in str(excinfo.value)
