"""T-024.2 — Markdown vira `PageContent` com a mesma leitura do extrator de HTML."""

from __future__ import annotations

from geo_analyzer.domain.entities.page import PageContent
from geo_analyzer.infrastructure.http import extractor, markdown_extractor

MARKDOWN = """# Guia de GEO

Primeiro paragrafo com uma referencia a [um estudo](https://arxiv.org/abs/2311.09735)
e a uma [pagina interna](/sobre).

## Metodologia

- primeiro item da lista
- segundo item da lista

### Detalhe

Segundo paragrafo, com <https://exemplo.gov.br/dados> solto no texto.

## Resultados

Terceiro paragrafo do documento.
"""

HTML_EQUIVALENTE = """
<html><head><title>Guia de GEO</title></head><body>
<h1>Guia de GEO</h1>
<p>Primeiro paragrafo com uma referencia a
<a href="https://arxiv.org/abs/2311.09735">um estudo</a> e a uma
<a href="/sobre">pagina interna</a>.</p>
<h2>Metodologia</h2>
<ul><li>primeiro item da lista</li><li>segundo item da lista</li></ul>
<h3>Detalhe</h3>
<p>Segundo paragrafo, com <a href="https://exemplo.gov.br/dados">https://exemplo.gov.br/dados</a>
solto no texto.</p>
<h2>Resultados</h2>
<p>Terceiro paragrafo do documento.</p>
</body></html>
"""


def _markdown() -> PageContent:
    return markdown_extractor.extract(MARKDOWN, url="https://meusite.com.br/guia")


def test_titulos_viram_headings_com_o_nivel_do_markdown() -> None:
    content = _markdown()
    assert [(h.level, h.text) for h in content.headings] == [
        (1, "Guia de GEO"),
        (2, "Metodologia"),
        (3, "Detalhe"),
        (2, "Resultados"),
    ]


def test_itens_de_lista_sao_contados() -> None:
    assert _markdown().list_items == 2


def test_links_sao_absolutos_e_classificados_como_internos_ou_externos() -> None:
    content = _markdown()
    por_href = {link.href: link for link in content.links}

    assert por_href["https://arxiv.org/abs/2311.09735"].is_external is True
    assert por_href["https://arxiv.org/abs/2311.09735"].text == "um estudo"
    assert por_href["https://meusite.com.br/sobre"].is_external is False


def test_url_solta_no_texto_tambem_e_link() -> None:
    """Em Markdown a URL crua e clicavel; descartar-la zeraria `cite_sources`."""
    hrefs = {link.href for link in _markdown().links}
    assert "https://exemplo.gov.br/dados" in hrefs


def test_titulo_do_documento_vem_do_h1() -> None:
    assert _markdown().title == "Guia de GEO"


def test_marcacao_nao_vaza_para_o_texto() -> None:
    text = _markdown().text
    assert "#" not in text
    assert "](" not in text
    assert "um estudo" in text
    assert "primeiro item da lista" in text


def test_o_mesmo_documento_em_markdown_e_em_html_produz_a_mesma_leitura() -> None:
    """A tool mede rascunho com os mesmos criterios da pagina publicada.

    Compara o que os criterios realmente consomem: estrutura de headings,
    contagem de itens e links externos. O texto corrido nao e comparado
    caractere a caractere porque a quebra de linha do Markdown e do HTML
    difere por natureza.
    """
    md = _markdown()
    html = extractor.extract(HTML_EQUIVALENTE, url="https://meusite.com.br/guia")

    # Comparados como conjunto: o extrator de HTML agrupa por nivel e este
    # devolve na ordem do documento. Nenhum criterio le a ordem — `content_structure`
    # conta quantos headings ha em cada nivel —, e igualar as duas ordens trocaria
    # fidelidade ao documento por simetria que ninguem consome.
    assert sorted((h.level, h.text) for h in md.headings) == sorted(
        (h.level, h.text) for h in html.headings
    )
    assert md.list_items == html.list_items
    assert {link.href for link in md.external_links} == {link.href for link in html.external_links}
    assert len(md.paragraphs) == len(html.paragraphs)


def test_texto_puro_nao_inventa_estrutura() -> None:
    """`plain` nao tem marcacao: nenhum heading, nenhum link de marcacao."""
    content = markdown_extractor.extract_plain("Um texto corrido.\n\nCom dois paragrafos.")
    assert content.headings == ()
    assert content.list_items == 0
    assert content.paragraphs == ("Um texto corrido.", "Com dois paragrafos.")


def test_texto_puro_ainda_reconhece_url_escrita_por_extenso() -> None:
    content = markdown_extractor.extract_plain("Fonte: https://www.ibge.gov.br/dados acessado hoje")
    assert [link.href for link in content.links] == ["https://www.ibge.gov.br/dados"]
    assert content.links[0].is_external is True


def test_bloco_de_codigo_nao_vira_paragrafo_nem_link() -> None:
    markdown = """# T

```python
# isto e comentario, nao heading
print("https://nao-e-fonte.example")
```

Paragrafo de verdade.
"""
    content = markdown_extractor.extract(markdown, url="https://meusite.com.br/x")
    assert [h.text for h in content.headings] == ["T"]
    assert content.links == ()
    assert content.paragraphs == ("Paragrafo de verdade.",)
